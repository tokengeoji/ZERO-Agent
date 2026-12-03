"""Single-attempt publication against the approved account on X or Reddit."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Literal, TypedDict

import httpx


X_ME = "https://api.x.com/2/users/me"
X_POST = "https://api.x.com/2/tweets"
REDDIT_ME = "https://oauth.reddit.com/api/v1/me"
REDDIT_POST = "https://oauth.reddit.com/api/submit"
X_ID = re.compile(r"[1-9][0-9]{0,19}")
SUBREDDIT = re.compile(r"[A-Za-z0-9_]{2,21}")
REDDIT_USERNAME = re.compile(r"[A-Za-z0-9_-]{3,20}")
REDDIT_ID = re.compile(r"[a-z0-9]{1,16}")
BEARER = re.compile(r"[!-~]{1,8192}")
USER_AGENT = re.compile(r"[ -~]{1,256}")
MAX_RESPONSE_BYTES = 128 * 1024


class PublicationReceipt(TypedDict):
    status: Literal["posted", "unknown", "error"]
    receipt_id: str | None
    reason: str | None
    http_status: int | None


def _receipt(
    status: Literal["posted", "unknown", "error"],
    reason: str | None,
    http_status: int | None = None,
    receipt_id: str | None = None,
) -> PublicationReceipt:
    return {"status": status, "reason": reason, "http_status": http_status, "receipt_id": receipt_id}


def _text(value: str, maximum: int) -> bool:
    return bool(isinstance(value, str) and len(value) <= maximum and value.strip() and "\0" not in value)


async def _request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    json_body: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> tuple[int | None, dict | None]:
    code = None
    try:
        async with asyncio.timeout(20):
            async with client.stream(
                method, url, headers=headers, json=json_body, data=form, follow_redirects=False, auth=None,
            ) as response:
                code = response.status_code
                if not 200 <= code < 300:
                    return code, None
                body = bytearray()
                async for part in response.aiter_bytes():
                    if len(body) + len(part) > MAX_RESPONSE_BYTES:
                        return code, None
                    body.extend(part)
        payload = json.loads(body)
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return code, None
    return code, payload if isinstance(payload, dict) else None


def _post_failure(code: int | None) -> PublicationReceipt | None:
    if code is not None and 200 <= code < 300:
        return None
    if code is not None and 400 <= code < 500 and code not in (408, 409):
        return _receipt("error", "post_rejected", code)
    return _receipt("unknown", "post_unconfirmed", code)


async def publish_x(
    client: httpx.AsyncClient, destination_id: str, text: str, token: str,
) -> PublicationReceipt:
    """Verify the user-context bearer belongs to the approved numeric author."""
    if not X_ID.fullmatch(destination_id):
        return _receipt("error", "invalid_destination")
    if not _text(text, 280):
        return _receipt("error", "invalid_text")
    if not BEARER.fullmatch(token):
        return _receipt("error", "credential_unavailable")

    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    code, me = await _request(client, "GET", X_ME, headers)
    identity = me.get("data") if me else None
    if code != 200 or not isinstance(identity, dict) or not isinstance(identity.get("id"), str):
        return _receipt("error", "identity_unverified", code)
    if identity["id"] != destination_id:
        return _receipt("error", "identity_mismatch", code)

    code, result = await _request(client, "POST", X_POST, headers, json_body={"text": text})
    failure = _post_failure(code)
    if failure is not None:
        return failure
    data = result.get("data") if result else None
    identifier = data.get("id") if isinstance(data, dict) else None
    if isinstance(identifier, str) and X_ID.fullmatch(identifier):
        return _receipt("posted", None, code, identifier)
    return _receipt("unknown", "post_unconfirmed", code)


async def publish_reddit(
    client: httpx.AsyncClient,
    destination_id: str,
    text: str,
    token: str,
    *,
    expected_username: str,
    title: str,
    user_agent: str,
) -> PublicationReceipt:
    """Verify the approved Reddit user, then submit one exact self post."""
    if not SUBREDDIT.fullmatch(destination_id) or not REDDIT_USERNAME.fullmatch(expected_username):
        return _receipt("error", "invalid_destination")
    if not _text(text, 40000) or not _text(title, 300):
        return _receipt("error", "invalid_text")
    if not BEARER.fullmatch(token) or not USER_AGENT.fullmatch(user_agent) or not user_agent.strip():
        return _receipt("error", "credential_unavailable")

    headers = {"Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": user_agent}
    code, me = await _request(client, "GET", REDDIT_ME, headers)
    username = me.get("name") if me else None
    if code != 200 or not isinstance(username, str):
        return _receipt("error", "identity_unverified", code)
    if username.casefold() != expected_username.casefold():
        return _receipt("error", "identity_mismatch", code)

    code, result = await _request(client, "POST", REDDIT_POST, headers, form={
        "api_type": "json", "kind": "self", "sr": destination_id, "title": title, "text": text,
        "resubmit": "false",
    })
    failure = _post_failure(code)
    if failure is not None:
        return failure
    reply = result.get("json") if result else None
    if not isinstance(reply, dict) or not isinstance(reply.get("errors"), list):
        return _receipt("unknown", "post_unconfirmed", code)
    data = reply.get("data")
    name = data.get("name") if isinstance(data, dict) else None
    identifier = data.get("id") if isinstance(data, dict) else None
    if reply["errors"]:
        if name is not None or identifier is not None:
            return _receipt("unknown", "post_unconfirmed", code)
        return _receipt("error", "post_rejected", code)
    if name is None and isinstance(identifier, str) and REDDIT_ID.fullmatch(identifier):
        name = "t3_" + identifier
    if isinstance(name, str) and name.startswith("t3_") and REDDIT_ID.fullmatch(name[3:]):
        if identifier is None or identifier == name[3:]:
            return _receipt("posted", None, code, name)
    return _receipt("unknown", "post_unconfirmed", code)
