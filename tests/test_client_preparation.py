"""Isolated protocol fixtures; none are live opportunities, users, payments or quality claims."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import httpx
import pytest

import zero_agent.client_preparation as client_module
from zero_agent.client_preparation import (
    MAX_CONTENT_BYTES,
    MAX_DATA_BYTES,
    ClientPreparationService,
)
from zero_agent.documents import AssistanceContent, ReviewContent
from zero_agent.intake import AssessmentRequest, IntakeService
from zero_agent.models import Evidence, Opportunity
from zero_agent.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "isolated-client-fixture.sqlite3")


@pytest.fixture
def opportunity(store):
    return store.upsert_opportunity(Opportunity(
        kind="grant", title="테스트용 장학 공고", summary="재학생이 신청할 수 있습니다.",
        source_url="https://example.org/test-only",
        evidence=[Evidence(
            url="https://example.org/test-only", title="테스트용 제출 안내",
            excerpt="재학증명서를 제출합니다. 실제 선정 여부는 확인되지 않았습니다.",
        )],
    ))


@pytest.fixture
def service(store):
    return ClientPreparationService(store)


def assistance(draft="[사용자 입력 필요] 재학 여부와 제출 서류를 확인합니다."):
    return AssistanceContent(
        summary="재학생 대상 테스트용 안내입니다.", checklist=["재학증명서를 준비하세요."],
        unknowns=["최종 선정 여부"], draft=draft,
        source_quotes=[{"source_id": "evidence-0", "quote": "재학증명서를 제출합니다."}],
    )


def review(verdict="pass", unsupported=None):
    return ReviewContent(
        verdict=verdict, reasons=["제시된 원문의 문구와 대조한 사용자 AI의 검토입니다."],
        unsupported_claims=unsupported or [],
        source_quotes=[{"source_id": "evidence-0", "quote": "재학증명서를 제출합니다."}],
    )


def saved(service, opportunity):
    request = service.prepare(opportunity.id)
    artifact = service.save(request["request_id"], assistance(), "isolated-draft-key")
    return request, artifact


@pytest.fixture
def evaluated_discovery(store, opportunity):
    snapshot = opportunity.model_copy(update={
        "id": "discovery-test-isolated",
        "source": "github",
        "source_id": "isolated-tests/grants/issues/1",
        "evidence": [opportunity.evidence[0].model_copy(update={
            "excerpt": "재학증명서를 제출합니다. 테스트 지원액 10,000원.",
            "source_kind": "public_api",
            "content_hash": "a" * 64,
        })],
        "metadata": {
            "source_page": 1, "source_page_size": 20, "source_modified_at": "fixture-v1",
            "source_endpoint": "https://api.github.com/search/issues",
            "discovery_scope": "public_github", "source_kind_note": "테스트용 공개 이슈 출처",
        },
    })
    store.upsert_opportunity(snapshot)
    assessment = IntakeService(store).assess(snapshot.id, AssessmentRequest(
        idempotency_key="test-only-assessment-10k",
        evidence_index=0, source_quote="테스트 지원액 10,000원.", confirmed_against_source=True,
        reward_amount="10000", eligibility="eligible", eligibility_reason="격리 테스트에서 확인한 자격입니다.",
    ))
    return snapshot, assessment


def test_public_issue_refresh_through_another_endpoint_reuses_preparation_and_review(
    service, store, evaluated_discovery,
):
    discovered, assessed = evaluated_discovery
    _, artifact = saved(service, discovered)
    pending_draft = service.prepare(discovered.id)
    pending_review = service.review_context(artifact["id"])
    fetched_at = discovered.updated_at + timedelta(minutes=5)
    refreshed = store.upsert_opportunity(discovered.model_copy(update={
        "created_at": fetched_at, "updated_at": fetched_at,
        "evidence": [discovered.evidence[0].model_copy(update={"retrieved_at": fetched_at})],
        "metadata": {
            **discovered.metadata, "source_page": None, "source_modified_at": "fixture-v2",
            "source_endpoint": "https://api.github.com/repos/isolated-tests/grants/issues/1",
            "discovery_scope": "public_github_issue",
        },
    }))

    assert refreshed.evidence[0].retrieved_at == fetched_at and refreshed.metadata["source_page"] is None
    assert refreshed.metadata["discovery_scope"] == "public_github_issue"
    assert str(refreshed.reward_amount) == assessed["reward_amount"]
    assert refreshed.eligibility == "eligible"
    assert refreshed.metadata["client_assessment"] == assessed["metadata"]["client_assessment"]
    references = service.prepare(discovered.id)["existing_artifacts"]
    assert [ref["id"] for ref in references] == [artifact["id"]]
    new_draft = service.save(pending_draft["request_id"], assistance(), "save-after-public-rediscovery")
    checked = service.save_review(pending_review["request_id"], review(), "review-after-public-rediscovery")
    assert new_draft["status"] == "needs_review" and checked["status"] == "client_reviewed"


@pytest.mark.parametrize(
    "changed_term", ["excerpt", "source_url", "reward_amount", "deadline", "evidence_digest", "source_kind_note"],
)
def test_material_public_source_change_hides_preparations_and_clears_previous_assessment(
    service, store, evaluated_discovery, changed_term,
):
    discovered, _ = evaluated_discovery
    _, artifact = saved(service, discovered)
    pending_draft = service.prepare(discovered.id)
    pending_review = service.review_context(artifact["id"])
    changes = {
        "excerpt": {"evidence": [discovered.evidence[0].model_copy(update={
            "excerpt": "재학증명서를 제출합니다. 테스트 지원액 20,000원.",
        })]},
        "source_url": {"source_url": "https://example.org/changed-test-source"},
        "reward_amount": {"reward_amount": "20000", "reward_basis": "source_stated"},
        "deadline": {"deadline": discovered.created_at + timedelta(days=3)},
        "evidence_digest": {"evidence": [discovered.evidence[0].model_copy(update={"content_hash": "b" * 64})]},
        "source_kind_note": {"metadata": {**discovered.metadata, "source_kind_note": "테스트 출처의 새 조건"}},
    }
    changed = Opportunity.model_validate({**discovered.model_dump(), **changes[changed_term]})
    refreshed = store.upsert_opportunity(changed)

    assert refreshed.eligibility == "unknown"
    assert "client_assessment" not in refreshed.metadata
    assert service.prepare(discovered.id)["existing_artifacts"] == []
    assert store.get("artifact", artifact["id"]) == artifact
    with pytest.raises(ValueError, match="원문 자료가 변경"):
        service.save(pending_draft["request_id"], assistance(), "save-after-material-source-change")
    with pytest.raises(ValueError, match="원문 자료가 변경"):
        service.save_review(pending_review["request_id"], review(), "review-after-material-source-change")


def test_existing_full_record_fingerprint_remains_usable_for_same_snapshot(
    service, store, opportunity, monkeypatch,
):
    with monkeypatch.context() as old_version:
        old_version.setattr(client_module, "opportunity_revision", lambda item: item.model_dump(mode="json"))
        _, artifact = saved(service, opportunity)
        pending = service.prepare(opportunity.id)
    assert [ref["id"] for ref in service.prepare(opportunity.id)["existing_artifacts"]] == [artifact["id"]]
    assert service.review_context(artifact["id"])["artifact_id"] == artifact["id"]
    assert service.save(pending["request_id"], assistance(), "save-pending-legacy-request")["status"] == "needs_review"
    assert len(store.list("artifact")) == 2


def test_entire_host_flow_needs_no_keys_and_never_calls_network_or_model(
    service, store, opportunity, monkeypatch,
):
    for name in ["LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL_CHEAP", "LLM_MODEL_STRONG"]:
        monkeypatch.delenv(name, raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("Host-AI preparation must not call network or a server model")

    monkeypatch.setattr(httpx.Client, "request", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "request", forbidden)
    original = store.get("opportunity", opportunity.id)
    request, artifact = saved(service, opportunity)
    context = service.review_context(artifact["id"])
    result = service.save_review(context["request_id"], review(), "isolated-review-key")

    assert request["next_tool"] == "save_client_preparation"
    assert context["next_tool"] == "save_client_review"
    assert context["CANDIDATE"] == assistance().model_dump(mode="json")
    assert context["DATA"] == request["DATA"]
    assert result["status"] == "client_reviewed"
    assert result["provenance"] == result["review_provenance"] == "mcp_client_supplied"
    assert result["independent_review_verified"] is False
    assert result["verification"]["factual_claims"] == "not_independently_verified"
    assert result["verification"]["payment"] == "not_verified"
    assert result["verification"]["external_submission"] == "not_executed"
    assert result["external_action_performed"] is False
    assert result["cost"] == {
        "server_model_calls": 0, "server_model_api_cost_krw": "0",
        "client_model_cost_krw": None, "client_model_cost_status": "unknown",
    }
    assert result["calls"] == [] and result["model_call_attempted"] is False
    assert store.get("opportunity", opportunity.id) == original
    assert store.outcomes() == []
    assert store.cost_summary()["call_count"] == 0


def test_context_redacts_credentials_identifiers_and_embedded_urls(service, store, opportunity):
    secret = "sk-test-secret-1234567890"
    changed = Opportunity.model_validate({**opportunity.model_dump(mode="json"),
        "summary": "테스트 안내: 문의 test-user@example.org, 010-1234-5678. "
                   f"API_KEY={secret} https://private.example.org/a?token=opaque-test-token",
        "source_url": "https://private.example.org/source?token=opaque-source-token",
        "metadata": {"raw_coupon": "test-private-coupon", "api_key": "opaque-metadata-secret"},
        "eligibility_reasons": ["GOV24_API_KEY=opaque-labelled-secret"],
    })
    store.upsert_opportunity(changed)
    context = service.prepare(opportunity.id)
    text = json.dumps(context, ensure_ascii=False)
    for private in [secret, "test-user@example.org", "010-1234-5678", "private.example.org",
                    "opaque-test-token", "opaque-source-token", "test-private-coupon",
                    "opaque-metadata-secret", "opaque-labelled-secret"]:
        assert private not in text
    assert "URL_REDACTED" in text and "SECRET_REDACTED" in text
    assert "metadata" not in context["DATA"]["opportunity"]
    assert "source_url" not in context["DATA"]["opportunity"]
    with store.connect() as conn:
        request = conn.execute("SELECT payload FROM client_preparation_requests").fetchone()[0]
    assert secret not in request and "opaque-metadata-secret" not in request


@pytest.mark.parametrize("text,secret", [
    ("Authorization: Bearer isolated_test_bearer", "isolated_test_bearer"),
    ('{"secret_key": "isolated_test_json_key"}', "isolated_test_json_key"),
    ("LANGFUSE_SECRET_KEY=isolated_test_named_key", "isolated_test_named_key"),
    ("token=isolated_test_token", "isolated_test_token"),
    ("Authorization: Basic aXNvbGF0ZWRfdGVzdF9jcmVkZW50aWFs", "aXNvbGF0ZWRfdGVzdF9jcmVkZW50aWFs"),
])
def test_embedded_auth_schemes_and_quoted_key_names_are_redacted(service, store, opportunity, text, secret):
    store.upsert_opportunity(opportunity.model_copy(update={"summary": text}))
    context = service.prepare(opportunity.id)
    assert secret not in json.dumps(context)
    assert "SECRET_REDACTED" in json.dumps(context)


def test_long_sources_are_bounded_and_omissions_are_disclosed(service, store, opportunity):
    changed = opportunity.model_copy(update={
        "summary": "테스트 원문입니다. " * 1000,
        "eligibility_reasons": ["테스트 조건 " * 100] * 15,
        "evidence": [Evidence(url="https://example.org/test-only", title=f"테스트 원문 {index}",
                              excerpt="가" * 12000) for index in range(20)],
    })
    store.upsert_opportunity(changed)
    context = service.prepare(opportunity.id)
    data = context["DATA"]
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    assert len(encoded) <= MAX_DATA_BYTES
    limits = data["context_limits"]
    assert limits["source_count_available"] == 21
    assert limits["source_count_included"] < 21
    assert limits["facts_were_truncated"] is True
    assert limits["truncated_source_ids"]
    assert all(len(source["text"]) <= 4000 for source in data["sources"])


@pytest.mark.parametrize("quote", [
    {"source_id": "evidence-0", "quote": "지원금이 이미 지급되었습니다."},
    {"source_id": "evidence-99", "quote": "재학증명서를 제출합니다."},
])
def test_invented_or_wrong_source_quote_is_rejected_without_artifact(service, store, opportunity, quote):
    context = service.prepare(opportunity.id)
    content = assistance().model_dump(mode="json")
    content["source_quotes"] = [quote]
    with pytest.raises(ValueError, match="원문과 일치"):
        service.save(context["request_id"], content, "invalid-quote-key")
    assert store.list("artifact") == [] and store.outcomes() == []


def test_source_revision_detects_changes_to_metadata_omitted_from_context(service, store, opportunity):
    context = service.prepare(opportunity.id)
    store.upsert_opportunity(opportunity.model_copy(update={"metadata": {"version": "changed-test-source"}}))
    with pytest.raises(ValueError, match="원문 자료가 변경"):
        service.save(context["request_id"], assistance(), "stale-source-key")
    assert store.list("artifact") == []


def test_request_expires_at_24_hours_in_utc(service, opportunity, monkeypatch):
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone(timedelta(hours=9)))
    monkeypatch.setattr(client_module, "utcnow", lambda: now)
    context = service.prepare(opportunity.id)
    assert datetime.fromisoformat(context["expires_at"]) == now + timedelta(hours=24)
    assert context["expires_at"].endswith("+00:00")
    monkeypatch.setattr(client_module, "utcnow", lambda: now + timedelta(hours=24))
    with pytest.raises(ValueError, match="24시간"):
        service.save(context["request_id"], assistance(), "expired-save-key")


def test_naive_or_malformed_expiry_fails_closed(service, store, opportunity):
    context = service.prepare(opportunity.id)
    with store.connect() as conn:
        conn.execute("UPDATE client_preparation_requests SET expires_at=? WHERE id=?", (
            "2099-01-01T00:00:00", context["request_id"],
        ))
    with pytest.raises(ValueError, match="유효기간을 확인"):
        service.save(context["request_id"], assistance(), "bad-expiry-key")


def test_same_request_same_key_same_payload_returns_original_result(service, store, opportunity):
    request, artifact = saved(service, opportunity)
    replay = service.save(request["request_id"], assistance(), "isolated-draft-key")
    assert replay == artifact
    assert len(store.list("artifact")) == 1


def test_context_offers_bounded_existing_artifacts_only_for_current_source_and_mode(service, store, opportunity):
    for index in range(6):
        context = service.prepare(opportunity.id)
        artifact = service.save(context["request_id"], assistance(), f"reuse-existing-{index}")
    context = service.prepare(opportunity.id)
    assert len(context["existing_artifacts"]) == 5
    assert context["existing_artifacts"][0] == {
        "id": artifact["id"], "status": "needs_review", "next_tool": "get_artifact",
    }
    assert service.prepare(opportunity.id, "checklist")["existing_artifacts"] == []
    store.upsert_opportunity(opportunity.model_copy(update={"summary": "변경된 테스트 원문"}))
    assert service.prepare(opportunity.id)["existing_artifacts"] == []


def test_key_reuse_with_different_payload_or_request_and_consumed_request_are_rejected(
    service, store, opportunity,
):
    request, artifact = saved(service, opportunity)
    with pytest.raises(ValueError, match="다른 요청 또는 내용"):
        service.save(request["request_id"], assistance("다른 테스트 초안"), "isolated-draft-key")
    another = service.prepare(opportunity.id)
    with pytest.raises(ValueError, match="다른 요청 또는 내용"):
        service.save(another["request_id"], assistance(), "isolated-draft-key")
    with pytest.raises(ValueError, match="이미 결과가 저장"):
        service.save(request["request_id"], assistance(), "different-save-key")
    assert store.get("artifact", artifact["id"]) == artifact


def test_concurrent_identical_saves_create_one_artifact(service, store, opportunity):
    context = service.prepare(opportunity.id)
    barrier = Barrier(4)

    def save_concurrently(_):
        barrier.wait(timeout=5)
        return service.save(context["request_id"], assistance(), "concurrent-save-key")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(save_concurrently, range(4)))
    assert all(result == results[0] for result in results)
    assert len(store.list("artifact")) == 1
    with store.connect() as conn:
        assert conn.execute("SELECT count(*) FROM client_preparation_receipts").fetchone()[0] == 1


def test_concurrent_conflicting_payloads_cannot_overwrite_the_winner(service, store, opportunity):
    context = service.prepare(opportunity.id)
    barrier = Barrier(2)

    def save_concurrently(index):
        barrier.wait(timeout=5)
        try:
            return service.save(context["request_id"], assistance(f"테스트 초안 {index}"), "collision-save-key")
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save_concurrently, range(2)))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1
    assert store.list("artifact") == winners


def test_idempotent_save_returns_original_even_after_review_source_change_and_expiry(
    service, store, opportunity, monkeypatch,
):
    request, initial = saved(service, opportunity)
    context = service.review_context(initial["id"])
    reviewed = service.save_review(context["request_id"], review(), "review-before-retry")
    store.upsert_opportunity(opportunity.model_copy(update={"summary": "원문 변경 테스트"}))
    monkeypatch.setattr(client_module, "utcnow", lambda: datetime(2099, 1, 1, tzinfo=timezone.utc))
    assert service.save(request["request_id"], assistance(), "isolated-draft-key") == initial
    assert service.save_review(context["request_id"], review(), "review-before-retry") == reviewed
    assert store.get("artifact", initial["id"])["status"] == "client_reviewed"


def test_review_rejects_changed_source_and_changed_candidate(service, store, opportunity):
    _, artifact = saved(service, opportunity)
    context = service.review_context(artifact["id"])
    changed = {**artifact, "content": assistance("수정된 테스트 초안").model_dump(mode="json")}
    store.put("artifact", artifact["id"], changed)
    with pytest.raises(ValueError, match="검토 대상 결과가 변경"):
        service.save_review(context["request_id"], review(), "stale-candidate-key")
    context = service.review_context(artifact["id"])
    store.upsert_opportunity(opportunity.model_copy(update={"summary": "원문 변경 테스트"}))
    with pytest.raises(ValueError, match="원문 자료가 변경"):
        service.save_review(context["request_id"], review(), "stale-review-source")
    with pytest.raises(ValueError, match="원문 자료가 변경"):
        service.review_context(artifact["id"])


def test_review_receipt_is_immutable_after_later_review(service, store, opportunity):
    _, artifact = saved(service, opportunity)
    first_context = service.review_context(artifact["id"])
    first = service.save_review(first_context["request_id"], review(), "first-review-key")
    second_context = service.review_context(artifact["id"])
    second = service.save_review(second_context["request_id"], review("revise"), "second-review-key")
    assert second["status"] == "needs_review"
    assert first["status"] == "client_reviewed"
    assert service.save_review(first_context["request_id"], review(), "first-review-key") == first
    assert store.get("artifact", artifact["id"]) == second


def test_parallel_review_contexts_cannot_overwrite_newer_review(service, store, opportunity):
    _, artifact = saved(service, opportunity)
    first = service.review_context(artifact["id"])
    second = service.review_context(artifact["id"])
    result = service.save_review(first["request_id"], review(), "first-version-key")
    with pytest.raises(ValueError, match="검토 대상 결과가 변경"):
        service.save_review(second["request_id"], review("revise"), "older-version-key")
    assert store.get("artifact", artifact["id"]) == result


def test_review_quotes_and_pass_consistency_are_checked(service, store, opportunity):
    _, artifact = saved(service, opportunity)
    context = service.review_context(artifact["id"])
    with pytest.raises(ValueError, match="근거 없는 주장"):
        service.save_review(context["request_id"], review("pass", ["확인되지 않은 지급 주장"]), "bad-pass-key")
    invalid = review().model_dump(mode="json")
    invalid["source_quotes"] = [{"source_id": "evidence-0", "quote": "원문에 없는 테스트 문구"}]
    with pytest.raises(ValueError, match="인용이 원문과 일치"):
        service.save_review(context["request_id"], invalid, "bad-review-quote")
    assert store.get("artifact", artifact["id"])["review"] is None


@pytest.mark.parametrize("verdict", ["revise", "blocked"])
def test_unresolved_review_keeps_needs_review_without_income(service, store, opportunity, verdict):
    _, artifact = saved(service, opportunity)
    context = service.review_context(artifact["id"])
    result = service.save_review(context["request_id"], review(verdict), f"test-{verdict}-key")
    assert result["status"] == "needs_review"
    assert result["independent_review_verified"] is False
    assert store.outcomes() == []


@pytest.mark.parametrize("secret", [
    "sk-test-client-secret-123456789", "API_KEY=opaque-client-secret",
    "https://private.example.org/test?token=opaque-client-secret", "010-1234-5678",
])
def test_sensitive_client_content_is_rejected_without_echo(service, store, opportunity, secret):
    context = service.prepare(opportunity.id)
    with pytest.raises(ValueError) as error:
        service.save(context["request_id"], assistance(secret), "secret-content-key")
    assert secret not in str(error.value)
    assert store.list("artifact") == []


def test_bad_schema_does_not_echo_secret_and_size_is_limited(service, store, opportunity):
    context = service.prepare(opportunity.id)
    secret = "sk-test-unexpected-secret-123456"
    bad = assistance().model_dump(mode="json")
    bad["secret_field"] = secret
    with pytest.raises(ValueError) as error:
        service.save(context["request_id"], bad, "bad-schema-key")
    assert secret not in str(error.value)
    huge = assistance().model_dump(mode="json")
    huge["checklist"] = ["가" * MAX_CONTENT_BYTES]
    with pytest.raises(ValueError, match="크기"):
        service.save(context["request_id"], huge, "too-large-key")
    assert store.list("artifact") == []


def test_mode_contract_and_request_types_are_enforced(service, store, opportunity):
    with pytest.raises(ValueError, match="모드"):
        service.prepare(opportunity.id, "payment")
    context = service.prepare(opportunity.id, "checklist")
    with pytest.raises(ValueError, match="모드"):
        service.save(context["request_id"], assistance(), "wrong-mode-key")
    result = service.save(context["request_id"], assistance(None), "correct-mode-key")
    assert result["content"]["draft"] is None
    unused = service.prepare(opportunity.id)
    with pytest.raises(ValueError, match="요청 종류"):
        service.save_review(unused["request_id"], review(), "wrong-purpose-key")


def test_artifact_and_idempotency_receipt_commit_as_one_transaction(service, store, opportunity):
    context = service.prepare(opportunity.id)
    with store.connect() as conn:
        conn.execute("""
            CREATE TRIGGER isolated_fail_receipt BEFORE INSERT ON client_preparation_receipts
            BEGIN SELECT RAISE(ABORT, 'isolated fixture storage failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError):
        service.save(context["request_id"], assistance(), "atomic-storage-key")
    assert store.list("artifact") == []
    with store.connect() as conn:
        conn.execute("DROP TRIGGER isolated_fail_receipt")
    artifact = service.save(context["request_id"], assistance(), "atomic-storage-key")
    assert store.list("artifact") == [artifact]


def test_unverified_client_claims_do_not_change_facts_or_record_financial_outcomes(service, store, opportunity):
    context = service.prepare(opportunity.id)
    before = store.get("opportunity", opportunity.id)
    content = assistance().model_dump(mode="json")
    content["summary"] = "테스트용으로 클라이언트가 주장한 선정 및 지급 완료 문구입니다."
    artifact = service.save(context["request_id"], content, "unverified-claims-key")
    assert artifact["provenance"] == "mcp_client_supplied"
    assert artifact["verification"]["factual_claims"] == "not_independently_verified"
    assert artifact["status"] == "needs_review"
    assert store.get("opportunity", opportunity.id) == before
    assert store.outcomes() == []
