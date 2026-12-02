"""MCP preparation goals: synthetic isolated sources, no model calls or payouts."""

import asyncio
import json
from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from zero_agent.config import Settings
from zero_agent.goals import GoalRequest, GoalService
from zero_agent.models import ConnectorResult, Evidence, Opportunity, utcnow
from zero_agent.store import Store


def fixture_opportunity(**changes):
    return Opportunity(
        **{
            "id": "test-only-goal-source", "source": "unit_test_fixture", "source_id": "fixture-one",
            "kind": "bounty", "title": "TEST ONLY synthetic preparation candidate",
            "source_url": "https://example.org/isolated-goal-fixture",
            "summary": "Synthetic task; no actual payment.",
            "evidence": [Evidence(url="https://example.org/isolated-goal-fixture", title="TEST ONLY",
                                  excerpt="Synthetic task; no actual payment.")],
            **changes,
        }
    )


class FakeConnector:
    def __init__(self, *, opportunities=None, status="ok", source="github", raises=False):
        self.opportunities = opportunities or []
        self.status, self.source, self.raises, self.calls = status, source, raises, 0

    async def fetch(self, **kwargs):
        self.calls += 1
        if self.raises:
            raise RuntimeError("TEST ONLY secret must not appear in goal history")
        return ConnectorResult(source=self.source, status=self.status, opportunities=self.opportunities,
                               message="Synthetic connector response.")


@pytest.fixture
def workspace(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path, gov24_api_key="", github_token="",
                        github_bounty_repos="", api_auth_token="")
    return settings, Store(tmp_path / "goal-test.sqlite3")


def service(workspace, *, opportunities=None, github=None):
    settings, store = workspace
    github = github or FakeConnector(opportunities=opportunities)
    runner = GoalService(settings, store, github=github,
                         gov24=FakeConnector(source="gov24", status="not_configured"))
    return runner, github


async def test_goal_creates_only_real_source_local_artifacts_and_unknown_income(workspace):
    runner, github = service(workspace, opportunities=[fixture_opportunity(deadline=utcnow() + timedelta(days=1))])
    result = await runner.run(GoalRequest())
    assert github.calls == 1 and result["status"] == "completed"
    assert result["summary"]["prepared_opportunities"] == 1
    assert result["summary"]["artifact_count"] == 2
    assert result["summary"]["submitted_count"] == 0
    assert result["summary"]["realized_income_krw"] is None
    assert result["summary"]["host_documents_completion"] == "tracked_by_client"
    assert result["external_action_performed"] is False
    assert all(not step["id"].startswith(("setup", "llm:")) for step in result["steps"])
    store = workspace[1]
    assert store.outcomes() == [] and store.cost_summary()["call_count"] == 0
    calendar = next(artifact for artifact in result["artifacts"] if artifact["kind"] == "calendar")
    assert "BEGIN:VCALENDAR" in store.get("artifact", calendar["id"])["content"]
    assert next(step for step in result["steps"] if step["id"] == "discover_gov24")["status"] == "waiting_user"


async def test_idempotent_run_reuses_artifacts_and_conflicting_request_rejected(workspace):
    runner, github = service(workspace, opportunities=[fixture_opportunity()])
    request = GoalRequest(idempotency_key="test-only-replay")
    first = await runner.run(request)
    second = await runner.run(request)
    assert first == second == await runner.resume(first["id"])
    assert github.calls == 1 and len(workspace[1].list("artifact")) == 1
    with pytest.raises(ValueError, match="같은 실행 키"):
        await runner.run(request.model_copy(update={"keyword": "different test request"}))


async def test_empty_source_never_seeds_candidates_or_claims_work_completed(workspace):
    runner, _ = service(workspace)
    result = await runner.run(GoalRequest())
    assert result["status"] == "waiting_user" and result["next_action"]["id"] == "add_source"
    assert result["summary"]["prepared_opportunities"] == 0 and result["artifacts"] == []
    assert workspace[1].opportunities() == [] and workspace[1].outcomes() == []


async def test_capital_blocked_source_is_not_prepared(workspace):
    runner, _ = service(workspace, opportunities=[fixture_opportunity(upfront_cost=Decimal("1"))])
    result = await runner.run(GoalRequest())
    assert result["artifacts"] == []
    assert workspace[1].get("run", result["plan_id"])["items"][0]["decision"] == "blocked"


async def test_failed_read_can_resume_without_duplicate_artifacts(workspace):
    github = FakeConnector(status="error")
    runner, _ = service(workspace, github=github)
    first = await runner.run(GoalRequest())
    github.status, github.opportunities = "ok", [fixture_opportunity()]
    second = await runner.resume(first["id"])
    assert second["status"] == "completed" and second["summary"]["prepared_opportunities"] == 1
    assert github.calls == 2 and len(workspace[1].list("artifact")) == 1
    assert await runner.resume(second["id"]) == second and github.calls == 2


