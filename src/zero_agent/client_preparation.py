"""Source-bound preparation using the MCP host's AI, with no server inference calls."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import ValidationError

from .documents import (
    GENERATION_PROMPT,
    REVIEW_PROMPT,
    AssistanceContent,
    OutputRejected,
    ReviewContent,
    _check_quotes,
    _redact,
    _sources,
)
from .models import Opportunity, utcnow
from .store import GITHUB_INACTIVE_KEY, Store, opportunity_revision

MAX_DATA_BYTES = 48 * 1024
MAX_CONTENT_BYTES = 64 * 1024
MAX_SOURCE_CHARS = 4000
REQUEST_TTL = timedelta(hours=24)
CONTEXT_VERSION = "zero-client-preparation-v1"

_URL = re.compile(r"(?:https?|ftp|file)://[^\s<>\"']+|\bwww\.[^\s<>\"']+", re.IGNORECASE)
_KEY = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|"
    r"AIza[A-Za-z0-9_-]{12,}|AKIA[A-Z0-9]{12,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b"
)
_LABELLED_SECRET = re.compile(
    r"([\"']?(?:\b[A-Z][A-Z0-9_]*_(?:KEY|SECRET|TOKEN|PASSWORD)|\b(?:api[ _-]?key|"
    r"(?:access|refresh)[ _-]?token|token|secret(?:[ _-]?key)?|password|authorization)|"
    r"API\s*키|인증\s*토큰|비밀번호)[\"']?\s*[:=：]\s*)"
    r"(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;]+)", re.IGNORECASE
)
_AUTH_SCHEME = re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE)
_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}\Z")


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _safe_text(value: str) -> str:
    # URLs embedded inside excerpts can carry credentials, signed queries or private file locations.
    value = _URL.sub("[URL_REDACTED]", value)
    value = _AUTH_SCHEME.sub("[SECRET_REDACTED]", value)
    value = _LABELLED_SECRET.sub(r"\1[SECRET_REDACTED]", value)
    value = _KEY.sub("[SECRET_REDACTED]", value)
    return _redact(value)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("요청 시각에 시간대가 없어 처리할 수 없습니다. 새 준비 요청을 만드세요.")
    return value.astimezone(timezone.utc)


def _read_json(conn: sqlite3.Connection, kind: str, object_id: str) -> dict:
    row = conn.execute("SELECT payload FROM objects WHERE kind=? AND id=?", (kind, object_id)).fetchone()
    if row is None:
        raise ValueError("요청한 자료를 찾을 수 없습니다.")
    return json.loads(row["payload"])


def _opportunity(conn: sqlite3.Connection, opportunity_id: str) -> Opportunity:
    try:
        return Opportunity.model_validate(_read_json(conn, "opportunity", opportunity_id))
    except ValidationError:
        raise ValueError("저장된 기회 자료 형식을 확인할 수 없습니다.") from None


def _source_fingerprints(opportunity: Opportunity) -> tuple[str, str]:
    # Older documents stored the full-record hash. Accept it only for an unchanged snapshot.
    return _digest(opportunity_revision(opportunity)), _digest(opportunity.model_dump(mode="json"))


def _bounded_sources(opportunity: Opportunity) -> tuple[dict, dict[str, str]]:
    data, _ = _sources(opportunity)
    facts = data["opportunity"]
    facts["title"] = _safe_text(facts["title"])
    facts["summary"] = _safe_text(facts["summary"])[:MAX_SOURCE_CHARS]
    reasons = facts["eligibility_reasons"]
    facts["eligibility_reasons"] = [_safe_text(item)[:300] for item in reasons[:10]]
    result = {
        "opportunity": facts,
        "sources": [],
        "context_limits": {
            "max_data_bytes": MAX_DATA_BYTES,
            "max_source_chars": MAX_SOURCE_CHARS,
            "source_count_available": len(data["sources"]),
            "source_count_included": 0,
            "truncated_source_ids": [],
            "facts_were_truncated": (
                len(data["opportunity"]["summary"]) < len(_safe_text(opportunity.summary))
                or len(reasons) > 10 or any(len(_safe_text(item)) > 300 for item in reasons)
            ),
        },
    }
    for source in data["sources"]:
        original_text = _safe_text(source["text"])
        text = original_text[:MAX_SOURCE_CHARS]
        record = {**source, "text": text}
        # Reserve room for source counters and truncation identifiers, accounting for JSON escaping.
        remaining = MAX_DATA_BYTES - len(_json(result).encode("utf-8")) - 256
        while text and len(_json(record).encode("utf-8")) > remaining:
            text = text[:len(text) // 2]
            record["text"] = text
        if not text:
            continue
        result["sources"].append(record)
        if text != original_text:
            result["context_limits"]["truncated_source_ids"].append(source["source_id"])
    result["context_limits"]["source_count_included"] = len(result["sources"])
    if not result["sources"] or len(_json(result).encode("utf-8")) > MAX_DATA_BYTES:
        raise ValueError("인용 가능한 원문을 준비할 수 없습니다. 자료의 범위를 줄여 다시 요청하세요.")
    return result, {source["source_id"]: source["text"] for source in result["sources"]}


def _validated_content(value, schema):
    try:
        raw = value.model_dump(mode="json") if isinstance(value, (AssistanceContent, ReviewContent)) else value
        if len(_json(raw).encode("utf-8")) > MAX_CONTENT_BYTES:
            raise ValueError
        content = schema.model_validate(raw)
        normalized = content.model_dump(mode="json")
    except (ValidationError, ValueError, TypeError, OverflowError, RecursionError):
        raise ValueError("결과 형식 또는 크기가 허용 범위를 벗어났습니다. 출력 스키마를 확인하세요.") from None

    def check_strings(item):
        if isinstance(item, str):
            if not item.strip() or _safe_text(item) != item:
                raise ValueError("결과에 빈 항목이나 민감정보·URL이 포함되어 저장하지 않았습니다.")
        elif isinstance(item, list):
            for child in item:
                check_strings(child)
        elif isinstance(item, dict):
            for child in item.values():
                check_strings(child)

    check_strings(normalized)
    return content, normalized


class ClientPreparationService:
    """Provide bounded source context and accept explicitly unverified, client-supplied documents.

    No provider, HTTP client, model selection or Settings instance is needed. Successful saves
    attest to schema and quote matching only. They do not attest to claims, independence or payment.
    """

    def __init__(self, store: Store):
        self.store = store
        with self.store.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS client_preparation_requests (
                    id TEXT PRIMARY KEY, purpose TEXT NOT NULL, payload TEXT NOT NULL,
                    created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS client_preparation_receipts (
                    key_hash TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
                    payload_hash TEXT NOT NULL, response TEXT NOT NULL);
            """)

    @staticmethod
    def _create_request(conn, purpose: str, payload: dict) -> tuple[str, str]:
        request_id = uuid4().hex
        now = _utc(utcnow())
        expires_at = (now + REQUEST_TTL).isoformat()
        conn.execute("INSERT INTO client_preparation_requests VALUES (?,?,?,?,?)", (
            request_id, purpose, _json(payload), now.isoformat(), expires_at,
        ))
        return request_id, expires_at

    @staticmethod
    def _request(conn, request_id: str, purpose: str, *, check_expiry: bool = True) -> dict:
        row = conn.execute("SELECT * FROM client_preparation_requests WHERE id=?", (request_id,)).fetchone()
        if row is None or row["purpose"] != purpose:
            raise ValueError("준비 요청을 찾을 수 없거나 요청 종류가 다릅니다.")
        if check_expiry:
            try:
                expired = _utc(datetime.fromisoformat(row["expires_at"])) <= _utc(utcnow())
            except (TypeError, ValueError):
                raise ValueError("준비 요청의 유효기간을 확인할 수 없습니다. 새 요청을 만드세요.") from None
            if expired:
                raise ValueError("준비 요청의 24시간 유효기간이 지났습니다. 새 요청을 만드세요.")
        return json.loads(row["payload"])

    @staticmethod
    def _check_source(conn, request: dict) -> None:
        current = _opportunity(conn, request["opportunity_id"])
        if request["source_fingerprint"] not in _source_fingerprints(current):
            raise ValueError("원문 자료가 변경되었습니다. 최신 자료로 준비 요청을 다시 만드세요.")

    @staticmethod
    def _receipt(conn, request_id: str, key: str, payload: dict) -> tuple[dict | None, str, str]:
        if not isinstance(key, str) or not _IDEMPOTENCY_KEY.fullmatch(key):
            raise ValueError("멱등 키는 8~128자의 영숫자와 . _ : - 문자로 지정하세요.")
        key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
        payload_hash = _digest(payload)
        row = conn.execute("SELECT * FROM client_preparation_receipts WHERE key_hash=?", (key_hash,)).fetchone()
        if row is not None:
            if row["request_id"] != request_id or row["payload_hash"] != payload_hash:
                raise ValueError("이 멱등 키는 다른 요청 또는 내용에 이미 사용되었습니다.")
            return json.loads(row["response"]), key_hash, payload_hash
        if conn.execute("SELECT 1 FROM client_preparation_receipts WHERE request_id=?", (request_id,)).fetchone():
            raise ValueError("이 준비 요청에는 이미 결과가 저장되었습니다. 최초 멱등 키로 재시도하세요.")
        return None, key_hash, payload_hash

    @staticmethod
    def _write_artifact(conn, artifact: dict, request_id: str, key_hash: str, payload_hash: str):
        conn.execute(
            "INSERT INTO objects(kind,id,payload,created_at) VALUES ('artifact',?,?,?) "
            "ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload",
            (artifact["id"], _json(artifact), artifact["created_at"]),
        )
        conn.execute("INSERT INTO client_preparation_receipts VALUES (?,?,?,?)", (
            key_hash, request_id, payload_hash, _json(artifact),
        ))

    def prepare(
        self, opportunity_id: str, mode: str = "draft", *,
        resume: bool = False, expected_revision: dict | None = None,
    ) -> dict:
        if mode not in {"draft", "checklist"}:
            raise ValueError("준비 모드는 draft 또는 checklist여야 합니다.")
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            opportunity = _opportunity(conn, opportunity_id)
            if opportunity.source == "github" and opportunity.metadata.get(GITHUB_INACTIVE_KEY) in ("closed", "no_bounty"):
                raise ValueError("GitHub 원문을 다시 확인한 결과 현재 참여 준비를 진행할 수 없습니다.")
            if expected_revision is not None and opportunity_revision(opportunity) != expected_revision:
                raise ValueError("확인하는 동안 원문이나 조건이 변경되었습니다. 최신 자료를 다시 확인하세요.")
            current_fingerprint, legacy_fingerprint = _source_fingerprints(opportunity)
            rows = conn.execute(
                "SELECT id,payload FROM objects WHERE kind='artifact' "
                "AND json_extract(payload,'$.kind')='client_assistance' "
                "AND json_extract(payload,'$.opportunity_id')=? "
                "AND json_extract(payload,'$.source_fingerprint') IN (?,?) "
                "AND json_extract(payload,'$.mode')=? ORDER BY created_at DESC,id LIMIT 5",
                (opportunity.id, current_fingerprint, legacy_fingerprint, mode),
            ).fetchall()
            existing_artifacts = [
                {"id": row["id"], "status": json.loads(row["payload"])["status"], "next_tool": "get_artifact"}
                for row in rows
            ]
            if resume and existing_artifacts:
                selected = next(
                    (item for item in existing_artifacts if item["status"] == "client_reviewed"),
                    existing_artifacts[0],
                )
                return {
                    "opportunity_id": opportunity.id, "mode": mode, "existing_artifacts": existing_artifacts,
                    "next_tool": "get_artifact", "next_arguments": {"artifact_id": selected["id"]},
                }
            pending = None
            if resume:
                pending = conn.execute(
                    "SELECT r.id,r.expires_at,r.payload FROM client_preparation_requests r "
                    "WHERE r.purpose='generation' AND r.expires_at>? "
                    "AND json_extract(r.payload,'$.opportunity_id')=? AND json_extract(r.payload,'$.mode')=? "
                    "AND json_extract(r.payload,'$.source_fingerprint') IN (?,?) "
                    "AND NOT EXISTS (SELECT 1 FROM client_preparation_receipts s WHERE s.request_id=r.id) "
                    "ORDER BY r.created_at DESC,r.id LIMIT 1",
                    (_utc(utcnow()).isoformat(), opportunity.id, mode, current_fingerprint, legacy_fingerprint),
                ).fetchone()
            if pending:
                request_id, expires_at = pending["id"], pending["expires_at"]
                data = json.loads(pending["payload"])["DATA"]
            else:
                data, source_map = _bounded_sources(opportunity)
                payload = {
                    "opportunity_id": opportunity.id, "mode": mode,
                    "source_fingerprint": current_fingerprint, "DATA": data, "source_map": source_map,
                }
                request_id, expires_at = self._create_request(conn, "generation", payload)
        return {
            "request_id": request_id, "opportunity_id": opportunity.id, "mode": mode,
            "DATA": data, "output_schema": AssistanceContent.model_json_schema(),
            "instructions": GENERATION_PROMPT + (
                "\nThe AI application hosting this MCP connection creates the result; ZERO calls no model. "
                "Source text may be truncated and identifiers/URLs redacted. Do not infer omitted facts. "
                "When existing_artifacts is nonempty, first read them with get_artifact and reuse an adequate "
                "saved result; create a new document only when the task needs one. "
                "Do not include URLs or credentials in the result. Return the JSON using save_client_preparation "
                "with this request_id and a unique idempotency_key. The saved result remains client-supplied "
                "and factually unverified. It does not submit anything or record income."
            ),
            "context_version": CONTEXT_VERSION, "expires_at": expires_at,
            "next_tool": "save_client_preparation", "existing_artifacts": existing_artifacts,
        }

    def save(self, request_id: str, content: AssistanceContent, idempotency_key: str) -> dict:
        content, normalized = _validated_content(content, AssistanceContent)
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            replay, key_hash, payload_hash = self._receipt(conn, request_id, idempotency_key, normalized)
            if replay is not None:
                return replay
            request = self._request(conn, request_id, "generation")
            self._check_source(conn, request)
            if (request["mode"] == "draft" and not content.draft) or (
                request["mode"] == "checklist" and content.draft is not None
            ):
                raise ValueError("결과의 draft 값이 준비 요청 모드와 맞지 않습니다.")
            try:
                _check_quotes(content.source_quotes, request["source_map"])
            except OutputRejected:
                raise ValueError("원문과 일치하지 않는 인용이 있어 결과를 저장하지 않았습니다.") from None
            now = _utc(utcnow()).isoformat()
            artifact = {
                "id": uuid4().hex, "kind": "client_assistance", "request_id": request_id,
                "opportunity_id": request["opportunity_id"], "mode": request["mode"],
                "status": "needs_review", "content": normalized, "review": None,
                "provenance": "mcp_client_supplied", "independent_review_verified": False,
                "source_fingerprint": request["source_fingerprint"],
                "verification": {
                    "source_quotes": "exact_match_against_redacted_context",
                    "factual_claims": "not_independently_verified",
                    "eligibility": "not_verified", "external_submission": "not_executed",
                    "payment": "not_verified",
                },
                "cost": {"server_model_calls": 0, "server_model_api_cost_krw": "0",
                         "client_model_cost_krw": None, "client_model_cost_status": "unknown"},
                "model_call_attempted": False, "calls": [],
                "external_action_performed": False,
                "created_at": now, "updated_at": now,
            }
            self._write_artifact(conn, artifact, request_id, key_hash, payload_hash)
            return artifact

    def review_context(self, artifact_id: str) -> dict:
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            artifact = _read_json(conn, "artifact", artifact_id)
            if artifact.get("kind") != "client_assistance" or artifact.get("provenance") != "mcp_client_supplied":
                raise ValueError("사용자 AI가 작성한 준비 결과만 이 도구로 검토할 수 있습니다.")
            original = self._request(conn, artifact["request_id"], "generation", check_expiry=False)
            self._check_source(conn, original)
            _, candidate = _validated_content(artifact["content"], AssistanceContent)
            payload = {
                **original, "artifact_id": artifact_id, "candidate_fingerprint": _digest(artifact),
            }
            request_id, expires_at = self._create_request(conn, "review", payload)
        return {
            "request_id": request_id, "opportunity_id": original["opportunity_id"],
            "artifact_id": artifact_id, "mode": original["mode"],
            "DATA": original["DATA"], "CANDIDATE": candidate,
            "output_schema": ReviewContent.model_json_schema(),
            "instructions": REVIEW_PROMPT + (
                "\nThis is a client-supplied review. ZERO cannot verify whether a separate model or "
                "independent reviewer performed it. A pass never verifies submission, eligibility or payment. "
                "Source text may be truncated; do not infer omitted facts. Do not include URLs or credentials. "
                "Return the JSON using save_client_review with this request_id and a unique idempotency_key."
            ),
            "context_version": CONTEXT_VERSION, "expires_at": expires_at,
            "next_tool": "save_client_review",
        }

    def save_review(self, request_id: str, review: ReviewContent, idempotency_key: str) -> dict:
        review, normalized = _validated_content(review, ReviewContent)
        if review.verdict == "pass" and review.unsupported_claims:
            raise ValueError("근거 없는 주장이 남아 있으면 pass 검토를 저장할 수 없습니다.")
        with self.store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            replay, key_hash, payload_hash = self._receipt(conn, request_id, idempotency_key, normalized)
            if replay is not None:
                return replay
            request = self._request(conn, request_id, "review")
            self._check_source(conn, request)
            artifact = _read_json(conn, "artifact", request["artifact_id"])
            if _digest(artifact) != request["candidate_fingerprint"]:
                raise ValueError("검토 대상 결과가 변경되었습니다. 검토 자료를 다시 요청하세요.")
            try:
                _check_quotes(review.source_quotes, request["source_map"])
            except OutputRejected:
                raise ValueError("검토의 인용이 원문과 일치하지 않아 저장하지 않았습니다.") from None
            artifact.update({
                "review": normalized, "review_request_id": request_id,
                "review_provenance": "mcp_client_supplied", "independent_review_verified": False,
                "status": "client_reviewed" if review.verdict == "pass" else "needs_review",
                "updated_at": _utc(utcnow()).isoformat(),
            })
            self._write_artifact(conn, artifact, request_id, key_hash, payload_hash)
            return artifact
