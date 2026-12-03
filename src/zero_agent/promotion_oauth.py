"""Refresh explicitly configured user OAuth grants without publishing or retrying."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Literal

import httpx
from pydantic import SecretStr


X_TOKEN_URL = "https://api.x.com/2/oauth2/token"
REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
X_REQUIRED_SCOPES = frozenset({"tweet.read", "tweet.write", "users.read"})
REDDIT_REQUIRED_SCOPES = frozenset({"identity", "submit"})
MAX_RESPONSE_BYTES = 128 * 1024
TOKEN_PATTERN = re.compile(r"[!-~]{1,8192}")
CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_.~-]{1,512}")
USER_AGENT_PATTERN = re.compile(r"[ -~]{1,256}")
SCOPE_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,79}")
INVALID_GRANT = {"invalid_grant", "invalid_token", "revoked_token"}


@dataclass(frozen=True, slots=True)
class RefreshResult:
    status: Literal["refreshed", "revoked", "unknown", "error"]
    reason: str | None = None
    http_status: int | None = None
    access_token: SecretStr | None = field(default=None, repr=False)
    refresh_token: SecretStr | None = field(default=None, repr=False)
    expires_in: int | None = None
    scopes: tuple[str, ...] | None = field(default=None, repr=False)


def _secret_value(value: str | SecretStr) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def _token(value: object) -> SecretStr | None:
    return SecretStr(value) if isinstance(value, str) and TOKEN_PATTERN.fullmatch(value) else None


async def _request(
    client: httpx.AsyncClient, url: str, form: dict[str, str], auth: httpx.BasicAuth | None,
    *, user_agent: str | None = None,
) -> tuple[int | None, dict | None]:
    code = None
    try:
        async with asyncio.timeout(20):
            headers = {"Accept": "application/json"}
            if user_agent is not None:
                headers["User-Agent"] = user_agent
            # Avoid forwarding caller defaults such as an unrelated Authorization or Cookie.
            request = httpx.Request("POST", url, headers=headers, data=form)
            response = await client.send(request, auth=auth, follow_redirects=False, stream=True)
            try:
                code = response.status_code
                if not (200 <= code < 300 or code in (400, 401, 403)):
                    return code, None
                body = bytearray()
                async for part in response.aiter_bytes():
                    if len(body) + len(part) > MAX_RESPONSE_BYTES:
                        return code, None
                    body.extend(part)
            finally:
                await response.aclose()
        payload = json.loads(body)
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        return code, None
    return code, payload if isinstance(payload, dict) else None


def _parse_response(
    code: int | None, payload: dict | None, previous_refresh: SecretStr, required_scopes: frozenset[str],
) -> RefreshResult:
    error = payload.get("error") if payload is not None else None
    if (
        isinstance(error, str) and error in INVALID_GRANT and code in (200, 400, 401, 403)
        and "access_token" not in payload and "refresh_token" not in payload
    ):
        return RefreshResult("revoked", "reauthorization_required", code)
    if code is not None and 400 <= code < 500 and code not in (408, 409):
        return RefreshResult("error", "refresh_rejected", code)
    if code is None or not 200 <= code < 300 or payload is None:
        return RefreshResult("unknown", "refresh_unconfirmed", code)

    new_refresh = _token(payload.get("refresh_token"))
    rotated = new_refresh if "refresh_token" in payload else previous_refresh
    access = _token(payload.get("access_token"))
    token_type = payload.get("token_type")
    if error or access is None or rotated is None or not isinstance(token_type, str) or token_type.lower() != "bearer":
        return RefreshResult("unknown", "refresh_unconfirmed", code, refresh_token=new_refresh)

    expires_in = payload.get("expires_in")
    if "expires_in" in payload and (type(expires_in) is not int or not 0 < expires_in <= 2**31 - 1):
        return RefreshResult("error", "invalid_expiry", code, refresh_token=rotated)
    scopes = None
    if "scope" in payload:
        raw_scope = payload["scope"]
        if not isinstance(raw_scope, str) or len(raw_scope) > 4096:
            return RefreshResult("error", "invalid_scope", code, access, rotated, expires_in)
        scopes = tuple(sorted(set(raw_scope.split())))
        if not all(SCOPE_PATTERN.fullmatch(scope) for scope in scopes):
            return RefreshResult("error", "invalid_scope", code, access, rotated, expires_in)
        if not required_scopes.issubset(scopes):
            return RefreshResult("error", "insufficient_scope", code, access, rotated, expires_in, scopes)
    return RefreshResult("refreshed", None, code, access, rotated, expires_in, scopes)


async def refresh_x(
    client: httpx.AsyncClient, client_id: str, refresh_token: str | SecretStr,
    *, client_secret: str | SecretStr | None = None,
) -> RefreshResult:
    """Use client_id in public PKCE grants, and Basic authentication in confidential grants."""
    previous = _token(_secret_value(refresh_token))
    secret = None if client_secret is None else _token(_secret_value(client_secret))
    if (
        not isinstance(client_id, str) or not CLIENT_ID_PATTERN.fullmatch(client_id) or previous is None
        or (client_secret is not None and secret is None)
    ):
        return RefreshResult("error", "invalid_credentials")
    form = {"grant_type": "refresh_token", "refresh_token": previous.get_secret_value()}
    auth = None
    if secret is None:
        form["client_id"] = client_id
    else:
        auth = httpx.BasicAuth(client_id, secret.get_secret_value())
    code, payload = await _request(client, X_TOKEN_URL, form, auth)
    return _parse_response(code, payload, previous, X_REQUIRED_SCOPES)


async def refresh_reddit(
    client: httpx.AsyncClient, client_id: str, refresh_token: str | SecretStr,
    *, client_secret: str | SecretStr, user_agent: str,
) -> RefreshResult:
    """Use the original app's Basic client authentication, including empty installed-app secrets."""
    previous = _token(_secret_value(refresh_token))
    password = _secret_value(client_secret)
    if (
        not isinstance(client_id, str) or not CLIENT_ID_PATTERN.fullmatch(client_id) or previous is None
        or not isinstance(password, str) or (password and not TOKEN_PATTERN.fullmatch(password))
        or not isinstance(user_agent, str) or not USER_AGENT_PATTERN.fullmatch(user_agent) or not user_agent.strip()
    ):
        return RefreshResult("error", "invalid_credentials")
    form = {"grant_type": "refresh_token", "refresh_token": previous.get_secret_value()}
    code, payload = await _request(
        client, REDDIT_TOKEN_URL, form, httpx.BasicAuth(client_id, password), user_agent=user_agent,
    )
    return _parse_response(code, payload, previous, REDDIT_REQUIRED_SCOPES)
