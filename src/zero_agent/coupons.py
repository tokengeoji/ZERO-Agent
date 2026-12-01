"""User-supplied, cited coupon policy calculation; no automatic refund claims."""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Literal

from pydantic import Field, HttpUrl, model_validator

from zero_agent.models import StrictModel


class CouponCalculationRequest(StrictModel):
    base_amount: Decimal = Field(gt=0, max_digits=16, decimal_places=2)
    refund_rate: Decimal = Field(ge=0, le=1, max_digits=8, decimal_places=6)
    currency: Literal["KRW", "USD"] = "KRW"
    policy_url: HttpUrl
    policy_title: str = Field(min_length=1, max_length=300)
    policy_excerpt: str = Field(min_length=1, max_length=6000)
    applicability_confirmed: bool
    applicability_reason: str = Field(min_length=1, max_length=2000)


class CouponCalculationResult(StrictModel):
    status: Literal["calculated", "needs_review"]
    refund_amount: Decimal | None
    currency: Literal["KRW", "USD"]
    policy_url: HttpUrl
    policy_title: str
    policy_source: Literal["user_provided"] = "user_provided"
    message: str
    rounding: str
    actual_recovered_amount: None = None

    @model_validator(mode="after")
    def consistent_status(self) -> "CouponCalculationResult":
        if (self.status == "calculated") != (self.refund_amount is not None):
            raise ValueError("Only calculated results have a refund_amount")
        return self


def calculate_coupon(request: CouponCalculationRequest) -> CouponCalculationResult:
    unit = Decimal("1") if request.currency == "KRW" else Decimal("0.01")
    amount = None
    if request.applicability_confirmed:
        amount = (request.base_amount * request.refund_rate).quantize(unit, rounding=ROUND_DOWN)
    return CouponCalculationResult(
        status="calculated" if amount is not None else "needs_review",
        refund_amount=amount,
        currency=request.currency,
        policy_url=request.policy_url,
        policy_title=request.policy_title,
        message=(
            "사용자가 입력한 환불 기준액·비율·적용 확인에 따른 계산값입니다. "
            "발행처의 실제 승인액이나 환불 완료를 뜻하지 않습니다."
            if amount is not None
            else "정책의 실제 적용 여부가 확인되지 않아 환불액을 계산하지 않았습니다."
        ),
        rounding="KRW 원 미만 절사 / USD 센트 미만 절사. 발행처 정산 규정은 별도 확인 필요.",
    )
