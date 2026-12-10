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

from .connectors.github import github_issue_source_id
from .models import Opportunity, OutcomeRequest, RunResult, utcnow

# The ledger's current-day contract is KST (UTC+09:00). Do not depend on an
# operating-system IANA database, which is absent in a default Windows install.
KST = timezone(timedelta(hours=9), name="KST")
_DISCOVERY_SOURCES = {"github", "gov24"}
GITHUB_INACTIVE_KEY = "github_issue_unavailable"
_GITHUB_REVISION_KEY = "github_issue_last_inactive_at"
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
    metadata.pop(GITHUB_INACTIVE_KEY, None)
    metadata.pop(_GITHUB_REVISION_KEY, None)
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


def _apply_github_observation(opportunity: Opportunity, observation: dict) -> Opportunity:
    metadata = dict(opportunity.metadata)
    if observation["status"] == "open":
        metadata.pop(GITHUB_INACTIVE_KEY, None)
    else:
        metadata[GITHUB_INACTIVE_KEY] = observation["status"]
    if observation["last_inactive_at"] is not None:
        metadata[_GITHUB_REVISION_KEY] = observation["last_inactive_at"]
    return opportunity.model_copy(update={"metadata": metadata})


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
            observation = self._github_observation(conn, opportunity.source_id) if opportunity.source == "github" else None
            return self._upsert_opportunity(conn, opportunity, observation)

    @staticmethod
    def _github_observation(conn, source_id: str) -> dict | None:
        row = conn.execute(
            "SELECT payload FROM objects WHERE kind='github_issue_observation' AND id=?", (source_id,),
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    @staticmethod
    def _opportunity_row(conn, source: str, source_id: str):
        return conn.execute(
            "SELECT source_index.object_id, objects.payload FROM source_index "
            "LEFT JOIN objects ON kind='opportunity' AND id=source_index.object_id WHERE source=? AND source_id=?",
            (source, source_id),
        ).fetchone()

    def github_issue_history(self, source_id: str) -> dict | None:
        """Read earlier observations and one artifact reference without refreshing the source."""
        source_url = f"https://github.com/{source_id}"
        if github_issue_source_id(source_url) != source_id:
            return None
        with self.connect() as conn:
            conn.execute("BEGIN")
            observation = self._github_observation(conn, source_id)
            row = self._opportunity_row(conn, "github", source_id)
            try:
                candidate = Opportunity.model_validate_json(row["payload"]) if row and row["payload"] else None
            except ValidationError:
                candidate = None
            if observation is None and candidate is None:
                return None
            evidence = None
            artifact = None
            if candidate:
                evidence = next((
                    item for item in candidate.evidence
                    if item.source_kind == "public_api" and github_issue_source_id(str(item.url)) == source_id
                ), None)
                artifact = conn.execute(
                    "SELECT id, json_extract(payload,'$.kind') AS kind, "
                    "json_extract(payload,'$.status') AS status, json_extract(payload,'$.created_at') AS created_at "
                    "FROM objects WHERE kind='artifact' AND json_extract(payload,'$.opportunity_id')=? "
                    "ORDER BY CASE WHEN json_extract(payload,'$.kind')='client_assistance' THEN 0 ELSE 1 END, "
                    "created_at DESC, id LIMIT 1",
                    (candidate.id,),
                ).fetchone()
            return {
                "opportunity_id": candidate.id if candidate else None,
                "title": candidate.title if candidate else None,
                "source_url": source_url,
                "source_checked_at": evidence.retrieved_at.isoformat() if evidence else None,
                "last_exact_observation": {
                    "status": observation["status"], "requested_at": observation["requested_at"],
                } if observation else None,
                "artifact": dict(artifact) if artifact else None,
            }

    def _upsert_opportunity(self, conn, opportunity: Opportunity, observation: dict | None) -> Opportunity:
        existing = self._opportunity_row(conn, opportunity.source, opportunity.source_id)
        if existing:
            opportunity = opportunity.model_copy(update={"id": existing["object_id"]})
            if opportunity.source in _DISCOVERY_SOURCES and existing["payload"] is not None:
                try:
                    previous = Opportunity.model_validate_json(existing["payload"])
                except ValidationError:
                    previous = None
                if previous is not None:
                    if observation and observation["status"] != "open":
                        return previous
                    opportunity = _preserve_assessment(previous, opportunity)
        if observation:
            opportunity = _apply_github_observation(opportunity, observation)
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

    def record_github_issue(
        self, source_id: str, status: str, requested_at: datetime, opportunity: Opportunity | None,
    ) -> Opportunity | None:
        """Apply exact public reads in request order; return the current active candidate only."""
        if status not in {"open", "closed", "no_bounty"} or requested_at.utcoffset() is None:
            raise ValueError("invalid GitHub issue observation")
        if status == "open" and (opportunity is None or opportunity.source != "github"
                                 or opportunity.source_id != source_id):
            raise ValueError("the GitHub candidate does not match its observation")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = self._github_observation(conn, source_id)
            if previous and datetime.fromisoformat(previous["requested_at"]) >= requested_at:
                row = self._opportunity_row(conn, "github", source_id)
                if previous["status"] == "open" and row is not None and row["payload"] is not None:
                    return Opportunity.model_validate_json(row["payload"])
                return None
            last_inactive_at = previous["last_inactive_at"] if previous else None
            if status != "open" and (previous is None or previous["status"] == "open"):
                last_inactive_at = requested_at.isoformat()
            observation = {"status": status, "requested_at": requested_at.isoformat(), "last_inactive_at": last_inactive_at}
            conn.execute(
                "INSERT INTO objects VALUES ('github_issue_observation',?,?,?) "
                "ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload",
                (source_id, json.dumps(observation), requested_at.isoformat()),
            )
            if status == "open" and opportunity is not None:
                return self._upsert_opportunity(conn, opportunity, observation)
            row = self._opportunity_row(conn, "github", source_id)
            if row is not None and row["payload"] is not None:
                blocked = _apply_github_observation(Opportunity.model_validate_json(row["payload"]), observation)
                conn.execute(
                    "UPDATE objects SET payload=? WHERE kind='opportunity' AND id=?",
                    (blocked.model_dump_json(), blocked.id),
                )
            return None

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
