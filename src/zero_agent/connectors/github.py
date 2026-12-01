"""Discover public bounty issues, optionally scoped to chosen repositories."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

import httpx

from zero_agent.models import ConnectorResult, Evidence, Opportunity, utcnow

from .service import ConnectorDataError, content_hash, failure_message, get_json, stable_id, text_field, validate_page

ENDPOINT = "https://api.github.com/search/issues"
REPO_PATTERN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}\Z")


class GithubBountyConnector:
    def __init__(self, token: str = "", repos: list[str] | None = None, client: httpx.AsyncClient | None = None):
        supplied = repos or []
        if len(supplied) > 10:
            raise ValueError("at most 10 repository names are allowed")
        normalized: list[str] = []
        for repo in supplied:
            value = repo.strip()
            if not REPO_PATTERN.fullmatch(value) or value.split("/")[1] in {".", ".."}:
                raise ValueError("repository must be a plain owner/name, not a URL or query")
            if value.casefold() not in {item.casefold() for item in normalized}:
                normalized.append(value)
        self._repos = normalized
        self._token = token.strip()
        self._client = client

    async def fetch(self, keyword: str = "", page: int = 1, per_page: int = 20) -> ConnectorResult:
        validate_page(page, per_page)
        if len(keyword) > 200:
            raise ValueError("keyword must be at most 200 characters")
        if page * per_page > 1000:
            raise ValueError("GitHub search supports at most the first 1000 results")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        scope = " ".join(f"repo:{repo}" for repo in self._repos) if self._repos else "is:public"
        query = "is:issue is:open label:bounty " + scope
        try:
            payload = await get_json(
                ENDPOINT, headers=headers,
                params={"q": query, "per_page": per_page, "page": page, "sort": "updated", "order": "desc"},
                client=self._client,
            )
            rows = payload.get("items")
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ConnectorDataError("items must be a bounded array")
            retrieved = utcnow()
            opportunities: list[Opportunity] = []
            allowlist = {repo.casefold() for repo in self._repos}
            seen: set[str] = set()
            skipped = 0
            for row in rows:
                if not isinstance(row, dict):
                    raise ConnectorDataError("items contains invalid records")
                if "pull_request" in row or row.get("state") != "open":
                    skipped += 1
                    continue
                title = text_field(row, "title", required=True)
                link = text_field(row, "html_url", required=True)
                parsed = urlsplit(link)
                parts = parsed.path.strip("/").split("/")
                if (parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or parsed.query
                    or parsed.fragment or len(parts) != 4 or parts[2] != "issues" or not parts[3].isdigit()
                    or not REPO_PATTERN.fullmatch("/".join(parts[:2]))
                    or parts[1] in {".", ".."}
                    or (allowlist and "/".join(parts[:2]).casefold() not in allowlist)):
                    raise ConnectorDataError("source is outside configured repositories")
                labels = row.get("labels")
                if not isinstance(labels, list):
                    raise ConnectorDataError("missing label list")
                names = [label.get("name", "") if isinstance(label, dict) else label for label in labels]
                if not any(isinstance(name, str) and name.casefold() == "bounty" for name in names):
                    skipped += 1
                    continue
                body = text_field(row, "body")
                if keyword.strip().casefold() not in f"{title}\n{body}".casefold():
                    continue
                source_id = "/".join(parts).casefold()
                if source_id in seen:
                    continue
                seen.add(source_id)
                opportunities.append(Opportunity(
                    id=stable_id("github", source_id), source="github", source_id=source_id,
                    kind="bounty", title=title[:300], summary=body[:12000], source_url=link,
                    evidence=[Evidence(url=link, title=title[:300], retrieved_at=retrieved,
                                       excerpt=body[:12000], source_kind="public_api", content_hash=content_hash(row))],
                    metadata={"repository": "/".join(parts[:2]), "issue_number": int(parts[3]),
                              "labels": [name for name in names if isinstance(name, str)],
                              "source_endpoint": ENDPOINT, "source_page": page,
                              "discovery_scope": "configured_repositories" if self._repos else "public_github",
                              "source_modified_at": text_field(row, "updated_at"),
                              "bounty_verified": False, "source_kind_note": "bounty 라벨은 지급 약속 또는 AI 사용 허가를 증명하지 않습니다."},
                    created_at=retrieved, updated_at=retrieved,
                ))
            incomplete = payload.get("incomplete_results") is True
            scope_label = "지정한 저장소" if self._repos else "공개 GitHub 저장소 전체 검색"
            message = (f"{scope_label}의 bounty 라벨 {page}페이지에서 {len(opportunities)}건을 가져왔습니다. "
                       "검색어는 받은 페이지에만 적용됩니다. 보상 금액·지급 가능성·AI 허용 여부는 미확인입니다.")
            if incomplete:
                message += " GitHub가 불완전한 검색 결과임을 알렸습니다."
            if skipped:
                message += f" 열려 있는 bounty 이슈 조건을 충족하지 않은 {skipped}건을 제외했습니다."
            return ConnectorResult(source="github", status="ok", opportunities=opportunities, fetched_at=retrieved, message=message)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            return ConnectorResult(source="github", status="error", message=failure_message(exc))
