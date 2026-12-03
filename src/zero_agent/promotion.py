"""Prepare and publish one operator-approved promotion to a configured destination."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values, load_dotenv
from pydantic import Field

from .config import Settings
from .models import StrictModel, utcnow
from .promotion_auth import AUTH_ENV, PromotionAuthError, credential_source, resolve_promotion_token
from .promotion_credentials import VaultError
from .store import Store

Platform = Literal["telegram", "discord", "slack", "x", "reddit"]
POST_KIND = "promotion_post"
APPROVAL_KIND = "promotion_approval"


class PromotionTarget(StrictModel):
    platform: Platform
    destination_id: str = Field(min_length=1, max_length=100)
    permission: Literal["own_space", "promotion_allowed"]
    expected_username: str | None = Field(default=None, min_length=3, max_length=20)
    user_agent: str | None = Field(default=None, min_length=10, max_length=160)
    zero_extra_cost: bool = False


class PromotionRequest(StrictModel):
    target: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    source_url: str = Field(max_length=500)
    title: str | None = Field(default=None, min_length=1, max_length=100)
    text: str = Field(min_length=8, max_length=4000)


def _runtime_environment() -> dict[str, str]:
    return {**{key: value for key, value in dotenv_values(".env").items() if value is not None}, **os.environ}


def _configured_targets(environment: Mapping[str, str]) -> dict[str, PromotionTarget]:
    try:
        raw = json.loads(environment.get("ZERO_PROMOTION_TARGETS", "{}"))
        if not isinstance(raw, dict) or len(raw) > 30:
            raise ValueError
        if any(not re.fullmatch(r"[a-z0-9_-]{1,40}", key) for key in raw):
            raise ValueError
        return {key: PromotionTarget.model_validate(value) for key, value in raw.items()}
    except ValueError:
        raise ValueError("홍보 게시 대상 설정을 확인하세요.") from None


def _active_target(environment: Mapping[str, str], alias: str) -> PromotionTarget:
    target = _configured_targets(environment).get(alias)
    if target is None:
        raise ValueError("허용된 게시 대상 별칭을 등록하세요.")
    if target.platform == "reddit" and (not target.expected_username or not target.user_agent):
        raise ValueError("Reddit 사용자 이름과 API User-Agent를 등록하세요.")
    if target.platform in {"x", "reddit"} and not target.zero_extra_cost:
        raise ValueError("플랫폼 약관과 호출 요금을 확인한 뒤 추가 비용이 없는 게시 대상만 등록하세요.")
    return target


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _stored_post(conn, identifier: str) -> dict:
    row = conn.execute("SELECT payload FROM objects WHERE kind=? AND id=?", (POST_KIND, identifier)).fetchone()
    if row is None:
        raise ValueError("게시 초안을 찾을 수 없습니다.")
    return json.loads(row[0])


def promotion_connections(
    environment: Mapping[str, str] | None = None,
    *,
    data_dir: Path | None = None,
) -> dict:
    environment = _runtime_environment() if environment is None else environment
    data_dir = data_dir if data_dir is not None else Path(environment.get("DATA_DIR") or "data")
    targets = _configured_targets(environment)
    platforms = []
    for platform in AUTH_ENV:
        source = credential_source(platform, data_dir, environment)
        platforms.append({
            "platform": platform,
            "credential_configured": source is not None,
            "credential_source": source,
            "target_aliases": [name for name, target in targets.items() if target.platform == platform],
        })
    return {
        "platforms": platforms,
        "requires_exact_post_approval": True,
    }


def prepare_promotion(store: Store, request: PromotionRequest, environment: Mapping[str, str] | None = None) -> dict:
    environment = _runtime_environment() if environment is None else environment
    target = _active_target(environment, request.target)
    source = urlsplit(request.source_url)
    if source.scheme != "https" or not source.hostname or source.username is not None or source.password is not None:
        raise ValueError("프로그램의 공식 공개 HTTPS 원문 링크를 등록하세요.")
    if not request.text.startswith(("[광고] ", "[Ad] ", "[광고]\n", "[Ad]\n")):
        raise ValueError("보상형 홍보글의 첫 줄에 [광고] 또는 [Ad]를 표시하세요.")
    if (target.platform == "reddit") != (request.title is not None):
        raise ValueError("Reddit 게시글에만 제목을 입력하세요.")
    content = request.text + (request.title or "")
    if any(value in content for variable in AUTH_ENV.values() if (value := environment.get(variable, "").strip())):
        raise ValueError("게시 문안에 계정 인증정보를 넣지 마세요.")
    route = target.model_dump(mode="json")
    identity = {"platform": target.platform, "destination": target.destination_id.lower(),
                "title": request.title, "text": request.text}
    identifier = "promo-" + hashlib.sha256(_canonical(identity)).hexdigest()[:20]
    prepared_at = utcnow().isoformat()
    plan = {
        **request.model_dump(mode="json"), "route": route, "id": identifier,
        "status": "awaiting_approval", "prepared_at": prepared_at,
    }
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT OR IGNORE INTO objects VALUES (?,?,?,?)",
            (POST_KIND, identifier, _canonical(plan).decode(), prepared_at),
        )
        return _stored_post(conn, identifier)


def _approve_terminal(store: Store, identifier: str) -> None:
    if not sys.stdin.isatty():
        raise ValueError("공개 게시 승인은 대화형 터미널에서 입력하세요.")
    with store.connect() as conn:
        plan = _stored_post(conn, identifier)
    if plan["status"] not in {"awaiting_approval", "error"}:
        raise ValueError("게시 결과를 먼저 확인하세요. 이 초안은 다시 제출할 수 없습니다.")
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if input("위 내용과 대상의 공개 게시를 승인하면 '게시 승인'을 입력하세요. ") != "게시 승인":
        raise ValueError("게시 승인을 확인하지 못했습니다.")
    store.put(APPROVAL_KIND, identifier, {"plan_digest": hashlib.sha256(_canonical(plan)).hexdigest()})


async def _dispatch(client: httpx.AsyncClient, target: PromotionTarget, plan: dict, token: str) -> dict:
    if target.platform == "discord":
        from .promotion_discord import deliver_discord_promotion

        return await deliver_discord_promotion(client, target.destination_id, plan["text"], token, plan["id"])
    if target.platform in {"slack", "telegram"}:
        from .promotion_delivery import deliver_approved_promotion

        return await deliver_approved_promotion(client, target.platform, target.destination_id, plan["text"], token)

    from .promotion_public import publish_reddit, publish_x

    if target.platform == "x":
        return await publish_x(client, target.destination_id, plan["text"], token)
    return await publish_reddit(
        client, target.destination_id, plan["text"], token, expected_username=target.expected_username,
        title=plan["title"], user_agent=target.user_agent,
    )


async def publish_approved_promotion(
    store: Store,
    identifier: str,
    client: httpx.AsyncClient,
    environment: Mapping[str, str] | None = None,
) -> dict:
    environment = _runtime_environment() if environment is None else environment
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        plan = _stored_post(conn, identifier)
        if plan["status"] not in {"awaiting_approval", "error"}:
            return plan
        target = _active_target(environment, plan["target"])
        if plan["route"] != target.model_dump(mode="json"):
            raise ValueError("게시 대상 설정이 변경되었습니다.")
        approval = conn.execute(
            "SELECT payload FROM objects WHERE kind=? AND id=?", (APPROVAL_KIND, identifier),
        ).fetchone()
        if not approval or json.loads(approval[0]).get("plan_digest") != hashlib.sha256(_canonical(plan)).hexdigest():
            raise ValueError("현재 문구와 게시 대상에 대한 게시 승인이 필요합니다.")
        if not credential_source(target.platform, store.path.parent, environment):
            raise ValueError("이 게시 채널의 전용 API 인증을 비공개 설정에 등록하세요.")
        conn.execute("DELETE FROM objects WHERE kind=? AND id=?", (APPROVAL_KIND, identifier))
        plan.update(status="attempting", attempted_at=utcnow().isoformat())
        conn.execute("UPDATE objects SET payload=? WHERE kind=? AND id=?",
                     (_canonical(plan).decode(), POST_KIND, identifier))

    try:
        token = await resolve_promotion_token(
            client, target.platform, store.path.parent, environment, user_agent=target.user_agent,
        )
        if token in plan["text"] or token in (plan["title"] or ""):
            raise PromotionAuthError("게시 문안에 계정 인증정보를 넣지 마세요.")
    except (VaultError, PromotionAuthError) as error:
        status, receipt = "error", {"reason": str(error), "receipt_id": None}
    else:
        try:
            receipt = await _dispatch(client, target, plan, token)
            status = receipt["status"]
            if status not in {"posted", "unknown", "error"} or (status == "posted" and not receipt.get("receipt_id")):
                raise ValueError("invalid_promotion_receipt")
        except Exception:
            status, receipt = "unknown", {"reason": "dispatch_unconfirmed", "receipt_id": None}
    plan.update(status=status, receipt=receipt, checked_at=utcnow().isoformat())
    store.put(POST_KIND, identifier, plan)
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description="허용된 채널에 승인된 홍보글을 게시합니다.")
    parser.add_argument("action", choices=("connections", "publish"))
    parser.add_argument("id", nargs="?")
    options = parser.parse_args()
    load_dotenv(dotenv_path=".env", override=False)
    try:
        if options.action == "connections" and options.id is None:
            result = promotion_connections()
        elif options.action == "publish" and options.id is not None:
            store = Store(Settings().data_dir / "zero.sqlite3")
            _approve_terminal(store, options.id)

            async def submit() -> dict:
                async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
                    return await publish_approved_promotion(store, options.id, client)

            result = asyncio.run(submit())
        else:
            parser.error("connections 또는 publish <초안 ID>를 입력하세요.")
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
