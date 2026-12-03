"""Authentication selection, renewal, and cache safety using synthetic credentials."""

from contextlib import nullcontext
from datetime import datetime, timezone

import httpx
import pytest
from pydantic import SecretStr

from zero_agent import promotion_auth
from zero_agent.promotion_oauth import RefreshResult


@pytest.mark.asyncio
async def test_environment_credential_requires_no_vault_or_login(tmp_path, monkeypatch):
    def not_used(*args):
        pytest.fail("direct authentication should not open the vault")

    monkeypatch.setattr(promotion_auth, "get_vault_token", not_used)
    env = {"ZERO_PROMOTION_TELEGRAM_BOT_TOKEN": "fixture-telegram-token"}
    async with httpx.AsyncClient() as client:
        assert await promotion_auth.resolve_promotion_token(client, "telegram", tmp_path, env) == env[
            "ZERO_PROMOTION_TELEGRAM_BOT_TOKEN"
        ]
    assert promotion_auth.credential_source("telegram", tmp_path, env) == "environment"


@pytest.fixture
def synthetic_bundle(tmp_path, monkeypatch):
    bundle = {"client_id": "fixture-app", "refresh_token": "fixture-first-refresh"}
    writes = []
    monkeypatch.setattr(promotion_auth, "get_vault_token", lambda *args: None)
    monkeypatch.setattr(promotion_auth, "vault_has_oauth", lambda *args: True)
    monkeypatch.setattr(promotion_auth, "vault_refresh_lock", lambda *args: nullcontext())
    monkeypatch.setattr(promotion_auth, "get_vault_oauth", lambda *args: dict(bundle))

    def preserve(platform, updated, data_dir, environment):
        writes.append(dict(updated))
        bundle.clear()
        bundle.update(updated)

    monkeypatch.setattr(promotion_auth, "set_vault_oauth", preserve)
    return bundle, writes


@pytest.mark.asyncio
async def test_rotated_refresh_is_saved_before_token_is_used_and_cache_is_reused(
    tmp_path, monkeypatch, synthetic_bundle,
):
    bundle, writes = synthetic_bundle
    call_count = 0
    now = int(datetime(2026, 12, 3, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(promotion_auth.time, "time", lambda: now)

    async def refresh(*args, **kwargs):
        nonlocal call_count
        assert writes[-1]["refresh_state"] == "pending"
        call_count += 1
        return RefreshResult(
            status="refreshed", access_token=SecretStr("fixture-access"),
            refresh_token=SecretStr("fixture-rotated"), expires_in=300,
            scopes=("tweet.read", "tweet.write", "users.read"),
        )

    monkeypatch.setattr(promotion_auth, "refresh_x", refresh)
    async with httpx.AsyncClient() as client:
        result = await promotion_auth.resolve_promotion_token(client, "x", tmp_path, {})
        assert result == await promotion_auth.resolve_promotion_token(client, "x", tmp_path, {})
    assert result == "fixture-access"
    assert call_count == 1 and len(writes) == 2
    assert bundle["refresh_token"] == "fixture-rotated"
    assert bundle["expires_at"] == now + 300
    assert "refresh_state" not in bundle


@pytest.mark.asyncio
async def test_bad_scope_preserves_rotated_refresh_without_granting_access(tmp_path, monkeypatch, synthetic_bundle):
    bundle, _ = synthetic_bundle

    async def refresh(*args, **kwargs):
        return RefreshResult(
            status="error", access_token=SecretStr("fixture-not-for-use"),
            refresh_token=SecretStr("fixture-rotated-no-scope"), scopes=("users.read",),
        )

    monkeypatch.setattr(promotion_auth, "refresh_x", refresh)
    async with httpx.AsyncClient() as client:
        with pytest.raises(promotion_auth.PromotionAuthError, match="권한"):
            await promotion_auth.resolve_promotion_token(client, "x", tmp_path, {})
    assert bundle["refresh_token"] == "fixture-rotated-no-scope"
    assert "access_token" not in bundle


@pytest.mark.asyncio
async def test_ambiguous_single_use_refresh_is_not_replayed(tmp_path, monkeypatch, synthetic_bundle):
    bundle, _ = synthetic_bundle
    calls = []

    async def refresh(*args, **kwargs):
        calls.append(1)
        return RefreshResult(status="unknown")

    monkeypatch.setattr(promotion_auth, "refresh_x", refresh)
    async with httpx.AsyncClient() as client:
        with pytest.raises(promotion_auth.PromotionAuthError):
            await promotion_auth.resolve_promotion_token(client, "x", tmp_path, {})
        with pytest.raises(promotion_auth.PromotionAuthError, match="다시 연결"):
            await promotion_auth.resolve_promotion_token(client, "x", tmp_path, {})
    assert len(calls) == 1 and bundle["refresh_state"] == "reauthorize"
