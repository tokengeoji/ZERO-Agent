"""Local MCP intake, source assessment and user-reported outcomes.

This service performs no network request and cannot prove external eligibility or payment.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from typing import Literal
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from pydantic import Field, HttpUrl, ValidationError, field_validator

from .client_preparation import _safe_text
from .connectors.ocr import MAX_IMAGE_BYTES, extract_redacted_text
from .models import Evidence, Opportunity, OutcomeRequest, StrictModel, utcnow
from .store import Store

_KEY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,99}$"
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_SCALE = {"": Decimal(1), "천": Decimal(1000), "만": Decimal(10000), "억": Decimal(100000000)}
_MAX_BASE64_LENGTH = 4 * ((MAX_IMAGE_BYTES + 2) // 3)
_SENSITIVE_URL_PARAMETERS = {
    "key", "apikey", "servicekey", "token", "accesstoken", "refreshtoken", "idtoken", "sessiontoken",
    "password", "passwd", "secret", "clientsecret", "signature", "sig", "auth", "authorization", "authkey",
    "awsaccesskeyid", "xamzsignature", "xamzcredential", "xamzsecuritytoken",
    "googleaccessid", "xgoogsignature", "xgoogcredential", "xgoogsecuritytoken",
}


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _safe_source_url(value: HttpUrl) -> HttpUrl:
    parsed = urlsplit(str(value))
    # OAuth fragments and hash-router queries can carry credentials just like URL queries.
    parameters = (parsed.query, parsed.fragment, parsed.fragment.partition("?")[2])
    sensitive_parameter = any(
        name.casefold().replace("-", "").replace("_", "") in _SENSITIVE_URL_PARAMETERS
        for part in parameters for name, _ in parse_qsl(part.replace(";", "&"), keep_blank_values=True)
    )
    if parsed.username or parsed.password or sensitive_parameter:
        raise ValueError("인증정보가 포함되지 않은 공개 원문 URL을 사용하세요.")
    return value


class EvidenceInput(StrictModel):
    url: HttpUrl
    title: str = Field(min_length=1, max_length=300)
    excerpt: str = Field(default="", max_length=12000)

    _source_url = field_validator("url")(_safe_source_url)


class OpportunityInput(StrictModel):
    """User-provided source only; source identifiers and verification flags are server-owned."""

    kind: Literal["grant", "bounty", "coupon", "event", "saving"]
    title: str = Field(min_length=1, max_length=300)
    source_url: HttpUrl
    idempotency_key: str = Field(pattern=_KEY_PATTERN, min_length=8, max_length=100)
    summary: str = Field(default="", max_length=12000)
    currency: str = Field(default="KRW", pattern=r"^[A-Z]{3}$")
    reward_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    upfront_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    fee: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    human_minutes: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    estimated_execution_cost_krw: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    deadline: datetime | None = None
    evidence: list[EvidenceInput] = Field(default_factory=list, max_length=20)

    _source_url = field_validator("source_url")(_safe_source_url)

    @field_validator("deadline")
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("마감에는 시간대가 필요합니다.")
        return value


class AssessmentRequest(StrictModel):
    """Client-supplied judgments; confirmation is a declaration, not verified human review."""

    idempotency_key: str = Field(pattern=_KEY_PATTERN, min_length=8, max_length=100)
    evidence_index: int = Field(ge=0, le=19)
    source_quote: str = Field(min_length=3, max_length=6000)
    confirmed_against_source: Literal[True] = Field(
        description="클라이언트의 원문 대조 확인 진술입니다. 사람이 직접 확인했다는 독립 검증은 아닙니다.",
    )
    reward_amount: Decimal = Field(ge=0, max_digits=18, decimal_places=6)
    payout_probability: Decimal | None = Field(default=None, ge=0, le=1, max_digits=7, decimal_places=6)
    probability_reason: str = Field(default="", max_length=1000)
    upfront_cost: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    fee: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    human_minutes: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    estimated_execution_cost_krw: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=6)
    eligibility: Literal["unknown", "eligible", "ineligible"] = "unknown"
    eligibility_reason: str = Field(default="", max_length=1000)
    automation_permission: Literal["unknown", "allowed", "prohibited"] = "unknown"
    automation_reason: str = Field(default="", max_length=1000)


def _validated(request, schema):
    try:
        return schema.model_validate(request.model_dump(mode="json") if isinstance(request, schema) else request)
    except (ValidationError, ValueError, TypeError):
        raise ValueError("입력 형식이 올바르지 않습니다. 도구의 입력 스키마를 확인하세요.") from None


def _stated_amounts(text: str, currency: str) -> set[Decimal]:
    """Match explicit currency amounts, not unrelated counts, dates or identifiers."""
    prefixes, suffixes = {
        "KRW": (r"₩|KRW", r"원|KRW"),
        "USD": (r"US\$|\$|USD", r"USD|달러"),
        "EUR": (r"€|EUR", r"EUR|유로"),
        "JPY": (r"¥|JPY", r"JPY|엔"),
    }.get(currency, (re.escape(currency), re.escape(currency)))
    patterns = (
        rf"(?<![\d.,+\-천만억])({_NUMBER})\s*(천|만|억)?\s*(?:{suffixes})(?![A-Za-z0-9])",
        rf"(?<![A-Za-z0-9+\-])(?:{prefixes})\s*({_NUMBER})\s*(천|만|억)?(?![\d.,천만억])",
    )
    result = set()
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            before, after = text[:match.start()].rstrip(), text[match.end():].lstrip()
            if before.endswith(("-", "+")) or re.search(r"\d\s*[천만억]$", before):
                continue
            if re.match(r"(?:\d[\d,]*(?:\.\d+)?\s*[천만억]|thousand\b|million\b|billion\b)", after, re.IGNORECASE):
                continue
            result.add(Decimal(match[1].replace(",", "")) * _SCALE[match[2] or ""])
    return result


def _lookup(conn, opportunity_id: str) -> Opportunity:
    row = conn.execute("SELECT payload FROM objects WHERE kind='opportunity' AND id=?", (opportunity_id,)).fetchone()
    if row is None:
        raise ValueError("항목을 찾을 수 없습니다. 실제 기회 ID를 확인하세요.")
    return Opportunity.model_validate_json(row["payload"])


class IntakeService:
    def __init__(self, store: Store):
        self.store = store
        with store.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS intake_receipts (
                key_hash TEXT PRIMARY KEY, action TEXT NOT NULL,
                payload_hash TEXT NOT NULL, response TEXT NOT NULL)""")

    @staticmethod
    def _receipt(conn, action: str, key: str, payload: dict) -> tuple[dict | None, str, str]:
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        payload_hash = hashlib.sha256(_json(payload).encode()).hexdigest()
        row = conn.execute("SELECT * FROM intake_receipts WHERE key_hash=?", (key_hash,)).fetchone()
        if row is not None:
            if row["action"] != action or row["payload_hash"] != payload_hash:
                raise ValueError("같은 멱등 키로 서로 다른 입력을 저장할 수 없습니다.")
            return json.loads(row["response"]), key_hash, payload_hash
        return None, key_hash, payload_hash

    @staticmethod
    def _save_receipt(conn, action: str, key_hash: str, payload_hash: str, response: dict):
        conn.execute("INSERT INTO intake_receipts VALUES (?,?,?,?)", (key_hash, action, payload_hash, _json(response)))

    def add(self, request: OpportunityInput) -> dict:
        request = _validated(request, OpportunityInput)
        payload = request.model_dump(mode="json")
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            replay, key_hash, payload_hash = self._receipt(conn, "add", request.idempotency_key, payload)
            if replay is not None:
                return replay
            object_id = uuid4().hex
            values = request.model_dump(exclude={"idempotency_key", "evidence"})
            values["title"], values["summary"] = _safe_text(request.title), _safe_text(request.summary)
            evidence = [Evidence(url=e.url, title=_safe_text(e.title), excerpt=_safe_text(e.excerpt),
                                 source_kind="user_provided") for e in request.evidence]
            if not evidence and values["summary"]:
                evidence = [Evidence(url=request.source_url, title=values["title"], excerpt=values["summary"])]
            opportunity = Opportunity(
                **values, id=object_id, source="manual", source_id=object_id,
                reward_basis="user_reported" if request.reward_amount is not None else "unknown",
                evidence=evidence, metadata={"origin": "user_input", "financial_facts_verified_by_service": False},
            )
            result = opportunity.model_dump(mode="json")
            conn.execute("INSERT INTO source_index VALUES ('manual',?,?)", (object_id, object_id))
            conn.execute("INSERT INTO objects VALUES ('opportunity',?,?,?)", (object_id, _json(result), result["created_at"]))
            self._save_receipt(conn, "add", key_hash, payload_hash, result)
            return result

    def assess(self, opportunity_id: str, request: AssessmentRequest) -> dict:
        request = _validated(request, AssessmentRequest)
        payload = {"opportunity_id": opportunity_id, "request": request.model_dump(mode="json")}
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            replay, key_hash, payload_hash = self._receipt(conn, "assess", request.idempotency_key, payload)
            if replay is not None:
                return replay
            opportunity = _lookup(conn, opportunity_id)
            if request.evidence_index >= len(opportunity.evidence):
                raise ValueError("선택한 원문 증빙이 없습니다.")
            source = opportunity.evidence[request.evidence_index]
            if request.source_quote not in source.excerpt:
                raise ValueError("인용문은 저장된 원문에 그대로 존재해야 합니다.")
            if request.reward_amount not in _stated_amounts(request.source_quote, opportunity.currency):
                raise ValueError("입력한 금액과 통화 표기를 인용문에서 확인할 수 없습니다.")
            if request.payout_probability is not None and len(request.probability_reason.strip()) < 8:
                raise ValueError("지급 확률의 근거를 적으세요. 모르면 확률을 비워두세요.")
            if request.eligibility != "unknown" and not request.eligibility_reason:
                raise ValueError("자격 판단 근거가 필요합니다.")
            if request.automation_permission != "unknown" and not request.automation_reason:
                raise ValueError("자동화 허용·금지 판단 근거가 필요합니다.")
            excluded = {"idempotency_key", "evidence_index", "source_quote", "confirmed_against_source",
                        "probability_reason", "eligibility_reason", "automation_reason"}
            updates = request.model_dump(exclude=excluded)
            now = utcnow()
            assessment = {
                "provenance": "mcp_client_supplied", "user_confirmation": "client_declared",
                "human_confirmation_verified": False,
                "source_authenticity": "not_independently_verified",
                "quote": _safe_text(request.source_quote), "evidence_index": request.evidence_index,
                "probability_reason": _safe_text(request.probability_reason),
                "automation_reason": _safe_text(request.automation_reason), "assessed_at": now.isoformat(),
            }
            updates.update({
                "reward_basis": "source_stated", "updated_at": now,
                "eligibility_reasons": [_safe_text(request.eligibility_reason)] if request.eligibility_reason else [],
                "metadata": {**opportunity.metadata, "financial_facts_verified_by_service": False,
                             "client_assessment": assessment},
            })
            result = Opportunity.model_validate({**opportunity.model_dump(), **updates}).model_dump(mode="json")
            conn.execute("UPDATE objects SET payload=? WHERE kind='opportunity' AND id=?", (_json(result), opportunity_id))
            conn.execute("INSERT INTO objects VALUES ('assessment',?,?,?)", (
                uuid4().hex, _json({"opportunity_id": opportunity_id, "assessment": assessment}), now.isoformat(),
            ))
            self._save_receipt(conn, "assess", key_hash, payload_hash, result)
            return result

    def record_outcome(self, request: OutcomeRequest) -> dict:
        request = _validated(request, OutcomeRequest)
        if self.store.get("opportunity", request.opportunity_id) is None:
            raise ValueError("항목을 찾을 수 없습니다. 실제 기회 ID를 확인하세요.")
        sanitized = request.model_copy(update={"evidence_note": _safe_text(request.evidence_note)})
        return self.store.record_outcome(sanitized)

    def list_outcomes(self) -> list[dict]:
        return self.store.outcomes()

    @staticmethod
    def process_ocr(image_base64: str, language: str = "kor+eng") -> dict:
        if not isinstance(image_base64, str) or not image_base64 or len(image_base64) > _MAX_BASE64_LENGTH:
            raise ValueError("5 MiB 이하 PNG/JPEG 이미지의 base64 문자열이 필요합니다.")
        try:
            raw = base64.b64decode(image_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("올바른 base64 문자열이 아닙니다. URL·파일 경로·data URI는 받지 않습니다.") from None
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise ValueError("이미지는 비어 있지 않은 5 MiB 이하 PNG/JPEG이어야 합니다.")
        result = extract_redacted_text(raw, language).model_dump(mode="json")
        safe_text = _safe_text(result["text"])
        if safe_text != result["text"]:
            result["redactions"].append("additional_secret_or_url")
            result["text"] = safe_text
        return {**result, "raw_image_persisted": False, "external_model_called": False,
                "source_verification": "ocr_requires_original_comparison"}
