"""Isolated synthetic fixtures for execution behavior, never real opportunities or receipts."""

import asyncio
import json
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from zero_agent.config import Settings
from zero_agent.connectors.github import GithubBountyConnector
from zero_agent.goals import GoalRequest, GoalService
from zero_agent.llm import LlmService
from zero_agent.models import ConnectorResult, Evidence, Opportunity, utcnow
from zero_agent.store import Store


def fixture_opportunity(**changes):
    return Opportunity.model_validate({
        "id": "test-only-goal-source", "source": "test-fixture", "source_id": "test-goal-source",
        "kind": "bounty", "title": "TEST ONLY execution source", "summary": "Synthetic task; no actual payment.",
        "source_url": "https://github.com/test-owner/test-repo/issues/1",
        "evidence": [Evidence(url="https://github.com/test-owner/test-repo/issues/1", title="TEST ONLY",
                              excerpt="Synthetic task; no actual payment.", source_kind="public_api")], **changes,
    })


class FakeSetup:
    def __init__(self, settings, ready=False):
        self.settings, self.ready, self.calls = settings, ready, 0

    async def prepare(self, preference):
        self.calls += 1
        if self.ready:
            self.settings = self.settings.model_copy(update={"llm_provider": "ollama",
                "llm_cheap_input_usd_per_million": Decimal("0"), "llm_cheap_output_usd_per_million": Decimal("0"),
                "llm_strong_input_usd_per_million": Decimal("0"), "llm_strong_output_usd_per_million": Decimal("0")})
        return {"status": "ready" if self.ready else "waiting_user", "llm_ready": self.ready,
                "provider": "ollama" if self.ready else None, "models": {}, "checked_at": utcnow().isoformat(),
                "next_action": None if self.ready else {"id": "connect_openrouter", "label": "무료 모델 연결"}}


class FakeConnector:
    def __init__(self, source="github", opportunities=None, status="ok"):
        self.source, self.opportunities, self.status = source, opportunities or [], status
        self.calls = 0

    async def fetch(self, **kwargs):
        self.calls += 1
        return ConnectorResult(source=self.source, status=self.status, opportunities=self.opportunities,
                               message="TEST ONLY response")


class FakeLlm:
    def __init__(self, raises=False, status="completed"):
        self.calls, self.raises, self.status = 0, raises, status

    async def assist(self, opportunity, mode):
        self.calls += 1
        if self.raises:
            raise RuntimeError("test-only-secret must never be saved")
        return {"status": self.status, "content": {"summary": "TEST ONLY generated preparation",
                                                  "draft": "TEST ONLY, not actual submission"},
                "calls": [], "model_call_attempted": self.status != "not_configured",
                "message": "TEST ONLY response", "run_id": "test-only-llm-run"}


@pytest.fixture
def workspace(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, api_auth_token="", gov24_api_key="", github_token="",
                        github_bounty_repos="", llm_api_key="", llm_model_cheap="", llm_model_strong="")
    return settings, Store(tmp_path / "test-goal.sqlite3")


def service(workspace, *, ready=False, opportunities=None, llm=None, github=None):
    settings, store = workspace
    setup = FakeSetup(settings, ready=ready)
    github = github or FakeConnector(opportunities=opportunities or [])
    gov24 = FakeConnector(source="gov24", status="not_configured")
    return GoalService(settings, store, setup=setup, github=github, gov24=gov24, llm=llm), setup, github


