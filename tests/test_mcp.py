"""MCP transport and auth tests; fixture credentials/data are not live secrets."""

from __future__ import annotations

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
            llm_api_key="fixture-llm-key",
        )
    )
    response = unpack(await server.call_tool("configuration_status", {}))
    serialized = json.dumps(response)
    assert FIXTURE_TOKEN not in serialized
    assert "fixture-gov-key" not in serialized
    assert "fixture-llm-key" not in serialized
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


async def test_empty_store_plan_is_not_a_fake_successful_workflow(tmp_path):
    server = create_mcp(settings_for(tmp_path))
    with pytest.raises(ToolError, match="실제 공고"):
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
        assert initialized.json()["result"]["serverInfo"]["name"] == "ZERO Agent"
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
            assert initialized.serverInfo.name == "ZERO Agent"
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            assert {"discover", "plan", "checklist", "deadline", "coupon_calculate",
                    "prepare_workspace", "run_goal", "resume_goal", "list_goals", "get_artifact"} <= names
            response = await session.call_tool("list_opportunities", arguments={})
            assert not response.isError
            data = json.loads(response.content[0].text)
            assert data["opportunities"] == []
            assert data["count"] == 0
