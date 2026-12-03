"""Synthetic bot messages only, with every Discord request mocked."""

import json

import httpx
import pytest
from pydantic import SecretStr

from zero_agent.promotion_discord import MAX_RESPONSE_BYTES, deliver_discord_promotion

CHANNEL = "123456789012345678"
OTHER_CHANNEL = "223456789012345678"
MESSAGE = "345678901234567890"
GUILD = "456789012345678901"
AUTHOR = "567890123456789012"
TOKEN = "synthetic-discord-bot-token-only"
TEXT = "Synthetic approved promotional fixture. No actual product, customer or payment."
DELIVERY = "synthetic-delivery-001"


def response_for(request, **changes):
    payload = json.loads(request.content)
    return {
        "id": MESSAGE, "channel_id": CHANNEL, "content": payload["content"], "nonce": payload["nonce"],
        "author": {"id": AUTHOR, "bot": True}, **changes,
    }


async def test_posts_exact_text_to_fixed_api_with_bot_auth_and_mentions_disabled():
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "POST"
        assert str(request.url) == f"https://discord.com/api/v10/channels/{CHANNEL}/messages"
        assert request.headers["Authorization"] == "Bot " + TOKEN
        assert "X-Unrelated-Secret" not in request.headers
        payload = json.loads(request.content)
        assert payload["content"] == TEXT
        assert payload["allowed_mentions"] == {"parse": [], "users": [], "roles": [], "replied_user": False}
        assert payload["enforce_nonce"] is True and len(payload["nonce"]) <= 25
        return httpx.Response(200, json=response_for(request, guild_id=GUILD))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond),
                                 headers={"X-Unrelated-Secret": "synthetic-other-key"}) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, SecretStr(TOKEN), DELIVERY)
    assert len(calls) == 1
    assert result["status"] == "posted" and result["receipt_id"] == MESSAGE
    assert result["receipt_url"] == f"https://discord.com/channels/{GUILD}/{CHANNEL}/{MESSAGE}"
    assert TOKEN not in json.dumps(result)


async def test_dedup_key_is_stable_for_retry_and_distinct_across_destinations():
    nonces = []

    def respond(request):
        payload = json.loads(request.content)
        nonces.append(payload["nonce"])
        channel = request.url.path.split("/")[-2]
        return httpx.Response(200, json=response_for(request, channel_id=channel))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for channel in [CHANNEL, CHANNEL, OTHER_CHANNEL]:
            result = await deliver_discord_promotion(client, channel, TEXT, TOKEN, DELIVERY)
            assert result["status"] == "posted"
    assert nonces[0] == nonces[1] and nonces[0] != nonces[2]


async def test_no_guild_link_is_invented_from_a_message_only_receipt():
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=response_for(request)))) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, TOKEN, DELIVERY)
    assert result["status"] == "posted" and "receipt_url" not in result


@pytest.mark.parametrize("overrides", [
    {"destination_id": "../other-channel"}, {"destination_id": "0"},
    {"destination_id": str(2**64)}, {"token": "Bot injected-header"}, {"token": "secret\nheader"},
    {"delivery_id": "unapproved\nidentifier"}, {"delivery_id": ""},
    {"text": " "}, {"text": "x" * 2001}, {"text": "😀" * 1001},
    {"text": "credential=" + TOKEN}, {"text": "control\x00character"}, {"text": "bad\ud800"},
])
async def test_invalid_or_oversized_message_never_sends_a_request(overrides):
    arguments = dict(destination_id=CHANNEL, text=TEXT, token=TOKEN, delivery_id=DELIVERY)
    arguments.update(overrides)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected send"))) as client:
        result = await deliver_discord_promotion(client, **arguments)
    assert result["status"] == "error"


async def test_content_boundary_preserves_the_exact_reviewed_text():
    text = "😀" * 1000
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=response_for(request)))) as client:
        result = await deliver_discord_promotion(client, CHANNEL, text, TOKEN, DELIVERY)
    assert result["status"] == "posted"


@pytest.mark.parametrize("status,expected", [(302, "unknown"), (400, "error"), (401, "error"),
    (403, "error"), (404, "error"), (408, "unknown"), (429, "error"), (500, "unknown")])
async def test_failure_statuses_do_not_follow_redirects_leak_bodies_or_retry(status, expected):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, headers={"Location": "https://untrusted.example/steal"}, text=TOKEN)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, TOKEN, DELIVERY)
    assert result == {"status": expected, "reason": "http_error", "http_status": status}
    assert len(calls) == 1 and TOKEN not in json.dumps(result)


@pytest.mark.parametrize("changes", [
    {"id": "invalid"}, {"channel_id": OTHER_CHANNEL}, {"nonce": "different-action"},
    {"content": "a previously posted different message"}, {"author": {"id": AUTHOR, "bot": False}},
    {"author": None}, {"id": True},
])
async def test_receipt_must_match_approved_channel_content_nonce_and_bot(changes):
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=response_for(request, **changes)))) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, TOKEN, DELIVERY)
    assert result == {"status": "unknown", "reason": "invalid_acknowledgement"}


@pytest.mark.parametrize("body", [b"not JSON", b"[]", b"x" * (MAX_RESPONSE_BYTES + 1)])
async def test_malformed_or_oversized_ack_is_uncertain(body):
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(200, content=body))) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, TOKEN, DELIVERY)
    assert result == {"status": "unknown", "reason": "invalid_acknowledgement"}


async def test_timeout_is_uncertain_and_provider_exception_text_is_not_returned():
    calls = []

    def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout("synthetic provider echoed " + TOKEN, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await deliver_discord_promotion(client, CHANNEL, TEXT, TOKEN, DELIVERY)
    assert result == {"status": "unknown", "reason": "transport_failed"}
    assert len(calls) == 1 and TOKEN not in json.dumps(result)
