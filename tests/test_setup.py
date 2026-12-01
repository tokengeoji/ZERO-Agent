"""Synthetic protocol fixtures; no actual accounts, issued keys, or provider calls."""

import base64
import hashlib
import json
import os
import stat
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from zero_agent.config import Settings
from zero_agent.managed import (
    MANAGED_FILENAME,
    ManagedSettingsError,
    ensure_local_auth,
    load_managed_settings,
    save_managed_settings,
)
from zero_agent.models import utcnow
from zero_agent.providers import OLLAMA_TAGS_URL, OPENROUTER_BASE_URL, OPENROUTER_MODELS_URL
from zero_agent.setup import KEY_INFO_URL, OAUTH_EXCHANGE_URL, SetupManager
from zero_agent.store import Store


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path / "private")


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.sqlite3")


def model(provider="openrouter_free"):
    return {"id": "test/model:free" if provider == "openrouter_free" else "test-local:latest",
            "provider": provider, "context_length": 8000, "input_price_usd_per_million": "0",
            "output_price_usd_per_million": "0", "pricing_verified": True,
            "capabilities": ["response_format"], "source_url": OPENROUTER_MODELS_URL}


class Catalog:
    def __init__(self, *, local=False, remote=True):
        self.local, self.remote = local, remote
        self.calls = []

    async def ollama_models(self):
        self.calls.append("ollama")
        return {"status": "ok", "models": [model("ollama")] if self.local else [],
                "source": OLLAMA_TAGS_URL, "fetched_at": utcnow().isoformat(), "message": "test fixture"}

    async def openrouter_models(self):
        self.calls.append("openrouter")
        return {"status": "ok", "models": [model()] if self.remote else [],
                "source": OPENROUTER_MODELS_URL, "fetched_at": utcnow().isoformat(), "message": "test fixture"}


@pytest.fixture
def probes(monkeypatch):
    seen = []
    class Probe:
        def __init__(self, settings, store, client=None):
            self.settings = settings

        async def probe(self):
            seen.append(self.settings)
            return {"status": "completed", "verified": True, "message": "테스트용 연결 검사가 완료되었습니다."}

    monkeypatch.setattr("zero_agent.setup.LlmService", Probe)
    return seen


def key_response(remaining=45):
    return httpx.Response(200, json={"data": {"label": "must-not-be-persisted",
        "free_model_daily_requests": {"used": 5, "limit": 50, "remaining": remaining}}})


def test_managed_secret_saved_privately_survives_restart_without_env(settings):
    saved = save_managed_settings(settings, {"llm_api_key": "synthetic-not-a-real-key", "llm_provider": "openrouter_free"})
    path = settings.data_dir / MANAGED_FILENAME
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert saved.llm_api_key.get_secret_value() == "synthetic-not-a-real-key"
    reloaded = load_managed_settings(settings)
    assert reloaded.llm_api_key == saved.llm_api_key
    assert reloaded.app_host == settings.app_host
    assert reloaded.data_dir == settings.data_dir
    assert "synthetic-not-a-real-key" not in repr(saved)
    assert not (settings.data_dir / ".env").exists()


def test_local_token_is_generated_once_and_never_overrides_provided_one(settings):
    first = ensure_local_auth(settings)
    second = ensure_local_auth(settings)
    assert len(first.api_auth_token.get_secret_value()) >= 64
    assert first.api_auth_token == second.api_auth_token
    supplied = Settings(_env_file=None, data_dir=settings.data_dir / "other", api_auth_token="provided-token")
    assert ensure_local_auth(supplied).api_auth_token.get_secret_value() == "provided-token"
    assert not (supplied.data_dir / MANAGED_FILENAME).exists()


@pytest.mark.parametrize("updates", [{"app_host": "0.0.0.0"}, {"data_dir": "/tmp"}, {"llm_free_daily_limit": -1}])
def test_managed_cannot_change_binding_paths_or_save_invalid_values(settings, updates):
    with pytest.raises(ManagedSettingsError):
        save_managed_settings(settings, updates)
    assert not (settings.data_dir / MANAGED_FILENAME).exists()


def test_managed_settings_reject_symbolic_link_and_world_readable_file(settings, tmp_path):
    settings.data_dir.mkdir()
    target = tmp_path / "other.json"
    target.write_text("{}")
    path = settings.data_dir / MANAGED_FILENAME
    path.symlink_to(target)
    with pytest.raises(ManagedSettingsError):
        save_managed_settings(settings, {"api_auth_token": "not-real"})
    assert target.read_text() == "{}"
    path.unlink()
    path.write_text('{"version":1,"values":{}}')
    os.chmod(path, 0o644)
    with pytest.raises(ManagedSettingsError):
        load_managed_settings(settings)


