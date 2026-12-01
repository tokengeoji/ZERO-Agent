"""Shared contracts. Unknown facts are None/unknown, never invented estimates."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Evidence(StrictModel):
    url: HttpUrl
    title: str = Field(min_length=1, max_length=300)
    retrieved_at: datetime = Field(default_factory=utcnow)
    excerpt: str = Field(default="", max_length=12000)
    source_kind: Literal["official_api", "public_api", "user_provided", "official_document"] = "user_provided"
    content_hash: str | None = None


class Opportunity(StrictModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    source: str = Field(default="manual", max_length=60)
    source_id: str = Field(default_factory=lambda: uuid4().hex, max_length=200)
    kind: Literal["grant", "bounty", "coupon", "event", "saving"]
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=12000)
    source_url: HttpUrl
    reward_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    currency: str = Field(default="KRW", pattern=r"^[A-Z]{3}$")
    reward_basis: Literal["unknown", "user_reported", "source_stated", "confirmed"] = "unknown"
    payout_probability: Decimal | None = Field(default=None, ge=0, le=1, max_digits=7, decimal_places=6)
    upfront_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    fee: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    human_minutes: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    estimated_execution_cost_krw: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    deadline: datetime | None = None
    eligibility: Literal["unknown", "eligible", "ineligible"] = "unknown"
    eligibility_reasons: list[str] = Field(default_factory=list)
    automation_permission: Literal["unknown", "allowed", "prohibited"] = "unknown"
    evidence: list[Evidence] = Field(default_factory=list, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @field_validator("deadline")
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("deadline must contain a timezone, e.g. +09:00")
        return value


class RunRequest(StrictModel):
    opportunity_ids: list[str] = Field(default_factory=list, max_length=100)
    max_upfront_krw: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=6)
    max_human_minutes: Decimal = Field(default=Decimal("30"), ge=0, max_digits=18, decimal_places=6)
    time_value_per_hour_krw: Decimal = Field(default=Decimal("0"), ge=0, max_digits=18, decimal_places=6)
    max_actions: int = Field(default=5, ge=1, le=30)


class PlanStep(StrictModel):
    tool: Literal["verify_evidence", "prepare_checklist", "prepare_draft", "export_calendar", "external_submission"]
    title: str
    executable: bool = False
    requires_approval: bool = False


class PlanItem(StrictModel):
    opportunity_id: str
    title: str
    decision: Literal["ready", "review", "blocked"]
    reasons: list[str]
    estimated_net_krw: Decimal | None = None
    steps: list[PlanStep] = Field(default_factory=list)


class RunEvent(StrictModel):
    stage: str
    message: str
    at: datetime = Field(default_factory=utcnow)


class RunResult(StrictModel):
    id: str = Field(default_factory=lambda: uuid4().hex)
    status: Literal["completed", "failed"] = "completed"
    request: RunRequest
    items: list[PlanItem]
    events: list[RunEvent]
    created_at: datetime = Field(default_factory=utcnow)
    engine: str = "langgraph"


class ConnectorResult(StrictModel):
    source: str
    status: Literal["ok", "not_configured", "error"]
    opportunities: list[Opportunity] = Field(default_factory=list)
    message: str = ""
    fetched_at: datetime = Field(default_factory=utcnow)


class OutcomeRequest(StrictModel):
    opportunity_id: str
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    currency: str = Field(default="KRW", pattern=r"^[A-Z]{3}$")
    kind: Literal["income", "recovered", "saved"]
    evidence_note: str = Field(min_length=8, max_length=1000)
    received_at: datetime
    idempotency_key: str = Field(min_length=8, max_length=100)

    @field_validator("received_at")
    @classmethod
    def received_timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("received_at must contain a timezone")
        if value > utcnow():
            raise ValueError("future receipts cannot be recorded as realized outcomes")
        return value
