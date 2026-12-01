"""Local auth and one-click orchestration; all records and HTTP data are synthetic fixtures."""

import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from zero_agent.api import create_app
from zero_agent.config import Settings
from zero_agent.connectors.github import GithubBountyConnector
from zero_agent.sessions import OAUTH_COOKIE, SESSION_COOKIE

TOKEN = "TEST-ONLY-local-access-not-a-live-secret"


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(_env_file=None, data_dir=tmp_path, api_auth_token=TOKEN))


def connected_client(app):
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    response = client.post("/api/session/local", headers={"X-Zero-Local": "1"})
    assert response.status_code == 200
    return client


def test_local_browser_connects_without_revealing_generated_bearer(app):
    with connected_client(app) as client:
        response = client.get("/api/status")
        assert response.status_code == 200
        cookie = client.cookies[SESSION_COOKIE]
        assert TOKEN not in cookie and TOKEN not in response.text
        assert client.post("/api/session/local", headers={"X-Zero-Local": "1"}).headers["set-cookie"].lower().count("httponly") == 1
        assert client.get("/api/status", headers={"Origin": "https://unrelated.example"}).status_code == 403
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, cookie[:-1] + ("0" if cookie[-1] != "0" else "1"))
        assert client.get("/api/status").status_code == 401


@pytest.mark.parametrize("host,peer,headers", [
    ("http://127.0.0.1:8000", "198.51.100.4", {"X-Zero-Local": "1"}),
    ("http://malicious.example", "127.0.0.1", {"X-Zero-Local": "1"}),
    ("http://127.0.0.1:8000", "127.0.0.1", {}),
    ("http://127.0.0.1:8000", "127.0.0.1", {"X-Zero-Local": "1", "Origin": "https://malicious.example"}),
])
def test_local_session_cannot_be_bootstrapped_by_remote_or_cross_site_request(app, host, peer, headers):
    with TestClient(app, base_url=host, client=(peer, 50000)) as client:
        response = client.post("/api/session/local", headers=headers)
        assert response.status_code == 403
        assert SESSION_COOKIE not in client.cookies


def test_openrouter_callback_requires_same_browser_nonce_and_does_not_return_credentials(app):
    with connected_client(app) as client:
        started = client.post("/api/setup/openrouter/start")
        assert started.status_code == 200
        query = parse_qs(urlsplit(started.json()["authorization_url"]).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["callback_url"] == ["http://127.0.0.1:8000/api/setup/openrouter/callback"]
        assert OAUTH_COOKIE in client.cookies
        assert "code_verifier" not in started.text
        assert TOKEN not in started.text
        client.cookies.delete(OAUTH_COOKIE)
        response = client.get("/api/setup/openrouter/callback", params={"code": "TEST-ONLY-code", "state": query["state"][0]})
        assert response.status_code == 400


class WaitingSetup:
    def __init__(self, settings):
        self.settings = settings
    async def prepare(self, provider_preference="auto"):
        return self.status()
    def status(self):
        return {"status": "waiting_user", "llm_ready": False, "provider": "custom", "models": {},
                "tasks": [], "next_action": {"id": "connect_openrouter", "label": "무료 AI 연결"}}


def test_one_click_goal_prepares_real_files_before_optional_login_and_repeats_are_idempotent(app):
    app.state.setup = WaitingSetup(app.state.settings)
    requests = []
    def transport(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"total_count": 1, "items": [{
            "number": 1, "id": 1001, "title": "TEST ONLY synthetic documentation task",
            "body": "Synthetic API fixture; no actual offer or reward.", "state": "open",
            "html_url": "https://github.com/fixture-only/project/issues/1",
            "repository_url": "https://api.github.com/repos/fixture-only/project",
            "labels": [{"name": "bounty"}], "updated_at": "2026-12-01T00:00:00Z",
        }]})
    app.state.github = GithubBountyConnector(client=httpx.AsyncClient(transport=httpx.MockTransport(transport)))
    payload = {"idempotency_key": "TEST-ONLY-goal-idempotency", "max_items": 1, "include_gov24": False}
    with connected_client(app) as client:
        first = client.post("/api/goals", json=payload)
        assert first.status_code == 201
        result = first.json()
        assert result["status"] == "waiting_user"
        assert result["summary"]["prepared_opportunities"] == 1
        assert result["summary"]["submitted_count"] == 0
        assert result["summary"]["realized_income_krw"] is None
        assert result["artifacts"]
        artifact = client.get("/api/artifacts/" + result["artifacts"][0]["id"]).json()
        assert artifact["kind"] == "checklist"
        assert "https://github.com/fixture-only/project/issues/1" in artifact["content"]
        assert artifact["external_action_performed"] is False
        repeated = client.post("/api/goals", json=payload)
        assert repeated.json() == result
        assert len(requests) == 1
        assert client.get("/api/goals/" + result["id"]).json() == result
        assert client.get("/api/outcomes").json() == []
        assert TOKEN not in json.dumps(result)
        assert client.post("/api/goals", json=payload | {"max_items": 2}).status_code == 409


def test_missing_goal_and_artifact_have_clear_404(app):
    with connected_client(app) as client:
        assert client.get("/api/goals/test-only-missing").status_code == 404
        assert client.post("/api/goals/test-only-missing/resume").status_code == 404
        assert client.get("/api/artifacts/test-only-missing").status_code == 404


@pytest.mark.parametrize("key", ["PRIVATE", "TEST ONLY invalid key containing spaces", "X" * 513])
def test_invalid_credentials_are_never_echoed_in_validation_errors(app, key):
    with connected_client(app) as client:
        response = client.post("/api/setup/gov24", json={"key": key})
        assert response.status_code == 422
        assert key not in response.text
        assert '"input"' not in response.text


def test_programmatic_app_generates_and_reuses_auth_without_first_setup_lockout(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, api_auth_token="")
    first = create_app(settings)
    token = first.state.settings.api_auth_token.get_secret_value()
    assert token
    second = create_app(settings)
    assert second.state.settings.api_auth_token.get_secret_value() == token
    with connected_client(second) as client:
        assert client.get("/api/status").status_code == 200
