"""Single approved promotional post to a Slack or Telegram channel."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Literal

import httpx

from .daily_slack import BOT_TOKEN, REJECTED, SLACK_POST_URL, SLACK_TS
from .promotion_slack_oauth import SLACK_ROTATED_BOT_TOKEN
from .watch_chats import _SLACK_CHANNEL, _TELEGRAM_CHAT, _TELEGRAM_TOKEN, _TelegramLogFilter

PromotionPlatform = Literal["telegram", "slack"]
MAX_POST_CHARS = 4000
MAX_RESPONSE_BYTES = 128 * 1024

_MENTION = re.compile(r"<[!@#]|(?<![\w@])@[A-Za-z0-9_]", re.IGNORECASE)
_SECRET = re.compile(
    r"\b(?:(?:xox[baprs]|xoxe(?:\.xox[bp])?)-[A-Za-z0-9_-]+|[0-9]{5,20}:[A-Za-z0-9_-]{20,160})\b"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def _request(
    platform: PromotionPlatform, destination_id: str, text: str, token: str,
) -> httpx.Request | None:
    if platform == "slack":
        if not _SLACK_CHANNEL.fullmatch(destination_id) or not (
            BOT_TOKEN.fullmatch(token) or SLACK_ROTATED_BOT_TOKEN.fullmatch(token)
        ):
            return None
        return httpx.Request(
            "POST",
            SLACK_POST_URL,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            json={
                "channel": destination_id,
                "text": text,
                "mrkdwn": False,
                "parse": "none",
                "link_names": False,
                "unfurl_links": False,
                "unfurl_media": False,
            },
        )
    if platform == "telegram":
        if (
            not _TELEGRAM_CHAT.fullmatch(destination_id) or abs(int(destination_id)) >= 2**52
            or not _TELEGRAM_TOKEN.fullmatch(token)
        ):
            return None
        logger = logging.getLogger("httpx")
        if not any(isinstance(item, _TelegramLogFilter) for item in logger.filters):
            logger.addFilter(_TelegramLogFilter())
        return httpx.Request(
            "POST",
            f"https://api.telegram.org/bot{token}/sendMessage",
            headers={"Accept": "application/json"},
            json={
                "chat_id": int(destination_id),
                "text": text,
                "disable_notification": True,
                "link_preview_options": {"is_disabled": True},
            },
        )
    return None


def _acknowledgement(platform: PromotionPlatform, destination_id: str, body: bytearray) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, dict):
        if platform == "slack":
            ts = data.get("ts")
            if (
                data.get("ok") is True and data.get("channel") == destination_id
                and isinstance(ts, str) and SLACK_TS.fullmatch(ts)
            ):
                return {"status": "posted", "receipt_id": ts}
            error = data.get("error")
            if data.get("ok") is False and isinstance(error, str) and error in REJECTED:
                return {"status": "error", "reason": error}
        elif data.get("ok") is True and isinstance(result := data.get("result"), dict):
            chat, message_id = result.get("chat"), result.get("message_id")
            if (
                isinstance(chat, dict) and type(chat.get("id")) is int and str(chat["id"]) == destination_id
                and chat.get("type") in ("channel", "supergroup")
                and type(message_id) is int and 0 < message_id < 2**53
            ):
                return {"status": "posted", "receipt_id": str(message_id)}
    return {"status": "unknown", "reason": "invalid_acknowledgement"}


async def deliver_approved_promotion(
    client: httpx.AsyncClient,
    platform: PromotionPlatform,
    destination_id: str,
    text: str,
    token: str,
) -> dict:
    """Deliver exact approved text once. The caller owns destination authorization and deduplication."""
    if (
        not isinstance(text, str) or not text.strip() or len(text) > MAX_POST_CHARS
        or _MENTION.search(text) or _CONTROL.search(text) or _SECRET.search(text)
    ):
        return {"status": "error", "reason": "invalid_post_text"}
    if not isinstance(destination_id, str) or not isinstance(token, str):
        return {"status": "error", "reason": "invalid_destination_or_credential"}
    if token and token in text:
        return {"status": "error", "reason": "invalid_post_text"}
    request = _request(platform, destination_id, text, token)
    if request is None:
        return {"status": "error", "reason": "invalid_destination_or_credential"}

    try:
        async with asyncio.timeout(15):
            response = await client.send(request, auth=None, follow_redirects=False, stream=True)
            try:
                if not response.is_success:
                    code = response.status_code
                    return {
                        "status": "error" if 400 <= code < 500 and code != 408 else "unknown",
                        "reason": "http_error",
                        "http_status": code,
                    }
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        return {"status": "unknown", "reason": "invalid_acknowledgement"}
                    body.extend(chunk)
            finally:
                await response.aclose()
    except (httpx.HTTPError, TimeoutError):
        return {"status": "unknown", "reason": "transport_failed"}
    return _acknowledgement(platform, destination_id, body)