def test_managed_unknown_fields_and_validation_errors_never_echo_secrets(settings):
    settings.data_dir.mkdir()
    path = settings.data_dir / MANAGED_FILENAME
    path.write_text(json.dumps({"version": 1, "values": {"llm_free_daily_limit": "secret-that-is-not-an-integer"}}))
    os.chmod(path, 0o600)
    with pytest.raises(ManagedSettingsError) as error:
        load_managed_settings(settings)
    assert "secret-that-is-not-an-integer" not in str(error.value)
    path.write_text(json.dumps({"version": 1, "values": {"app_host": "0.0.0.0"}}))
    with pytest.raises(ManagedSettingsError):
        load_managed_settings(settings)


async def test_empty_install_only_requests_login_not_environment_table(settings, store, probes):
    manager = SetupManager(settings, store, catalog=Catalog())
    result = await manager.prepare()
    assert result["status"] == "waiting_user"
    assert result["next_action"]["id"] == "connect_openrouter"
    assert not result["llm_ready"]
    assert manager.settings.api_auth_token.get_secret_value()
    assert result["catalog"]["model_count"] == 1
    assert len(probes) == 0
    assert next(item for item in result["tasks"] if item["id"] == "telemetry")["status"] == "completed"
    assert manager.settings.api_auth_token.get_secret_value() not in json.dumps(result)
    assert manager.status() == result


async def test_local_model_is_selected_configured_tested_without_account_or_fake_fx(settings, store, probes):
    catalog = Catalog(local=True)
    manager = SetupManager(settings, store, catalog=catalog)
    first = await manager.prepare()
    second = await manager.prepare()
    assert first["status"] == second["status"] == "ready"
    assert first["llm_ready"] is True
    assert manager.settings.llm_provider == "ollama"
    assert manager.settings.llm_model_cheap == manager.settings.llm_model_strong == "test-local:latest"
    assert manager.settings.llm_cheap_input_usd_per_million == Decimal("0")
    assert manager.settings.llm_daily_budget_krw == manager.settings.llm_run_budget_krw == 0
    assert manager.settings.usd_krw is None
    assert manager.settings.llm_api_key.get_secret_value() == ""
    assert catalog.calls == ["ollama", "ollama"]
    assert len(probes) == 1
    assert second["tasks"][-1]["cached_verification"] is True
    assert next(task for task in first["tasks"] if task["id"] == "gov24")["optional"] is True


async def test_model_catalog_failure_does_not_seed_or_claim_connection(settings, store, probes):
    manager = SetupManager(settings, store, catalog=Catalog(remote=False))
    result = await manager.prepare()
    assert result["status"] == "error"
    assert not result["llm_ready"]
    assert manager.settings.llm_model_cheap == ""
    assert probes == []


async def test_custom_connection_is_preserved_without_paid_probe(settings, store, probes):
    settings = settings.model_copy(update={"llm_model_cheap": "test-paid"})
    settings = Settings.model_validate({**settings.model_dump(), "llm_api_key": "private-custom-key"})
    catalog = Catalog(local=True)
    manager = SetupManager(settings, store, catalog=catalog)
    result = await manager.prepare()
    assert result["status"] == "waiting_user"
    assert result["next_action"]["id"] == "choose_free_provider"
    assert manager.settings.llm_model_cheap == "test-paid"
    assert manager.settings.llm_api_key.get_secret_value() == "private-custom-key"
    assert catalog.calls == probes == []


async def test_custom_key_is_not_sent_to_openrouter_on_explicit_switch(settings, store, probes):
    settings = Settings.model_validate({**settings.model_dump(), "llm_api_key": "private-custom-key"})
    async def forbidden(request):
        pytest.fail("A custom provider key must not be sent to OpenRouter")
    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        result = await SetupManager(settings, store, catalog=Catalog(), client=client).prepare("openrouter_free")
    assert result["next_action"]["id"] == "connect_openrouter"
    assert probes == []


async def test_openrouter_account_quota_and_probe_report_only_observed_fields(settings, store, probes):
    settings = Settings.model_validate({**settings.model_dump(), "llm_provider": "openrouter_free",
                                        "llm_api_key": "synthetic-private-key"})
    seen = []
    def handler(request):
        seen.append(request)
        assert str(request.url) == KEY_INFO_URL
        assert request.headers["authorization"] == "Bearer synthetic-private-key"
        return key_response()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, catalog=Catalog(), client=client)
        result = await manager.prepare()
    assert result["status"] == "ready"
    assert result["quota"]["remaining"] == 45
    assert len(probes) == len(seen) == 1
    public = json.dumps(result) + json.dumps(store.list("setup_receipt"))
    assert "synthetic-private-key" not in public
    assert "must-not-be-persisted" not in public


