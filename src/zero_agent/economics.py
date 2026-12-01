"""Decimal-only value calculations. No probability, price or exchange-rate guesses."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from zero_agent.models import Opportunity


@dataclass(frozen=True)
class ValueEstimate:
    net_krw: Decimal | None
    missing: tuple[str, ...]


def nonnegative_decimal(value: object) -> Decimal | None:
    """Parse optional user estimates without treating false/invalid data as zero."""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def to_krw(amount: Decimal | None, currency: str, fx_krw_per_usd: Decimal | None = None) -> Decimal | None:
    if amount is None:
        return None
    if currency == "KRW":
        return amount
    if currency == "USD" and fx_krw_per_usd is not None:
        if fx_krw_per_usd.is_finite() and fx_krw_per_usd > 0:
            return amount * fx_krw_per_usd
    return None


def estimate_net_value(
    opportunity: Opportunity,
    time_value_per_hour_krw: Decimal,
    *,
    execution_cost_krw: Decimal | None,
    fx_krw_per_usd: Decimal | None = None,
) -> ValueEstimate:
    """Conditional expected value; it is never a realized or guaranteed payout.

    Currency applies to reward, upfront and fee. Execution/time costs use KRW.
    Upfront is treated as an expenditure, not refundable capital, conservatively.
    Unknown probability remains unknown even when reward_basis is confirmed.
    """
    missing: list[str] = []
    amounts = {
        "reward_amount": opportunity.reward_amount,
        "upfront_cost": opportunity.upfront_cost,
        "fee": opportunity.fee,
    }
    converted: dict[str, Decimal | None] = {}
    for field, amount in amounts.items():
        if amount is None:
            missing.append(field)
        converted[field] = to_krw(amount, opportunity.currency, fx_krw_per_usd)
    if any(value is not None for value in amounts.values()) and any(
        amounts[key] is not None and value is None for key, value in converted.items()
    ):
        missing.append("currency_conversion")
    if opportunity.reward_basis not in {"source_stated", "confirmed"}:
        missing.append("reward_evidence")
    if opportunity.payout_probability is None:
        missing.append("payout_probability")
    if opportunity.human_minutes is None:
        missing.append("human_minutes")
    if execution_cost_krw is None or not execution_cost_krw.is_finite() or execution_cost_krw < 0:
        missing.append("execution_cost_krw")
    if missing:
        return ValueEstimate(None, tuple(missing))
    reward, upfront, fee = (converted[name] for name in ("reward_amount", "upfront_cost", "fee"))
    assert reward is not None and upfront is not None and fee is not None
    assert opportunity.payout_probability is not None and opportunity.human_minutes is not None
    assert execution_cost_krw is not None
    net = (
        opportunity.payout_probability * reward
        - upfront
        - fee
        - execution_cost_krw
        - time_value_per_hour_krw * opportunity.human_minutes / Decimal("60")
    )
    return ValueEstimate(net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ())
