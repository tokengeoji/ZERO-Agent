"""Send one approved Discord bot message and validate its provider receipt.

The caller owns destination permission, approval, and durable deduplication.
Discord's enforce_nonce only deduplicates the same author for recent minutes;
it cannot replace a persistent delivery ledger or reconcile an old timeout.

Official contract checked 2026-12-03:
https://docs.discord.com/developers/resources/message#create-message
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re

import httpx
from pydantic import SecretStr

DISCORD_API = "https://discord.com/api/v10"
MAX_MESSAGE_CHARS = 2000
MAX_RESPONSE_BYTES = 128 * 1024
_SNOWFLAKE = re.compile(r"[1-9][0-9]{5,19}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9._-]{20,512}\Z")
_DELIVERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def _snowflake(value: object) -> bool:
    return isinstance(value, str) and bool(_SNOWFLAKE.fullmatch(value)) and int(value) < 2**64


def _nonce(destination_id: str, delivery_id: str) -> str:
    # Nonces are at most 25 characters. Bind this stable key to the destination.
    return hashlib.sha256(f"{destination_id}\0{delivery_id}".encode()).hexdigest()[:24]


def _receipt(body: bytearray, destination_id: str, text: str, nonce: str) -> dict:
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return {"status": "unknown", "reason": "invalid_acknowledgement"}
    author = data.get("author")
    if (not _snowflake(data.get("id")) or data.get("channel_id") != destination_id
            or data.get("content") != text or data.get("nonce") != nonce
            or not isinstance(author, dict) or author.get("bot") is not True
            or not _snowflake(author.get("id"))):
        return {"status": "unknown", "reason": "invalid_acknowledgement"}
    result = {
        "status": "posted", "receipt_id": data["id"], "destination_id": destination_id,
        "nonce": nonce, "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
    }
    # REST message responses need not contain a guild ID. Do not invent a link.
    if _snowflake(data.get("guild_id")):
        result["receipt_url"] = f"https://discord.com/channels/{data['guild_id']}/{destination_id}/{data['id']}"
    return result


async def deliver_discord_promotion(
    client: httpx.AsyncClient,
    destination_id: str,
    text: str,
    token: str | SecretStr,
    delivery_id: str,
) -> dict:
    """Make at most one request, preserving the exact reviewed message text.

An ``unknown`` result must be reconciled before any later publication. Even a
matching nonce is not safe to retry indefinitely after Discord's short window.
"""
    if isinstance(token, SecretStr):
        token = token.get_secret_value()
    if not _snowflake(destination_id) or not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return {"status": "error", "reason": "invalid_destination_or_credential"}
    if not isinstance(delivery_id, str) or not _DELIVERY_ID.fullmatch(delivery_id):
        return {"status": "error", "reason": "invalid_delivery_id"}
    if (not isinstance(text, str) or not text.strip() or len(text) > MAX_MESSAGE_CHARS
            or _CONTROL.search(text) or token in text
            or len(text.encode("utf-16-le")) // 2 > MAX_MESSAGE_CHARS):
        # Reject rather than quietly publish a truncated, unreviewed variant.
        return {"status": "error", "reason": "invalid_post_text"}
    nonce = _nonce(destination_id, delivery_id)
    request = httpx.Request(
        "POST", f"{DISCORD_API}/channels/{destination_id}/messages",
        headers={"Authorization": f"Bot {token}", "Accept": "application/json"},
        json={
            "content": text, "nonce": nonce, "enforce_nonce": True,
            "allowed_mentions": {"parse": [], "users": [], "roles": [], "replied_user": False},
        },
        extensions={"timeout": {"connect": 10, "read": 10, "write": 10, "pool": 10}},
    )
    try:
        async with asyncio.timeout(15):
            response = await client.send(request, auth=None, follow_redirects=False, stream=True)
            try:
                if not response.is_success:
                    code = response.status_code
                    return {
                        "status": "error" if 400 <= code < 500 and code != 408 else "unknown",
                        "reason": "http_error", "http_status": code,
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
    return _receipt(body, destination_id, text, nonce)
