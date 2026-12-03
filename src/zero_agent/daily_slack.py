"""Deliver an approval notice to the explicitly configured Slack destination."""

from __future__ import annotations

import asyncio
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

import httpx

from .client_preparation import _safe_text

SLACK_POST_URL = "https://slack.com/api/chat.postMessage"
MAX_RESPONSE_BYTES = 128 * 1024
MAX_ITEMS = 10
CHANNEL_ID = re.compile(r"[CGD][A-Z0-9]{8,31}")
BOT_TOKEN = re.compile(r"xoxb-[A-Za-z0-9-]{10,255}")
BATCH_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
SLACK_TS = re.compile(r"[1-9][0-9]{8,12}\.[0-9]{6}")
SOURCE_PATH = re.compile(r"/[A-Za-z0-9_/.-]{0,180}")
SLACK_TOKEN = re.compile(r"\b(?:xox[baprs]|xapp)-[A-Za-z0-9-]+\b", re.IGNORECASE)
REJECTED = frozenset({
    "account_inactive", "channel_not_found", "invalid_auth", "invalid_blocks", "invalid_blocks_format",
    "invalid_arguments", "is_archived", "missing_scope", "msg_too_long", "no_text", "not_authed",
    "not_in_channel", "permission_denied", "restricted_action", "ratelimited", "token_revoked",
})


def _plain(value: object, limit: int) -> str:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        return ""
    text = unicodedata.normalize("NFKC", str(value)[:4000])
    text = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    text = SLACK_TOKEN.sub("[비밀정보 가림]", _safe_text(text))
    return " ".join(text.split()).translate(str.maketrans("@<>&", "＠＜＞＆"))[:limit]


def _source_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    path = url.path or "/"
    if (
        url.scheme != "https" or url.netloc.lower() != "donzomyo.kr"
        or not SOURCE_PATH.fullmatch(path) or "//" in path or {"..", "."} & set(path.split("/"))
    ):
        return None
    return f"https://donzomyo.kr{path}"


def _section(text: str) -> dict:
    return {"type": "section", "text": {"type": "plain_text", "text": text, "emoji": False}}


def _item_block(item: dict) -> dict:
    item_id = item.get("id")
    identifier = item_id if isinstance(item_id, str) and BATCH_ID.fullmatch(item_id) else "미확인"
    title = _plain(item.get("title"), 200) or "제목 미확인"
    category = _plain(item.get("category"), 70) or "미확인"
    amount = " ".join(value for value in (_plain(item.get("amount"), 48), _plain(item.get("asset"), 24)) if value)
    deadline = _plain(item.get("deadline"), 50) or "미확인"
    status = _plain(item.get("status"), 50) or "미확인"
    note = _plain(item.get("decision_note"), 450)
    lines = [
        f"{title} [{identifier}]", f"종류 {category} · 상태 {status}",
        f"보상 표기 {amount or '미확인'} · 마감 {deadline}",
    ]
    if note:
        lines.append(f"검토 근거 {note}")
    if source := _source_url(item.get("source_url")):
        lines.append(f"출처 {source}")
    return _section("\n".join(lines))


def _payload(channel_id: str, batch_id: str, items: list[dict]) -> dict:
    cta = f"Codex에서 ZERO 결재 {batch_id}를 열어 검토·승인하세요."
    heading = f"ZERO 일일 결재 · 후보 {len(items)}건"
    fallback = f"{heading}\n{cta}"
    blocks = [_section(fallback), *(_item_block(item) for item in items[:MAX_ITEMS])]
    if len(items) > MAX_ITEMS:
        blocks.append(_section(f"나머지 {len(items) - MAX_ITEMS}건은 Codex의 결재 목록에서 확인하세요."))
    return {
        "channel": channel_id,
        "text": fallback,
        "blocks": blocks,
        "mrkdwn": False,
        "parse": "none",
        "link_names": False,
        "unfurl_links": False,
        "unfurl_media": False,
    }


@dataclass(frozen=True)
class SlackDelivery:
    channel_id: str
    _token: str = field(repr=False)

    def __post_init__(self) -> None:
        if not CHANNEL_ID.fullmatch(self.channel_id) or not BOT_TOKEN.fullmatch(self._token):
            raise ValueError("ZERO 일일 결재 Slack 채널 ID와 전송용 봇 토큰을 확인하세요.")

    @classmethod
    def from_env(cls) -> SlackDelivery | None:
        channel_id = os.getenv("ZERO_DAILY_SLACK_CHANNEL_ID", "").strip()
        token = os.getenv("ZERO_DAILY_SLACK_BOT_TOKEN", "").strip()
        if not channel_id and not token:
            return None
        return cls(channel_id, token)

    async def send(self, client: httpx.AsyncClient, batch_id: str, items: list[dict]) -> dict:
        """Make at most one request; callers reconcile an unknown result before a new send."""
        if (
            not isinstance(batch_id, str) or not BATCH_ID.fullmatch(batch_id)
            or not isinstance(items, list) or any(not isinstance(item, dict) for item in items)
        ):
            return {"status": "error", "reason": "invalid_approval_batch"}
        payload = _payload(self.channel_id, batch_id, items)
        try:
            async with asyncio.timeout(15):
                async with client.stream(
                    "POST", SLACK_POST_URL, json=payload,
                    headers={"Authorization": f"Bearer {self._token}"},
                    follow_redirects=False, auth=None, timeout=10,
                ) as response:
                    if not response.is_success:
                        status = response.status_code
                        definitive = 400 <= status < 500 and status != 408
                        return {
                            "status": "error" if definitive else "unknown",
                            "reason": "http_error",
                            "http_status": status,
                        }
                    content = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                            return {"status": "unknown", "reason": "invalid_acknowledgement"}
                        content.extend(chunk)
        except (httpx.HTTPError, TimeoutError):
            return {"status": "unknown", "reason": "transport_failed"}
        try:
            data = json.loads(content)
        except (ValueError, UnicodeDecodeError, RecursionError):
            data = None
        if isinstance(data, dict):
            ts = data.get("ts")
            if data.get("ok") is True and data.get("channel") == self.channel_id and isinstance(ts, str) and SLACK_TS.fullmatch(ts):
                return {"status": "sent", "ts": ts}
            error = data.get("error")
            if data.get("ok") is False and isinstance(error, str) and error in REJECTED:
                return {"status": "error", "reason": error}
        return {"status": "unknown", "reason": "invalid_acknowledgement"}