async def test_exception_text_is_not_saved_and_read_can_retry(workspace):
    github = FakeConnector(raises=True)
    runner, _ = service(workspace, github=github)
    first = await runner.run(GoalRequest())
    assert "secret must not" not in json.dumps(first)
    assert first["next_action"]["id"] == "resume_goal"
    github.raises, github.opportunities = False, [fixture_opportunity()]
    assert (await runner.resume(first["id"]))["status"] == "completed"


async def test_concurrent_duplicate_request_and_resume_do_not_repeat_read(workspace):
    started, release = asyncio.Event(), asyncio.Event()

    class SlowConnector(FakeConnector):
        async def fetch(self, **kwargs):
            self.calls += 1
            started.set()
            await release.wait()
            return ConnectorResult(source="github", status="ok", opportunities=[fixture_opportunity()])

    github = SlowConnector()
    runner, _ = service(workspace, github=github)
    request = GoalRequest(idempotency_key="test-only-concurrent")
    task = asyncio.create_task(runner.run(request))
    await started.wait()
    duplicate = await runner.run(request)
    resumed = await runner.resume(duplicate["id"])
    assert duplicate["status"] == resumed["status"] == "running"
    assert github.calls == 1
    release.set()
    assert (await task)["status"] == "completed"


async def test_process_restart_resumes_local_work_without_repeating_completed_discovery(workspace):
    class InterruptBeforePreparation(GoalService):
        def _prepare(self, goal, token):
            raise RuntimeError("TEST ONLY stopped before local document preparation")

    settings, store = workspace
    github = FakeConnector(opportunities=[fixture_opportunity()])
    first = await InterruptBeforePreparation(settings, store, github=github).run(GoalRequest(include_gov24=False))
    assert first["status"] == "failed"
    assert next(step for step in first["steps"] if step["id"] == "discover_github")["status"] == "succeeded"
    resumed = await GoalService(settings, store, github=github).resume(first["id"])
    assert resumed["status"] == "completed" and github.calls == 1
    assert len(store.list("artifact")) == 1


async def test_live_execution_lease_is_not_taken_over(workspace):
    runner, github = service(workspace, opportunities=[fixture_opportunity()])
    goal, _ = runner._create(GoalRequest())
    running, token = runner._claim(goal["id"])
    assert token is not None
    result = await runner.resume(goal["id"])
    assert result == running and github.calls == 0
    runner._release(goal["id"], token)
    assert (await runner.resume(goal["id"]))["status"] == "completed"


async def test_expired_execution_lease_can_resume(workspace):
    runner, github = service(workspace, opportunities=[fixture_opportunity()])
    goal, _ = runner._create(GoalRequest())
    runner._claim(goal["id"])
    with workspace[1].connect() as connection:
        connection.execute("UPDATE goal_executions SET lease_until=? WHERE id=?",
                           ((utcnow() - timedelta(seconds=1)).isoformat(), goal["id"]))
    assert (await runner.resume(goal["id"]))["status"] == "completed"
    assert github.calls == 1


def test_goal_rejects_server_model_options_and_arbitrary_execution_intents():
    with pytest.raises(ValidationError):
        GoalRequest(intent="send_money")
    with pytest.raises(ValidationError):
        GoalRequest(include_llm=True)


async def test_legacy_goal_is_readable_but_cannot_restart_removed_model_flow(workspace):
    runner, _ = service(workspace)
    goal, _ = runner._create(GoalRequest())
    goal["request"]["include_llm"] = True
    with workspace[1].connect() as connection:
        connection.execute("UPDATE goal_executions SET payload=? WHERE id=?", (json.dumps(goal), goal["id"]))
    assert runner.get(goal["id"])["request"]["include_llm"] is True
    with pytest.raises(ValueError, match="이전 서버 모델 실행 기록"):
        await runner.resume(goal["id"])
    with workspace[1].connect() as connection:
        assert connection.execute("SELECT lease_token FROM goal_executions WHERE id=?", (goal["id"],)).fetchone()[0] is None


async def test_unknown_goal_is_not_found_and_list_is_durable(workspace):
    runner, _ = service(workspace)
    assert runner.get("missing-test-goal") is None
    with pytest.raises(KeyError):
        await runner.resume("missing-test-goal")
    result = await runner.run(GoalRequest())
    reloaded, _ = service(workspace)
    assert reloaded.list()[0]["id"] == result["id"]
