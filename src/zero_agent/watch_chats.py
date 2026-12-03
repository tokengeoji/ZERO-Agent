"""Optional official, read-only chat feeds for explicitly configured channels.

Telegram requires a dedicated bot. Its next offset is returned to the worker,
which must commit it atomically with the collected posts before the next poll.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone

import httpx

from .client_preparation import _safe_text
from .watch_types import Feed, Post

MAX_CHANNELS = 20
MAX_RESPONSE_BYTES = 512 * 1024
MAX_TEXT = 12000
_SNOWFLAKE = re.compile(r"[0-9]{6,22}\Z")
_SLACK_CHANNEL = re.compile(r"[CG][A-Z0-9]{7,24}\Z")
_SLACK_TS = re.compile(r"[0-9]{1,12}\.[0-9]{6}\Z")
_TELEGRAM_CHAT = re.compile(r"-100[0-9]{6,16}\Z")
_TELEGRAM_TOKEN = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,160}\Z")
_CHAT_SECRET = re.compile(r"\b(?:xox[baprs]-[A-Za-z0-9-]+|[0-9]{5,20}:[A-Za-z0-9_-]{20,160})\b")


def _text(value: object, token: str) -> str:
    if not isinstance(value, str):
        return ""
    value = value[:MAX_TEXT].replace(token, "[SECRET_REDACTED]")
    return _safe_text(_CHAT_SECRET.sub("[SECRET_REDACTED]", value))[:MAX_TEXT].strip()


def _date(value: object) -> datetime | None:
    try:
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
        if type(value) is int and 0 < value < 4102444800:
            return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def _ids(raw: str, pattern: re.Pattern) -> list[str]:
    values = list(dict.fromkeys(value.strip() for value in raw.split(",") if value.strip()))
    if not values or len(values) > MAX_CHANNELS or any(not pattern.fullmatch(value) for value in values):
        raise ValueError("chat_channel_configuration_invalid")
    return values


def _token(value: str) -> bool:
    return bool(value) and len(value) <= 512 and all(33 <= ord(char) <= 126 for char in value)


async def _json(client: httpx.AsyncClient, platform: str, url: str, *, token: str = "", params=None):
    headers = {"Accept": "application/json"}
    if platform == "discord":
        headers["Authorization"] = "Bot " + token
    elif platform == "slack":
        headers["Authorization"] = "Bearer " + token
    try:
        async with client.stream(
            "GET", url, headers=headers, params=params, timeout=20, follow_redirects=False, auth=None,
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"{platform}_http_{response.status_code}")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise ValueError(f"{platform}_response_too_large")
                body.extend(chunk)
    except httpx.HTTPError:
        # HTTPError includes the Telegram credential-bearing request URL.
        raise ValueError(f"{platform}_connection_failed") from None
    try:
        return json.loads(body)
    except (ValueError, UnicodeError):
        raise ValueError(f"{platform}_invalid_response") from None


def _unavailable(platform: str) -> Feed:
    async def gather(_client):
        raise ValueError(f"{platform}_configuration_incomplete_or_invalid")
    return Feed(key=platform + ":configuration", gather=gather)


def _discord_feed(token: str, channel: str) -> Feed:
    guild_id: str | None = None

    async def gather(client: httpx.AsyncClient) -> list[Post]:
        nonlocal guild_id
        if guild_id is None:
            metadata = await _json(client, "discord", f"https://discord.com/api/v10/channels/{channel}",
                                   token=token)
            if (not isinstance(metadata, dict) or metadata.get("id") != channel
                    or not isinstance(metadata.get("guild_id"), str)
                    or not _SNOWFLAKE.fullmatch(metadata["guild_id"])):
                raise ValueError("discord_channel_metadata_unavailable")
            guild_id = metadata["guild_id"]
        messages = await _json(client, "discord", f"https://discord.com/api/v10/channels/{channel}/messages",
                               token=token, params={"limit": 100})
        if not isinstance(messages, list):
            raise ValueError("discord_invalid_messages")
        posts = []
        seen = set()
        for row in messages[:100]:
            if not isinstance(row, dict):
                raise ValueError("discord_invalid_messages")
            if row.get("channel_id", channel) != channel or row.get("guild_id", guild_id) != guild_id:
                raise ValueError("discord_message_scope_mismatch")
            message_id = row.get("id")
            if not isinstance(message_id, str) or not _SNOWFLAKE.fullmatch(message_id):
                raise ValueError("discord_invalid_message_id")
            parts = [row.get("content", "")]
            embeds = row.get("embeds", [])
            if isinstance(embeds, list):
                for embed in embeds[:5]:
                    if isinstance(embed, dict):
                        parts.extend([embed.get("title", ""), embed.get("description", "")])
            text = _text("\n".join(x for x in parts if isinstance(x, str)), token)
            if not text or message_id in seen:
                continue
            seen.add(message_id)
            posts.append(Post(external_id=message_id,
                              url=f"https://discord.com/channels/{guild_id}/{channel}/{message_id}",
                              title=text.splitlines()[0][:300], text=text,
                              published_at=_date(row.get("edited_timestamp") or row.get("timestamp"))))
        if messages and not posts:
            raise ValueError("discord_no_readable_message_content")
        return posts

    return Feed(key="discord:" + channel, gather=gather)


def _slack_feed(token: str, channel: str) -> Feed:
    workspace_url: str | None = None

    async def gather(client: httpx.AsyncClient) -> list[Post]:
        nonlocal workspace_url
        if workspace_url is None:
            identity = await _json(client, "slack", "https://slack.com/api/auth.test", token=token)
            if (not isinstance(identity, dict) or identity.get("ok") is not True
                    or not isinstance(identity.get("url"), str)
                    or not re.fullmatch(r"https://[a-z0-9][a-z0-9-]{0,62}\.slack\.com/", identity["url"])):
                raise ValueError("slack_workspace_identity_unavailable")
            workspace_url = identity["url"].rstrip("/")
        payload = await _json(client, "slack", "https://slack.com/api/conversations.history",
                              token=token, params={"channel": channel, "limit": 15})
        if (not isinstance(payload, dict) or payload.get("ok") is not True
                or not isinstance(payload.get("messages"), list)):
            raise ValueError("slack_history_unavailable")
        posts = []
        seen = set()
        for row in payload["messages"][:15]:
            if not isinstance(row, dict):
                raise ValueError("slack_invalid_messages")
            ts = row.get("ts")
            if not isinstance(ts, str) or not _SLACK_TS.fullmatch(ts):
                raise ValueError("slack_invalid_message_timestamp")
            if row.get("subtype") in {"message_deleted", "channel_join", "channel_leave"}:
                continue
            text = _text(row.get("text"), token)
            if not text or ts in seen:
                continue
            seen.add(ts)
            posts.append(Post(external_id=ts, url=f"{workspace_url}/archives/{channel}/p{ts.replace('.', '')}",
                              title=text.splitlines()[0][:300], text=text,
                              published_at=_date(int(ts.split(".")[0]))))
        return posts

    return Feed(key="slack:" + channel, gather=gather)


class _TelegramLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # httpx logs request URLs at INFO, including Telegram's path credential.
        return "api.telegram.org/bot" not in record.getMessage()


def _telegram_feed(token: str, chats: list[str]) -> Feed:
    logger = logging.getLogger("httpx")
    if not any(isinstance(item, _TelegramLogFilter) for item in logger.filters):
        logger.addFilter(_TelegramLogFilter())
    allowed = set(chats)

    async def gather(client: httpx.AsyncClient, cursor: str | None) -> tuple[list[Post], str | None]:
        if cursor is not None and (not re.fullmatch(r"[0-9]{1,19}", cursor) or not 0 < int(cursor) < 2**63):
            raise ValueError("telegram_cursor_invalid")
        params = {"limit": 100, "timeout": 0,
                  "allowed_updates": json.dumps(["channel_post", "edited_channel_post"])}
        if cursor is not None:
            params["offset"] = int(cursor)
        payload = await _json(client, "telegram", f"https://api.telegram.org/bot{token}/getUpdates",
                              params=params)
        if (not isinstance(payload, dict) or payload.get("ok") is not True
                or not isinstance(payload.get("result"), list) or len(payload["result"]) > 100):
            raise ValueError("telegram_updates_unavailable")
        posts = []
        next_offset = int(cursor) if cursor is not None else None
        for update in payload["result"]:
            if (not isinstance(update, dict) or type(update.get("update_id")) is not int
                    or not 0 <= update["update_id"] < 2**63 - 1):
                raise ValueError("telegram_invalid_update")
            next_offset = max(next_offset or 1, update["update_id"] + 1)
            message = update.get("channel_post") or update.get("edited_channel_post")
            if not isinstance(message, dict) or not isinstance(message.get("chat"), dict):
                continue
            chat = message["chat"]
            chat_id = str(chat.get("id"))
            if chat_id not in allowed or chat.get("type") != "channel":
                continue
            message_id = message.get("message_id")
            if type(message_id) is not int or not 0 < message_id < 2**53:
                raise ValueError("telegram_invalid_message_id")
            text = _text(message.get("text") or message.get("caption"), token)
            if not text:
                continue
            username = chat.get("username")
            if isinstance(username, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", username):
                url = f"https://t.me/{username}/{message_id}"
            else:
                url = f"https://t.me/c/{chat_id[4:]}/{message_id}"
            posts.append(Post(external_id=f"{chat_id}:{message_id}", url=url,
                              title=text.splitlines()[0][:300], text=text,
                              published_at=_date(message.get("edit_date") or message.get("date"))))
        return posts, str(next_offset) if next_offset is not None else cursor

    return Feed(key="telegram:" + token.split(":", 1)[0], gather_with_cursor=gather)


def chat_feeds() -> list[Feed]:
    """No configuration means no requests; partial configuration reports a safe error feed."""
    feeds = []
    for platform, pattern, factory in [("DISCORD", _SNOWFLAKE, _discord_feed),
                                       ("SLACK", _SLACK_CHANNEL, _slack_feed)]:
        token = os.environ.get(f"ZERO_{platform}_BOT_TOKEN", "").strip()
        raw = os.environ.get(f"ZERO_{platform}_CHANNEL_IDS", "")
        if not token and not raw:
            continue
        try:
            channels = _ids(raw, pattern)
            if not _token(token):
                raise ValueError("chat_token_configuration_invalid")
        except ValueError:
            feeds.append(_unavailable(platform.lower()))
            continue
        feeds.extend(factory(token, channel) for channel in channels)
    token = os.environ.get("ZERO_TELEGRAM_BOT_TOKEN", "").strip()
    raw = os.environ.get("ZERO_TELEGRAM_CHAT_IDS", "")
    dedicated = os.environ.get("ZERO_TELEGRAM_DEDICATED_BOT", "").lower() == "true"
    if token or raw:
        try:
            chats = _ids(raw, _TELEGRAM_CHAT)
            if not _TELEGRAM_TOKEN.fullmatch(token) or not dedicated:
                raise ValueError("telegram_dedicated_bot_required")
        except ValueError:
            feeds.append(_unavailable("telegram"))
        else:
            feeds.append(_telegram_feed(token, chats))
    return feeds
