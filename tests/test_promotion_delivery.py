"""Synthetic Slack and Telegram receipts for a single approved advertisement."""

import json
import logging

import httpx
import pytest

from zero_agent.promotion_delivery import deliver_approved_promotion

SLACK_CHANNEL = "C12345678"
SLACK_TOKEN = "xoxb-fixture-only-token"
SLACK_TS = "1796202636.123456"
TELEGRAM_CHAT = "-1001234567890"
TELEGRAM_TOKEN = "123456789:fixture_only_unusable_token"
TEXT = "[광고]\n검토된 상품 안내 https://example.test/official\n대가를 받아 작성했습니다."


async def test_slack_sends_exact_text_once_and_requires_a_receipt():
    calls = []

    async def respond(request):
        calls.append(request)
        assert request.method == "POST"
        assert str(request.url) == "https://slack.com/api/chat.postMessage"
        assert request.headers["Authorization"] == f"Bearer {SLACK_TOKEN}"
        assert "Cookie" not in request.headers
        data = json.loads(request.content)
        assert data["channel"] == SLACK_CHANNEL and data["text"] == TEXT
        assert data["mrkdwn"] is False and data["parse"] == "none" and data["link_names"] is False
        assert data["unfurl_links"] is data["unfurl_media"] is False
        return httpx.Response(200, json={"ok": True, "channel": SLACK_CHANNEL, "ts": SLACK_TS})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Cookie": "client-default-fixture"},
    ) as client:
        result = await deliver_approved_promotion(client, "slack", SLACK_CHANNEL, TEXT, SLACK_TOKEN)
    assert result == {"status": "posted", "receipt_id": SLACK_TS}
    assert len(calls) == 1


async def test_telegram_sends_literal_text_without_exposing_path_token(caplog):
    caplog.set_level(logging.INFO, logger="httpx")

    async def respond(request):
        assert request.method == "POST" and request.url.host == "api.telegram.org"
        assert request.url.path == f"/bot{TELEGRAM_TOKEN}/sendMessage"
        assert not request.url.query
        assert "Authorization" not in request.headers
        data = json.loads(request.content)
        assert data["chat_id"] == int(TELEGRAM_CHAT) and data["text"] == TEXT
        assert "parse_mode" not in data and "entities" not in data
        assert data["disable_notification"] is True and data["link_preview_options"]["is_disabled"] is True
        return httpx.Response(200, json={
            "ok": True,
            "result": {"message_id": 42, "chat": {"id": int(TELEGRAM_CHAT), "type": "channel"}},
        })

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), headers={"Authorization": "Bearer shared-default-fixture"},
    ) as client:
        result = await deliver_approved_promotion(client, "telegram", TELEGRAM_CHAT, TEXT, TELEGRAM_TOKEN)
    assert result == {"status": "posted", "receipt_id": "42"}
    assert TELEGRAM_TOKEN not in caplog.text and TELEGRAM_TOKEN not in repr(result)


@pytest.mark.parametrize(("platform", "destination", "text", "token"), [
    ("x", SLACK_CHANNEL, TEXT, SLACK_TOKEN),
    ("slack", "D12345678", TEXT, SLACK_TOKEN),
    ("slack", SLACK_CHANNEL, TEXT, "xoxp-caller-fixture"),
    ("telegram", "@username", TEXT, TELEGRAM_TOKEN),
    ("telegram", "123456789", TEXT, TELEGRAM_TOKEN),
    ("telegram", TELEGRAM_CHAT, "[광고]\n@everyone " + TEXT, TELEGRAM_TOKEN),
    ("slack", SLACK_CHANNEL, "[광고]\n<!channel> " + TEXT, SLACK_TOKEN),
    ("slack", SLACK_CHANNEL, TEXT + SLACK_TOKEN, SLACK_TOKEN),
])
async def test_invalid_destinations_and_unsafe_text_stop_before_network(platform, destination, text, token):
    def unexpected(request):
        pytest.fail("Provided fixture must never reach the transport")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        result = await deliver_approved_promotion(client, platform, destination, text, token)
    assert result["status"] == "error"
    assert "receipt_id" not in result


@pytest.mark.parametrize(("platform", "payload"), [
    ("telegram", {"ok": True, "result": {"message_id": 3, "chat": {"id": -1001234567891, "type": "channel"}}}),
    ("telegram", {"ok": True, "result": {"message_id": 0, "chat": {"id": int(TELEGRAM_CHAT), "type": "channel"}}}),
    ("slack", {"ok": True, "channel": SLACK_CHANNEL}),
    ("slack", {"ok": True, "channel": "C00000000", "ts": SLACK_TS}),
])
async def test_provider_must_confirm_message_id_and_exact_destination(platform, payload):
    destination, token = (TELEGRAM_CHAT, TELEGRAM_TOKEN) if platform == "telegram" else (SLACK_CHANNEL, SLACK_TOKEN)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
    ) as client:
        result = await deliver_approved_promotion(client, platform, destination, TEXT, token)
    assert result == {"status": "unknown", "reason": "invalid_acknowledgement"}


@pytest.mark.parametrize(("code", "status"), [(307, "unknown"), (503, "unknown"), (403, "error")])
async def test_failures_do_not_follow_redirects_or_return_provider_body(code, status):
    calls = []

    async def respond(request):
        calls.append(request)
        return httpx.Response(code, text=TELEGRAM_TOKEN, headers={"Location": "https://untrusted.test/forward"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
        result = await deliver_approved_promotion(client, "telegram", TELEGRAM_CHAT, TEXT, TELEGRAM_TOKEN)
    assert result == {"status": status, "reason": "http_error", "http_status": code}
    assert len(calls) == 1


async def test_ambiguous_timeout_never_resends_or_echoes_error():
    calls = []

    async def respond(request):
        calls.append(request)
        raise httpx.ReadTimeout(f"synthetic {TELEGRAM_TOKEN}", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await deliver_approved_promotion(client, "telegram", TELEGRAM_CHAT, TEXT, TELEGRAM_TOKEN)
    assert result == {"status": "unknown", "reason": "transport_failed"}
    assert len(calls) == 1
