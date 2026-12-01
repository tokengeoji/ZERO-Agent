"""Isolated synthetic fixtures: storage/budget behavior, not financial results."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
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


def test_source_identity_upsert_does_not_create_duplicate(store):
    first = store.upsert_opportunity(opportunity())
    second = store.upsert_opportunity(opportunity(id="different-input-id", title="TEST ONLY refreshed source"))
    assert second.id == first.id
    assert len(store.opportunities()) == 1
    assert store.opportunities()[0].title == "TEST ONLY refreshed source"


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
