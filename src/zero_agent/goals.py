"""Durable execution of the supported preparation workflow, with actual receipts.

Goal titles are labels for this workflow, not arbitrary tool-execution prompts.
External submissions and payments are deliberately outside its implemented scope.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from pydantic import Field

from .actions import checklist, deadline_calendar
from .config import Settings
from .connectors.github import GithubBountyConnector
from .connectors.gov24 import Gov24Connector
from .engine import Planner
from .llm import LlmService
from .models import Opportunity, RunRequest, StrictModel, utcnow
from .store import Store

LEASE_SECONDS = 600


class GoalRequest(StrictModel):
    title: str = Field(default="오늘 가능한 무자본 경제활동 준비", min_length=1, max_length=200)
    intent: Literal["income_preparation"] = "income_preparation"
    keyword: str = Field(default="", max_length=100)
    max_items: int = Field(default=3, ge=1, le=5)
    include_llm: bool = True
    include_gov24: bool = True
    assist_mode: Literal["checklist", "draft"] = "draft"
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=8, max_length=100)


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _step(step_id: str, title: str, *, optional: bool = False, retry_safe: bool = True) -> dict:
    return {"id": step_id, "title": title, "status": "queued", "optional": optional,
            "retry_safe": retry_safe, "attempts": 0, "message": "", "receipt": None,
            "started_at": None, "finished_at": None}


class GoalService:
    """One local-user queue. Safe steps resume; uncertain LLM attempts do not."""

    def __init__(self, settings: Settings, store: Store, *, setup=None,
                 github=None, gov24=None, llm=None):
        self.settings, self.store = settings, store
        if setup is None:
            from .setup import SetupManager
            setup = SetupManager(settings, store)
        self.setup = setup
        self.github, self.gov24, self.llm = github, gov24, llm
        with self.store.connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS goal_executions (
                    id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
                    request_json TEXT NOT NULL, payload TEXT NOT NULL,
                    lease_token TEXT, lease_until TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)
            """)

    def get(self, goal_id: str) -> dict | None:
        with self.store.connect() as connection:
            row = connection.execute("SELECT payload FROM goal_executions WHERE id=?", (goal_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, limit: int = 50) -> list[dict]:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM goal_executions ORDER BY created_at DESC,id LIMIT ?", (min(max(limit, 1), 100),)
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def _create(self, request: GoalRequest) -> tuple[dict, bool]:
        request_json = _json(request.model_dump(mode="json"))
        now = utcnow().isoformat()
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT request_json,payload FROM goal_executions WHERE idempotency_key=?",
                (request.idempotency_key,),
            ).fetchone()
            if previous:
                if previous["request_json"] != request_json:
                    raise ValueError("같은 실행 키로 다른 목표를 만들 수 없습니다.")
                return json.loads(previous["payload"]), False
            goal = {
                "id": uuid4().hex, "request": request.model_dump(mode="json"), "status": "queued",
                "created_at": now, "updated_at": now, "scope": "income_preparation",
                "steps": [
                    _step("setup", "무료 모델과 실행 환경 준비", optional=not request.include_llm),
                    _step("discover_github", "공개 GitHub 과업 탐색"),
                    _step("discover_gov24", "정부24 혜택 탐색", optional=True),
                    _step("plan", "공통 근거·자본·시간 조건 평가"),
                ],
                "opportunity_ids": [], "discovered_ids": [], "selected_ids": [],
                "artifacts": [], "plan_id": None, "next_action": None,
                "summary": {"prepared_opportunities": 0, "artifact_count": 0, "discovered_count": 0,
                            "submitted_count": 0, "realized_income_krw": None},
                "external_action_performed": False,
            }
            connection.execute("INSERT INTO goal_executions VALUES (?,?,?,?,NULL,NULL,?,?)", (
                goal["id"], request.idempotency_key, request_json, _json(goal), now, now,
            ))
        return goal, True

    def _claim(self, goal_id: str) -> tuple[dict, str | None]:
        now = utcnow()
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM goal_executions WHERE id=?", (goal_id,)).fetchone()
            if row is None:
                raise KeyError("목표 실행 기록을 찾을 수 없습니다.")
            goal = json.loads(row["payload"])
            if goal["status"] == "completed":
                return goal, None
            if row["lease_token"] and row["lease_until"] and datetime.fromisoformat(row["lease_until"]) > now:
                return goal, None
            token = uuid4().hex
            goal["status"] = "running"
            goal["updated_at"] = now.isoformat()
            connection.execute(
                "UPDATE goal_executions SET lease_token=?,lease_until=?,payload=?,updated_at=? WHERE id=?",
                (token, (now + timedelta(seconds=LEASE_SECONDS)).isoformat(), _json(goal), now.isoformat(), goal_id),
            )
        return goal, token

    def _checkpoint(self, goal: dict, token: str) -> None:
        now = utcnow()
        goal["updated_at"] = now.isoformat()
        with self.store.connect() as connection:
            changed = connection.execute(
                "UPDATE goal_executions SET payload=?,updated_at=?,lease_until=? WHERE id=? AND lease_token=?",
                (_json(goal), now.isoformat(), (now + timedelta(seconds=LEASE_SECONDS)).isoformat(), goal["id"], token),
            ).rowcount
            if changed != 1:
                raise RuntimeError("목표 실행 권한이 다른 실행으로 이동했습니다.")

    def _release(self, goal_id: str, token: str) -> None:
        with self.store.connect() as connection:
            connection.execute(
                "UPDATE goal_executions SET lease_token=NULL,lease_until=NULL WHERE id=? AND lease_token=?",
                (goal_id, token),
            )

    @staticmethod
    def _find_step(goal: dict, step_id: str) -> dict:
        return next(step for step in goal["steps"] if step["id"] == step_id)

    def _start(self, goal: dict, step: dict, token: str) -> bool:
        if step["status"] != "queued":
            return False
        step.update(status="running", attempts=step["attempts"] + 1, started_at=utcnow().isoformat(),
                    finished_at=None, message="실행 중입니다.")
        self._checkpoint(goal, token)
        return True

    def _finish(self, goal: dict, step: dict, token: str, status: str, message: str, receipt=None) -> None:
        step.update(status=status, message=message, receipt=receipt, finished_at=utcnow().isoformat())
        self._checkpoint(goal, token)

    async def run(self, request: GoalRequest) -> dict:
        goal, created = self._create(request)
        # Re-sending a POST with the same key returns the existing execution.
        if not created:
            return goal
        return await self._execute(goal["id"], resume=False)

    async def resume(self, goal_id: str) -> dict:
        return await self._execute(goal_id, resume=True)

    def _reset_pending(self, goal: dict) -> None:
        for step in goal["steps"]:
            if step["status"] in {"failed", "waiting_user", "running"}:
                if step["retry_safe"]:
                    step["status"] = "queued"
                elif step["status"] == "running":
                    step.update(status="waiting_user", message="이전 모델 호출의 완료 여부를 확인할 수 없습니다. 중복 호출하지 않았습니다.",
                                receipt={"reason": "interrupted_model_call", "automatic_retry": False})

    async def _execute(self, goal_id: str, *, resume: bool) -> dict:
        goal, token = self._claim(goal_id)
        if token is None:
            return goal
        request = GoalRequest.model_validate(goal["request"])
        try:
            if resume:
                self._reset_pending(goal)
            await self._setup(goal, token, request)
            await self._discover(goal, token, request, "github")
            await self._discover(goal, token, request, "gov24")
            self._plan(goal, token, request)
            await self._prepare(goal, token, request)
            self._summarize(goal, request)
            self._checkpoint(goal, token)
        except Exception:
            # Internal/provider exception text can contain keys or request bodies.
            goal["status"] = "failed"
            goal["next_action"] = {"id": "resume_goal", "label": "저장된 단계부터 다시 진행", "goal_id": goal_id}
            goal["message"] = "실행 중 오류가 발생했습니다. 완료한 결과를 보존했으며 원문 오류와 인증정보는 기록하지 않았습니다."
            self._checkpoint(goal, token)
        finally:
            self._release(goal_id, token)
        return self.get(goal_id)

    async def _setup(self, goal: dict, token: str, request: GoalRequest) -> None:
        step = self._find_step(goal, "setup")
        if not self._start(goal, step, token):
            self.settings = self.setup.settings
            self._refresh_clients()
            if request.include_llm:
                self._validate_free_dispatch(goal, token)
            return
        if not request.include_llm:
            goal["llm_ready"] = False
            self._finish(goal, step, token, "skipped", "AI 문서 생성을 선택하지 않아 모델 연결을 생략했습니다.")
            return
        try:
            result = await self.setup.prepare("auto")
            self.settings = self.setup.settings
            self._refresh_clients()
            receipt = {key: result.get(key) for key in ["status", "llm_ready", "provider", "models", "checked_at", "next_action"]}
            goal["setup_receipt"] = receipt
            goal["llm_ready"] = result.get("llm_ready") is True and self._free_configuration()
            receipt["llm_ready"] = goal["llm_ready"]
            if result.get("llm_ready") is True and not goal["llm_ready"]:
                receipt["next_action"] = {"id": "choose_free_provider", "label": "무료 전용 모델 연결"}
            status = "succeeded" if goal["llm_ready"] else "waiting_user" if result.get("status") != "error" else "failed"
            message = "무료 모델의 실제 연결 검사를 완료했습니다." if goal["llm_ready"] else "모델 연결 대기 중에도 공개 탐색과 로컬 문서 준비를 진행합니다."
            self._finish(goal, step, token, status, message, receipt)
        except Exception:
            goal["llm_ready"] = False
            self._finish(goal, step, token, "failed", "무료 모델 준비를 확인하지 못했습니다. 공개 탐색과 로컬 문서는 계속 준비합니다.")

    def _free_configuration(self) -> bool:
        return self.settings.llm_provider in {"openrouter_free", "ollama"} and all(
            getattr(self.settings, f"llm_{tier}_{direction}_usd_per_million") == 0
            for tier in ("cheap", "strong") for direction in ("input", "output")
        )

    def _validate_free_dispatch(self, goal: dict, token: str) -> bool:
        """A saved ready flag never authorizes inference under changed settings."""
        self.settings = self.setup.settings
        self._refresh_clients()
        if self._free_configuration():
            return True
        setup_step = self._find_step(goal, "setup")
        if goal.get("llm_ready") or setup_step["status"] == "succeeded":
            goal["llm_ready"] = False
            next_action = {"id": "choose_free_provider", "label": "무료 전용 모델 다시 연결"}
            receipt = {**goal.get("setup_receipt", {}), "status": "waiting_user", "llm_ready": False,
                       "provider": self.settings.llm_provider,
                       "models": {"cheap": self.settings.llm_model_cheap, "strong": self.settings.llm_model_strong},
                       "checked_at": utcnow().isoformat(), "next_action": next_action,
                       "reason": "current_configuration_is_not_free_only"}
            goal["setup_receipt"], goal["next_action"] = receipt, next_action
            self._finish(goal, setup_step, token, "waiting_user",
                         "현재 모델 설정이 무료 전용 조건과 달라 호출을 멈췄습니다. 무료 모델을 다시 연결하세요.", receipt)
        else:
            goal["llm_ready"] = False
        return False

    def _refresh_clients(self) -> None:
        # Preserve injected transports while applying the credentials/models selected by setup.
        # Pure test doubles keep their own interfaces; real adapters are reconstructed.
        if isinstance(self.llm, LlmService):
            self.llm = LlmService(self.settings, self.store, client=self.llm.client)
        if isinstance(self.github, GithubBountyConnector):
            self.github = GithubBountyConnector(self.settings.github_token.get_secret_value(),
                                                self.settings.bounty_repos, client=self.github._client)
        if isinstance(self.gov24, Gov24Connector):
            self.gov24 = Gov24Connector(self.settings.gov24_api_key.get_secret_value(), client=self.gov24._client)

    async def _discover(self, goal: dict, token: str, request: GoalRequest, source: str) -> None:
        step = self._find_step(goal, "discover_" + source)
        if not self._start(goal, step, token):
            return
        if source == "gov24" and not request.include_gov24:
            self._finish(goal, step, token, "skipped", "정부24 탐색을 선택하지 않았습니다.")
            return
        connector = (self.github or GithubBountyConnector(self.settings.github_token.get_secret_value(), self.settings.bounty_repos)
                     if source == "github" else self.gov24 or Gov24Connector(self.settings.gov24_api_key.get_secret_value()))
        try:
            result = await connector.fetch(keyword=request.keyword, per_page=20)
            report_id = hashlib.sha256(f"{goal['id']}:{source}".encode()).hexdigest()[:32]
            saved = []
            if result.status == "ok":
                saved = [self.store.upsert_opportunity(item) for item in result.opportunities]
                goal["discovered_ids"] = list(dict.fromkeys([*goal["discovered_ids"], *[item.id for item in saved]]))
            report = {"id": report_id, "goal_id": goal["id"], "results": [result.model_dump(mode="json")],
                      "created_at": result.fetched_at.isoformat()}
            self.store.put("discovery", report_id, report)
            receipt = {"report_id": report_id, "source": source, "status": result.status,
                       "fetched_at": result.fetched_at.isoformat(), "count": len(saved),
                       "source_urls": [str(item.source_url) for item in saved],
                       "repositories": sorted({item.metadata["repository"] for item in saved if "repository" in item.metadata})}
            status = {"ok": "succeeded", "not_configured": "waiting_user", "error": "failed"}[result.status]
            self._finish(goal, step, token, status, result.message, receipt)
        except Exception:
            self._finish(goal, step, token, "failed", "원문 수집에 실패했습니다. 실제 데이터를 추가하지 않았습니다.")

    def _plan(self, goal: dict, token: str, request: GoalRequest) -> None:
        step = self._find_step(goal, "plan")
        if not self._start(goal, step, token):
            return
        opportunities = self.store.opportunities()
        if request.keyword:
            term = request.keyword.casefold()
            opportunities = [item for item in opportunities if term in f"{item.title}\n{item.summary}".casefold()]
        # The shared planner contract accepts up to 100 selected records per run.
        opportunities = opportunities[:100]
        goal["opportunity_ids"] = [item.id for item in opportunities]
        result = Planner(self.settings.usd_krw).run(opportunities, RunRequest(
            opportunity_ids=goal["opportunity_ids"], max_upfront_krw=Decimal("0"), max_actions=request.max_items,
        ))
        self.store.save_run(result)
        goal["plan_id"] = result.id
        selected = [item for item in result.items if item.decision != "blocked"][:request.max_items]
        goal["selected_ids"] = [item.opportunity_id for item in selected]
        indexed = {item.id: item for item in opportunities}
        for item in selected:
            opportunity = indexed[item.opportunity_id]
            for kind in ["checklist", "calendar", "llm"]:
                if kind == "calendar" and opportunity.deadline is None:
                    continue
                if kind == "llm" and not request.include_llm:
                    continue
                step_id = f"{kind}:{opportunity.id}"
                if not any(existing["id"] == step_id for existing in goal["steps"]):
                    label = {"checklist": "준비 문서 생성", "calendar": "마감 일정 생성", "llm": "AI 문서 생성·검토"}[kind]
                    goal["steps"].append(_step(step_id, label + " · " + opportunity.title, retry_safe=kind != "llm"))
        receipt = {"plan_id": result.id, "input_count": len(opportunities), "selected_count": len(selected),
                   "decisions": [{"opportunity_id": item.opportunity_id, "decision": item.decision,
                                  "estimated_net_krw": str(item.estimated_net_krw) if item.estimated_net_krw is not None else None}
                                 for item in result.items], "max_upfront_krw": "0"}
        if not opportunities:
            self._finish(goal, step, token, "waiting_user", "실제 조회 결과와 저장된 자료에 일치하는 후보가 없습니다.", receipt)
        elif not selected:
            self._finish(goal, step, token, "waiting_user", "확보한 후보가 모두 조건에 맞지 않아 준비 작업을 진행하지 않았습니다.", receipt)
        else:
            self._finish(goal, step, token, "succeeded", f"{len(opportunities)}건을 평가하고 {len(selected)}건의 준비 작업을 선택했습니다. 미확인 조건은 유지했습니다.", receipt)

    def _artifact(self, goal: dict, opportunity: Opportunity, kind: str, data: dict) -> dict:
        artifact_id = hashlib.sha256(f"{goal['id']}:{opportunity.id}:{kind}".encode()).hexdigest()[:32]
        artifact = {**data, "id": artifact_id, "goal_id": goal["id"], "opportunity_id": opportunity.id,
                    "kind": kind, "external_action_performed": False, "created_at": utcnow().isoformat()}
        self.store.put("artifact", artifact_id, artifact)
        reference = {"id": artifact_id, "opportunity_id": opportunity.id, "kind": kind,
                     "status": artifact.get("status", "prepared")}
        previous = next((item for item in goal["artifacts"] if item["id"] == artifact_id), None)
        if previous:
            previous.update(reference)
        else:
            goal["artifacts"].append(reference)
        return artifact

    async def _prepare(self, goal: dict, token: str, request: GoalRequest) -> None:
        for step in goal["steps"]:
            if ":" not in step["id"] or not self._start(goal, step, token):
                continue
            kind, opportunity_id = step["id"].split(":", 1)
            data = self.store.get("opportunity", opportunity_id)
            if data is None:
                self._finish(goal, step, token, "failed", "준비할 원문이 더 이상 저장되어 있지 않습니다.")
                continue
            opportunity = Opportunity.model_validate(data)
            if kind == "llm":
                free_configuration = self._validate_free_dispatch(goal, token)
                if not free_configuration or not goal.get("llm_ready"):
                    # No provider call was attempted; it is safe to resume after login.
                    step["retry_safe"] = True
                    self._finish(goal, step, token, "waiting_user", "무료 모델 연결을 마치면 이 자료의 AI 문서 준비를 이어갑니다.",
                                 {"reason": "provider_not_ready", "model_call_attempted": False})
                    continue
                step["retry_safe"] = False
                self._checkpoint(goal, token)
                try:
                    result = await (self.llm or LlmService(self.settings, self.store)).assist(opportunity, request.assist_mode)
                except Exception:
                    self._finish(goal, step, token, "waiting_user", "모델 호출 결과를 확인하지 못했습니다. 중복 호출하지 않았습니다.",
                                 {"reason": "model_result_unknown", "model_call_attempted": None, "automatic_retry": False})
                    continue
                artifact = self._artifact(goal, opportunity, "assistance", result)
                status = "succeeded" if result.get("status") == "completed" else "waiting_user"
                # Only an explicit, ledger-backed no-attempt signal permits another attempt.
                # An empty calls list does not distinguish a timeout from a preflight rejection.
                step["retry_safe"] = (result.get("model_call_attempted") is False
                                      and result.get("status") in {"not_configured", "budget_exceeded", "error"})
                receipt = {"artifact_id": artifact["id"], "provider_status": result.get("status"),
                           "cache_hit": result.get("cache_hit", False), "run_id": result.get("run_id"),
                           "model_call_attempted": result.get("model_call_attempted"),
                           "automatic_retry": step["retry_safe"]}
                self._finish(goal, step, token, status, result.get("message", "AI 문서 결과를 확인하세요."), receipt)
                continue
            try:
                content = checklist(opportunity) if kind == "checklist" else deadline_calendar(opportunity)
                artifact = self._artifact(goal, opportunity, kind, {"status": "prepared", "content": content,
                    "media_type": "text/markdown" if kind == "checklist" else "text/calendar"})
                self._finish(goal, step, token, "succeeded", "실제 원문으로 결과물을 생성하고 저장했습니다.",
                             {"artifact_id": artifact["id"], "source_url": str(opportunity.source_url),
                              "created_at": artifact["created_at"]})
            except ValueError:
                self._finish(goal, step, token, "waiting_user", "원문에서 확인한 조건이 부족하여 결과물을 만들지 않았습니다.")

    def _summarize(self, goal: dict, request: GoalRequest) -> None:
        artifacts = goal["artifacts"]
        prepared = {item["opportunity_id"] for item in artifacts if item["kind"] == "checklist"}
        goal["summary"] = {
            "discovered_count": len(goal["discovered_ids"]), "prepared_opportunities": len(prepared),
            "artifact_count": len(artifacts), "ai_documents_completed": sum(
                item["kind"] == "assistance" and item["status"] == "completed" for item in artifacts),
            "submitted_count": 0, "realized_income_krw": None,
            "scope": "저장된 준비 문서와 실행 기록이며 외부 신청·납품·수령 결과가 아닙니다.",
        }
        core_pending = [step for step in goal["steps"] if not step["optional"]
                        and step["status"] not in {"succeeded", "skipped"}]
        goal["status"] = "waiting_user" if core_pending else "completed"
        goal["message"] = f"{len(prepared)}건의 준비 자료를 만들었습니다. 외부 제출은 수행하지 않았습니다."
        if request.include_llm and not goal.get("llm_ready"):
            goal["next_action"] = (goal.get("setup_receipt", {}).get("next_action")
                                   or {"id": "prepare_setup", "label": "무료 모델 연결 이어가기"})
        elif any(step["status"] == "failed" and step["retry_safe"] for step in core_pending):
            goal["next_action"] = {"id": "resume_goal", "label": "실패한 조회부터 다시 진행", "goal_id": goal["id"]}
        elif not prepared:
            goal["next_action"] = {"id": "add_source", "label": "검색어를 바꾸거나 실제 공고 추가"}
        elif any(step["id"].startswith("llm:") and step["status"] == "waiting_user" and step["retry_safe"]
                 for step in core_pending):
            goal["next_action"] = {"id": "resume_goal", "label": "연결·호출 한도 확인 후 남은 작업 이어가기", "goal_id": goal["id"]}
        elif any(step["id"].startswith("llm:") and step["status"] == "waiting_user" for step in core_pending):
            goal["next_action"] = {"id": "review_artifacts", "label": "생성 결과와 호출 기록 확인", "goal_id": goal["id"]}
        else:
            goal["next_action"] = {"id": "review_evidence", "label": "준비된 자료의 자격·보상 조건 확인",
                                   "opportunity_id": goal["selected_ids"][0] if goal["selected_ids"] else None}
