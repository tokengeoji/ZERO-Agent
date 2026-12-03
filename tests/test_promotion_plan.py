import hashlib
import json

import httpx
import pytest

from zero_agent import promotion
from zero_agent.store import Store

CONFIGURATION = {"team": {"platform": "slack", "destination_id": "C123456", "permission": "own_space"}}
TEST_ENV = {
    "ZERO_PROMOTION_TARGETS": json.dumps(CONFIGURATION),
    "ZERO_PROMOTION_SLACK_BOT_TOKEN": "synthetic-token-for-unit-testing",
}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "zero.sqlite3")


def draft(store):
    return promotion.prepare_promotion(store, promotion.PromotionRequest(
        target="team", source_url="https://example.org/program",
        text="[광고] 테스트용 게시 문안입니다.",
    ), TEST_ENV)


def approve(store, plan):
    store.put(promotion.APPROVAL_KIND, plan["id"], {
        "plan_digest": hashlib.sha256(promotion._canonical(plan)).hexdigest(),
    })


def test_promotion_draft_keeps_one_record_per_target_and_text(store):
    assert draft(store) == draft(store)
    assert len(store.list(promotion.POST_KIND)) == 1
    state = promotion.promotion_connections(TEST_ENV)
    assert TEST_ENV["ZERO_PROMOTION_SLACK_BOT_TOKEN"] not in json.dumps(state)


async def test_approved_promotion_dispatches_once(store, monkeypatch):
    plan = draft(store)
    calls = []

    async def dispatch(*args):
        calls.append(args[2]["id"])
        return {"status": "posted", "receipt_id": "123"}

    monkeypatch.setattr(promotion, "_dispatch", dispatch)
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="승인"):
            await promotion.publish_approved_promotion(store, plan["id"], client, TEST_ENV)
        approve(store, plan)
        result = await promotion.publish_approved_promotion(store, plan["id"], client, TEST_ENV)
        assert result == await promotion.publish_approved_promotion(store, plan["id"], client, TEST_ENV)
    assert calls == [plan["id"]]
    assert result["status"] == "posted"


async def test_destination_change_is_blocked_before_contacting_provider(store):
    plan = draft(store)
    approve(store, plan)
    edited = {
        **TEST_ENV, "ZERO_PROMOTION_TARGETS": json.dumps({
            "team": {**CONFIGURATION["team"], "destination_id": "CNOTTHESAME"},
        }),
    }
    async with httpx.AsyncClient() as client:
        with pytest.raises(ValueError, match="변경"):
            await promotion.publish_approved_promotion(store, plan["id"], client, edited)
    assert store.get(promotion.POST_KIND, plan["id"])["status"] == "awaiting_approval"


async def test_uncertain_result_and_old_approval_cannot_cause_replay(store, monkeypatch):
    plan = draft(store)
    approve(store, plan)

    async def timed_out(*args):
        raise httpx.ReadTimeout("failure details may contain credentials")

    monkeypatch.setattr(promotion, "_dispatch", timed_out)
    async with httpx.AsyncClient() as client:
        result = await promotion.publish_approved_promotion(store, plan["id"], client, TEST_ENV)
        assert result == await promotion.publish_approved_promotion(store, plan["id"], client, TEST_ENV)
    assert result["status"] == "unknown"
    assert "credentials" not in json.dumps(result)
    assert store.get(promotion.APPROVAL_KIND, plan["id"]) is None