async def test_zero_setup_runs_real_adapter_contract_and_prepares_artifact(workspace):
    calls = []
    def respond(request):
        calls.append(request)
        assert request.url.params["q"] == "is:issue is:open label:bounty is:public"
        return httpx.Response(200, json={"items": [{
            "title": "TEST ONLY $123 fixture", "body": "Synthetic task; no actual payment.", "state": "open",
            "html_url": "https://github.com/test-owner/test-repo/issues/1", "labels": [{"name": "bounty"}],
        }]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        runner, setup, _ = service(workspace, github=GithubBountyConnector(client=client))
        result = await runner.run(GoalRequest(include_llm=False, include_gov24=False))
    store = workspace[1]
    assert result["status"] == "completed"
    assert result["summary"]["prepared_opportunities"] == 1
    assert result["summary"]["submitted_count"] == 0
    assert result["summary"]["realized_income_krw"] is None
    assert len(calls) == 1 and setup.calls == 0
    artifact = store.get("artifact", result["artifacts"][0]["id"])
    assert artifact["kind"] == "checklist" and "Synthetic task" in artifact["content"]
    assert artifact["external_action_performed"] is False
    plan = store.get("run", result["plan_id"])
    assert plan["items"][0]["decision"] == "review"
    assert plan["items"][0]["estimated_net_krw"] is None
    assert store.outcomes() == []


async def test_existing_real_input_gets_calendar_only_when_deadline_known(workspace):
    store = workspace[1]
    store.upsert_opportunity(fixture_opportunity(deadline=utcnow() + timedelta(days=7)))
    runner, _, _ = service(workspace)
    result = await runner.run(GoalRequest(include_llm=False))
    kinds = {artifact["kind"] for artifact in result["artifacts"]}
    assert kinds == {"checklist", "calendar"}
    calendar = next(artifact for artifact in result["artifacts"] if artifact["kind"] == "calendar")
    assert "BEGIN:VCALENDAR" in store.get("artifact", calendar["id"])["content"]
    assert result["status"] == "completed"  # Optional gov24 credentials do not block usable work.
    assert next(step for step in result["steps"] if step["id"] == "discover_gov24")["status"] == "waiting_user"


async def test_idempotent_run_reuses_artifacts_and_conflicting_request_rejected(workspace):
    runner, _, github = service(workspace, opportunities=[fixture_opportunity()])
    request = GoalRequest(include_llm=False, idempotency_key="test-only-replay")
    first = await runner.run(request)
    second = await runner.run(request)
    assert first == second
    assert github.calls == 1 and len(workspace[1].list("artifact")) == 1
    with pytest.raises(ValueError, match="같은 실행 키"):
        await runner.run(request.model_copy(update={"keyword": "different test request"}))


async def test_login_then_resume_completes_llm_without_repeating_finished_work(workspace):
    llm = FakeLlm()
    runner, setup, github = service(workspace, opportunities=[fixture_opportunity()], llm=llm)
    first = await runner.run(GoalRequest())
    assert first["status"] == "waiting_user"
    assert first["summary"]["prepared_opportunities"] == 1 and llm.calls == 0
    assert first["next_action"]["id"] == "connect_openrouter"
    checklist_id = first["artifacts"][0]["id"]
    setup.ready = True
    second = await runner.resume(first["id"])
    assert second["status"] == "completed"
    assert second["summary"]["ai_documents_completed"] == 1
    assert llm.calls == github.calls == 1
    assert second["artifacts"][0]["id"] == checklist_id
    assert len(workspace[1].list("artifact")) == 2
    await runner.resume(first["id"])
    assert llm.calls == 1


async def test_uncertain_model_attempt_is_not_retried_on_resume(workspace):
    llm = FakeLlm(raises=True)
    runner, _, github = service(workspace, ready=True, opportunities=[fixture_opportunity()], llm=llm)
    first = await runner.run(GoalRequest())
    second = await runner.resume(first["id"])
    assert llm.calls == 1 and github.calls == 1
    assert first["status"] == second["status"] == "waiting_user"
    assert "test-only-secret" not in json.dumps(second)
    llm_step = next(step for step in second["steps"] if step["id"].startswith("llm:"))
    assert llm_step["retry_safe"] is False
    assert llm_step["receipt"]["automatic_retry"] is False


async def test_rejected_model_output_is_preserved_for_review_not_recalled(workspace):
    llm = FakeLlm(status="needs_review")
    runner, _, _ = service(workspace, ready=True, opportunities=[fixture_opportunity()], llm=llm)
    first = await runner.run(GoalRequest())
    second = await runner.resume(first["id"])
    assert llm.calls == 1
    assert second["next_action"]["id"] == "review_artifacts"
    assert second["summary"]["ai_documents_completed"] == 0
    assert len(second["artifacts"]) == 2


async def test_paid_route_is_blocked_even_if_setup_claims_ready(workspace):
    settings, store = workspace
    class IncorrectSetup:
        def __init__(self):
            self.settings = settings.model_copy(update={"llm_provider": "custom",
                "llm_cheap_input_usd_per_million": Decimal("1"), "llm_cheap_output_usd_per_million": Decimal("1"),
                "llm_strong_input_usd_per_million": Decimal("1"), "llm_strong_output_usd_per_million": Decimal("1")})

        async def prepare(self, preference):
            return {"status": "ready", "llm_ready": True, "provider": "custom"}
    llm = FakeLlm()
    runner = GoalService(settings, store, setup=IncorrectSetup(), github=FakeConnector(
        opportunities=[fixture_opportunity()]), gov24=FakeConnector(source="gov24", status="not_configured"), llm=llm)
    result = await runner.run(GoalRequest())
    assert result["status"] == "waiting_user" and llm.calls == 0
    assert result["setup_receipt"]["llm_ready"] is False
    assert result["next_action"]["id"] == "choose_free_provider"


async def test_unattempted_not_configured_model_can_resume_and_updates_artifact_status(workspace):
    llm = FakeLlm(status="not_configured")
    runner, _, _ = service(workspace, ready=True, opportunities=[fixture_opportunity()], llm=llm)
    first = await runner.run(GoalRequest())
    llm.status = "completed"
    second = await runner.resume(first["id"])
    assert llm.calls == 2
    assert second["status"] == "completed" and second["summary"]["ai_documents_completed"] == 1
    assert len(second["artifacts"]) == 2
    assert len(workspace[1].list("artifact")) == 2


async def test_empty_source_never_seeds_candidates_or_claims_work_completed(workspace):
    runner, _, _ = service(workspace)
    result = await runner.run(GoalRequest(include_llm=False))
    assert result["status"] == "waiting_user" and result["next_action"]["id"] == "add_source"
    assert result["summary"]["prepared_opportunities"] == 0 and result["artifacts"] == []
    assert workspace[1].opportunities() == [] and workspace[1].outcomes() == []


async def test_capital_blocked_source_is_not_prepared(workspace):
    runner, _, _ = service(workspace, opportunities=[fixture_opportunity(upfront_cost=Decimal("1"))])
    result = await runner.run(GoalRequest(include_llm=False))
    assert result["artifacts"] == []
    assert workspace[1].get("run", result["plan_id"])["items"][0]["decision"] == "blocked"


async def test_failed_read_can_resume_without_duplicate_artifacts(workspace):
    github = FakeConnector(status="error")
    runner, _, _ = service(workspace, github=github)
    first = await runner.run(GoalRequest(include_llm=False))
    github.status, github.opportunities = "ok", [fixture_opportunity()]
    second = await runner.resume(first["id"])
    assert second["status"] == "completed" and second["summary"]["prepared_opportunities"] == 1
    assert github.calls == 2 and len(workspace[1].list("artifact")) == 1


async def test_concurrent_duplicate_request_and_resume_do_not_repeat_read(workspace):
    started, release = asyncio.Event(), asyncio.Event()
    class SlowConnector(FakeConnector):
        async def fetch(self, **kwargs):
            self.calls += 1
            started.set()
            await release.wait()
            return ConnectorResult(source="github", status="ok", opportunities=[fixture_opportunity()])
    github = SlowConnector()
    runner, _, _ = service(workspace, github=github)
    request = GoalRequest(include_llm=False, idempotency_key="test-only-concurrent")
    task = asyncio.create_task(runner.run(request))
    await started.wait()
    duplicate = await runner.run(request)
    resumed = await runner.resume(duplicate["id"])
    assert duplicate["status"] == resumed["status"] == "running"
    assert github.calls == 1
    release.set()
    result = await task
    assert result["status"] == "completed"


async def test_interrupted_model_step_is_held_after_process_restart(workspace):
    llm = FakeLlm()
    runner, _, _ = service(workspace, ready=True, opportunities=[fixture_opportunity()], llm=llm)
    result = await runner.run(GoalRequest())
    goal = runner.get(result["id"])
    goal["status"] = "running"
    llm_step = next(step for step in goal["steps"] if step["id"].startswith("llm:"))
    llm_step.update(status="running", retry_safe=False, receipt=None)
    with workspace[1].connect() as connection:
        connection.execute("UPDATE goal_executions SET payload=? WHERE id=?", (json.dumps(goal), goal["id"]))
    resumed = await runner.resume(goal["id"])
    assert llm.calls == 1
    held = next(step for step in resumed["steps"] if step["id"].startswith("llm:"))
    assert held["status"] == "waiting_user" and held["receipt"]["reason"] == "interrupted_model_call"


def test_goal_does_not_accept_arbitrary_execution_intents():
    with pytest.raises(ValidationError):
        GoalRequest(intent="send_money")


async def test_unknown_goal_is_not_found_and_list_is_durable(workspace):
    runner, _, _ = service(workspace)
    assert runner.get("missing-test-goal") is None
    with pytest.raises(KeyError):
        await runner.resume("missing-test-goal")
    result = await runner.run(GoalRequest(include_llm=False))
    reloaded, _, _ = service(workspace)
    assert reloaded.list()[0]["id"] == result["id"]


class StaticSetup:
    """Synthetic setup receipt; inference still uses the real service with MockTransport."""

    def __init__(self, settings):
        self.settings, self.calls = settings, 0

    async def prepare(self, preference):
        self.calls += 1
        return {"status": "ready", "llm_ready": True, "provider": self.settings.llm_provider,
                "checked_at": utcnow().isoformat(), "next_action": None}


def free_runtime_settings(settings, **changes):
    return settings.model_copy(update={
        "llm_provider": "openrouter_free", "llm_api_key": SecretStr("test-only-not-live"),
        "llm_base_url": "https://openrouter.ai/api/v1", "llm_model_cheap": "fixture/model:free",
        "llm_model_strong": "fixture/model:free", "llm_cheap_input_usd_per_million": Decimal("0"),
        "llm_cheap_output_usd_per_million": Decimal("0"), "llm_strong_input_usd_per_million": Decimal("0"),
        "llm_strong_output_usd_per_million": Decimal("0"), "llm_daily_budget_krw": Decimal("0"),
        "llm_run_budget_krw": Decimal("0"), "usd_krw": None, **changes,
    })


def free_catalog_fixture():
    return {"data": [{"id": "fixture/model:free", "context_length": 128000,
        "pricing": {"prompt": "0", "completion": "0"},
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "supported_parameters": ["response_format", "max_tokens"]}]}


def inference_fixture(*, draft=None):
    content = {"summary": "TEST ONLY preparation", "checklist": ["Review synthetic evidence"],
               "unknowns": ["TEST ONLY no actual payment"], "draft": draft,
               "source_quotes": [{"source_id": "evidence-0", "quote": "Synthetic task; no actual payment."}]}
    return httpx.Response(200, json={
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0},
    })


@pytest.mark.parametrize("changed_provider", ["custom", "free_with_changed_price"])
async def test_restart_with_changed_priced_configuration_blocks_real_llm_before_dispatch(workspace, changed_provider):
    settings, store = workspace
    initial = free_runtime_settings(settings)

    class InterruptBeforePreparation(GoalService):
        async def _prepare(self, goal, token, request):
            raise RuntimeError("TEST ONLY process stopped before inference")

    first = await InterruptBeforePreparation(initial, store, setup=StaticSetup(initial),
        github=FakeConnector(opportunities=[fixture_opportunity()])).run(
            GoalRequest(include_gov24=False, assist_mode="checklist"))
    assert first["status"] == "failed" and first["llm_ready"] is True
    assert next(step for step in first["steps"] if step["id"] == "setup")["status"] == "succeeded"
    changed = initial.model_copy(update={"llm_cheap_input_usd_per_million": Decimal("1"),
                                        "llm_strong_input_usd_per_million": Decimal("1")})
    if changed_provider == "custom":
        changed = changed.model_copy(update={"llm_provider": "custom", "llm_base_url": "https://llm.example.org/v1",
            "llm_model_cheap": "test-cheap", "llm_model_strong": "test-strong", "usd_krw": Decimal("1000"),
            "llm_daily_budget_krw": Decimal("10000"), "llm_run_budget_krw": Decimal("1000")})
    calls = []
    def handler(request):
        calls.append(request)
        return inference_fixture()
    setup = StaticSetup(changed)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        restarted = GoalService(changed, store, setup=setup, llm=LlmService(changed, store, client))
        result = await restarted.resume(first["id"])
    assert calls == [] and store.cost_summary()["call_count"] == 0
    assert setup.calls == 0  # Completed setup is not blindly repeated; current configuration is rechecked.
    assert result["status"] == "waiting_user" and result["llm_ready"] is False
    assert result["next_action"]["id"] == "choose_free_provider"
    assert next(step for step in result["steps"] if step["id"] == "setup")["status"] == "waiting_user"
    llm_step = next(step for step in result["steps"] if step["id"].startswith("llm:"))
    assert llm_step["receipt"]["model_call_attempted"] is False
    assert result["summary"]["prepared_opportunities"] == 1  # Local work still completes.


async def test_configuration_changed_between_goal_items_blocks_next_inference(workspace):
    settings, store = workspace
    settings = free_runtime_settings(settings)
    setup, posts = StaticSetup(settings), []
    second_opportunity = fixture_opportunity(id="test-only-goal-source-2", source_id="test-only-source-2")
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=free_catalog_fixture())
        posts.append(request)
        setup.settings = setup.settings.model_copy(update={"llm_provider": "custom",
            "llm_base_url": "https://llm.example.org/v1", "llm_model_cheap": "test-paid-cheap",
            "llm_model_strong": "test-paid-strong", "llm_cheap_input_usd_per_million": Decimal("1"),
            "llm_cheap_output_usd_per_million": Decimal("1"), "llm_strong_input_usd_per_million": Decimal("1"),
            "llm_strong_output_usd_per_million": Decimal("1"), "usd_krw": Decimal("1000"),
            "llm_daily_budget_krw": Decimal("10000"), "llm_run_budget_krw": Decimal("1000")})
        return inference_fixture()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = GoalService(settings, store, setup=setup, llm=LlmService(settings, store, client),
            github=FakeConnector(opportunities=[fixture_opportunity(), second_opportunity]))
        result = await runner.run(GoalRequest(include_gov24=False, assist_mode="checklist"))
    assert len(posts) == store.cost_summary()["call_count"] == 1
    assert posts[0].url.host == "openrouter.ai"
    assert result["summary"]["prepared_opportunities"] == 2
    assert result["summary"]["ai_documents_completed"] == 1
    assert result["next_action"]["id"] == "choose_free_provider"


