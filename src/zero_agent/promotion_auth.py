"""Resolve scoped publisher credentials without exposing them to callers."""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path

import httpx

from .promotion_credentials import (
    get_vault_oauth,
    get_vault_token,
    set_vault_oauth,
    vault_has_oauth,
    vault_has_token,
    vault_refresh_lock,
)
from .promotion_oauth import refresh_reddit, refresh_x

AUTH_ENV = {
    "telegram": "ZERO_PROMOTION_TELEGRAM_BOT_TOKEN",
    "discord": "ZERO_PROMOTION_DISCORD_BOT_TOKEN",
    "slack": "ZERO_PROMOTION_SLACK_BOT_TOKEN",
    "x": "ZERO_PROMOTION_X_USER_TOKEN",
    "reddit": "ZERO_PROMOTION_REDDIT_USER_TOKEN",
}
OAUTH_PLATFORMS = {"x", "reddit", "slack"}
PUBLISH_SCOPES = {"x": {"tweet.read", "tweet.write", "users.read"},
                  "reddit": {"identity", "submit"}, "slack": {"chat:write"}}
REFRESH_MARGIN_SECONDS = 60


class PromotionAuthError(ValueError):
    pass


def credential_source(platform: str, data_dir: Path, environment: Mapping[str, str]) -> str | None:
    if environment.get(AUTH_ENV[platform], "").strip():
        return "environment"
    if vault_has_token(platform, data_dir, environment):
        return "encrypted_token"
    if platform in OAUTH_PLATFORMS and vault_has_oauth(platform, data_dir, environment):
        return "encrypted_oauth"
    return None


async def _refresh(
    client: httpx.AsyncClient, platform: str, bundle: dict, user_agent: str | None,
):
    if platform == "x":
        return await refresh_x(
            client, bundle["client_id"], bundle["refresh_token"], client_secret=bundle.get("client_secret"),
        )
    if platform == "slack":
        from .promotion_slack_oauth import refresh_slack

        if not bundle.get("client_secret"):
            raise PromotionAuthError("Slack 앱의 OAuth client secret을 등록하세요.")
        return await refresh_slack(
            client, bundle["client_id"], bundle["refresh_token"], client_secret=bundle["client_secret"],
        )
    if not user_agent:
        raise PromotionAuthError("Reddit OAuth 앱의 User-Agent 설정을 확인하세요.")
    return await refresh_reddit(
        client, bundle["client_id"], bundle["refresh_token"], client_secret=bundle.get("client_secret", ""),
        user_agent=user_agent,
    )


async def resolve_promotion_token(
    client: httpx.AsyncClient,
    platform: str,
    data_dir: Path,
    environment: Mapping[str, str],
    *,
    user_agent: str | None = None,
) -> str:
    direct = environment.get(AUTH_ENV[platform], "").strip()
    if direct:
        return direct
    token = get_vault_token(platform, data_dir, environment)
    if token:
        return token
    if platform not in OAUTH_PLATFORMS or not vault_has_oauth(platform, data_dir, environment):
        raise PromotionAuthError("게시 플랫폼의 전용 인증을 등록하세요.")

    with vault_refresh_lock(platform, data_dir):
        bundle = get_vault_oauth(platform, data_dir, environment)
        if not bundle:
            raise PromotionAuthError("게시 플랫폼의 OAuth 연결을 다시 확인하세요.")
        if bundle.get("refresh_state"):
            raise PromotionAuthError("직전 OAuth 갱신을 확인할 수 없습니다. 해당 계정을 다시 연결하세요.")
        cached_scope = bundle.get("scope") or " ".join(bundle.get("scopes", ()))
        scope_ok = not cached_scope or PUBLISH_SCOPES[platform] <= set(cached_scope.split())
        if (bundle.get("access_token") and scope_ok
                and bundle.get("expires_at", 0) > time.time() + REFRESH_MARGIN_SECONDS):
            return bundle["access_token"]

        # Persist the gate before a provider can consume a one-use refresh token.
        bundle["refresh_state"] = "pending"
        set_vault_oauth(platform, bundle, data_dir, environment)
        result = await _refresh(client, platform, bundle, user_agent)
        bundle.pop("refresh_state")
        if result.refresh_token:
            bundle["refresh_token"] = result.refresh_token.get_secret_value()
        if result.scopes is not None:
            bundle.pop("scopes", None)
            if result.scopes:
                bundle["scope"] = " ".join(result.scopes)
            else:
                bundle.pop("scope", None)
        bundle.pop("access_token", None)
        bundle.pop("expires_at", None)
        if result.status == "refreshed" and result.access_token:
            access_token = result.access_token.get_secret_value()
            if result.expires_in:
                bundle.update(access_token=access_token, expires_at=int(time.time()) + result.expires_in)
            set_vault_oauth(platform, bundle, data_dir, environment)
            return access_token
        if not result.refresh_token and result.status in {"revoked", "unknown"}:
            bundle["refresh_state"] = "reauthorize"
        # The provider may rotate the refresh token even if the new grant
        # cannot be used to publish.
        set_vault_oauth(platform, bundle, data_dir, environment)
        if result.status == "revoked":
            raise PromotionAuthError("OAuth 승인이 만료되었거나 철회되었습니다. 해당 계정을 다시 연결하세요.")
        raise PromotionAuthError("OAuth 권한 또는 갱신 응답을 확인하세요.")
