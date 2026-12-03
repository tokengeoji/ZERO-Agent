"""Exercise publication adapters with synthetic responses and no real posts."""

import json
from urllib.parse import parse_qs

import httpx
import pytest

from zero_agent.promotion_public import publish_reddit, publish_x


async def test_x_checks_author_then_posts_exact_text():
    requests = []
    text = "  공개용 합성 테스트\n개발 내용을 정리했습니다."

    def respond(request):
        requests.append((request.method, str(request.url)))
        assert request.headers["Authorization"] == "Bearer fixture-token"
        if request.method == "GET":
            return httpx.Response(200, json={"data": {"id": "42"}})
        assert json.loads(request.content) == {"text": text}
        return httpx.Response(201, json={"data": {"id": "1234", "text": text}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await publish_x(client, "42", text, "fixture-token")

    assert requests == [
        ("GET", "https://api.x.com/2/users/me"),
        ("POST", "https://api.x.com/2/tweets"),
    ]
    assert result == {"status": "posted", "reason": None, "http_status": 201, "receipt_id": "1234"}


async def test_x_never_posts_for_different_author():
    def respond(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"data": {"id": "99"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await publish_x(client, "42", "Synthetic draft", "fixture-token")

    assert result["status"] == "error"
    assert result["reason"] == "identity_mismatch"
    assert result["receipt_id"] is None


@pytest.mark.parametrize("outcome", ["timeout", "server_error", "redirect", "missing_id", "rejected"])
async def test_x_preserves_ambiguous_completion_and_never_retries(outcome):
    post_attempts = 0

    def respond(request):
        nonlocal post_attempts
        assert request.url.host == "api.x.com"
        if request.method == "GET":
            return httpx.Response(200, json={"data": {"id": "42"}})
        post_attempts += 1
        if outcome == "timeout":
            raise httpx.ReadTimeout("sensitive fixture-token response detail", request=request)
        if outcome == "server_error":
            return httpx.Response(503, text="sensitive fixture-token response detail")
        if outcome == "redirect":
            return httpx.Response(307, headers={"Location": "https://example.invalid/"})
        if outcome == "rejected":
            return httpx.Response(403, json={"error": "sensitive fixture-token response detail"})
        return httpx.Response(201, json={"data": {"text": "Synthetic draft"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        result = await publish_x(client, "42", "Synthetic draft", "fixture-token")

    assert post_attempts == 1
    assert result["status"] == ("error" if outcome == "rejected" else "unknown")
    assert result["receipt_id"] is None
    assert "fixture-token" not in json.dumps(result)


async def test_reddit_checks_username_and_posts_exact_title_and_body():
    requests = []
    title = "합성 테스트 제목"
    text = "  승인 본문\n둘째 줄"

    def respond(request):
        requests.append((request.method, str(request.url)))
        assert request.headers["Authorization"] == "Bearer fixture-token"
        assert request.headers["User-Agent"] == "test:zero:1.0 (by /u/FixtureUser)"
        if request.method == "GET":
            return httpx.Response(200, json={"name": "fixtureuser"})
        assert parse_qs(request.content.decode()) == {
            "api_type": ["json"], "kind": ["self"], "sr": ["test_fixture"],
            "title": [title], "text": [text], "resubmit": ["false"],
        }
        return httpx.Response(200, json={"json": {"errors": [], "data": {"name": "t3_a012", "id": "a012"}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await publish_reddit(
            client, "test_fixture", text, "fixture-token",
            expected_username="FixtureUser", title=title, user_agent="test:zero:1.0 (by /u/FixtureUser)",
        )

    assert requests == [
        ("GET", "https://oauth.reddit.com/api/v1/me"),
        ("POST", "https://oauth.reddit.com/api/submit"),
    ]
    assert result == {"status": "posted", "reason": None, "http_status": 200, "receipt_id": "t3_a012"}


async def test_reddit_does_not_post_if_login_is_not_the_intended_account():
    def respond(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"name": "OtherUser"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await publish_reddit(
            client, "test_fixture", "Synthetic draft", "fixture-token",
            expected_username="FixtureUser", title="Synthetic title", user_agent="test:zero:1.0",
        )

    assert result["status"] == "error"
    assert result["reason"] == "identity_mismatch"


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        ({"errors": [["RATELIMIT", "fixture-token", "ratelimit"]]}, "error"),
        ({"errors": [], "data": {"name": "t3_a012", "id": "a013"}}, "unknown"),
    ],
)
async def test_reddit_surfaces_api_rejection_without_relaying_provider_body(reply, status):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"name": "FixtureUser"})
        return httpx.Response(200, json={"json": reply})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await publish_reddit(
            client, "test_fixture", "Synthetic draft", "fixture-token",
            expected_username="FixtureUser", title="Synthetic title", user_agent="test:zero:1.0",
        )

    assert result["status"] == status
    assert result["receipt_id"] is None
    assert "fixture-token" not in json.dumps(result)