async def test_real_request_quota_rejection_can_resume_once_after_quota_window(workspace):
    settings, store = workspace
    settings = free_runtime_settings(settings, llm_free_per_minute_limit=1)
    existing_cost = store.reserve("test-only-earlier-run", "fixture/model:free", Decimal("0"), Decimal("0"), Decimal("0"))
    store.settle(existing_cost, Decimal("0"), 1, 1)
    posts = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=free_catalog_fixture())
        posts.append(request)
        return inference_fixture()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = GoalService(settings, store, setup=StaticSetup(settings), llm=LlmService(settings, store, client),
            github=FakeConnector(opportunities=[fixture_opportunity()]))
        first = await runner.run(GoalRequest(include_gov24=False, assist_mode="checklist"))
        pending = next(step for step in first["steps"] if step["id"].startswith("llm:"))
        assert pending["receipt"]["provider_status"] == "budget_exceeded"
        assert pending["receipt"]["model_call_attempted"] is False and pending["retry_safe"] is True
        assert first["next_action"]["id"] == "resume_goal" and posts == []
        with store.connect() as connection:
            connection.execute("UPDATE costs SET created_at=? WHERE id=?",
                               ((utcnow() - timedelta(minutes=2)).isoformat(), existing_cost))
        second = await runner.resume(first["id"])
        await runner.resume(first["id"])
    assert len(posts) == 1
    assert second["status"] == "completed" and second["summary"]["ai_documents_completed"] == 1
    assert store.cost_summary()["call_count"] == 2  # Original fixture attempt + one new completed call.
    assert {item["id"] for item in first["artifacts"]} == {item["id"] for item in second["artifacts"]}


