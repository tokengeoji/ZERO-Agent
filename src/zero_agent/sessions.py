"""Local browser sessions without revealing the generated API bearer secret."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request

SESSION_COOKIE = "zero_local_session"
OAUTH_COOKIE = "zero_openrouter_browser"
SESSION_SECONDS = 12 * 60 * 60


def check_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    try:
        parsed = urlparse(origin)
        valid = (parsed.scheme, parsed.netloc) == (request.url.scheme, request.headers.get("host", ""))
        valid = valid and not any((parsed.username, parsed.password, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(403, "다른 웹사이트에서 보낸 요청은 허용하지 않습니다.")


def is_local_request(request: Request) -> bool:
    if not request.client or request.client.host not in {"127.0.0.1", "::1", "testclient"}:
        return False
    try:
        host = request.url.hostname
    except ValueError:
        return False
    if host == "testserver":
        return request.client.host == "testclient"
    return host in {"127.0.0.1", "::1", "localhost"}


def make_session(secret: str) -> str:
    payload = f"{int(time.time()) + SESSION_SECONDS}.{secrets.token_urlsafe(32)}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def valid_session(value: str, secret: str) -> bool:
    if not secret or len(value) > 200:
        return False
    try:
        payload, signature = value.rsplit(".", 1)
        if len(signature) != 64 or any(character not in "0123456789abcdef" for character in signature):
            return False
        expires, nonce = payload.split(".", 1)
        now = int(time.time())
        if not nonce or not now < int(expires) <= now + SESSION_SECONDS:
            return False
    except (ValueError, TypeError):
        return False
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
