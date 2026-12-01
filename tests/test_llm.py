"""Protocol fixtures only: no live API calls, earnings, or measured model-quality claims."""

import json
from decimal import Decimal

import httpx
import pytest

from zero_agent.config import Settings
from zero_agent.llm import LlmService
from zero_agent.models import Evidence, Opportunity
from zero_agent.observability import Telemetry
from zero_agent.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.sqlite3")


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None, data_dir=tmp_path, llm_api_key="test-key-not-live",
        llm_base_url="https://llm.example.org/v1", llm_model_cheap="test-cheap",
        llm_model_strong="test-strong", llm_cheap_input_usd_per_million="1",
        llm_cheap_output_usd_per_million="2", llm_strong_input_usd_per_million="3",
        llm_strong_output_usd_per_million="6", usd_krw="1000",
        llm_run_budget_krw="1000", llm_daily_budget_krw="10000",
        langfuse_public_key="", langfuse_secret_key="",
    )


@pytest.fixture
def opportunity():
    return Opportunity(
        kind="grant", title="테스트용 공고", summary="재학생이 신청할 수 있습니다.",
        source_url="https://example.org/program",
        evidence=[Evidence(url="https://example.org/program", title="테스트용 공고",
                           excerpt="재학생이 신청할 수 있습니다. 재학증명서를 제출합니다.")],
    )


def assistance(draft=None):
    return {"summary": "재학생 대상의 테스트용 안내입니다.",
            "checklist": ["재학 여부와 실제 공고를 확인하세요."], "unknowns": ["최종 선정 여부"],
            "draft": draft, "source_quotes": [{"source_id": "evidence-0", "quote": "재학증명서를 제출합니다."}]}


def review(verdict="pass", unsupported=None):
    return {"verdict": verdict, "reasons": ["원문과 대조했습니다."],
            "unsupported_claims": unsupported or [],
            "source_quotes": [{"source_id": "evidence-0", "quote": "재학증명서를 제출합니다."}]}


def response(content, *, usage=True, finish="stop"):
    value = {"choices": [{"finish_reason": finish, "message": {"content": json.dumps(content, ensure_ascii=False)}}]}
    if usage:
        value["usage"] = {"prompt_tokens": 100, "completion_tokens": 50}
    return httpx.Response(200, json=value)


async def test_unconfigured_never_calls_provider(store, opportunity):
    async def reject(request):
        pytest.fail("Provider must not be called without configuration")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        result = await LlmService(Settings(_env_file=None), store, client).assist(opportunity)
    assert result["status"] == "not_configured"
    assert result["content"] is None
    assert store.cost_summary()["call_count"] == 0


@pytest.mark.parametrize("field,value", [
    ("llm_cheap_input_usd_per_million", None), ("usd_krw", None),
    ("llm_base_url", "http://llm.example.org/v1"),
    ("llm_base_url", "https://user:password@llm.example.org/v1"),
])
async def test_missing_pricing_and_insecure_endpoint_prevent_requests(settings, store, opportunity, field, value):
    settings = settings.model_copy(update={field: value})
    async def reject(request):
        pytest.fail("Unpriced or insecure requests must not leave the application")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    assert result["status"] == "not_configured"
    assert store.cost_summary()["call_count"] == 0


async def test_checklist_routes_cheap_and_cache_avoids_new_cost(settings, store, opportunity):
    requests = []
    async def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        assert payload["model"] == "test-cheap"
        assert payload["max_completion_tokens"] == settings.llm_max_output_tokens
        assert "tools" not in payload
        assert request.url == "https://llm.example.org/v1/chat/completions"
        return response(assistance())

    before = opportunity.model_dump(mode="json")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = LlmService(settings, store, client)
        first = await service.assist(opportunity)
        second = await service.assist(opportunity)
    assert first["status"] == "completed"
    assert second["cache_hit"] is True
    assert second["calls"] == []
    assert len(requests) == 1
    assert opportunity.model_dump(mode="json") == before
    assert Decimal(store.cost_summary()["measured_cost_krw"]) == Decimal("0.2")


async def test_source_change_invalidates_cache(settings, store, opportunity):
    count = 0
    async def handler(request):
        nonlocal count
        count += 1
        return response(assistance())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = LlmService(settings, store, client)
        await service.assist(opportunity)
        changed = opportunity.model_copy(update={"summary": "조건이 변경되었습니다."})
        output = await service.assist(changed)
    assert count == 2
    assert output["cache_hit"] is False