async def test_real_timeout_without_call_receipt_does_not_resume_model_request(workspace):
    settings, store = workspace
    settings = free_runtime_settings(settings)
    posts = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=free_catalog_fixture())
        posts.append(request)
        raise httpx.ReadTimeout("TEST ONLY secret body must not be recorded", request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = GoalService(settings, store, setup=StaticSetup(settings), llm=LlmService(settings, store, client),
            github=FakeConnector(opportunities=[fixture_opportunity()]))
        first = await runner.run(GoalRequest(include_gov24=False, assist_mode="checklist"))
        second = await runner.resume(first["id"])
    assert len(posts) == store.cost_summary()["call_count"] == 1
    pending = next(step for step in second["steps"] if step["id"].startswith("llm:"))
    assert pending["receipt"]["model_call_attempted"] is True and pending["retry_safe"] is False
    assert second["next_action"]["id"] == "review_artifacts"


async def test_partial_real_draft_is_not_recreated_when_review_quota_recovers(workspace):
    settings, store = workspace
    settings = free_runtime_settings(settings, llm_free_per_minute_limit=1)
    posts = []
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=free_catalog_fixture())
        posts.append(request)
        return inference_fixture(draft="TEST ONLY draft [사용자 입력 필요]")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        runner = GoalService(settings, store, setup=StaticSetup(settings), llm=LlmService(settings, store, client),
            github=FakeConnector(opportunities=[fixture_opportunity()]))
        first = await runner.run(GoalRequest(include_gov24=False))
        with store.connect() as connection:
            connection.execute("UPDATE costs SET created_at=?", ((utcnow() - timedelta(minutes=2)).isoformat(),))
        second = await runner.resume(first["id"])
    assert len(posts) == store.cost_summary()["call_count"] == 1
    pending = next(step for step in second["steps"] if step["id"].startswith("llm:"))
    assert pending["receipt"]["provider_status"] == "needs_review"
    assert pending["receipt"]["model_call_attempted"] is True and pending["retry_safe"] is False
    assert second["next_action"]["id"] == "review_artifacts"
