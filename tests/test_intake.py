"""Synthetic local MCP intake tests, not actual public offers or received income."""
import base64
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

import pytest
from PIL import Image
from pydantic import ValidationError

from zero_agent.client_preparation import ClientPreparationService
from zero_agent.connectors.ocr import MAX_IMAGE_BYTES, OcrResult
from zero_agent.engine import Planner
from zero_agent.intake import AssessmentRequest, IntakeService, OpportunityInput
from zero_agent.models import Evidence, Opportunity, OutcomeRequest, RunRequest, utcnow
from zero_agent.store import Store


@pytest.fixture
def service(tmp_path):
    return IntakeService(Store(tmp_path / 'intake.sqlite3'))


def request(**changes):
    return OpportunityInput.model_validate({
        'kind': 'bounty', 'title': 'TEST ONLY 수동 입력',
        'source_url': 'https://example.org/synthetic-test-only',
        'summary': 'TEST ONLY 과업 보상 20,000원. 실제 공고나 지급 사실이 없는 합성 fixture.',
        'idempotency_key': 'test-only-intake-key', **changes,
    })


def assessment(**changes):
    return AssessmentRequest.model_validate({
        'idempotency_key': 'test-only-assessment-key',
        'evidence_index': 0, 'source_quote': 'TEST ONLY 과업 보상 20,000원',
        'confirmed_against_source': True, 'reward_amount': '20000', **changes,
    })


def test_manual_intake_preserves_unknowns_and_never_impersonates_api(service):
    item = service.add(request())
    assert item['source'] == 'manual' and item['source_id'] == item['id']
    assert item['reward_amount'] is None and item['reward_basis'] == 'unknown'
    assert item['payout_probability'] is None and item['upfront_cost'] is None
    assert item['eligibility'] == 'unknown' and item['automation_permission'] == 'unknown'
    assert item['metadata']['financial_facts_verified_by_service'] is False
    assert item['evidence'][0]['source_kind'] == 'user_provided'
    assert service.list_outcomes() == []
    plan = Planner().run(service.store.opportunities(), RunRequest())
    assert plan.items[0].decision == 'review'
    assert plan.items[0].estimated_net_krw is None


@pytest.mark.parametrize('extra', [
    {'source': 'gov24'}, {'id': 'forged-id'}, {'reward_basis': 'confirmed'},
    {'metadata': {'verified': True}}, {'payout_probability': '1'}, {'eligibility': 'eligible'},
    {'evidence': [{'url': 'https://example.org', 'title': 'TEST ONLY', 'source_kind': 'official_api'}]},
])
def test_source_and_verification_fields_are_not_caller_controlled(extra):
    with pytest.raises(ValidationError):
        request(**extra)


def test_user_entered_amount_does_not_become_confirmed(service):
    result = service.add(request(reward_amount='20000'))
    assert result['reward_basis'] == 'user_reported'
    assert result['reward_amount'] == '20000'
    assert result['payout_probability'] is None


def test_private_text_is_redacted_before_persistence_and_response(service):
    result = service.add(request(summary='TEST ONLY test@example.org 010-1234-5678 API_KEY=unit-private-fixture'))
    serialized = json.dumps(result)
    raw = service.store.path.read_bytes()
    for secret in ['test@example.org', '010-1234-5678', 'unit-private-fixture']:
        assert secret not in serialized and secret.encode() not in raw
    assert result['evidence'][0]['excerpt'] == result['summary']


@pytest.mark.parametrize('url', [
    'https://user:pass@example.org/source', 'https://example.org/source?api_key=test-only-secret',
    'https://example.org/source?serviceKey=test-only-secret',
    'https://example.org/source?X-Amz-Signature=test-only-secret',
    'https://example.org/source?X-Amz-Credential=test-only-secret',
    'https://example.org/source?sig=test-only-secret',
    'https://example.org/source?X-Goog-Signature=test-only-secret',
    'https://example.org/source#access_token=test-only-secret',
    'https://example.org/source#/auth?refresh_token=test-only-secret',
    'https://example.org/source#state=test-only;id_token=test-only-secret',
    'https://example.org/source?%58-Amz-Signature=test-only-secret',
])
def test_source_urls_cannot_contain_credentials_or_known_signatures(url):
    with pytest.raises(ValidationError):
        request(source_url=url)


