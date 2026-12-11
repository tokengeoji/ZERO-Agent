"""One shared, auditable LangGraph planner for every opportunity adapter."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from zero_agent.economics import estimate_net_value, to_krw
from zero_agent.models import (
    Opportunity,
    PlanItem,
    PlanStep,
    RunEvent,
    RunRequest,
    RunResult,
    utcnow,
)
from zero_agent.store import GITHUB_INACTIVE_KEY


class _State(TypedDict):
    opportunities: list[Opportunity]
    request: RunRequest
    now: datetime
    duplicates: set[str]
    items: list[PlanItem]
    events: list[RunEvent]


_MISSING_LABELS = {
    "reward_amount": "보상 금액",
    "upfront_cost": "선투입 비용",
    "fee": "수수료",
    "currency_conversion": "해당 통화의 원화 환산 기준",
    "reward_evidence": "보상 금액의 출처 확인",
    "payout_probability": "근거가 있는 지급 확률",
    "human_minutes": "사용자 소요 시간",
    "execution_cost_krw": "향후 Agent 실행 비용 추정",
}


class Planner:
    """Pure planning, without external submission, payout, or paid model calls.

    'ready' means the user-supplied conditions allow prioritization. It never
    means a platform has approved the user or paid them. Unknowns stay review.
    """

    def __init__(
        self,
        fx_krw_per_usd: Decimal | None = None,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        if fx_krw_per_usd is not None and (not fx_krw_per_usd.is_finite() or fx_krw_per_usd <= 0):
            raise ValueError("fx_krw_per_usd must be finite and positive")
        self.fx_krw_per_usd = fx_krw_per_usd
        self.clock = clock
        graph = StateGraph(_State)
        graph.add_node("validate", self._validate)
        graph.add_node("evaluate", self._evaluate)
        graph.add_node("prioritize", self._prioritize)
        graph.add_node("independent_review", self._review)
        graph.add_edge(START, "validate")
        graph.add_edge("validate", "evaluate")
        graph.add_edge("evaluate", "prioritize")
        graph.add_edge("prioritize", "independent_review")
        graph.add_edge("independent_review", END)
        self.graph = graph.compile()

    def run(self, opportunities: list[Opportunity], request: RunRequest) -> RunResult:
        now = self.clock()
        if now.tzinfo is None:
            raise ValueError("planner clock must return timezone-aware datetime")
        state = self.graph.invoke(
            {
                "opportunities": opportunities,
                "request": request,
                "now": now,
                "duplicates": set(),
                "items": [],
                "events": [],
            }
        )
        return RunResult(request=request, items=state["items"], events=state["events"])

    @staticmethod
    def _event(state: _State, stage: str, message: str) -> list[RunEvent]:
        return [*state["events"], RunEvent(stage=stage, message=message, at=state["now"])]

    def _validate(self, state: _State) -> dict:
        opportunities = state["opportunities"]
        ids = [opportunity.id for opportunity in opportunities]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate opportunity IDs make the plan ambiguous")
        requested = set(state["request"].opportunity_ids)
        if requested - set(ids):
            raise ValueError("Requested opportunity IDs were not found")
        selected = [item for item in opportunities if not requested or item.id in requested]
        selected.sort(key=lambda item: (item.source, item.source_id, item.id))
        seen: set[tuple[str, str]] = set()
        duplicates: set[str] = set()
        for item in selected:
            key = (item.source, item.source_id)
            if key in seen:
                duplicates.add(item.id)
            seen.add(key)
        return {
            "opportunities": selected,
            "duplicates": duplicates,
            "events": self._event(state, "validate", f"{len(selected)}건의 입력·출처 식별자를 검증했습니다."),
        }

    def _evaluate(self, state: _State) -> dict:
        items: list[PlanItem] = []
        request = state["request"]
        for opportunity in state["opportunities"]:
            blocked: list[str] = []
            review: list[str] = []
            if opportunity.id in state["duplicates"]:
                blocked.append(
                    "동일 출처·동일 원본 식별자의 중복 항목입니다. 경제적 이익을 중복 집계하지 않습니다."
                )
            if opportunity.deadline is not None and opportunity.deadline <= state["now"]:
                blocked.append("마감 시간이 지났습니다.")
            if opportunity.source == "github":
                observed = opportunity.metadata.get(GITHUB_INACTIVE_KEY)
                if observed == "closed":
                    blocked.append("공개 GitHub 원문을 다시 확인한 결과 이슈가 닫혔습니다.")
                elif observed == "no_bounty":
                    blocked.append("공개 GitHub 원문을 다시 확인한 결과 bounty 라벨이 없습니다.")
            if opportunity.eligibility == "ineligible":
                blocked.append("기록된 참가·환급 자격이 충족되지 않습니다.")
            elif opportunity.eligibility != "eligible" or not any(
                reason.strip() for reason in opportunity.eligibility_reasons
            ):
                review.append("자격 충족 여부와 판단 근거를 확인해야 합니다.")
            if opportunity.automation_permission == "prohibited":
                blocked.append("해당 경제활동의 자동화가 금지되어 있습니다.")
            elif opportunity.automation_permission == "unknown":
                review.append("외부 과업의 AI·자동화 허용 여부가 확인되지 않았습니다.")
            if not any(evidence.excerpt.strip() for evidence in opportunity.evidence):
                review.append(
                    "조건을 확인할 원문 발췌가 없습니다. URL만으로 자격이나 보상을 확정하지 않습니다."
                )
            upfront = to_krw(opportunity.upfront_cost, opportunity.currency, self.fx_krw_per_usd)
            if upfront is not None and upfront > request.max_upfront_krw:
                blocked.append("선투입 비용이 사용자의 자본 한도를 초과합니다.")
            if (
                opportunity.human_minutes is not None
                and opportunity.human_minutes > request.max_human_minutes
            ):
                blocked.append("예상 사용자 소요 시간이 전체 허용 시간을 초과합니다.")
            value = estimate_net_value(
                opportunity,
                request.time_value_per_hour_krw,
                execution_cost_krw=opportunity.estimated_execution_cost_krw,
                fx_krw_per_usd=self.fx_krw_per_usd,
            )
            if value.missing:
                labels = [_MISSING_LABELS[field] for field in value.missing]
                review.append("다음 정보가 미확인이라 순가치를 계산하지 않았습니다: " + ", ".join(labels))
            if value.net_krw is not None and value.net_krw < 0:
                blocked.append("입력된 조건에 따른 예상 순가치가 음수입니다.")
            elif value.net_krw == 0:
                review.append("입력된 조건에 따른 예상 순가치가 0원이므로 자동 우선선정하지 않습니다.")
            decision = "blocked" if blocked else "review" if review else "ready"
            reasons = blocked + review
            if decision == "ready":
                reasons.append(
                    "입력된 근거·비용·자격 조건으로 우선순위를 계산했습니다. 실제 지급이나 외부 승인은 별도입니다."
                )
            steps = self._steps(opportunity, decision)
            items.append(
                PlanItem(
                    opportunity_id=opportunity.id,
                    title=opportunity.title,
                    decision=decision,
                    reasons=reasons,
                    estimated_net_krw=value.net_krw,
                    steps=steps,
                )
            )
        return {
            "items": items,
            "events": self._event(
                state,
                "evaluate",
                "금액·기한·자격·자동화 권한과 미확인 조건을 계산했습니다. 유료 LLM 호출은 없습니다.",
            ),
        }

    @staticmethod
    def _steps(opportunity: Opportunity, decision: str) -> list[PlanStep]:
        if decision == "blocked":
            return [PlanStep(tool="verify_evidence", title="차단 사유와 원문 조건 확인", executable=False)]
        steps = [
            PlanStep(tool="verify_evidence", title="원문·자격·보상·AI 사용 조건 확인", executable=False),
            PlanStep(tool="prepare_checklist", title="신청·작업 준비 체크리스트 생성", executable=True),
        ]
        if opportunity.deadline is not None:
            steps.append(PlanStep(tool="export_calendar", title="마감 일정 ICS 파일 생성", executable=True))
        steps.append(
            PlanStep(
                tool="external_submission",
                title="외부 신청·납품·환불은 공식 경로에서 직접 완료",
                executable=False,
                requires_approval=True,
            )
        )
        return steps

    def _prioritize(self, state: _State) -> dict:
        opportunities = {item.id: item for item in state["opportunities"]}

        def priority(item: PlanItem) -> tuple:
            opportunity = opportunities[item.opportunity_id]
            # Missing value cannot outrank verified positive value; never coerce it to zero.
            status_order = {"ready": 0, "review": 1, "blocked": 2}
            value_order = (
                -item.estimated_net_krw if item.estimated_net_krw is not None else Decimal("Infinity")
            )
            deadline_order = (
                opportunity.deadline.timestamp() if opportunity.deadline is not None else float("inf")
            )
            return (status_order[item.decision], value_order, deadline_order, item.opportunity_id)

        ordered = sorted(state["items"], key=priority)
        used_capital, used_minutes, count = Decimal("0"), Decimal("0"), 0
        for item in ordered:
            if item.decision != "ready":
                continue
            opportunity = opportunities[item.opportunity_id]
            upfront = to_krw(opportunity.upfront_cost, opportunity.currency, self.fx_krw_per_usd)
            assert upfront is not None and opportunity.human_minutes is not None
            reason = None
            if count >= state["request"].max_actions:
                reason = "이번 실행의 작업 개수 한도에 도달하여 보류했습니다."
            elif used_capital + upfront > state["request"].max_upfront_krw:
                reason = "선정한 작업들의 선투입 비용 합계가 자본 한도를 넘어 보류했습니다."
            elif used_minutes + opportunity.human_minutes > state["request"].max_human_minutes:
                reason = "선정한 작업들의 사용자 소요 시간 합계가 허용 시간을 넘어 보류했습니다."
            if reason:
                item.decision = "review"
                item.reasons.append(reason)
            else:
                used_capital += upfront
                used_minutes += opportunity.human_minutes
                count += 1
        return {
            "items": sorted(ordered, key=priority),
            "events": self._event(
                state,
                "prioritize",
                f"공통 자본·시간·작업 수 한도 안에서 {count}건을 우선선정했습니다. 나머지 근거도 보존했습니다.",
            ),
        }

    def _review(self, state: _State) -> dict:
        """Independent invariant checks after routing, no extra model call required."""
        opportunity_map = {item.id: item for item in state["opportunities"]}
        ready = [item for item in state["items"] if item.decision == "ready"]
        if len(ready) > state["request"].max_actions:
            raise RuntimeError("Planning invariant failed: action budget")
        capital, minutes = Decimal("0"), Decimal("0")
        for item in ready:
            opportunity = opportunity_map[item.opportunity_id]
            amount = to_krw(opportunity.upfront_cost, opportunity.currency, self.fx_krw_per_usd)
            if amount is None or opportunity.human_minutes is None:
                raise RuntimeError("Planning invariant failed: unknown budget")
            if item.estimated_net_krw is None or item.estimated_net_krw <= 0:
                raise RuntimeError("Planning invariant failed: unknown or nonpositive value")
            capital += amount
            minutes += opportunity.human_minutes
        if capital > state["request"].max_upfront_krw or minutes > state["request"].max_human_minutes:
            raise RuntimeError("Planning invariant failed: aggregate budget")
        for item in state["items"]:
            if any(step.tool == "external_submission" and step.executable for step in item.steps):
                raise RuntimeError("Planning invariant failed: unsupported external submission")
        return {
            "events": self._event(
                state,
                "independent_review",
                "예산 합계·순가치 미확인 처리·지원하지 않는 외부 실행을 독립 규칙으로 재검사했습니다. 지급·환불을 실행하지 않았습니다.",
            ),
        }
