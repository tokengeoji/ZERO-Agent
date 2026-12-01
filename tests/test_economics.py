"""Synthetic unit fixtures only; no production opportunities or payout claims."""

from decimal import Decimal

import pytest

from zero_agent.economics import estimate_net_value, nonnegative_decimal, to_krw
from zero_agent.models import Opportunity


def fixture_opportunity(**overrides):
    data = {
        "id": "synthetic-value",
        "source": "unit_test_fixture",
        "source_id": "synthetic-value",
        "kind": "bounty",
        "title": "Synthetic calculation fixture; not a real offer",
        "source_url": "https://example.com/unit-test-fixture",
        "reward_amount": "10000",
        "reward_basis": "source_stated",
        "payout_probability": "0.5",
        "upfront_cost": "100",
        "fee": "50",
        "human_minutes": "30",
    }
    data.update(overrides)
    return Opportunity(**data)


def test_net_subtracts_all_costs_and_values_human_time_once():
    result = estimate_net_value(fixture_opportunity(), Decimal("6000"), execution_cost_krw=Decimal("20"))
    assert result.net_krw == Decimal("1830.00")
    assert result.missing == ()


@pytest.mark.parametrize(
    "missing", ["reward_amount", "payout_probability", "upfront_cost", "fee", "human_minutes"]
)
def test_unknown_input_never_becomes_zero_or_one(missing):
    result = estimate_net_value(
        fixture_opportunity(**{missing: None}), Decimal("0"), execution_cost_krw=Decimal("0")
    )
    assert result.net_krw is None
    assert missing in result.missing


def test_confirmed_reward_does_not_imply_probability_one():
    result = estimate_net_value(
        fixture_opportunity(reward_basis="confirmed", payout_probability=None),
        Decimal("0"),
        execution_cost_krw=Decimal("0"),
    )
    assert result.net_krw is None
    assert "payout_probability" in result.missing


def test_unknown_provider_cost_does_not_become_free_execution():
    result = estimate_net_value(fixture_opportunity(), Decimal("0"), execution_cost_krw=None)
    assert result.net_krw is None
    assert "execution_cost_krw" in result.missing


def test_explicit_zero_costs_are_valid():
    result = estimate_net_value(
        fixture_opportunity(upfront_cost="0", fee="0", human_minutes="0"),
        Decimal("0"),
        execution_cost_krw=Decimal("0"),
    )
    assert result.net_krw == Decimal("5000.00")


def test_usd_is_not_compared_to_krw_without_configured_exchange_rate():
    result = estimate_net_value(
        fixture_opportunity(currency="USD"), Decimal("0"), execution_cost_krw=Decimal("0")
    )
    assert result.net_krw is None
    assert "currency_conversion" in result.missing
    assert to_krw(Decimal("10"), "USD", Decimal("1300")) == Decimal("13000")
    assert to_krw(Decimal("10"), "EUR", Decimal("1300")) is None


def test_foreign_amounts_convert_before_krw_time_cost():
    result = estimate_net_value(
        fixture_opportunity(currency="USD", reward_amount="10", upfront_cost="1", fee="0", human_minutes="0"),
        Decimal("0"),
        execution_cost_krw=Decimal("100"),
        fx_krw_per_usd=Decimal("1000"),
    )
    assert result.net_krw == Decimal("3900.00")


@pytest.mark.parametrize("value", [True, False, "NaN", "Infinity", "-1", {}, "invalid", None])
def test_nonnegative_parser_rejects_unsafe_numeric_values(value):
    assert nonnegative_decimal(value) is None


def test_nonnegative_parser_preserves_exact_decimal():
    assert nonnegative_decimal("0.0001") == Decimal("0.0001")


@pytest.mark.parametrize("basis", ["unknown", "user_reported"])
def test_unverified_reward_basis_does_not_support_net_claim(basis):
    result = estimate_net_value(
        fixture_opportunity(reward_basis=basis), Decimal("0"), execution_cost_krw=Decimal("0")
    )
    assert result.net_krw is None
    assert "reward_evidence" in result.missing
