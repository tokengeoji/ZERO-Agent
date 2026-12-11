"""Synthetic transport fixtures only; no live grants, customers, or payouts."""

import asyncio

import httpx
import pytest

from zero_agent.connectors import GithubBountyConnector, Gov24Connector


def run(coro):
    return asyncio.run(coro)


def gov_record(**changes):
    record = {"서비스ID": "TEST-ONLY-001", "서비스명": "테스트 전용 가상 청년 지원", "지원내용": "실제 지급이 아닌 테스트용 레코드",
              "지원대상": "개별 심사 필요", "선정기준": None, "신청기한": "예산 소진 시까지", "신청방법": "기관 확인",
              "상세조회URL": "https://www.gov.kr/portal/rcvfvrSvc/dtlEx/TEST-ONLY-001", "소관기관명": "테스트 기관"}
    return record | changes


def github_record(**changes):
    record = {"id": 1, "title": "TEST ONLY $123 bounty fixture", "body": "Synthetic fixture: no actual paid task.",
              "html_url": "https://github.com/test-owner/test-repo/issues/1", "state": "open", "labels": [{"name": "bounty"}],
              "updated_at": "2026-01-01T00:00:00Z"}
    return record | changes


def test_unconfigured_government_source_makes_no_network_request():
    async def scenario():
        def unexpected(request):
            pytest.fail("unconfigured source must not call network")
        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
            gov = await Gov24Connector(client=client).fetch()
            assert gov.status == "not_configured"
            assert gov.opportunities == []
    run(scenario())


def test_gov_header_auth_evidence_and_unknowns():
    async def scenario():
        def respond(request):
            assert request.url.host == "api.odcloud.kr"
            assert request.headers["Authorization"] == "Infuser test-only-key"
            assert "serviceKey" not in request.url.params
            assert request.url.params["page"] == "2"
            return httpx.Response(200, json={"data": [gov_record()], "page": 2, "totalCount": 99})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            connector = Gov24Connector("test-only-key", client)
            first = await connector.fetch(keyword="청년", page=2)
            second = await connector.fetch(keyword="청년", page=2)
        assert first.status == "ok"
        item = first.opportunities[0]
        assert item.id == second.opportunities[0].id
        assert item.evidence[0].content_hash == second.opportunities[0].evidence[0].content_hash
        assert item.evidence[0].source_kind == "official_api"
        assert item.reward_amount is item.upfront_cost is item.fee is item.payout_probability is item.deadline is None
        assert item.eligibility == item.automation_permission == "unknown"
        assert item.metadata["deadline_text"] == "예산 소진 시까지"
        assert "페이지" in first.message
    run(scenario())


def test_page_filter_empty_is_honest_not_fallback_data():
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [gov_record()]}))) as client:
            result = await Gov24Connector("test-only-key", client).fetch(keyword="없는검색어")
        assert result.status == "ok" and not result.opportunities
        assert "받은 페이지에만" in result.message
    run(scenario())


@pytest.mark.parametrize("payload", [{}, {"data": None}, {"data": [None]}, {"data": [{"서비스명": "ID 누락"}]}])
def test_gov_malformed_contract_is_error(payload):
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
            result = await Gov24Connector("test-only-key", client).fetch()
        assert result.status == "error" and not result.opportunities
    run(scenario())


@pytest.mark.parametrize("status", [301, 401, 403, 429, 500])
def test_errors_never_expose_credentials_and_redirects_are_not_followed(status):
    calls = []
    async def scenario():
        def respond(request):
            calls.append(str(request.url))
            return httpx.Response(status, headers={"Location": "https://untrusted.example/steal"}, text="secret=test-only-secret")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as client:
            result = await Gov24Connector("test-only-secret", client).fetch()
        assert result.status == "error"
        assert "test-only-secret" not in result.model_dump_json()
        assert len(calls) == 1
    run(scenario())


def test_gov_empty_success_and_duplicate_identity():
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"data": []}))) as client:
            result = await Gov24Connector("test-only-key", client).fetch()
        assert result.status == "ok" and result.opportunities == []
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [gov_record(), gov_record()]}))) as client:
            result = await Gov24Connector("test-only-key", client).fetch()
        assert len(result.opportunities) == 1
    run(scenario())


def test_github_repos_scope_and_no_claimed_reward_from_title():
    async def scenario():
        def respond(request):
            assert request.url.host == "api.github.com"
            assert request.url.params["q"] == "is:issue is:open label:bounty repo:test-owner/test-repo"
            assert request.headers["Authorization"] == "Bearer test-only-token"
            return httpx.Response(200, json={"items": [github_record()], "incomplete_results": True, "total_count": 1})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            result = await GithubBountyConnector("test-only-token", ["test-owner/test-repo"], client).fetch()
        assert result.status == "ok"
        item = result.opportunities[0]
        assert item.kind == "bounty"
        assert item.reward_amount is None
        assert item.reward_basis == "unknown"
        assert item.automation_permission == "unknown"
        assert not item.metadata["bounty_verified"]
        assert "불완전" in result.message
    run(scenario())