async def test_zero_remaining_quota_does_not_infer_or_retry(settings, store, probes):
    settings = Settings.model_validate({**settings.model_dump(), "llm_provider": "openrouter_free",
                                        "llm_api_key": "synthetic-private-key"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: key_response(0))) as client:
        result = await SetupManager(settings, store, catalog=Catalog(), client=client).prepare()
    assert result["status"] == "waiting_user"
    assert not result["llm_ready"]
    assert probes == []


async def test_failed_inference_is_not_completed_setup(settings, store, monkeypatch):
    class FailedProbe:
        def __init__(self, *args, **kwargs):
            pass
        async def probe(self):
            return {"status": "error", "verified": False, "message": "형식 검사 실패"}
    monkeypatch.setattr("zero_agent.setup.LlmService", FailedProbe)
    result = await SetupManager(settings, store, catalog=Catalog(local=True)).prepare()
    assert result["status"] == "error"
    assert result["llm_ready"] is False


@pytest.mark.parametrize("callback", ["http://evil.example", "https://user:pass@site.example", "https://site.example/path",
                                      "https://site.example/?query=secret", "javascript:alert(1)"])
def test_oauth_rejects_untrusted_callback_shapes(settings, store, callback):
    with pytest.raises(ValueError):
        SetupManager(settings, store).begin_openrouter(callback, "n" * 48)


async def test_oauth_pkce_binds_browser_is_single_use_and_keeps_key_off_public_state(settings, store, probes):
    requests = []
    def handler(request):
        requests.append(request)
        if str(request.url) == OAUTH_EXCHANGE_URL:
            assert request.method == "POST"
            assert "authorization" not in request.headers
            return httpx.Response(200, json={"key": "synthetic-key-from-authorization"})
        assert str(request.url) == KEY_INFO_URL
        return key_response()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, catalog=Catalog(), client=client)
        start = manager.begin_openrouter("http://localhost:8000", "n" * 48)
        query = parse_qs(urlsplit(start["authorization_url"]).query)
        assert query["callback_url"] == ["http://localhost:8000/api/setup/openrouter/callback"]
        assert query["state"] == [start["state"]]
        with pytest.raises(ValueError, match="브라우저"):
            await manager.complete_openrouter(start["state"], "test-code", "x" * 48)
        assert not requests
        result = await manager.complete_openrouter(start["state"], "test-code", "n" * 48)
        with pytest.raises(ValueError, match="이미 사용"):
            await manager.complete_openrouter(start["state"], "test-code", "n" * 48)
    body = json.loads(requests[0].content)
    expected = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert query["code_challenge"] == [expected]
    assert body["code_challenge_method"] == "S256"
    assert body["code"] == "test-code"
    assert result["status"] == "ready"
    assert len(probes) == 1
    assert manager.settings.llm_base_url == OPENROUTER_BASE_URL
    public = json.dumps(result) + json.dumps(store.list("setup")) + json.dumps(store.list("setup_receipt"))
    for secret in ["synthetic-key-from-authorization", "test-code", body["code_verifier"]]:
        assert secret not in public


async def test_oauth_expiry_and_exchange_failure_are_not_replayable(settings, store):
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(401, json={"error": "secret-provider-body"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, catalog=Catalog(), client=client)
        expired = manager.begin_openrouter("https://app.example", "n" * 48)
        manager._pending_auth[expired["state"]]["expires_at"] = utcnow() - timedelta(seconds=1)
        with pytest.raises(ValueError, match="만료"):
            await manager.complete_openrouter(expired["state"], "test-code", "n" * 48)
        assert calls == []
        start = manager.begin_openrouter("https://app.example", "n" * 48)
        result = await manager.complete_openrouter(start["state"], "test-code", "n" * 48)
        with pytest.raises(ValueError):
            await manager.complete_openrouter(start["state"], "test-code", "n" * 48)
    assert result["status"] == "error"
    assert calls == [OAUTH_EXCHANGE_URL]
    assert "secret-provider-body" not in json.dumps(result)
    assert manager.settings.llm_api_key.get_secret_value() == ""


async def test_auth_redirect_cannot_forward_keys_or_inherit_client_auth(settings, store):
    calls = []
    def handler(request):
        calls.append(str(request.url))
        assert "authorization" not in request.headers
        assert "cookie" not in request.headers
        return httpx.Response(307, headers={"Location": "https://evil.example/collect"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True,
                                headers={"Authorization": "Bearer client-default-must-not-leak"},
                                cookies={"session": "must-not-leak"}) as client:
        manager = SetupManager(settings, store, catalog=Catalog(), client=client)
        start = manager.begin_openrouter("http://127.0.0.1:8000", "n" * 48)
        result = await manager.complete_openrouter(start["state"], "test-code", "n" * 48)
    assert calls == [OAUTH_EXCHANGE_URL]
    assert result["status"] == "error"


async def test_gov24_key_is_saved_only_after_real_read_response(settings, store):
    seen = []
    def handler(request):
        seen.append(request)
        assert request.headers["authorization"] == "Infuser gov-test-key"
        return httpx.Response(200, json={"data": []})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, client=client)
        result = await manager.connect_gov24("gov-test-key")
    assert result["status"] == "completed"
    assert result["records_observed"] == 0
    assert len(seen) == 1
    assert manager.settings.gov24_api_key.get_secret_value() == "gov-test-key"
    assert "gov-test-key" not in json.dumps(store.list("setup_receipt"))


async def test_gov24_failure_does_not_persist_key(settings, store):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(403))) as client:
        manager = SetupManager(settings, store, client=client)
        result = await manager.connect_gov24("gov-test-invalid-key")
    assert result["status"] == "error"
    assert manager.settings.gov24_api_key.get_secret_value() == ""
    assert store.get("setup_receipt", "gov24") is None


