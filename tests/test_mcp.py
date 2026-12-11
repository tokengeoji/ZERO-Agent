"""MCP transport and auth tests; fixture credentials/data are not live secrets."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import LATEST_PROTOCOL_VERSION
from starlette.testclient import TestClient

from zero_agent.config import Settings
from zero_agent.mcp_server import _transport_security, create_http_app, create_mcp
from zero_agent.models import Evidence, Opportunity
from zero_agent.store import Store


FIXTURE_TOKEN = "synthetic-mcp-auth-fixture-never-use-in-production"


def settings_for(path: Path, **kwargs) -> Settings:
    return Settings(_env_file=None, data_dir=path, **kwargs)


def seeded_store(path: Path) -> Store:
    store = Store(path / "zero.sqlite3")
    store.upsert_opportunity(
        Opportunity(
            id="mcp-unit-fixture",
            source="unit_test_fixture",
            source_id="mcp-unit-fixture",
            kind="grant",
            title="Synthetic MCP unit test, not an actual offer",
            source_url="https://example.com/unit-test-only",
            deadline=datetime(2099, 1, 1, tzinfo=timezone.utc),
            evidence=[
                Evidence(
                    url="https://example.com/unit-test-only",
                    title="Synthetic fixture",
                    excerpt="Isolated test fixture; no real reward or policy.",
                )
            ],
        )
    )
    return store


def unpack(result) -> dict:
    if isinstance(result, dict):
        return result
    return json.loads(result[0].text)


async def test_tools_share_store_and_keep_unknown_values(tmp_path):
    store = seeded_store(tmp_path)
    server = create_mcp(settings_for(tmp_path), store)
    listing = unpack(await server.call_tool("list_opportunities", {}))
    assert listing["count"] == 1
    assert listing["opportunities"][0]["reward_amount"] is None
    result = unpack(await server.call_tool("plan", {"request": {}}))
    assert result["items"][0]["decision"] == "review"
    assert result["items"][0]["estimated_net_krw"] is None
    assert store.get("run", result["id"]) is not None
    assert result["engine"] == "langgraph"


async def test_local_preparation_does_not_claim_external_action(tmp_path):
    server = create_mcp(settings_for(tmp_path), seeded_store(tmp_path))
    checklist = unpack(await server.call_tool("checklist", {"opportunity_id": "mcp-unit-fixture"}))
    deadline = unpack(await server.call_tool("deadline", {"opportunity_id": "mcp-unit-fixture"}))
    assert not checklist["external_action_performed"]
    assert "example.com/unit-test-only" in checklist["content"]
    assert not deadline["external_action_performed"]
    assert "BEGIN:VCALENDAR" in deadline["content"]


async def test_configuration_status_never_returns_api_secrets(tmp_path):
    server = create_mcp(
        settings_for(
            tmp_path,
            api_auth_token=FIXTURE_TOKEN,
            gov24_api_key="fixture-gov-key",
            github_token="fixture-gh-key",
        )
    )
    response = unpack(await server.call_tool("configuration_status", {}))
    serialized = json.dumps(response)
    assert FIXTURE_TOKEN not in serialized
    assert "fixture-gov-key" not in serialized
    assert "fixture-gh-key" not in serialized
    assert response["authentication_enabled"] is True
    assert response["builder_integration_verified"] is False


async def test_discover_without_keys_uses_public_github_and_gov24_stays_optional(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"items": [], "total_count": 0})))
    monkeypatch.setattr("zero_agent.mcp_server.GithubBountyConnector", lambda *args: GithubBountyConnector(client=client))
    server = create_mcp(settings_for(tmp_path))
    result = unpack(await server.call_tool("discover", {"sources": ["gov24", "github"]}))
    assert len(result["results"]) == 2
    assert {item["source"]: item["status"] for item in result["results"]} == {"gov24": "not_configured", "github": "ok"}
    assert all(item["opportunities"] == [] for item in result["results"])
    await client.aclose()


async def test_invalid_discovery_arguments_fail_before_network(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    with pytest.raises(ToolError):
        await server.call_tool("discover", {"sources": ["gov24"], "per_page": 10000})
    with pytest.raises(ToolError):
        await server.call_tool("discover", {"sources": ["arbitrary-website"]})


async def test_prepare_public_github_issue_through_mcp(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector

    url = "https://github.com/test-owner/test-repo/issues/1"
    response = {
        "html_url": url, "title": "Synthetic bounty fixture, not an actual offer",
        "body": "This is a test fixture.", "state": "open", "labels": [{"name": "bounty"}],
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=response))) as client:
        monkeypatch.setattr(
            "zero_agent.mcp_server.GithubBountyConnector", lambda *_: GithubBountyConnector(client=client),
        )
        server = create_mcp(settings_for(tmp_path))
        result = unpack(await server.call_tool("prepare_github_issue", {"issue_url": url}))
        assert result["status"] == "prepared"
        assert result["source_kind"] == "public_api"
        assert result["plan"]["decision"] == "review" and result["plan"]["estimated_net_krw"] is None
        assert url in result["checklist"]
        assert result["next_tool"] == "get_preparation_context"
        context = unpack(await server.call_tool(result["next_tool"], result["next_arguments"]))
        assert context["existing_artifacts"] == []
        assert context["request_id"]
        assert result["external_action_performed"] is False


async def test_github_draft_one_call_reuses_pending_and_saved_work(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector

    url = "https://github.com/test-owner/test-repo/issues/1"
    source = {
        "html_url": url, "number": 1, "title": "Isolated GitHub draft fixture",
        "body": "격리 테스트의 자료 준비 조건입니다.", "state": "open", "labels": [{"name": "bounty"}],
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=source))) as client:
        monkeypatch.setattr(
            "zero_agent.mcp_server.GithubBountyConnector", lambda *_: GithubBountyConnector(client=client),
        )
        store = Store(tmp_path / "zero.sqlite3")
        server = create_mcp(settings_for(tmp_path), store)

        async def call(name, **kwargs):
            return unpack(await server.call_tool(name, kwargs))

        draft = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        request = draft["preparation"]
        assert request["DATA"]["sources"]
        assert draft["next_tool"] == "save_client_preparation"
        assert draft["next_arguments"] == {"request_id": request["request_id"]}
        assert draft["additional_inputs"] == ["content", "idempotency_key"]
        retry = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        assert retry["preparation"]["request_id"] == request["request_id"]
        assert retry["preparation"]["DATA"] == request["DATA"]
        artifact = await call(
            draft["next_tool"], **draft["next_arguments"], idempotency_key="isolated-fast-draft-key",
            content={
                "summary": "격리 테스트 초안", "checklist": ["자료 준비 조건을 확인합니다."],
                "unknowns": ["실제 지급 여부"], "draft": "테스트 전용 문구입니다.",
                "source_quotes": [{"source_id": "evidence-0", "quote": source["body"]}],
            },
        )
        resumed = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        assert resumed["next_tool"] == "get_artifact"
        assert resumed["next_arguments"] == {"artifact_id": artifact["id"]}
        assert "request_id" not in resumed["preparation"]
        assert (await call(resumed["next_tool"], **resumed["next_arguments"])) == artifact
        with store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM client_preparation_requests").fetchone()[0] == 1

        source["body"] = "내용이 실제로 바뀐 격리 테스트 원문입니다."
        changed = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        assert changed["next_tool"] == "save_client_preparation"
        assert changed["preparation"]["request_id"] != request["request_id"]
        assert changed["preparation"]["existing_artifacts"] == []


async def test_github_source_error_can_read_previous_memo_without_new_preparation(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector

    url = "https://github.com/test-owner/test-repo/issues/1"
    source = {
        "html_url": url, "number": 1, "title": "Isolated history fixture",
        "body": "격리 테스트 자료입니다.", "state": "open", "labels": [{"name": "bounty"}],
    }
    http_status = 200

    def respond(_request):
        return httpx.Response(http_status, json=source if http_status == 200 else {})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(
            "zero_agent.mcp_server.GithubBountyConnector", lambda *_: GithubBountyConnector(client=client),
        )
        store = Store(tmp_path / "zero.sqlite3")
        server = create_mcp(settings_for(tmp_path), store)

        async def call(name, **kwargs):
            return unpack(await server.call_tool(name, kwargs))

        ready = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        artifact = await call(
            ready["next_tool"], **ready["next_arguments"], idempotency_key="isolated-cached-draft-key",
            content={
                "summary": "격리 테스트 준비 기록", "checklist": ["원문 조건을 확인합니다."],
                "unknowns": ["지급 여부"], "draft": "테스트 전용 메모입니다.",
                "source_quotes": [{"source_id": "evidence-0", "quote": source["body"]}],
            },
        )
        http_status = 502
        failed = await call("prepare_github_issue", issue_url=url, prepare_draft=True)
        history = failed["cached_history"]
        assert failed["status"] == "source_error"
        assert history["source_checked_at"] == ready["source_checked_at"]
        assert history["last_exact_observation"]["status"] == "open"
        assert history["artifact"]["id"] == artifact["id"]
        assert set(failed) == {"status", "message", "external_action_performed", "cached_history"}
        assert "cached_history" not in (await call("prepare_github_issue", issue_url=url + "9"))
        assert "cached_history" not in (await call("prepare_github_issue", issue_url="https://example.org/issue/1"))
        assert (await call("get_artifact", artifact_id=artifact["id"])) == artifact

        http_status = 200
        source["state"] = "closed"
        assert (await call("prepare_github_issue", issue_url=url, prepare_draft=True))["status"] == "no_open_bounty"
        http_status = 502
        closed_history = (await call("prepare_github_issue", issue_url=url, prepare_draft=True))["cached_history"]
        assert closed_history["last_exact_observation"]["status"] == "closed"
        assert closed_history["artifact"]["id"] == artifact["id"]
        assert (await call("plan", request={}))["items"][0]["decision"] == "blocked"
        with store.connect() as conn:
            assert conn.execute("SELECT count(*) FROM client_preparation_requests").fetchone()[0] == 1


@pytest.mark.parametrize("inactive", [{"state": "closed"}, {"labels": [{"name": "documentation"}]}])
async def test_exact_inactive_github_issue_blocks_preparation_and_reopens_without_losing_history(
    tmp_path, monkeypatch, inactive,
):
    from zero_agent.connectors.github import GithubBountyConnector

    url = "https://github.com/test-owner/test-repo/issues/1"
    opened = {
        "html_url": url, "number": 1, "title": "Synthetic bounty fixture, not an actual offer",
        "body": "테스트 보상 10,000원.", "state": "open", "labels": [{"name": "bounty"}],
    }
    exact = opened
    indexed = []

    def respond(request):
        if request.url.path == "/search/issues":
            return httpx.Response(200, json={"items": indexed})
        return httpx.Response(200, json=exact)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(
            "zero_agent.mcp_server.GithubBountyConnector", lambda *_: GithubBountyConnector(client=client),
        )
        store = Store(tmp_path / "zero.sqlite3")
        server = create_mcp(settings_for(tmp_path), store)

        async def call(name, **kwargs):
            return unpack(await server.call_tool(name, kwargs))

        initial = await call("prepare_github_issue", issue_url=url)
        op_id = initial["opportunity"]["id"]
        await call("assess_opportunity", opportunity_id=op_id, request={
            "evidence_index": 0, "source_quote": opened["body"], "confirmed_against_source": True,
            "reward_amount": "10000", "idempotency_key": "test-github-pre-closure-assessment",
        })
        context = await call("get_preparation_context", opportunity_id=op_id)
        content = {
            "summary": "격리 테스트 초안", "checklist": ["테스트 문구 준비"], "unknowns": ["지급 여부"],
            "draft": "격리 테스트 문구를 저장합니다.",
            "source_quotes": [{"source_id": "evidence-0", "quote": opened["body"]}],
        }
        artifact = await call("save_client_preparation", request_id=context["request_id"], content=content,
                              idempotency_key="test-github-pre-closure-artifact")
        old_context = await call("get_preparation_context", opportunity_id=op_id)
        await call("discover", sources=["github"])
        assert (await call("plan", request={"opportunity_ids": [op_id]}))["items"][0]["decision"] == "review"

        exact = opened | inactive
        assert (await call("prepare_github_issue", issue_url=url))["status"] == "no_open_bounty"
        with pytest.raises(ToolError, match="참여 준비"):
            await call("get_preparation_context", opportunity_id=op_id)
        indexed.append(opened)
        await call("discover", sources=["github"])
        assert (await call("plan", request={"opportunity_ids": [op_id]}))["items"][0]["decision"] == "blocked"
        assert (await call("get_artifact", artifact_id=artifact["id"])) == artifact
        assert len(store.list("assessment")) == 1

        exact = opened
        restored = await call("prepare_github_issue", issue_url=url)
        assert restored["opportunity"]["id"] == op_id and restored["plan"]["decision"] == "review"
        assert restored["opportunity"]["reward_amount"] == "10000"
        with pytest.raises(ToolError, match="원문 자료가 변경"):
            await call("save_client_preparation", request_id=old_context["request_id"], content=content,
                       idempotency_key="test-github-save-after-reopening")


async def test_exact_unknown_github_state_cannot_block_and_late_open_cannot_overwrite_closed(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector

    url = "https://github.com/test-owner/test-repo/issues/1"
    opened = {
        "html_url": url, "number": 1, "title": "Isolated GitHub fixture",
        "state": "open", "labels": [{"name": "bounty"}],
    }
    responses = [
        (200, opened),
        (502, {}),
        (200, opened | {"state": "pending", "labels": []}),
        (200, opened | {"state": "closed", "labels": [{}]}),
        (200, opened | {"state": "closed", "number": 2}),
        (200, opened),
        (200, opened | {"state": "closed"}),
    ]
    earlier_started, release_earlier = asyncio.Event(), asyncio.Event()

    async def respond(_request):
        status, payload = responses.pop(0)
        if len(responses) == 1:
            earlier_started.set()
            await release_earlier.wait()
        return httpx.Response(status, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(
            "zero_agent.mcp_server.GithubBountyConnector", lambda *_: GithubBountyConnector(client=client),
        )
        server = create_mcp(settings_for(tmp_path))

        async def lookup():
            return unpack(await server.call_tool("prepare_github_issue", {"issue_url": url}))

        initial = await lookup()
        for _ in range(4):
            assert (await lookup())["status"] == "source_error"
        plan_args = {"request": {"opportunity_ids": [initial["opportunity"]["id"]]}}
        assert unpack(await server.call_tool("plan", plan_args))["items"][0]["decision"] == "review"
        earlier_call = asyncio.create_task(lookup())
        try:
            await asyncio.wait_for(earlier_started.wait(), timeout=2)
            assert (await lookup())["status"] == "no_open_bounty"
        finally:
            release_earlier.set()
        assert (await earlier_call)["status"] == "no_open_bounty"
        assert unpack(await server.call_tool("plan", plan_args))["items"][0]["decision"] == "blocked"


async def test_empty_store_plan_is_not_a_fake_successful_workflow(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    with pytest.raises(ToolError, match="실제 원문"):
        await server.call_tool("plan", {"request": {}})


def test_http_refuses_starting_without_bearer_token(tmp_path):
    with pytest.raises(ValueError, match="API_AUTH_TOKEN"):
        create_http_app(settings_for(tmp_path))


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_every_http_method_is_authenticated(tmp_path, method):
    app = create_http_app(settings_for(tmp_path, api_auth_token=FIXTURE_TOKEN))
    with TestClient(app, base_url="http://127.0.0.1:8001") as client:
        assert client.request(method, "/mcp").status_code == 401
        assert (
            client.request(method, "/mcp", headers={"Authorization": "Bearer wrong-fixture"}).status_code
            == 401
        )
        assert client.request(method, "/mcp", headers={"Authorization": FIXTURE_TOKEN}).status_code == 401


@pytest.mark.parametrize(
    "headers,code",
    [
        ({"Host": "attacker.invalid"}, 421),
        ({"Origin": "https://attacker.invalid"}, 403),
        ({"Origin": "http://localhost:8001"}, 403),
        ({"Origin": "http://["}, 403),
    ],
)
def test_http_host_and_origin_are_restricted(tmp_path, headers, code):
    app = create_http_app(settings_for(tmp_path, api_auth_token=FIXTURE_TOKEN))
    with TestClient(app, base_url="http://127.0.0.1:8001") as client:
        response = client.post(
            "/mcp", headers={"Authorization": f"Bearer {FIXTURE_TOKEN}", **headers}, json={}
        )
        assert response.status_code == code


def test_http_sdk_initialization_and_tool_call_with_bearer(tmp_path):
    app = create_http_app(settings_for(tmp_path, api_auth_token=FIXTURE_TOKEN))
    headers = {
        "Authorization": f"Bearer {FIXTURE_TOKEN}",
        "Accept": "application/json, text/event-stream",
        "Origin": "http://127.0.0.1:8001",
    }
    with TestClient(app, base_url="http://127.0.0.1:8001") as client:
        initialized = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": LATEST_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "zero-agent-unit-test", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        assert initialized.json()["result"]["serverInfo"]["name"] == "ZERO MCP"
        response = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "configuration_status", "arguments": {}},
            },
        )
        assert response.status_code == 200
        body = response.json()["result"]
        assert body.get("isError") is False
        result = json.loads(body["content"][0]["text"])
        assert result["authentication_enabled"] is True
        assert FIXTURE_TOKEN not in json.dumps(body)


@pytest.mark.parametrize(
    "host", ["*", "https://agent.example.com", "agent.example.com/path", "agent.example.com:99999"]
)
def test_public_host_requires_exact_valid_authority(host):
    with pytest.raises(ValueError):
        _transport_security(public_host=host)


def test_public_host_does_not_disable_rebinding_protection():
    settings = _transport_security(public_host="agent.example.com")
    assert settings.enable_dns_rebinding_protection
    assert "agent.example.com" in settings.allowed_hosts
    assert "https://agent.example.com" in settings.allowed_origins
    assert "*" not in settings.allowed_hosts


async def test_real_stdio_sdk_client_initializes_lists_and_calls(tmp_path):
    project_src = Path(__file__).resolve().parents[1] / "src"
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "zero_agent.mcp_server"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(project_src), "DATA_DIR": str(tmp_path / "stdio-data")},
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.name == "ZERO MCP"
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"discover", "plan", "checklist", "deadline", "coupon_calculate",
                    "prepare_workspace", "run_goal", "resume_goal", "list_goals", "get_artifact",
                    "get_preparation_context", "save_client_preparation", "get_client_review_context",
                    "save_client_review", "cost_status", "add_opportunity", "assess_opportunity",
                    "record_outcome", "list_outcomes", "ocr_document", "list_artifacts"} <= names
            response = await session.call_tool("list_opportunities", arguments={})
            assert not response.isError
            data = json.loads(response.content[0].text)
            assert data["opportunities"] == []
            assert data["count"] == 0


async def test_stdio_validation_errors_never_echo_sensitive_arguments_or_log_them(tmp_path):
    project_src = Path(__file__).resolve().parents[1] / "src"
    data_dir = tmp_path / "stdio-data"
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "zero_agent.mcp_server"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(project_src), "DATA_DIR": str(data_dir)},
    )
    sentinel = "SYNTHETIC_SECRET_SENTINEL"
    log_path = tmp_path / "stdio-errors.log"
    calls = [
        ("ocr_document", {"image_base64": {"secret": sentinel}}),
        ("add_opportunity", {"request": {
            "kind": "bounty", "title": "TEST ONLY invalid credential URL",
            "source_url": f"https://user:{sentinel}@example.org/source",
            "idempotency_key": "test-only-private-source",
        }}),
        ("save_client_preparation", {
            "request_id": "test-only-request", "idempotency_key": "test-only-document",
            "content": {"summary": {"secret": sentinel}},
        }),
    ]
    with log_path.open("w+", encoding="utf-8") as errlog:
        async with stdio_client(parameters, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for tool, arguments in calls:
                    response = await session.call_tool(tool, arguments=arguments)
                    assert response.isError
                    serialized = response.model_dump_json()
                    assert sentinel not in serialized and "input_value" not in serialized
                    assert "입력 형식이 올바르지 않습니다" in response.content[0].text
                user_error = await session.call_tool("ocr_document", arguments={"image_base64": "not_base64!"})
                assert user_error.isError and "올바른 base64 문자열이 아닙니다" in user_error.content[0].text
    assert sentinel not in log_path.read_text(encoding="utf-8")
    assert sentinel.encode() not in (data_dir / "zero.sqlite3").read_bytes()


async def test_sdk_schemas_default_to_host_and_mark_context_writes(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    tools = {tool.name: tool for tool in await server.list_tools()}
    schema = tools["run_goal"].inputSchema
    request_schema = schema["$defs"][schema["properties"]["request"]["$ref"].rsplit("/", 1)[1]]
    assert "include_llm" not in request_schema["properties"]
    assert request_schema["additionalProperties"] is False
    assert tools["prepare_workspace"].inputSchema["properties"] == {}
    assert tools["prepare_workspace"].annotations.readOnlyHint is True
    for name in ("get_preparation_context", "save_client_preparation",
                 "get_client_review_context", "save_client_review"):
        assert tools[name].annotations.readOnlyHint is False
        assert tools[name].annotations.openWorldHint is False
    assert tools["cost_status"].annotations.readOnlyHint is True


async def test_workspace_and_costs_never_call_network_or_accept_legacy_model_configuration(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Local status must not make any HTTP requests")

    monkeypatch.setattr(httpx.AsyncClient, "request", forbidden)
    monkeypatch.setenv("LLM_API_KEY", "test-only-provider-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/test-only-provider")
    server = create_mcp(settings_for(tmp_path))
    status = unpack(await server.call_tool("configuration_status", {}))
    assert "llm_configured" not in status
    assert status["server_llm_execution_supported"] is False
    assert status["inference_mode"] == "host"
    assert status["server_llm_required"] is False
    assert status["host_model_control"] == "host_client"
    assert status["host_inference_cost_krw"] is None
    ready = unpack(await server.call_tool("prepare_workspace", {}))
    assert ready["status"] == "ready" and ready["inference_mode"] == "host"
    assert ready["server_model_probe_performed"] is False
    assert ready["account_connection_required"] is False
    assert ready["capabilities"]["public_github_discovery"] == "available_not_yet_fetched"
    costs = unpack(await server.call_tool("cost_status", {}))
    assert costs["server_llm"]["call_count"] == 0
    assert costs["server_llm"]["measured_cost_krw"] == "0"
    assert costs["host_inference_cost_status"] == "unknown"
    assert costs["total_workflow_cost_krw"] is None
    assert "test-only-provider-key" not in json.dumps([status, ready, costs])


async def test_default_goal_fetches_and_prepares_with_host_next_steps_without_server_llm(tmp_path, monkeypatch):
    from zero_agent.connectors.github import GithubBountyConnector

    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"items": [{
            "title": "Synthetic MCP goal fixture", "body": "Isolated fixture, no actual income.",
            "state": "open", "html_url": "https://github.com/test-owner/test-repo/issues/1",
            "labels": [{"name": "bounty"}],
        }]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        class FixtureGithubConnector(GithubBountyConnector):
            def __init__(self, token="", repos=None, **kwargs):
                super().__init__(token, repos, client=client)

        monkeypatch.setattr("zero_agent.mcp_server.GithubBountyConnector", FixtureGithubConnector)
        monkeypatch.setattr("zero_agent.goals.GithubBountyConnector", FixtureGithubConnector)
        store = Store(tmp_path / "zero.sqlite3")
        server = create_mcp(settings_for(tmp_path), store)
        args = {"request": {"idempotency_key": "test-only-host-goal"}}
        result = unpack(await server.call_tool("run_goal", args))
        replay = unpack(await server.call_tool("run_goal", args))
        resumed = unpack(await server.call_tool("resume_goal", {"goal_id": result["id"]}))
        assert result == replay == resumed
        with pytest.raises(ToolError, match="같은 실행 키"):
            await server.call_tool("run_goal", {"request": {**args["request"], "keyword": "conflicting"}})
    assert len(requests) == 1
    assert requests[0].url.host == "api.github.com"
    assert result["status"] == "completed"
    assert "include_llm" not in result["request"]
    assert result["inference_mode"] == "host"
    assert result["completion_scope"] == "server_steps_only"
    assert result["client_next_steps_kind"] == "initial_suggestions"
    assert len(result["selected_ids"]) == 1
    assert result["client_next_steps"] == [{
        "tool": "get_preparation_context",
        "arguments": {"opportunity_id": result["selected_ids"][0], "mode": "draft"},
    }]
    assert store.get("opportunity", result["selected_ids"][0])["source"] == "github"
    assert {item["kind"] for item in result["artifacts"]} == {"checklist"}
    assert result["summary"]["submitted_count"] == 0
    assert result["summary"]["realized_income_krw"] is None
    assert store.outcomes() == []
    assert store.cost_summary()["call_count"] == 0
    goals = unpack(await server.call_tool("list_goals", {}))
    assert goals["goals"] == [result]


async def test_removed_server_model_option_is_rejected_before_any_work(tmp_path):
    store = Store(tmp_path / "zero.sqlite3")
    server = create_mcp(settings_for(tmp_path), store)
    with pytest.raises(ToolError):
        await server.call_tool("run_goal", {"request": {"include_llm": True}})
    assert store.opportunities() == []
    assert store.list("artifact") == []
    assert unpack(await server.call_tool("list_goals", {}))["goals"] == []


async def test_actual_stdio_context_save_review_roundtrip_is_client_supplied_not_income(tmp_path):
    # All source text and AI output below are synthetic fixtures, not an actual model response.
    data_dir = tmp_path / "stdio-data"
    store = Store(data_dir / "zero.sqlite3")
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "zero_agent.mcp_server"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "DATA_DIR": str(data_dir)},
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            async def call(name, arguments):
                response = await session.call_tool(name, arguments)
                assert not response.isError
                return json.loads(response.content[0].text)

            item = await call("add_opportunity", {"request": {
                "kind": "grant", "title": "Synthetic stdio source, not a real offer",
                "source_url": "https://example.com/stdio-source-test-only",
                "summary": "Synthetic source; no actual income or submission.",
                "idempotency_key": "test-stdio-source-registration",
            }})
            opportunity_id = item["id"]
            original = store.get("opportunity", opportunity_id)
            context = await call("get_preparation_context", {"opportunity_id": opportunity_id})
            assert context["next_tool"] == "save_client_preparation"
            source = context["DATA"]["sources"][-1]
            quote = {"source_id": source["source_id"], "quote": source["text"]}
            content = {
                "summary": "Synthetic client draft for an isolated transport test.",
                "checklist": ["Check the synthetic source."], "unknowns": ["Payment is unverified."],
                "draft": "Synthetic draft only; no actual submission or income.", "source_quotes": [quote],
            }
            invalid = await session.call_tool("save_client_preparation", {
                "request_id": context["request_id"], "idempotency_key": "test-invalid-quote",
                "content": {**content, "source_quotes": [{**quote, "quote": "A fabricated source claim"}]},
            })
            assert invalid.isError
            assert store.list("artifact") == []
            save_args = {"request_id": context["request_id"], "content": content,
                         "idempotency_key": "test-only-stdio-client-draft"}
            artifact = await call("save_client_preparation", save_args)
            assert await call("save_client_preparation", save_args) == artifact
            assert artifact["status"] == "needs_review"
            assert artifact["provenance"] == "mcp_client_supplied"
            review_context = await call("get_client_review_context", {"artifact_id": artifact["id"]})
            review_args = {
                "request_id": review_context["request_id"], "idempotency_key": "test-only-stdio-client-review",
                "review": {"verdict": "pass", "reasons": ["Synthetic fixture quote matches the source."],
                           "unsupported_claims": [], "source_quotes": [quote]},
            }
            reviewed = await call("save_client_review", review_args)
            assert await call("save_client_review", review_args) == reviewed
            assert reviewed["status"] == "client_reviewed"
            assert reviewed["independent_review_verified"] is False
            assert reviewed["model_call_attempted"] is False
            assert reviewed["external_action_performed"] is False
            assert await call("get_artifact", {"artifact_id": artifact["id"]}) == reviewed
            references = await call("list_artifacts", {"opportunity_id": opportunity_id})
            assert references["artifacts"][0]["id"] == artifact["id"]
            assert "content" not in references["artifacts"][0]
            costs = await call("cost_status", {})
            assert costs["server_llm"]["call_count"] == 0
            assert costs["host_inference_cost_krw"] is None
            assert costs["total_workflow_cost_krw"] is None
    assert store.get("opportunity", opportunity_id) == original
    assert store.outcomes() == []
    assert len(store.list("artifact")) == 1


@pytest.mark.parametrize("uv_path", ["/test-only/uv", None])
def test_print_config_resolves_paths_without_setup_secrets_or_writes(tmp_path, monkeypatch, capsys, uv_path):
    from zero_agent import mcp_server

    data_dir = tmp_path / "uncreated-data"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_API_KEY", "synthetic-print-config-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", FIXTURE_TOKEN)
    monkeypatch.setattr(sys, "argv", ["zero-mcp", "--print-config"])

    def forbidden(*args, **kwargs):
        raise AssertionError("Printing configuration must not initialize the workspace or server")

    monkeypatch.setattr(mcp_server, "load_managed_settings", forbidden)
    monkeypatch.setattr(mcp_server, "ensure_local_auth", forbidden)
    monkeypatch.setattr(mcp_server, "create_mcp", forbidden)
    monkeypatch.setattr(mcp_server.shutil, "which", lambda name: uv_path)
    mcp_server.main()
    printed = capsys.readouterr().out
    config = json.loads(printed)["mcpServers"]["zero-agent"]
    project = Path(__file__).resolve().parents[1]
    assert config["command"] == (uv_path or sys.executable)
    assert config["args"] == (["--directory", str(project), "run", "--frozen", "zero-mcp"]
                              if uv_path else ["-m", "zero_agent.mcp_server"])
    assert config["env"] == {"DATA_DIR": str(data_dir)}
    assert "synthetic-print-config-secret" not in printed
    assert FIXTURE_TOKEN not in printed
    assert not data_dir.exists()


@pytest.mark.parametrize("legacy_flag", ["--check", "--print-config"])
def test_cli_inspection_does_not_generate_or_print_access_token(tmp_path, monkeypatch, capsys, legacy_flag):
    from zero_agent import mcp_server

    data_dir = tmp_path / "not-created"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("API_AUTH_TOKEN", FIXTURE_TOKEN)
    monkeypatch.setattr(sys, "argv", ["zero-mcp", legacy_flag])

    def forbidden(*args, **kwargs):
        raise AssertionError("Inspection may not create auth credentials or start a server")

    monkeypatch.setattr(mcp_server, "ensure_local_auth", forbidden)
    monkeypatch.setattr(mcp_server, "create_mcp", forbidden)
    mcp_server.main()
    result = capsys.readouterr().out
    assert FIXTURE_TOKEN not in result
    assert not data_dir.exists()
    if legacy_flag == "--check":
        assert json.loads(result)["external_connections_tested"] is False


def test_access_token_is_printed_only_by_explicit_operator_command(tmp_path, monkeypatch, capsys):
    from zero_agent import mcp_server

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("API_AUTH_TOKEN", FIXTURE_TOKEN)
    monkeypatch.setattr(sys, "argv", ["zero-mcp", "--print-access-token"])
    mcp_server.main()
    assert capsys.readouterr().out.strip() == FIXTURE_TOKEN


async def test_mcp_user_source_intake_and_outcome_stay_user_reported(tmp_path):
    from datetime import timedelta
    from zero_agent.models import utcnow

    store = Store(tmp_path / "zero.sqlite3")
    server = create_mcp(settings_for(tmp_path), store)
    request = {"kind": "bounty", "title": "TEST ONLY manual source",
               "source_url": "https://example.org/mcp-intake-test-only",
               "summary": "TEST ONLY 보상 10,000원", "idempotency_key": "test-mcp-manual-source"}
    item = unpack(await server.call_tool("add_opportunity", {"request": request}))
    assert unpack(await server.call_tool("add_opportunity", {"request": request})) == item
    assert item["source"] == "manual"
    assert all(evidence["source_kind"] == "user_provided" for evidence in item["evidence"])
    assert item["eligibility"] == "unknown" and item["reward_amount"] is None
    assessed = unpack(await server.call_tool("assess_opportunity", {"opportunity_id": item["id"], "request": {
        "idempotency_key": "test-mcp-source-assessment", "evidence_index": 0,
        "source_quote": "TEST ONLY 보상 10,000원", "reward_amount": "10000",
        "confirmed_against_source": True,
    }}))
    assert assessed["reward_amount"] == "10000" and assessed["reward_basis"] == "source_stated"
    assert assessed["source"] == "manual" and assessed["eligibility"] == "unknown"
    assert unpack(await server.call_tool("list_outcomes", {}))["outcomes"] == []
    outcome = {"opportunity_id": item["id"], "amount": "10000", "currency": "KRW", "kind": "income",
               "received_at": (utcnow() - timedelta(minutes=1)).isoformat(),
               "evidence_note": "TEST ONLY synthetic outcome input, not actual funds",
               "idempotency_key": "test-mcp-user-outcome"}
    saved = unpack(await server.call_tool("record_outcome", {"request": outcome}))
    assert unpack(await server.call_tool("record_outcome", {"request": outcome})) == saved
    listing = unpack(await server.call_tool("list_outcomes", {}))
    assert listing["provenance"] == "user_reported" and len(listing["outcomes"]) == 1
    assert store.cost_summary()["call_count"] == 0


async def test_mcp_ocr_has_no_arbitrary_file_or_remote_url_input(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    for value in ("file:///private/path.png", "https://example.org/image.png", "not-a-base64-image"):
        with pytest.raises(ToolError):
            await server.call_tool("ocr_document", {"image_base64": value})


async def test_artifact_listing_checks_bounds_and_opportunity_id(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    with pytest.raises(ToolError):
        await server.call_tool("list_artifacts", {"limit": 101})
    with pytest.raises(ToolError):
        await server.call_tool("list_artifacts", {"opportunity_id": "not-an-existing-opportunity"})


def test_http_proxy_host_from_environment_and_cli_override(tmp_path, monkeypatch):
    monkeypatch.setenv("ZERO_PUBLIC_HOST", "release.example.org")
    settings = settings_for(tmp_path, api_auth_token=FIXTURE_TOKEN)
    app = create_http_app(settings)
    assert "release.example.org" in app.security.allowed_hosts
    assert "https://release.example.org" in app.security.allowed_origins
    override = create_http_app(settings, public_host="operator.example.org")
    assert "operator.example.org" in override.security.allowed_hosts
    assert "release.example.org" not in override.security.allowed_hosts


def test_public_discovery_only_exposes_handshake_and_tool_metadata(tmp_path):
    settings = settings_for(tmp_path, api_auth_token=FIXTURE_TOKEN, zero_public_discovery=True)
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(create_http_app(settings), base_url="http://127.0.0.1:8001", headers=headers) as client:
        def rpc(method, params):
            return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}

        init = rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}
        })
        assert "serverInfo" in client.post("/mcp", json=init).json()["result"]
        listing = rpc("tools/list", {})
        assert client.post("/mcp", json=listing).json()["result"]["tools"]
        call = rpc("tools/call", {"name": "get_artifact", "arguments": {"artifact_id": "example"}})
        for denied in (call, [listing, call]):
            assert client.post("/mcp", json=denied).status_code == 401
        assert client.post("/mcp", json=listing, headers={"Origin": "https://invalid.example"}).status_code == 403
