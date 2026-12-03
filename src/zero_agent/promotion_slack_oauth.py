"""Refresh a dedicated Slack bot's rotation-enabled chat:write grant."""

from __future__ import annotations

import re

import httpx
from pydantic import SecretStr

from .promotion_oauth import CLIENT_ID_PATTERN, SCOPE_PATTERN, RefreshResult, _request, _secret_value, _token

SLACK_TOKEN_URL = "https://slack.com/api/oauth.v2.access"
SLACK_ROTATED_BOT_TOKEN = re.compile(r"xoxe\.xoxb-[A-Za-z0-9_-]{10,512}")
_SLACK_REFRESH_TOKEN = re.compile(r"xoxe-1-[A-Za-z0-9_-]{8,512}")
_INVALID_GRANT = frozenset({"invalid_refresh_token", "token_expired", "token_revoked"})
_REJECTED = frozenset({"bad_client_secret", "invalid_client_id", "invalid_grant_type", "ratelimited"})


def _parse_slack(code: int | None, payload: dict | None, previous_refresh: str) -> RefreshResult:
    error = payload.get("error") if payload is not None else None
    if (
        payload is not None and payload.get("ok") is False and isinstance(error, str) and code in (200, 400, 401, 403)
        and "access_token" not in payload and "refresh_token" not in payload
    ):
        if error in _INVALID_GRANT:
            return RefreshResult("revoked", "reauthorization_required", code)
        if error in _REJECTED:
            return RefreshResult("error", "refresh_rejected", code)
    if payload is None or code is None or not 200 <= code < 300:
        status = "error" if code is not None and 400 <= code < 500 and code not in (408, 409) else "unknown"
        return RefreshResult(status, "refresh_rejected" if status == "error" else "refresh_unconfirmed", code)

    refresh_value = payload.get("refresh_token")
    rotated = (
        SecretStr(refresh_value)
        if (
            isinstance(refresh_value, str) and refresh_value != previous_refresh
            and _SLACK_REFRESH_TOKEN.fullmatch(refresh_value)
        )
        else None
    )
    if payload.get("ok") is not True or error is not None or rotated is None:
        return RefreshResult("unknown", "refresh_unconfirmed", code, refresh_token=rotated)

    access = payload.get("access_token")
    if payload.get("token_type") != "bot" or not isinstance(access, str) or not SLACK_ROTATED_BOT_TOKEN.fullmatch(access):
        return RefreshResult("error", "invalid_bot_grant", code, refresh_token=rotated)
    expiry = payload.get("expires_in")
    if type(expiry) is not int or not 0 < expiry <= 2**31 - 1:
        return RefreshResult("error", "invalid_expiry", code, refresh_token=rotated)
    scopes = None
    if "scope" in payload:
        scope = payload["scope"]
        if not isinstance(scope, str) or len(scope) > 4096:
            return RefreshResult("error", "invalid_scope", code, refresh_token=rotated)
        scopes = tuple(sorted({value.strip() for value in scope.split(",") if value.strip()}))
        if not all(SCOPE_PATTERN.fullmatch(value) for value in scopes):
            return RefreshResult("error", "invalid_scope", code, refresh_token=rotated)
        if "chat:write" not in scopes:
            # Preserve rotation without making the new access token available for posting.
            return RefreshResult("error", "insufficient_scope", code, refresh_token=rotated, scopes=scopes)
    return RefreshResult("refreshed", None, code, SecretStr(access), rotated, expiry, scopes)


async def refresh_slack(
    client: httpx.AsyncClient, client_id: str, refresh_token: str | SecretStr,
    *, client_secret: str | SecretStr,
) -> RefreshResult:
    """Exchange one rotation token without retrying or publishing a message."""
    previous = _secret_value(refresh_token)
    secret = _token(_secret_value(client_secret))
    if (
        not isinstance(client_id, str) or not CLIENT_ID_PATTERN.fullmatch(client_id)
        or not isinstance(previous, str) or not _SLACK_REFRESH_TOKEN.fullmatch(previous) or secret is None
    ):
        return RefreshResult("error", "invalid_credentials")
    form = {"grant_type": "refresh_token", "refresh_token": previous}
    code, payload = await _request(
        client, SLACK_TOKEN_URL, form, httpx.BasicAuth(client_id, secret.get_secret_value()),
    )
    return _parse_slack(code, payload, previous)