@pytest.mark.parametrize('url', [
    'https://example.org/source?programId=123&page=2#eligibility',
    'https://example.org/source#/program?category=grant',
])
def test_public_source_urls_keep_normal_queries_and_fragments(service, url):
    result = service.add(request(source_url=url))
    assert result['source_url'] == url


def test_evidence_urls_apply_the_same_credential_boundary():
    with pytest.raises(ValidationError):
        request(evidence=[{'url': 'https://example.org/source?sig=test-only-secret', 'title': 'TEST ONLY'}])


def test_add_retry_and_concurrent_requests_create_exactly_one_source(service):
    req = request()
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: service.add(req), range(12)))
    assert all(item == results[0] for item in results)
    assert len(service.store.opportunities()) == 1
    with pytest.raises(ValueError, match='멱등'):
        service.add(request(title='Different test-only request'))


def test_add_rolls_back_if_receipt_write_fails(service, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('test-only storage interruption')
    monkeypatch.setattr(service, '_save_receipt', fail)
    with pytest.raises(RuntimeError):
        service.add(request())
    assert service.store.opportunities() == []
    with service.store.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM source_index').fetchone()[0] == 0


def test_deadline_requires_timezone():
    with pytest.raises(ValidationError):
        request(deadline='2026-12-10T12:00:00')


def test_assessment_records_client_claims_without_human_or_money_verification(service):
    item = service.add(request())
    reviewed = service.assess(item['id'], assessment(
        payout_probability='1', probability_reason='TEST ONLY isolated test assumption',
        upfront_cost='0', fee='0', human_minutes='5', estimated_execution_cost_krw='1',
        eligibility='eligible', eligibility_reason='TEST ONLY manually supplied reason',
        automation_permission='allowed', automation_reason='TEST ONLY explicit test reason',
    ))
    assert reviewed['reward_basis'] == 'source_stated'
    assert reviewed['source'] == 'manual' and reviewed['evidence'][0]['source_kind'] == 'user_provided'
    assert reviewed['metadata']['financial_facts_verified_by_service'] is False
    client_assessment = reviewed['metadata']['client_assessment']
    assert client_assessment['provenance'] == 'mcp_client_supplied'
    assert client_assessment['user_confirmation'] == 'client_declared'
    assert client_assessment['human_confirmation_verified'] is False
    assert client_assessment['source_authenticity'] == 'not_independently_verified'
    assert 'confirmed_by' not in client_assessment
    assert 'human_assessment' not in reviewed['metadata']
    assert service.store.list('assessment')[0]['assessment'] == client_assessment
    plan = Planner().run(service.store.opportunities(), RunRequest())
    assert plan.items[0].decision == 'ready'
    assert plan.items[0].estimated_net_krw == Decimal('19999')
    assert service.list_outcomes() == []


def test_new_client_assessment_preserves_legacy_human_assessment_without_reconfirming(service):
    item = service.add(request())
    legacy_assessment = {
        'confirmed_by': 'user', 'assessed_at': '2026-01-01T00:00:00+00:00',
        'quote': 'TEST ONLY legacy declaration, not a new human confirmation',
    }
    item['metadata']['human_assessment'] = legacy_assessment
    service.store.upsert_opportunity(Opportunity.model_validate(item))

    reviewed = service.assess(item['id'], assessment())

    assert reviewed['metadata']['human_assessment'] == legacy_assessment
    assert reviewed['metadata']['client_assessment']['provenance'] == 'mcp_client_supplied'
    assert reviewed['metadata']['client_assessment']['human_confirmation_verified'] is False
    persisted = service.store.get('opportunity', item['id'])
    assert persisted['metadata']['human_assessment'] == legacy_assessment
    assert persisted['metadata']['client_assessment'] == reviewed['metadata']['client_assessment']


@pytest.mark.parametrize('changes', [
    {'source_quote': 'TEST ONLY invented amount 20,000원'}, {'reward_amount': '25000'},
    {'evidence_index': 1}, {'payout_probability': '1'}, {'eligibility': 'eligible'},
    {'automation_permission': 'allowed'},
])
def test_assessment_rejects_missing_evidence_and_unsupported_claims(service, changes):
    original = service.add(request())
    with pytest.raises(ValueError):
        service.assess(original['id'], assessment(**changes))
    assert service.store.get('opportunity', original['id']) == original
    assert service.store.list('assessment') == []


@pytest.mark.parametrize('quote,amount,currency', [
    ('TEST ONLY 보상 2만원', '20000', 'KRW'), ('TEST ONLY 보상 2천원', '2000', 'KRW'),
    ('TEST ONLY 보상 1억원', '100000000', 'KRW'), ('TEST ONLY 보상 1.5만 원', '15000', 'KRW'),
    ('TEST ONLY reward $20', '20', 'USD'), ('TEST ONLY reward USD 20', '20', 'USD'),
    ('TEST ONLY reward 20 USD', '20', 'USD'), ('TEST ONLY reward €20', '20', 'EUR'),
])
def test_only_explicit_currency_amounts_can_support_assessment(service, quote, amount, currency):
    item = service.add(request(summary=quote, currency=currency))
    result = service.assess(item['id'], assessment(source_quote=quote, reward_amount=amount))
    assert Decimal(result['reward_amount']) == Decimal(amount)
    assert result['payout_probability'] is None
    assert result['eligibility'] == 'unknown'


@pytest.mark.parametrize('quote,amount,currency', [
    ('TEST ONLY 20 tasks, reward unknown', '20', 'USD'),
    ('TEST ONLY reward $20', '20', 'KRW'),
    ('TEST ONLY 20명 모집, 보상 5,000원', '20', 'KRW'),
])
def test_counts_or_other_currencies_cannot_be_used_as_reward(service, quote, amount, currency):
    item = service.add(request(summary=quote, currency=currency))
    with pytest.raises(ValueError, match='통화'):
        service.assess(item['id'], assessment(source_quote=quote, reward_amount=amount))


def test_assessment_retries_are_atomic_and_bound_to_opportunity(service):
    item = service.add(request())
    req = assessment()
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: service.assess(item['id'], req), range(10)))
    assert all(result == results[0] for result in results)
    assert len(service.store.list('assessment')) == 1
    another = service.add(request(idempotency_key='test-only-second-intake'))
    with pytest.raises(ValueError, match='멱등'):
        service.assess(another['id'], req)