async def test_direct_github_issue_matches_search_identity_and_ignores_unrelated_activity():
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "GET"
        if request.url.path == "/search/issues":
            return httpx.Response(200, json={"items": [github_record()]})
        assert str(request.url) == "https://api.github.com/repos/test-owner/test-repo/issues/1"
        assert "Authorization" not in request.headers
        return httpx.Response(200, json=github_record(comments=42, updated_at="2026-02-01T00:00:00Z"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        connector = GithubBountyConnector("synthetic-optional-test-key", client=client)
        search = await connector.fetch()
        direct = await connector.fetch_issue("https://github.com/test-owner/test-repo/issues/1")
    candidate, = direct.opportunities
    earlier, = search.opportunities
    assert len(calls) == 2
    assert candidate.id == earlier.id
    assert candidate.evidence[0].content_hash == earlier.evidence[0].content_hash
    assert candidate.evidence[0].source_kind == "public_api"
    assert candidate.reward_amount is candidate.deadline is None
    assert candidate.eligibility == "unknown"


async def test_direct_github_issue_requires_open_bounty():
    def respond(_request):
        return httpx.Response(200, json=github_record(state="closed"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await GithubBountyConnector(client=client).fetch_issue("https://github.com/test-owner/test-repo/issues/1")
    assert result.status == "ok" and result.opportunities == []


async def test_direct_github_issue_rejects_non_github_input_without_request():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("unexpected request"))) as client:
        result = await GithubBountyConnector(client=client).fetch_issue("https://example.org/test-owner/test-repo/issues/1")
    assert result.status == "error" and result.opportunities == []


def test_public_github_url_maps_to_exact_local_issue_identity():
    from zero_agent.connectors.github import github_issue_source_id

    assert github_issue_source_id("https://GitHub.com/Test-Owner/Test-Repo/issues/1") == "test-owner/test-repo/issues/1"
    for invalid in (
        "https://example.org/Test-Owner/Test-Repo/issues/1",
        "https://github.com/Test-Owner/Test-Repo/pull/1",
        "https://github.com/Test-Owner/Test-Repo/issues/1?token=test-only",
        "https://github.com/Test-Owner/Test-Repo/issues/1#issuecomment-1",
    ):
        assert github_issue_source_id(invalid) is None


def test_github_discovers_public_repositories_without_setup_or_token():
    async def scenario():
        def respond(request):
            assert request.url.params["q"] == "is:issue is:open label:bounty is:public"
            assert "Authorization" not in request.headers
            return httpx.Response(200, json={"items": [github_record(), github_record(
                html_url="https://github.com/another-test-owner/another-test-repo/issues/2") ]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            result = await GithubBountyConnector(client=client).fetch()
        assert result.status == "ok"
        assert {item.metadata["repository"] for item in result.opportunities} == {
            "test-owner/test-repo", "another-test-owner/another-test-repo"}
        assert all(item.metadata["discovery_scope"] == "public_github" for item in result.opportunities)
        assert all(item.reward_amount is None and item.automation_permission == "unknown" for item in result.opportunities)
    run(scenario())


@pytest.mark.parametrize("url", ["https://github.com.evil.example/a/b/issues/1", "https://github.com/a/b/issues/1?key=x",
                                 "http://github.com/a/b/issues/1", "https://github.com/a%20x/b/issues/1"])
def test_global_discovery_still_rejects_invalid_source_urls(url):
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(
                200, json={"items": [github_record(html_url=url)]}))) as client:
            result = await GithubBountyConnector(client=client).fetch()
        assert result.status == "error" and result.opportunities == []
    run(scenario())


def test_github_keywords_cannot_inject_query_or_expand_scope():
    async def scenario():
        def respond(request):
            assert "other/repo" not in request.url.params["q"]
            return httpx.Response(200, json={"items": [github_record()]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            result = await GithubBountyConnector(repos=["test-owner/test-repo"], client=client).fetch(keyword="repo:other/repo")
        assert result.status == "ok" and not result.opportunities
    run(scenario())


@pytest.mark.parametrize("repo", ["https://github.com/a/b", "a/b repo:private/secret", "a/../b", "a/..", "a", "a/b?token=x"])
def test_github_rejects_non_plain_repository_names(repo):
    with pytest.raises(ValueError):
        GithubBountyConnector(repos=[repo])


def test_github_rejects_provider_scope_mismatch():
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"items": [github_record(html_url="https://github.com/other/repo/issues/1")]}))) as client:
            result = await GithubBountyConnector(repos=["test-owner/test-repo"], client=client).fetch()
        assert result.status == "error" and result.opportunities == []
    run(scenario())


def test_github_closed_and_pr_records_are_not_opportunities():
    async def scenario():
        rows = [github_record(state="closed"), github_record(pull_request={}), github_record(labels=[{"name": "help wanted"}])]
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"items": rows}))) as client:
            result = await GithubBountyConnector(repos=["test-owner/test-repo"], client=client).fetch()
        assert result.status == "ok" and result.opportunities == []
        assert "3건" in result.message
    run(scenario())


@pytest.mark.parametrize("page,per_page", [(0, 20), (1, 101), (True, 20), (1, 0)])
def test_page_bounds(page, per_page):
    with pytest.raises(ValueError):
        run(Gov24Connector().fetch(page=page, per_page=per_page))
