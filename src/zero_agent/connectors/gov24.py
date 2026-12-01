"""대한민국 공공서비스(혜택) 정보 v3. Read only; no eligibility claims."""

from __future__ import annotations

import httpx

from zero_agent.models import ConnectorResult, Evidence, Opportunity, utcnow

from .service import ConnectorDataError, content_hash, failure_message, get_json, public_url, stable_id, text_field, validate_page

ENDPOINT = "https://api.odcloud.kr/api/gov24/v3/serviceList"
CATALOG_URL = "https://www.data.go.kr/data/15113968/openapi.do"
FIELDS = ("서비스목적요약", "지원내용", "지원대상", "선정기준", "신청방법", "신청기한", "소관기관명")


class Gov24Connector:
    def __init__(self, api_key: str = "", client: httpx.AsyncClient | None = None):
        self._api_key = api_key.strip()
        self._client = client

    async def fetch(self, keyword: str = "", page: int = 1, per_page: int = 20) -> ConnectorResult:
        validate_page(page, per_page)
        if len(keyword) > 200:
            raise ValueError("keyword must be at most 200 characters")
        if not self._api_key:
            return ConnectorResult(source="gov24", status="not_configured", message="GOV24_API_KEY가 없습니다. 실제 데이터를 가져오지 않았습니다.")
        try:
            payload = await get_json(
                ENDPOINT,
                headers={"Authorization": f"Infuser {self._api_key}", "Accept": "application/json"},
                params={"page": page, "perPage": per_page, "returnType": "JSON"},
                client=self._client,
            )
            rows = payload.get("data")
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ConnectorDataError("data must be a bounded array")
            if any(not isinstance(row, dict) for row in rows):
                raise ConnectorDataError("data contains invalid records")
            retrieved = utcnow()
            opportunities: list[Opportunity] = []
            seen: set[str] = set()
            for row in rows:
                source_id = text_field(row, "서비스ID", required=True)
                title = text_field(row, "서비스명", required=True)
                detail = {name: text_field(row, name) for name in FIELDS}
                excerpt = "\n".join(f"{key}: {value}" for key, value in detail.items() if value)[:12000]
                if keyword.strip().casefold() not in f"{title}\n{excerpt}".casefold():
                    continue
                if source_id in seen:
                    continue
                seen.add(source_id)
                link = public_url(row.get("상세조회URL"), CATALOG_URL)
                opportunities.append(Opportunity(
                    id=stable_id("gov24", source_id),
                    source="gov24",
                    source_id=source_id,
                    kind="grant",
                    title=title[:300],
                    summary=excerpt,
                    source_url=link,
                    evidence=[Evidence(
                        url=link,
                        title=title[:300],
                        retrieved_at=retrieved,
                        excerpt=excerpt,
                        source_kind="official_api",
                        content_hash=content_hash(row),
                    )],
                    metadata={
                        "source_endpoint": ENDPOINT,
                        "agency": detail["소관기관명"],
                        "deadline_text": detail["신청기한"],
                        "target_text": detail["지원대상"],
                        "criteria_text": detail["선정기준"],
                        "application_text": detail["신청방법"],
                        "source_page": page,
                        "source_page_size": per_page,
                        "source_modified_at": text_field(row, "수정일시"),
                    },
                    created_at=retrieved,
                    updated_at=retrieved,
                ))
            return ConnectorResult(
                source="gov24", status="ok", opportunities=opportunities, fetched_at=retrieved,
                message=(f"목록 {page}페이지 {len(rows)}건 중 {len(opportunities)}건을 가져왔습니다. "
                         "검색어는 받은 페이지에만 적용됩니다. 전체 공고 검색·개인 자격 심사·신청·지급은 수행하지 않았습니다."),
            )
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            return ConnectorResult(source="gov24", status="error", message=failure_message(exc))