def test_assessment_changes_source_version_and_invalidates_previous_context(service):
    item = service.add(request())
    prepared = ClientPreparationService(service.store).prepare(item['id'])
    service.assess(item['id'], assessment())
    source = prepared['DATA']['sources'][0]
    candidate = {'summary': 'TEST ONLY stale context', 'checklist': ['TEST ONLY source comparison'],
                 'unknowns': ['No real payment'], 'draft': 'TEST ONLY document',
                 'source_quotes': [{'source_id': source['source_id'], 'quote': source['text'][:20]}]}
    with pytest.raises(ValueError, match='변경'):
        ClientPreparationService(service.store).save(prepared['request_id'], candidate, 'test-only-stale-document')


def test_assessment_of_public_api_source_preserves_that_source_kind(service):
    opportunity = Opportunity(kind='bounty', title='TEST ONLY API fixture', source='github', source_id='test-only',
        source_url='https://example.org', evidence=[Evidence(url='https://example.org', title='TEST ONLY',
        excerpt='TEST ONLY 과업 보상 20,000원', source_kind='public_api')])
    service.store.upsert_opportunity(opportunity)
    result = service.assess(opportunity.id, assessment())
    assert result['source'] == 'github' and result['evidence'][0]['source_kind'] == 'public_api'
    assert result['metadata']['financial_facts_verified_by_service'] is False


def outcome(item_id, **changes):
    return OutcomeRequest.model_validate({
        'opportunity_id': item_id, 'amount': '1234.56', 'currency': 'KRW', 'kind': 'income',
        'evidence_note': 'TEST ONLY synthetic receipt, no real income.',
        'received_at': (utcnow() - timedelta(hours=1)).isoformat(), 'idempotency_key': 'test-only-outcome-key',
        **changes,
    })


def test_outcome_requires_existing_source_and_preserves_user_reported_provenance(service):
    with pytest.raises(ValueError, match='항목'):
        service.record_outcome(outcome('missing'))
    item = service.add(request())
    req = outcome(item['id'])
    result = service.record_outcome(req)
    assert result['verification'] == 'user_reported'
    assert result['request']['amount'] == '1234.56'
    assert service.record_outcome(req) == result
    assert service.list_outcomes() == [result]
    with pytest.raises(ValueError):
        service.record_outcome(outcome(item['id'], idempotency_key='test-only-second-receipt'))
    assert service.store.get('opportunity', item['id']) == item