async def test_existing_gov24_is_verified_automatically_once_without_extra_user_input(settings, store, probes):
    settings = Settings.model_validate({**settings.model_dump(), "gov24_api_key": "existing-gov-key"})
    calls = []
    def handler(request):
        calls.append(request)
        assert request.headers["authorization"] == "Infuser existing-gov-key"
        return httpx.Response(200, json={"data": []})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, catalog=Catalog(local=True), client=client)
        first = await manager.prepare()
        second = await manager.prepare()
    assert first["status"] == second["status"] == "ready"
    gov = next(item for item in second["tasks"] if item["id"] == "gov24")
    assert gov["status"] == "completed"
    assert len(calls) == 1
    assert len(probes) == 1


async def test_optional_gov24_error_does_not_block_free_model_ready(settings, store, probes):
    settings = Settings.model_validate({**settings.model_dump(), "gov24_api_key": "invalid-existing-gov-key"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(403))) as client:
        result = await SetupManager(settings, store, catalog=Catalog(local=True), client=client).prepare()
    assert result["status"] == "ready"
    gov = next(item for item in result["tasks"] if item["id"] == "gov24")
    assert gov["status"] == "error"
    assert gov["optional"] is True


async def test_complete_connection_runs_catalog_key_check_and_real_llm_path(settings, store):
    """Mock only HTTP: exercise the production catalog, setup, inference and cost ledger together."""
    calls = []
    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == OAUTH_EXCHANGE_URL:
            return httpx.Response(200, json={"key": "integration-fixture-key"})
        if str(request.url) == OPENROUTER_MODELS_URL:
            assert "authorization" not in request.headers
            return httpx.Response(200, json={"data": [{
                "id": "test/model:free", "name": "Synthetic integration model", "context_length": 8000,
                "pricing": {"prompt": "0", "completion": "0", "request": "0"},
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                "supported_parameters": ["response_format", "max_tokens"],
            }]})
        if str(request.url) == KEY_INFO_URL:
            return key_response()
        assert str(request.url) == OPENROUTER_BASE_URL + "/chat/completions"
        assert request.headers["authorization"] == "Bearer integration-fixture-key"
        payload = json.loads(request.content)
        assert payload["max_tokens"] == min(1600, settings.llm_max_output_tokens)
        assert payload["provider"]["allow_fallbacks"] is False
        assert payload["provider"]["max_price"]["request"] == 0
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 5, "cost": 0},
        })
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        manager = SetupManager(settings, store, client=client)
        started = manager.begin_openrouter("http://localhost:8000", "b" * 48)
        result = await manager.complete_openrouter(started["state"], "integration-code", "b" * 48)
    assert result["status"] == "ready"
    assert result["llm_ready"] is True
    assert calls == [OAUTH_EXCHANGE_URL, OPENROUTER_MODELS_URL, KEY_INFO_URL, OPENROUTER_MODELS_URL,
                     OPENROUTER_BASE_URL + "/chat/completions"]
    assert store.cost_summary()["call_count"] == 1
    assert Decimal(store.cost_summary()["measured_cost_krw"]) == 0
    assert manager.settings.usd_krw is None


async def test_unexpected_charge_invalidates_previously_successful_connection_receipt(settings, store, probes):
    manager = SetupManager(settings, store, catalog=Catalog(local=True))
    first = await manager.prepare()
    assert first["llm_ready"] is True
    store.put("llm_free_cost_guard", "ollama", {"cost_usd": "0.1", "fixture": "synthetic_charge_guard"})
    assert manager.status()["llm_ready"] is False
    assert manager.status()["next_action"]["id"] == "inspect_costs"
    second = await manager.prepare()
    assert second["status"] == "error"
    assert second["llm_ready"] is False
    assert len(probes) == 1
    assert store.get("setup_receipt", "llm_probe")["verified"] is False
