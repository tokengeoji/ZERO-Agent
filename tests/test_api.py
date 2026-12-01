"""API integration with isolated synthetic inputs; no network and no real payouts."""

import io
from datetime import timedelta
from decimal import Decimal

import pytest
import httpx
from fastapi.testclient import TestClient
from PIL import Image

from zero_agent.api import create_app
from zero_agent.config import Settings
from zero_agent.models import utcnow
from zero_agent.store import Store


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None, data_dir=tmp_path, api_auth_token="", gov24_api_key="", github_token="",
        github_bounty_repos="", llm_api_key="", langfuse_public_key="", langfuse_secret_key="",
    )


@pytest.fixture
def app(settings):
    return create_app(settings, Store(settings.data_dir / "api-test.sqlite3"))


@pytest.fixture
def client(app):
    with TestClient(app) as client:
        assert client.post("/api/session/local", headers={"X-Zero-Local": "1"}).status_code == 200
        yield client


def payload(**changes):
    return {
        "kind": "event", "title": "TEST ONLY 가상 공고", "summary": "실제 공고·당첨·수령이 아닌 통합 테스트 자료입니다.",
        "source_url": "https://example.org/test-only", **changes,
    }


def add(client, **changes):
    response = client.post("/api/opportunities", json=payload(**changes))
    assert response.status_code == 201
    return response.json()


def test_default_app_starts_empty_and_public_search_never_invents_data(client, app):
    app.state.github._client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"items": [], "total_count": 0})))
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/opportunities").json() == []
    result = client.post("/api/discover", json={}).json()
    assert {item["source"] for item in result["results"]} == {"gov24", "github"}
    assert {item["source"]: item["status"] for item in result["results"]} == {"gov24": "not_configured", "github": "ok"}
    assert all(item["opportunities"] == [] for item in result["results"])
    assert client.get("/api/opportunities").json() == []
    assert client.get("/api/outcomes").json() == []
    assert client.post("/api/runs", json={}).status_code == 400


def test_manual_intake_cannot_impersonate_official_source_or_guaranteed_reward(client):
    item = add(client, id="forged-id", source="gov24", source_id="forged-source", reward_amount="10000", reward_basis="confirmed",
               metadata={"officially_verified": True}, evidence=[{"url": "https://example.org/test-only", "title": "TEST ONLY", "excerpt": "테스트 자료", "source_kind": "official_api"}])
    assert item["id"] != "forged-id"
    assert item["source"] == "manual"
    assert item["source_id"] == item["id"]
    assert item["reward_basis"] == "user_reported"
    assert item["metadata"]["financial_facts_verified_by_service"] is False
    assert "officially_verified" not in item["metadata"]
    assert all(evidence["source_kind"] == "user_provided" for evidence in item["evidence"])


def test_manual_text_redacts_identifiers_before_persistence(client, app):
    item = add(client, summary="TEST ONLY 연락 test@example.com 쿠폰번호 1234-5678-9012")
    persisted = app.state.store.get("opportunity", item["id"])
    assert "test@example.com" not in str(persisted)
    assert "1234-5678-9012" not in str(persisted)


def test_status_and_auth_errors_do_not_disclose_secret_values(settings):
    settings = Settings(_env_file=None, **(settings.model_dump() | {
        "api_auth_token": "test-only-api-secret", "gov24_api_key": "test-only-gov-secret",
        "github_token": "test-only-gh-secret", "llm_api_key": "test-only-llm-secret",
    }))
    with TestClient(create_app(settings)) as client:
        rejected = client.get("/api/status", headers={"Authorization": "Bearer wrong"})
        assert rejected.status_code == 401
        response = client.get("/api/status", headers={"Authorization": "Bearer test-only-api-secret"})
        assert response.status_code == 200
        for secret in ("test-only-api-secret", "test-only-gov-secret", "test-only-gh-secret", "test-only-llm-secret"):
            assert secret not in response.text and secret not in rejected.text


def test_authentication_requires_bearer_scheme(settings):
    settings = Settings(_env_file=None, **(settings.model_dump() | {"api_auth_token": "test-only-api-secret"}))
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/status", headers={"Authorization": "test-only-api-secret"}).status_code == 401
        assert client.get("/api/status", headers={"Authorization": "Basic test-only-api-secret"}).status_code == 401
        assert client.get("/api/status", headers={"Authorization": "Bearer test-only-api-secret"}).status_code == 200


def test_remote_clients_require_configured_authentication(app):
    with TestClient(app, client=("198.51.100.8", 50000)) as remote:
        assert remote.get("/api/status").status_code == 401
        assert remote.get("/api/opportunities").status_code == 401
        assert remote.get("/health").status_code == 200


@pytest.mark.parametrize("origin", ["https://unrelated.example", "null", "https://testserver"])
def test_cross_origin_requests_are_rejected(client, origin):
    assert client.get("/api/status", headers={"Origin": origin}).status_code == 403