def test_future_or_invalid_outcomes_are_not_recorded(service):
    item = service.add(request())
    with pytest.raises(ValidationError):
        outcome(item['id'], received_at=utcnow() + timedelta(hours=1))
    with pytest.raises(ValidationError):
        outcome(item['id'], amount='NaN')
    assert service.list_outcomes() == []


def image_bytes():
    buffer = io.BytesIO()
    with Image.new('RGB', (20, 20), 'white') as image:
        image.save(buffer, format='PNG')
    return buffer.getvalue()


@pytest.mark.parametrize('value', ['', 'https://example.org/image.png', '/tmp/private.png',
                                  'data:image/png;base64,eA==', 'eA==\n', 'not base64!'])
def test_ocr_requires_strict_base64_without_files_or_urls(service, value):
    with pytest.raises(ValueError):
        service.process_ocr(value)


def test_ocr_rejects_large_input_before_engine(service, monkeypatch):
    def unexpected(*args):
        raise AssertionError('OCR must not run for overlarge payload')
    monkeypatch.setattr('zero_agent.intake.extract_redacted_text', unexpected)
    with pytest.raises(ValueError, match='5 MiB'):
        service.process_ocr(base64.b64encode(b'x' * (MAX_IMAGE_BYTES + 1)).decode())


def test_ocr_returns_missing_engine_without_invented_text_or_image_persistence(service, monkeypatch):
    monkeypatch.setattr('zero_agent.connectors.ocr.shutil.which', lambda _: None)
    result = service.process_ocr(base64.b64encode(image_bytes()).decode())
    assert result['status'] == 'not_available' and result['text'] == ''
    assert result['raw_image_persisted'] is False and result['external_model_called'] is False
    assert not list(service.store.path.parent.glob('*.png'))
    assert service.store.opportunities() == []


def test_ocr_result_additionally_masks_credentials_without_storing_source(service, monkeypatch):
    calls = []
    def extract(raw, language):
        calls.append((raw, language))
        return OcrResult(status='ok', text='TEST ONLY API_KEY=unit-private-secret 20,000원')
    monkeypatch.setattr('zero_agent.intake.extract_redacted_text', extract)
    image = image_bytes()
    result = service.process_ocr(base64.b64encode(image).decode(), language='eng')
    assert calls == [(image, 'eng')]
    assert 'unit-private-secret' not in json.dumps(result)
    assert '20,000원' in result['text']
    assert service.store.list('artifact') == []


@pytest.mark.parametrize('quote,currency', [('TEST ONLY -₩20', 'KRW'), ('TEST ONLY -$20', 'USD')])
def test_negative_amounts_cannot_be_reinterpreted_as_positive(service, quote, currency):
    item = service.add(request(summary=quote, currency=currency))
    with pytest.raises(ValueError, match='통화'):
        service.assess(item['id'], assessment(source_quote=quote, reward_amount='20'))


def test_assessment_rolls_back_source_and_history_if_receipt_fails(service, monkeypatch):
    original = service.add(request())
    def fail(*args, **kwargs):
        raise RuntimeError('test-only storage interruption')
    monkeypatch.setattr(service, '_save_receipt', fail)
    with pytest.raises(RuntimeError):
        service.assess(original['id'], assessment())
    assert service.store.get('opportunity', original['id']) == original
    assert service.store.list('assessment') == []


def test_initial_intake_receipt_stays_stable_after_later_assessment(service):
    req = request()
    original = service.add(req)
    updated = service.assess(original['id'], assessment())
    assert service.add(req) == original
    assert service.store.get('opportunity', original['id']) == updated


@pytest.mark.parametrize('quote,amount,currency', [
    ('TEST ONLY 1억2천원', '2000', 'KRW'), ('TEST ONLY 1억 2천원', '2000', 'KRW'),
    ('TEST ONLY ₩1억2천', '1', 'KRW'), ('TEST ONLY USD 1 million', '1', 'USD'),
    ('TEST ONLY - ₩20', '20', 'KRW'),
])
def test_ambiguous_or_composite_amount_is_not_partially_accepted(service, quote, amount, currency):
    item = service.add(request(summary=quote, currency=currency))
    with pytest.raises(ValueError, match='통화'):
        service.assess(item['id'], assessment(source_quote=quote, reward_amount=amount))
