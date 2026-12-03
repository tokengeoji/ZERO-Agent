"""Synthetic Slack rotation grants and post receipts; no provider is contacted."""

import base64
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from zero_agent.promotion_delivery import deliver_approved_promotion
from zero_agent.promotion_slack_oauth import refresh_slack

CLIENT_ID = "100200300.400500600"
CLIENT_SECRET = "fixture-only-private-client-secret"
OLD_REFRESH = "xoxe-1-fixture-old-refresh"
NEW_REFRESH = "xoxe-1-fixture-new-refresh"
NEW_ACCESS = "xoxe.xoxb-1-fixture-new-access"


def grant(**changes):
    return {
        "ok": True,
        "access_token": NEW_ACCESS,
        "refresh_token": NEW_REFRESH,
        "token_type": "bot",
        "scope": "chat:write,channels:history",
        "expires_in": 43200,
        **changes,
    }


async def test_bot_grant_rotates_token_and_validates_scope_without_leaking_secrets():
    calls = []

    async def respond(request):
        calls.append(request)
        assert str(request.url) == "https://slack.com/api/oauth.v2.access" and request.method == "POST"
        encoded = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
        assert request.headers["Authorization"] == f"Basic {encoded}"
        assert "Cookie" not in request.headers
        assert parse_qs(request.content.decode()) == {
            "grant_type": ["refresh_token"], "refresh_token": [OLD_REFRESH],
        }
        return httpx.Response(200, json=grant())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Cookie": "unrelated-synthetic-cookie"},
    ) as client:
        result = await refresh_slack(client, CLIENT_ID, SecretStr(OLD_REFRESH), client_secret=SecretStr(CLIENT_SECRET))
    assert len(calls) == 1
    assert result.status == "refreshed" and result.expires_in == 43200
    assert result.scopes == ("channels:history", "chat:write")
    assert result.access_token.get_secret_value() == NEW_ACCESS
    assert result.refresh_token.get_secret_value() == NEW_REFRESH
    assert all(secret not in repr(result) for secret in (CLIENT_SECRET, OLD_REFRESH, NEW_REFRESH, NEW_ACCESS))


@pytest.mark.parametrize(("changes", "reason"), [
    ({"scope": "channels:history"}, "insufficient_scope"),
    ({"scope": ["chat:write"]}, "invalid_scope"),
    ({"token_type": "user"}, "invalid_bot_grant"),
    ({"access_token": "xoxe.xoxp-1-fixture-user-access"}, "invalid_bot_grant"),
    ({"expires_in": True}, "invalid_expiry"),
])
async def test_refused_grants_preserve_new_refresh_but_never_return_access(changes, reason):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=grant(**changes))),
    ) as client:
        result = await refresh_slack(client, CLIENT_ID, OLD_REFRESH, client_secret=CLIENT_SECRET)
    assert result.status == "error" and result.reason == reason
    assert result.access_token is None
    assert result.refresh_token.get_secret_value() == NEW_REFRESH


@pytest.mark.parametrize(("code", "payload", "status"), [
    (200, {"ok": False, "error": "invalid_refresh_token"}, "revoked"),
    (200, grant(refresh_token=OLD_REFRESH), "unknown"),
    (200, grant(refresh_token=None), "unknown"),
    (500, {"description": OLD_REFRESH}, "unknown"),
    (307, {}, "unknown"),
])
async def test_does_not_retry_redirects_or_unconfirmed_token_exchange(code, payload, status):
    calls = []

    async def respond(request):
        calls.append(request)
        return httpx.Response(code, json=payload, headers={"Location": "https://untrusted.test/receive"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        result = await refresh_slack(client, CLIENT_ID, OLD_REFRESH, client_secret=CLIENT_SECRET)
    assert len(calls) == 1
    assert result.status == status and result.access_token is result.refresh_token is None
    assert OLD_REFRESH not in repr(result)


async def test_absent_scope_keeps_previously_validated_scope_for_caller():
    payload = grant()
    del payload["scope"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        result = await refresh_slack(client, CLIENT_ID, OLD_REFRESH, client_secret=CLIENT_SECRET)
    assert result.status == "refreshed" and result.scopes is None


async def test_promotion_accepts_rotated_bot_token_and_rejects_secret_in_post():
    calls = []

    async def respond(request):
        calls.append(request)
        assert str(request.url) == "https://slack.com/api/chat.postMessage"
        assert request.headers["Authorization"] == f"Bearer {NEW_ACCESS}"
        return httpx.Response(200, json={"ok": True, "channel": "C12345678", "ts": "1796202636.123456"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await deliver_approved_promotion(client, "slack", "C12345678", "[광고]\n공식 상품 안내", NEW_ACCESS)
        refused = await deliver_approved_promotion(client, "slack", "C12345678", NEW_REFRESH, NEW_ACCESS)
    assert result["status"] == "posted" and refused["status"] == "error"
    assert len(calls) == 1
