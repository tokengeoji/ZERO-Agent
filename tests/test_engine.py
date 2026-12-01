"""Synthetic fixtures exercise safety/value invariants; no real reward claims."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from zero_agent.engine import Planner
from zero_agent.models import Evidence, Opportunity, RunRequest


NOW = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def fixture_opportunity(identifier="test-a", **overrides):
    data = {
        "id": identifier,
        "source": "unit_test_fixture",
        "source_id": identifier,
        "kind": "bounty",
        "title": "Synthetic unit test opportunity, not a real reward",
        "source_url": "https://example.com/unit-test",
        "reward_amount": "10000",
        "reward_basis": "source_stated",
        "payout_probability": "1",
        "upfront_cost": "0",
        "fee": "0",
        "human_minutes": "5",
        "estimated_execution_cost_krw": "0",
        "eligibility": "eligible",
        "eligibility_reasons": ["Synthetic unit test condition"],
        "automation_permission": "allowed",
        "deadline": NOW + timedelta(days=1),
        "evidence": [
            Evidence(
                url="https://example.com/unit-test",
                title="Synthetic fixture",
                excerpt="This is an isolated unit test fixture, not a live opportunity.",
            )
        ],
    }
    data.update(overrides)
    return Opportunity(**data)


def planner(**kwargs):
    return Planner(clock=lambda: NOW, **kwargs)


def test_real_graph_has_four_auditable_stages():
    result = planner().run([fixture_opportunity()], RunRequest())
    assert result.engine == "langgraph"
    assert [event.stage for event in result.events] == [
        "validate",
        "evaluate",
        "prioritize",
        "independent_review",
    ]
    assert result.items[0].decision == "ready"
    assert result.items[0].estimated_net_krw == Decimal("10000.00")
    assert all(not step.executable for step in result.items[0].steps if step.tool == "external_submission")


@pytest.mark.parametrize(
    "changes",
    [
        {"eligibility": "unknown"},
        {"eligibility_reasons": []},
        {"automation_permission": "unknown"},
        {"evidence": []},
        {"payout_probability": None},
        {"upfront_cost": None},
        {"estimated_execution_cost_krw": None},
    ],
)
def test_unproven_conditions_stay_review_and_local_preparation_still_works(changes):
    item = planner().run([fixture_opportunity(**changes)], RunRequest()).items[0]
    assert item.decision == "review"
    tools = {step.tool: step for step in item.steps}
    assert tools["prepare_checklist"].executable
    assert tools["export_calendar"].executable
    assert not tools["external_submission"].executable


@pytest.mark.parametrize(
    "changes",
    [
        {"deadline": NOW},
        {"eligibility": "ineligible"},
        {"automation_permission": "prohibited"},
        {"upfront_cost": "1"},
        {"human_minutes": "31"},
        {"estimated_execution_cost_krw": "10001"},
    ],
)
def test_failed_conditions_block_selection(changes):
    item = planner().run([fixture_opportunity(**changes)], RunRequest()).items[0]
    assert item.decision == "blocked"
    assert not any(step.executable for step in item.steps)


def test_url_only_is_insufficient_evidence():
    item = (
        planner()
        .run(
            [fixture_opportunity(evidence=[Evidence(url="https://example.com/", title="URL only")])],
            RunRequest(),
        )
        .items[0]
    )
    assert item.decision == "review"


def test_aggregate_time_limit_is_not_individual_limit():
    items = (
        planner()
        .run(
            [fixture_opportunity("a", human_minutes="20"), fixture_opportunity("b", human_minutes="20")],
            RunRequest(max_human_minutes=30),
        )
        .items
    )
    assert [item.decision for item in items] == ["ready", "review"]
    assert "합계" in items[1].reasons[-1]


def test_aggregate_capital_limit_is_checked_after_ranking():
    items = (
        planner()
        .run(
            [fixture_opportunity("a", upfront_cost="600"), fixture_opportunity("b", upfront_cost="600")],
            RunRequest(max_upfront_krw=1000),
        )
        .items
    )
    assert [item.decision for item in items] == ["ready", "review"]


def test_max_actions_preserves_review_and_blocked_evidence():
    items = (
        planner()
        .run(
            [
                fixture_opportunity("a"),
                fixture_opportunity("b"),
                fixture_opportunity("c", eligibility="unknown"),
                fixture_opportunity("d", eligibility="ineligible"),
            ],
            RunRequest(max_actions=1),
        )
        .items
    )
    assert len(items) == 4
    assert sum(item.decision == "ready" for item in items) == 1
    assert any(item.opportunity_id == "d" and item.decision == "blocked" for item in items)


def test_repeated_run_decisions_are_stable_without_mutating_input():
    opportunities = [fixture_opportunity("z"), fixture_opportunity("a")]
    first = planner().run(opportunities, RunRequest(max_actions=1))
    second = planner().run(list(reversed(opportunities)), RunRequest(max_actions=1))
    assert first.items == second.items
    assert opportunities[0].eligibility == "eligible"


def test_unknown_net_never_ranked_as_zero_or_a_large_prize():
    items = (
        planner()
        .run(
            [
                fixture_opportunity("unknown", reward_amount="1000000", payout_probability=None),
                fixture_opportunity("known", reward_amount="100"),
            ],
            RunRequest(),
        )
        .items
    )
    assert items[0].opportunity_id == "known"
    assert items[1].estimated_net_krw is None


def test_duplicate_original_offer_cannot_be_selected_twice():
    items = (
        planner()
        .run(
            [
                fixture_opportunity("a", source_id="same-original"),
                fixture_opportunity("b", source_id="same-original"),
            ],
            RunRequest(),
        )
        .items
    )
    assert [item.decision for item in items] == ["ready", "blocked"]


def test_missing_request_id_is_a_visible_error():
    with pytest.raises(ValueError, match="not found"):
        planner().run([], RunRequest(opportunity_ids=["not-present"]))


def test_unsupported_currency_stays_unknown():
    item = planner().run([fixture_opportunity(currency="EUR")], RunRequest()).items[0]
    assert item.decision == "review"
    assert item.estimated_net_krw is None


def test_zero_net_is_not_autoselected():
    item = planner().run([fixture_opportunity(reward_amount="0")], RunRequest()).items[0]
    assert item.decision == "review"


def test_empty_dataset_returns_empty_real_plan():
    result = planner().run([], RunRequest())
    assert result.items == []
    assert result.status == "completed"