async def test_draft_has_separate_review_call_and_cost(settings, store, opportunity):
    requests = []
    async def handler(request):
        payload = json.loads(request.content)
        requests.append(payload)
        return response(assistance("재학증명서를 첨부할 예정입니다. [사용자 입력 필요]")) if len(requests) == 1 else response(review())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await LlmService(settings, store, client).assist(opportunity, "draft")
    assert result["status"] == "completed"
    assert result["review"]["verdict"] == "pass"
    assert len(requests) == 2
    assert all(item["model"] == "test-strong" for item in requests)
    assert requests[0]["messages"][0]["content"] != requests[1]["messages"][0]["content"]
    assert "CANDIDATE" in json.loads(requests[1]["messages"][1]["content"])
    calls = store.cost_summary()["recent_calls"]
    assert len({item["run_id"] for item in calls}) == 1
    assert Decimal(store.cost_summary()["measured_cost_krw"]) == Decimal("1.2")


async def test_reviewer_rejection_is_not_cached_or_reported_complete(settings, store, opportunity):
    count = 0
    async def handler(request):
        nonlocal count
        count += 1
        return response(assistance("[사용자 입력 필요]")) if count % 2 else response(review("revise", ["자격 미확인"]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = LlmService(settings, store, client)
        first = await service.assist(opportunity, "draft")
        second = await service.assist(opportunity, "draft")
    assert first["status"] == "needs_review"
    assert second["cache_hit"] is False
    assert count == 4


async def test_fabricated_quote_is_rejected_but_provider_usage_is_accounted(settings, store, opportunity):
    bad = assistance()
    bad["source_quotes"][0]["quote"] = "당신은 무조건 100만 원을 받습니다."
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response(bad))) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    assert result["status"] == "needs_review"
    assert result["content"] is None
    assert Decimal(store.cost_summary()["measured_cost_krw"]) == Decimal("0.2")


async def test_zero_budget_blocks_before_network(settings, store, opportunity):
    settings = settings.model_copy(update={"llm_run_budget_krw": Decimal("0")})
    async def reject(request):
        pytest.fail("Budget must be checked before sending request")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    assert result["status"] == "budget_exceeded"
    assert store.cost_summary()["call_count"] == 0


@pytest.mark.parametrize("failure", ["timeout", "http", "missing_usage", "invalid_usage"])
async def test_unknown_cost_reservation_is_retained(settings, store, opportunity, failure):
    async def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("contains no user-facing provider payload", request=request)
        if failure == "http":
            return httpx.Response(429, json={"error": "secret text should never be echoed"})
        if failure == "invalid_usage":
            result = response(assistance()).json()
            result["usage"]["prompt_tokens"] = True
            return httpx.Response(200, json=result)
        return response(assistance(), usage=False)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    summary = store.cost_summary()
    assert result["status"] in {"error", "needs_review"}
    assert summary["call_count"] == summary["unknown_cost_calls"] == 1
    assert Decimal(summary["unresolved_reservations_krw"]) > 0
    assert "secret text" not in json.dumps(result)


async def test_redirect_does_not_forward_api_key(settings, store, opportunity):
    calls = []
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(307, headers={"Location": "https://attacker.example.org/collect"})

    # The supplied client follows redirects by default; the call itself must override that setting.
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    assert result["status"] == "error"
    assert calls == ["https://llm.example.org/v1/chat/completions"]


async def test_source_identifiers_are_redacted_before_provider(settings, store, opportunity):
    opportunity.summary = "연락처 010-1234-5678, email test@example.com, 쿠폰번호 1234567890123456"
    opportunity.metadata["secret"] = "must-never-be-sent"
    seen = []
    def handler(request):
        seen.append(request.content.decode())
        return response(assistance())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await LlmService(settings, store, client).assist(opportunity)
    assert seen
    assert all(value not in seen[0] for value in ["010-1234-5678", "test@example.com", "1234567890123456", "must-never-be-sent"])


@pytest.mark.parametrize("output", [[], {"unexpected": "schema mismatch"}, "not json"])
async def test_invalid_output_is_not_success_and_still_charged(settings, store, opportunity, output):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response(output))) as client:
        result = await LlmService(settings, store, client).assist(opportunity)
    assert result["status"] == "needs_review"
    assert result["content"] is None
    assert Decimal(store.cost_summary()["measured_cost_krw"]) == Decimal("0.2")


def test_telemetry_accepts_only_metadata(settings):
    records = []
    class Span:
        def end(self):
            pass

    class Client:
        def start_observation(self, **kwargs):
            records.append(kwargs)
            return Span()

    telemetry = Telemetry(settings)
    telemetry._client = Client()
    telemetry.record(run_id="opaque-run", model="test-cheap", stage="checklist", status="content_received",
                     input_tokens=10, output_tokens=5, cost_usd=Decimal("0.01"), latency_ms=20)
    assert "input" not in records[0]
    assert "output" not in records[0]
    assert records[0]["metadata"]["content_collection"] is False
    assert records[0]["usage_details"] == {"input": 10, "output": 5}
