"""Mock OAuth exchanges without calling a live identity provider."""

from base64 import b64encode
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from zero_agent.promotion_oauth import refresh_reddit, refresh_x


async def test_x_refresh_public_client_drops_unrelated_session_headers_and_keeps_rotation():
    def respond(request):
        assert str(request.url) == "https://api.x.com/2/oauth2/token"
        assert request.method == "POST"
        assert "Authorization" not in request.headers
        assert "Cookie" not in request.headers
        assert parse_qs(request.content.decode()) == {
            "grant_type": ["refresh_token"], "refresh_token": ["fixture-old"], "client_id": ["fixture-client"],
        }
        return httpx.Response(200, json={
            "token_type": "bearer", "access_token": "fixture-access", "refresh_token": "fixture-rotated",
            "scope": "tweet.read users.read offline.access tweet.write", "expires_in": 7200,
        })

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Authorization": "Bearer unrelated"},
        cookies={"fixture": "unrelated"},
    ) as client:
        result = await refresh_x(client, "fixture-client", SecretStr("fixture-old"))

    assert result.status == "refreshed"
    assert result.access_token.get_secret_value() == "fixture-access"
    assert result.refresh_token.get_secret_value() == "fixture-rotated"
    assert result.expires_in == 7200
    assert set(result.scopes) == {"tweet.read", "tweet.write", "users.read", "offline.access"}
    assert "fixture-access" not in repr(result) and "fixture-rotated" not in repr(result)


@pytest.mark.parametrize(("provider", "password"), [("x", "fixture-secret"), ("reddit", "")])
async def test_confidential_x_and_installed_reddit_use_app_basic_auth(provider, password):
    def respond(request):
        assert str(request.url) == {
            "x": "https://api.x.com/2/oauth2/token", "reddit": "https://www.reddit.com/api/v1/access_token",
        }[provider]
        assert request.headers["Authorization"] == "Basic " + b64encode(f"fixture-client:{password}".encode()).decode()
        if provider == "reddit":
            assert request.headers["User-Agent"] == "test:zero:1.0"
        assert parse_qs(request.content.decode()) == {
            "grant_type": ["refresh_token"], "refresh_token": ["fixture-old"],
        }
        return httpx.Response(200, json={"token_type": "Bearer", "access_token": "fixture-access", "expires_in": 900})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        if provider == "x":
            result = await refresh_x(client, "fixture-client", "fixture-old", client_secret=SecretStr(password))
        else:
            result = await refresh_reddit(
                client, "fixture-client", "fixture-old", client_secret=password, user_agent="test:zero:1.0",
            )

    assert result.status == "refreshed"
    assert result.refresh_token.get_secret_value() == "fixture-old"
    assert result.scopes is None


@pytest.mark.parametrize(("code", "provider_error", "status"), [
    (400, "invalid_grant", "revoked"),
    (200, "invalid_grant", "revoked"),
    (401, "invalid_client", "error"),
    (403, "insufficient_scope", "error"),
])
async def test_refresh_distinguishes_lost_grant_from_app_rejection(code, provider_error, status):
    def respond(request):
        return httpx.Response(code, json={"error": provider_error, "error_description": "fixture-secret-info"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await refresh_x(client, "fixture-client", "fixture-old")

    assert result.status == status
    assert result.http_status == code
    assert result.access_token is None
    assert "fixture-secret-info" not in repr(result)


@pytest.mark.parametrize("outcome", ["redirect", "timeout", "server_error", "malformed"])
async def test_ambiguous_refresh_does_not_retry_or_forward_refresh_token(outcome):
    requests = []

    def respond(request):
        requests.append(str(request.url))
        if outcome == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.invalid/token"})
        if outcome == "timeout":
            raise httpx.ReadTimeout("fixture-old may have been consumed", request=request)
        if outcome == "server_error":
            return httpx.Response(503, text="fixture-old")
        return httpx.Response(200, content=b"unfinished")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        result = await refresh_x(client, "fixture-client", "fixture-old")

    assert requests == ["https://api.x.com/2/oauth2/token"]
    assert result.status == "unknown"
    assert result.access_token is None and result.refresh_token is None
    assert "fixture-old" not in repr(result)


async def test_insufficient_scope_preserves_rotated_grant_for_vault_without_success_status():
    def respond(request):
        return httpx.Response(200, json={
            "token_type": "bearer", "access_token": "fixture-access", "refresh_token": "fixture-rotated",
            "scope": "identity",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await refresh_reddit(
            client, "fixture-client", "fixture-old", client_secret="fixture-secret", user_agent="test:zero:1.0",
        )

    assert result.status == "error"
    assert result.reason == "insufficient_scope"
    assert result.scopes == ("identity",)
    assert result.refresh_token.get_secret_value() == "fixture-rotated"
    assert "fixture-rotated" not in repr(result)