def test_same_origin_requests_allowed_and_security_headers_present(client):
    result = client.get("/api/status", headers={"Origin": "http://testserver"})
    assert result.status_code == 200
    assert result.headers["x-content-type-options"] == "nosniff"
    assert result.headers["cache-control"] == "no-store"
    response = client.get("/")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_shared_workflow_records_only_real_stages_and_preserves_unknowns(client):
    item = add(client)
    result = client.post("/api/runs", json={"opportunity_ids": [item["id"]]})
    assert result.status_code == 201
    run = result.json()
    assert run["engine"] == "langgraph"
    assert [event["stage"] for event in run["events"]] == ["validate", "evaluate", "prioritize", "independent_review"]
    assert run["items"][0]["decision"] == "review"
    assert run["items"][0]["estimated_net_krw"] is None
    assert all(not step["executable"] for step in run["items"][0]["steps"] if step["tool"] == "external_submission")
    assert client.get(f"/api/runs/{run['id']}").json() == run
    events = client.get(f"/api/runs/{run['id']}/events")
    assert events.status_code == 200
    assert "recorded_event_replay" in events.text
    assert events.text.count("event: stage") == 4
    assert client.get("/api/dashboard").json()["costs"]["call_count"] == 0


def test_missing_selected_item_returns_404_without_plan(client):
    add(client)
    result = client.post("/api/runs", json={"opportunity_ids": ["nonexistent-test-fixture"]})
    assert result.status_code == 404
    assert client.get("/api/runs").json() == []


def test_preparation_does_not_claim_or_record_external_execution(client):
    item = add(client)
    result = client.post(f"/api/opportunities/{item['id']}/checklist").json()
    assert result["status"] == "prepared"
    assert result["external_action_performed"] is False
    assert client.get("/api/outcomes").json() == []
    assert client.get(f"/api/opportunities/{item['id']}/deadline.ics").status_code == 409


def test_outcome_idempotency_unknown_currencies_and_unresolved_costs(client, app):
    first, second = add(client), add(client)
    received = (utcnow() - timedelta(days=1)).isoformat()
    request = {"opportunity_id": first["id"], "amount": "1.20", "currency": "USD", "kind": "income",
               "evidence_note": "TEST ONLY synthetic outcome fixture", "received_at": received, "idempotency_key": "test-only-usd-outcome"}
    first_result = client.post("/api/outcomes", json=request)
    repeated = client.post("/api/outcomes", json=request)
    assert first_result.status_code == repeated.status_code == 201
    assert first_result.json() == repeated.json()
    assert first_result.json()["verification"] == "user_reported"
    assert client.post("/api/outcomes", json=request | {"idempotency_key": "test-only-duplicate"}).status_code == 409
    assert client.post("/api/outcomes", json=request | {"opportunity_id": second["id"], "amount": "2.30", "currency": "EUR", "idempotency_key": "test-only-eur-outcome"}).status_code == 201
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["reported_outcomes_by_currency"] == {"USD": "1.20", "EUR": "2.30"}
    assert Decimal(dashboard["reported_net_krw"]) == 0
    assert "KRW" in dashboard["net_scope"]
    pending = app.state.store.reserve("test-run", "test-model", Decimal("3"), Decimal("100"), Decimal("100"))
    app.state.store.settle(pending, None, None, None)
    assert client.get("/api/dashboard").json()["reported_net_krw"] is None


def test_future_or_unknown_opportunity_outcomes_are_rejected(client):
    item = add(client)
    request = {"opportunity_id": item["id"], "amount": "1", "currency": "KRW", "kind": "income",
               "evidence_note": "TEST ONLY synthetic outcome fixture", "received_at": (utcnow() + timedelta(days=1)).isoformat(), "idempotency_key": "test-only-invalid"}
    assert client.post("/api/outcomes", json=request).status_code == 422
    request.update(opportunity_id="unknown-test-fixture", received_at=(utcnow() - timedelta(days=1)).isoformat())
    assert client.post("/api/outcomes", json=request).status_code == 404


def test_ocr_upload_is_bounded_and_no_raw_document_is_persisted(client, settings, monkeypatch):
    too_big = client.post("/api/documents/ocr", files={"file": ("test-only.png", b"x" * (5 * 1024 * 1024 + 1), "image/png")})
    assert too_big.status_code == 413
    bad = client.post("/api/documents/ocr", files={"file": ("test-only.png", b"not an image", "image/png")})
    assert bad.status_code == 200 and bad.json()["status"] == "error"
    monkeypatch.setattr("zero_agent.connectors.ocr.shutil.which", lambda _: None)
    image = io.BytesIO()
    with Image.new("RGB", (20, 20)) as blank:
        blank.save(image, format="PNG")
    response = client.post("/api/documents/ocr", files={"file": ("test-only-private.png", image.getvalue(), "image/png")})
    assert response.status_code == 200
    assert response.json()["status"] == "not_available"
    assert not list(settings.data_dir.rglob("*.png"))
    assert not list(settings.data_dir.rglob("*.jpg"))


