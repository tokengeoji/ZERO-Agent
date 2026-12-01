"""Synthetic arithmetic fixtures; percentages here are not issuer policies."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from zero_agent.coupons import CouponCalculationRequest, calculate_coupon


def fixture_request(**overrides):
    data = {
        "base_amount": "10001",
        "refund_rate": "0.8",
        "policy_url": "https://example.com/synthetic-policy-fixture",
        "policy_title": "Synthetic test policy, not a real issuer",
        "policy_excerpt": "Unit test mathematical rule, not production data.",
        "applicability_confirmed": True,
        "applicability_reason": "Synthetic unit test applicability assumption.",
    }
    data.update(overrides)
    return CouponCalculationRequest(**data)


def test_requires_applicability_before_estimation():
    result = calculate_coupon(fixture_request(applicability_confirmed=False))
    assert result.status == "needs_review"
    assert result.refund_amount is None
    assert result.actual_recovered_amount is None


def test_formula_is_exact_and_not_a_receipt():
    result = calculate_coupon(fixture_request())
    assert result.refund_amount == Decimal("8000")
    assert result.policy_source == "user_provided"
    assert result.actual_recovered_amount is None
    assert "사용자가 입력한" in result.message


def test_dollar_rounding_uses_cents():
    result = calculate_coupon(fixture_request(currency="USD", base_amount="10.01"))
    assert result.refund_amount == Decimal("8.00")


@pytest.mark.parametrize("rate", ["-0.1", "1.1", "NaN", "Infinity"])
def test_invalid_rates_rejected(rate):
    with pytest.raises(ValidationError):
        fixture_request(refund_rate=rate)


@pytest.mark.parametrize("missing", ["policy_excerpt", "applicability_reason"])
def test_evidence_cannot_be_empty(missing):
    with pytest.raises(ValidationError):
        fixture_request(**{missing: ""})


def test_policy_url_has_no_code_or_file_scheme():
    with pytest.raises(ValidationError):
        fixture_request(policy_url="javascript:alert(1)")
