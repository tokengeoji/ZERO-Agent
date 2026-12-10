"""Local SQLite state; Decimal is persisted as text, never SQL floating point."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from .models import Opportunity, OutcomeRequest, RunResult, utcnow

# The ledger's current-day contract is KST (UTC+09:00). Do not depend on an
# operating-system IANA database, which is absent in a default Windows install.
KST = timezone(timedelta(hours=9), name="KST")
_DISCOVERY_SOURCES = {"github", "gov24"}
_ASSESSMENT_FIELDS = (
    "reward_amount", "reward_basis", "payout_probability", "upfront_cost", "fee",
    "human_minutes", "estimated_execution_cost_krw", "eligibility", "eligibility_reasons",
    "automation_permission",
)


def opportunity_revision(opportunity: Opportunity) -> dict:
    """Facts and provenance with only local retrieval observations removed."""
    snapshot = opportunity.model_dump(mode="json", exclude={"created_at", "updated_at"})
    for evidence in snapshot["evidence"]:
        del evidence["retrieved_at"]
    metadata = snapshot["metadata"]
    if opportunity.source in _DISCOVERY_SOURCES:
        metadata.pop("source_page", None)
        metadata.pop("source_page_size", None)
    if opportunity.source == "github" and opportunity.evidence and all(
        item.source_kind == "public_api" and item.content_hash for item in opportunity.evidence
    ):
        # Search and direct issue reads can describe the same hashed public source.
        for field in ("source_endpoint", "discovery_scope", "source_modified_at"):
            metadata.pop(field, None)
    return snapshot


def _preserve_assessment(previous: Opportunity, incoming: Opportunity) -> Opportunity:
    if "client_assessment" not in previous.metadata or "client_assessment" in incoming.metadata:
        return incoming
    source_before_assessment = opportunity_revision(previous)
    metadata = source_before_assessment["metadata"]
    metadata.pop("client_assessment")
    metadata.pop("financial_facts_verified_by_service", None)
    # These connector records begin with the model defaults for client-assessed terms.
    for field in _ASSESSMENT_FIELDS:
        source_before_assessment[field] = Opportunity.model_fields[field].get_default(call_default_factory=True)
    if source_before_assessment != opportunity_revision(incoming):
        return incoming
    return incoming.model_copy(update={
        **{field: getattr(previous, field) for field in _ASSESSMENT_FIELDS},
        "metadata": {
            **incoming.metadata,
            "client_assessment": previous.metadata["client_assessment"],
            "financial_facts_verified_by_service": False,
        },
    })


class BudgetExceeded(ValueError):
    pass


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS objects (
                    kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
                    created_at TEXT NOT NULL, PRIMARY KEY(kind, id));
                CREATE TABLE IF NOT EXISTS source_index (
                    source TEXT NOT NULL, source_id TEXT NOT NULL, object_id TEXT NOT NULL,
                    PRIMARY KEY(source, source_id));
                CREATE TABLE IF NOT EXISTS costs (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL, model TEXT NOT NULL,
                    day_kst TEXT NOT NULL, status TEXT NOT NULL, reserved_krw TEXT NOT NULL,
                    cost_krw TEXT, input_tokens INTEGER, output_tokens INTEGER,
                    created_at TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY, payload TEXT NOT NULL, expires_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS outcomes (
                    id TEXT PRIMARY KEY, opportunity_id TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def put(self, kind: str, object_id: str, payload: dict) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO objects VALUES (?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload",
                (kind, object_id, json.dumps(payload, ensure_ascii=False), utcnow().isoformat()),
            )

    def get(self, kind: str, object_id: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("SELECT payload FROM objects WHERE kind=? AND id=?", (kind, object_id)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, kind: str, limit: int = 500) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM objects WHERE kind=? ORDER BY created_at DESC,id LIMIT ?", (kind, limit)
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def upsert_opportunity(self, opportunity: Opportunity) -> Opportunity:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT source_index.object_id, objects.payload FROM source_index "
                "LEFT JOIN objects ON kind='opportunity' AND id=source_index.object_id "
                "WHERE source=? AND source_id=?",
                (opportunity.source, opportunity.source_id),
            ).fetchone()
            if existing:
                opportunity = opportunity.model_copy(update={"id": existing["object_id"]})
                if opportunity.source in _DISCOVERY_SOURCES and existing["payload"] is not None:
                    try:
                        previous = Opportunity.model_validate_json(existing["payload"])
                    except ValidationError:
                        previous = None
                    if previous is not None:
                        opportunity = _preserve_assessment(previous, opportunity)
            conn.execute(
                "INSERT OR REPLACE INTO source_index VALUES (?,?,?)",
                (opportunity.source, opportunity.source_id, opportunity.id),
            )
            conn.execute(
                "INSERT INTO objects VALUES ('opportunity',?,?,?) "
                "ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload",
                (opportunity.id, opportunity.model_dump_json(), utcnow().isoformat()),
            )
        return opportunity

    def opportunities(self) -> list[Opportunity]:
        return [Opportunity.model_validate(value) for value in self.list("opportunity")]

    def save_run(self, result: RunResult) -> None:
        self.put("run", result.id, result.model_dump(mode="json"))

    def cache_get(self, key: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM cache WHERE key=?", (key,)).fetchone()
            if row and datetime.fromisoformat(row["expires_at"]) > utcnow():
                return json.loads(row["payload"])
        return None

    def cache_put(self, key: str, payload: dict, ttl: int) -> None:
        if ttl <= 0:
            return
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (
                key, json.dumps(payload, ensure_ascii=False), (utcnow() + timedelta(seconds=ttl)).isoformat()
            ))

    @staticmethod
    def _cost_sum(rows) -> Decimal:
        return sum((Decimal(row["cost_krw"] if row["cost_krw"] is not None else row["reserved_krw"])
                    for row in rows), Decimal("0"))

    def reserve(self, run_id: str, model: str, amount: Decimal, daily_limit: Decimal, run_limit: Decimal,
                daily_request_limit: int | None = None, per_minute_request_limit: int | None = None) -> str:
        if not amount.is_finite() or amount < 0:
            raise ValueError("Reservation must be finite and non-negative")
        for limit in (daily_request_limit, per_minute_request_limit):
            if limit is not None and (type(limit) is not int or limit < 1):
                raise ValueError("Request limits must be positive integers")
        cost_id = uuid4().hex
        now = utcnow()
        day = now.astimezone(KST).date().isoformat()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            daily_rows = conn.execute("SELECT * FROM costs WHERE day_kst=?", (day,)).fetchall()
            run_rows = conn.execute("SELECT * FROM costs WHERE run_id=?", (run_id,)).fetchall()
            if self._cost_sum(daily_rows) + amount > daily_limit:
                raise BudgetExceeded("일일 AI 예산을 초과하므로 호출하지 않았습니다.")
            if self._cost_sum(run_rows) + amount > run_limit:
                raise BudgetExceeded("이번 작업의 AI 예산을 초과하므로 호출하지 않았습니다.")
            # Attempts (including failed/unknown requests) consume free-provider quotas.
            # Provider free daily quotas reset in UTC; monetary budgets retain KST.
            if daily_request_limit is not None:
                utc_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
                count = conn.execute("SELECT COUNT(*) FROM costs WHERE created_at>=?", (utc_start,)).fetchone()[0]
                if count >= daily_request_limit:
                    raise BudgetExceeded("무료 모델의 앱 일일 호출 한도에 도달했습니다. 다음 UTC 날짜에 다시 시도하세요.")
            if per_minute_request_limit is not None:
                recent = (now - timedelta(seconds=60)).isoformat()
                count = conn.execute("SELECT COUNT(*) FROM costs WHERE created_at>?", (recent,)).fetchone()[0]
                if count >= per_minute_request_limit:
                    raise BudgetExceeded("무료 모델의 앱 분당 호출 한도에 도달했습니다. 잠시 후 다시 시도하세요.")
            conn.execute("INSERT INTO costs VALUES (?,?,?,?,?,?,NULL,NULL,NULL,?,'')", (
                cost_id, run_id, model, day, "reserved", str(amount), now.isoformat()
            ))
        return cost_id

    def settle(self, cost_id: str, amount: Decimal | None, input_tokens: int | None, output_tokens: int | None,
               note: str = "") -> None:
        if amount is not None and (not amount.is_finite() or amount < 0):
            raise ValueError("Cost must be finite and non-negative")
        with self.connect() as conn:
            conn.execute("UPDATE costs SET status=?,cost_krw=?,input_tokens=?,output_tokens=?,note=? WHERE id=?", (
                "measured" if amount is not None else "unknown", str(amount) if amount is not None else None,
                input_tokens, output_tokens, note, cost_id,
            ))

    def has_model_attempt(self, run_id: str) -> bool:
        """A reservation is the conservative boundary before an inference request is sent."""
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM costs WHERE run_id=? LIMIT 1", (run_id,)).fetchone() is not None

    def cost_summary(self) -> dict:
        day = utcnow().astimezone(KST).date().isoformat()
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM costs ORDER BY created_at DESC").fetchall()
        measured = [row for row in rows if row["cost_krw"] is not None]
        unresolved = [row for row in rows if row["cost_krw"] is None]
        return {
            "measured_cost_krw": str(self._cost_sum(measured)),
            "unresolved_reservations_krw": str(self._cost_sum(unresolved)),
            "daily_committed_krw": str(self._cost_sum([row for row in rows if row["day_kst"] == day])),
            "call_count": len(rows), "unknown_cost_calls": len(unresolved),
            "cost_basis": "provider-reported cost or usage × verified/configured rates; not an invoice",
            "recent_calls": [dict(row) for row in rows[:50]],
            "provider_reported_costs": self.list("llm_provider_cost", 50),
            "free_cost_guards": self.list("llm_free_cost_guard", 10),
        }

    def record_outcome(self, request: OutcomeRequest) -> dict:
        payload = request.model_dump(mode="json")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT payload FROM outcomes WHERE idempotency_key=?",
                               (request.idempotency_key,)).fetchone()
            if row:
                old = json.loads(row[0])
                if old["request"] != payload:
                    raise ValueError("같은 멱등 키로 서로 다른 수령 기록을 저장할 수 없습니다.")
                return old
            if conn.execute("SELECT 1 FROM outcomes WHERE opportunity_id=?", (request.opportunity_id,)).fetchone():
                raise ValueError("이 항목의 성과는 이미 기록되었습니다. 중복 합산을 차단했습니다.")
            result = {"id": uuid4().hex, "request": payload, "verification": "user_reported",
                      "recorded_at": utcnow().isoformat()}
            conn.execute("INSERT INTO outcomes VALUES (?,?,?,?)", (
                result["id"], request.opportunity_id, request.idempotency_key, json.dumps(result, ensure_ascii=False)
            ))
        return result

    def outcomes(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("SELECT payload FROM outcomes ORDER BY rowid DESC").fetchall()
        return [json.loads(row[0]) for row in rows]