def assessment(**changes):
    """Declared synthetic source/claims; no evidence of an actual paid activity."""
    return {
        "evidence_index": 0, "source_quote": "TEST ONLY 과업 보상 20,000원",
        "confirmed_against_source": True, "reward_amount": "20000",
        "payout_probability": "1", "probability_reason": "TEST ONLY 테스트 조건으로 확률 1을 입력함",
        "upfront_cost": "0", "fee": "0", "human_minutes": "5", "estimated_execution_cost_krw": "1",
        "eligibility": "eligible", "eligibility_reason": "TEST ONLY 가상 자격 조건을 충족하는 입력",
        "automation_permission": "allowed", "automation_reason": "TEST ONLY 가상 허용 조건을 입력함",
        **changes,
    }


def test_local_network_client_cannot_use_untrusted_host_for_dns_rebinding(app):
    with TestClient(app, base_url="http://unrelated.example", client=("127.0.0.1", 50000)) as local:
        response = local.get("/api/status", headers={"Origin": "http://unrelated.example"})
        assert response.status_code == 401


def test_human_assessment_reaches_conditional_ready_without_promoting_source_or_recording_money(client):
    item = add(client, summary="TEST ONLY 과업 보상 20,000원. 실제 공고나 지급 사실이 없는 합성 fixture.")
    result = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment())
    assert result.status_code == 200
    reviewed = result.json()
    assert reviewed["reward_basis"] == "source_stated"
    assert reviewed["source"] == "manual"
    assert reviewed["evidence"][0]["source_kind"] == "user_provided"
    assert reviewed["metadata"]["financial_facts_verified_by_service"] is False
    assert reviewed["metadata"]["human_assessment"]["confirmed_by"] == "user"
    assert reviewed["metadata"]["human_assessment"]["source_authenticity"] == "not_independently_verified"
    planned = client.post("/api/runs", json={"opportunity_ids": [item["id"]]}).json()
    assert planned["items"][0]["decision"] == "ready"
    assert Decimal(planned["items"][0]["estimated_net_krw"]) == Decimal("19999")
    assert client.get("/api/outcomes").json() == []
    assert client.get("/api/dashboard").json()["reported_outcomes_by_currency"] == {}


@pytest.mark.parametrize("changes", [
    {"source_quote": "TEST ONLY 원문에 없는 보상 20,000원"},
    {"reward_amount": "25000"},
    {"confirmed_against_source": False},
])
def test_assessment_rejects_unmatched_quote_amount_or_false_confirmation(client, changes):
    item = add(client, summary="TEST ONLY 과업 보상 20,000원")
    response = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment(**changes))
    assert response.status_code == 422
    persisted = client.get(f"/api/opportunities/{item['id']}").json()
    assert persisted["reward_basis"] == "unknown"
    assert "human_assessment" not in persisted["metadata"]


@pytest.mark.parametrize("missing_reason", ["probability_reason", "eligibility_reason", "automation_reason"])
def test_assessment_requires_claim_reasons(client, missing_reason):
    item = add(client, summary="TEST ONLY 과업 보상 20,000원")
    response = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment(**{missing_reason: ""}))
    assert response.status_code == 422


def test_assessment_unknown_probability_remains_unknown_and_unselected(client):
    item = add(client, summary="TEST ONLY 과업 보상 20,000원")
    response = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment(payout_probability=None, probability_reason=""))
    assert response.status_code == 200
    assert response.json()["payout_probability"] is None
    plan = client.post("/api/runs", json={"opportunity_ids": [item["id"]]}).json()
    assert plan["items"][0]["decision"] == "review"
    assert plan["items"][0]["estimated_net_krw"] is None


@pytest.mark.parametrize("quote,amount", [
    ("TEST ONLY 보상 2만원", "20000"),
    ("TEST ONLY 보상 2천원", "2000"),
    ("TEST ONLY 보상 1억원", "100000000"),
])
def test_assessment_checks_korean_monetary_unit_scales(client, quote, amount):
    item = add(client, summary=quote)
    response = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment(source_quote=quote, reward_amount=amount))
    assert response.status_code == 200
    assert Decimal(response.json()["reward_amount"]) == Decimal(amount)


def test_assessment_cannot_select_missing_evidence(client):
    item = add(client, summary="TEST ONLY 과업 보상 20,000원")
    response = client.post(f"/api/opportunities/{item['id']}/assessment", json=assessment(evidence_index=1))
    assert response.status_code == 422
