"""Isolated synthetic fixtures: storage/budget behavior, not financial results."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier

import pytest

from zero_agent.models import Opportunity, OutcomeRequest, utcnow
from zero_agent.store import BudgetExceeded, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "store-test.sqlite3")


def opportunity(**changes):
    return Opportunity.model_validate({
        "id": "test-only-opportunity", "source": "test-fixture", "source_id": "test-source-id",
        "kind": "grant", "title": "TEST ONLY storage fixture",
        "source_url": "https://example.org/test-only", **changes,
    })


def outcome(**changes):
    return OutcomeRequest.model_validate({
        "opportunity_id": "test-only-opportunity", "amount": "12.30", "currency": "KRW",
        "kind": "income", "evidence_note": "TEST ONLY fixture receipt, not real money",
        "received_at": utcnow() - timedelta(days=1), "idempotency_key": "test-only-idempotency", **changes,
    })


def test_empty_database_contains_no_fabricated_opportunities_or_payouts(store):
    assert store.opportunities() == []
    assert store.outcomes() == []
    costs = store.cost_summary()
    assert costs["call_count"] == 0
    assert Decimal(costs["measured_cost_krw"]) == 0


def test_daily_ledger_uses_kst_midnight_without_system_timezone_database(store, monkeypatch):
    clock = datetime(2026, 12, 1, 14, 59, 59, tzinfo=timezone.utc)
    monkeypatch.setattr("zero_agent.store.utcnow", lambda: clock)
    store.reserve("old-day", "test-model", Decimal("12"), Decimal("20"), Decimal("20"))
    assert store.cost_summary()["daily_committed_krw"] == "12"
    clock += timedelta(seconds=1)
    assert store.cost_summary()["daily_committed_krw"] == "0"
    store.reserve("new-day", "test-model", Decimal("15"), Decimal("20"), Decimal("20"))
    summary = store.cost_summary()
    assert summary["daily_committed_krw"] == "15"
    assert summary["unresolved_reservations_krw"] == "27"
    assert {row["day_kst"] for row in summary["recent_calls"]} == {"2026-12-01", "2026-12-02"}


def test_source_identity_upsert_does_not_create_duplicate(store):
    first = store.upsert_opportunity(opportunity())
    second = store.upsert_opportunity(opportunity(id="different-input-id", title="TEST ONLY refreshed source"))
    assert second.id == first.id
    assert len(store.opportunities()) == 1
    assert store.opportunities()[0].title == "TEST ONLY refreshed source"


def test_public_github_history_returns_only_matching_document_reference_and_observed_status(store):
    source_id = "fixture-owner/fixture-repo/issues/1"
    source_url = f"https://github.com/{source_id}"
    observed = datetime(2026, 12, 10, 5, tzinfo=timezone.utc)
    item = opportunity(
        source="github", source_id=source_id, source_url=source_url, metadata={"secret": "fixture-only"},
        evidence=[{
            "url": source_url, "title": "Synthetic public issue", "excerpt": "fixture-only original body",
            "retrieved_at": observed, "source_kind": "public_api",
        }],
    )
    store.record_github_issue(source_id, "open", observed, item)
    artifact = {
        "id": "historical-test-memo", "opportunity_id": item.id, "kind": "client_assistance",
        "status": "client_reviewed", "created_at": observed.isoformat(), "content": "fixture-only draft",
    }
    store.put("artifact", artifact["id"], artifact)
    store.put("artifact", "more-recent-checklist", {
        **artifact, "kind": "checklist", "created_at": (observed + timedelta(minutes=1)).isoformat(),
    })
    blocked_at = observed + timedelta(minutes=2)
    store.record_github_issue(source_id, "closed", blocked_at, None)
    before = store.get("opportunity", item.id)

    assert store.github_issue_history(source_id) == {
        "opportunity_id": item.id, "title": item.title, "source_url": source_url,
        "source_checked_at": observed.isoformat(),
        "last_exact_observation": {"status": "closed", "requested_at": blocked_at.isoformat()},
        "artifact": {key: artifact[key] for key in ("id", "kind", "status", "created_at")},
    }
    assert store.get("opportunity", item.id) == before
    assert store.get("artifact", artifact["id"]) == artifact
    assert store.github_issue_history("fixture-owner/fixture-repo/issues/2") is None
    assert store.github_issue_history(f"{source_id}?token=fixture-only") is None


def test_public_github_history_keeps_inactive_observation_without_a_candidate(store):
    source_id = "fixture-owner/fixture-repo/issues/5"
    observed = datetime(2026, 12, 10, 5, tzinfo=timezone.utc)
    store.record_github_issue(source_id, "no_bounty", observed, None)

    assert store.github_issue_history(source_id) == {
        "opportunity_id": None, "title": None, "source_url": f"https://github.com/{source_id}",
        "source_checked_at": None, "last_exact_observation": {
            "status": "no_bounty", "requested_at": observed.isoformat(),
        },
        "artifact": None,
    }
    assert store.opportunities() == []


def test_budget_reservation_is_atomic_across_concurrent_connections(store):
    barrier = Barrier(2)
    def reserve_one(index):
        barrier.wait()
        try:
            return store.reserve(f"test-run-{index}", "test-model", Decimal("60"), Decimal("100"), Decimal("100"))
        except BudgetExceeded:
            return "rejected"
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve_one, [1, 2]))
    assert results.count("rejected") == 1
    summary = store.cost_summary()
    assert summary["call_count"] == 1
    assert Decimal(summary["daily_committed_krw"]) == Decimal("60")


def test_per_run_budget_applies_across_separate_calls(store):
    store.reserve("same-run", "test-model", Decimal("60"), Decimal("1000"), Decimal("100"))
    with pytest.raises(BudgetExceeded):
        store.reserve("same-run", "other-model", Decimal("41"), Decimal("1000"), Decimal("100"))
    assert store.cost_summary()["call_count"] == 1


def test_missing_usage_retains_reserved_cost_instead_of_refunding_to_zero(store):
    cost_id = store.reserve("test-run", "test-model", Decimal("80.25"), Decimal("100"), Decimal("100"))
    store.settle(cost_id, None, None, None, note="TEST ONLY timeout / usage missing")
    summary = store.cost_summary()
    assert summary["unknown_cost_calls"] == 1
    assert Decimal(summary["measured_cost_krw"]) == 0
    assert Decimal(summary["unresolved_reservations_krw"]) == Decimal("80.25")
    assert Decimal(summary["daily_committed_krw"]) == Decimal("80.25")
    with pytest.raises(BudgetExceeded):
        store.reserve("another-run", "test-model", Decimal("20"), Decimal("100"), Decimal("100"))


def test_measured_usage_replaces_reservation_without_decimal_rounding_loss(store):
    cost_id = store.reserve("test-run", "test-model", Decimal("1"), Decimal("100"), Decimal("100"))
    store.settle(cost_id, Decimal("0.123456789"), 7, 5)
    summary = store.cost_summary()
    assert Decimal(summary["measured_cost_krw"]) == Decimal("0.123456789")
    assert summary["unknown_cost_calls"] == 0
    assert summary["recent_calls"][0]["status"] == "measured"


@pytest.mark.parametrize("amount", [Decimal("NaN"), Decimal("Infinity"), Decimal("-1")])
def test_invalid_reservation_amount_never_reaches_ledger(store, amount):
    with pytest.raises(ValueError):
        store.reserve("test-run", "test-model", amount, Decimal("100"), Decimal("100"))
    assert store.cost_summary()["call_count"] == 0


def test_outcome_same_idempotency_and_content_returns_existing_result(store):
    request = outcome()
    first = store.record_outcome(request)
    second = store.record_outcome(request)
    assert first == second
    assert first["verification"] == "user_reported"
    assert len(store.outcomes()) == 1


def test_outcome_idempotency_collision_and_duplicate_opportunity_are_blocked(store):
    request = outcome()
    store.record_outcome(request)
    with pytest.raises(ValueError):
        store.record_outcome(request.model_copy(update={"amount": Decimal("99")}))
    with pytest.raises(ValueError):
        store.record_outcome(request.model_copy(update={"idempotency_key": "another-test-only-key"}))
    assert len(store.outcomes()) == 1


def test_zero_ttl_disables_cache_and_expired_values_are_not_returned(store):
    store.cache_put("disabled", {"fixture": True}, 0)
    assert store.cache_get("disabled") is None
    store.cache_put("active", {"fixture": True}, 60)
    assert store.cache_get("active") == {"fixture": True}
    with store.connect() as connection:
        connection.execute("UPDATE cache SET expires_at=? WHERE key=?", ((utcnow() - timedelta(seconds=1)).isoformat(), "active"))
    assert store.cache_get("active") is None


def test_zero_price_attempts_are_atomically_limited_even_with_zero_budget(store):
    barrier = Barrier(3)
    def reserve_free(index):
        barrier.wait()
        try:
            return store.reserve(f"free-{index}", "test-free", Decimal(0), Decimal(0), Decimal(0),
                                 daily_request_limit=2, per_minute_request_limit=2)
        except BudgetExceeded:
            return "limited"
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(reserve_free, range(3)))
    assert results.count("limited") == 1
    assert store.cost_summary()["call_count"] == 2
    assert store.cost_summary()["daily_committed_krw"] == "0"


def test_failed_free_attempt_still_consumes_request_quota(store):
    key = store.reserve("free-failed", "test-free", Decimal(0), Decimal(0), Decimal(0), daily_request_limit=1)
    store.settle(key, None, None, None, "TEST ONLY failed request")
    with pytest.raises(BudgetExceeded, match="일일 호출"):
        store.reserve("free-again", "test-free", Decimal(0), Decimal(0), Decimal(0), daily_request_limit=1)
    assert store.cost_summary()["call_count"] == 1


def test_free_quota_resets_at_utc_day_and_minute_window_ages_out(store, monkeypatch):
    from datetime import datetime, timezone
    clock = datetime(2026, 12, 1, 23, 59, 50, tzinfo=timezone.utc)
    monkeypatch.setattr("zero_agent.store.utcnow", lambda: clock)
    store.reserve("first", "test-free", Decimal(0), Decimal(0), Decimal(0), 1, 1)
    clock += timedelta(seconds=20)
    with pytest.raises(BudgetExceeded, match="분당 호출"):
        store.reserve("next-day-too-soon", "test-free", Decimal(0), Decimal(0), Decimal(0), 1, 1)
    clock += timedelta(seconds=41)
    store.reserve("next-day", "test-free", Decimal(0), Decimal(0), Decimal(0), 1, 1)
    assert store.cost_summary()["call_count"] == 2
