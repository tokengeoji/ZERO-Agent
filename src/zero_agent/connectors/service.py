"""Small transport helpers shared by fixed-origin, read-only connectors."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from urllib.parse import urlsplit

import httpx

MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class ConnectorDataError(ValueError):
    """The source did not return the documented public data contract."""


def stable_id(source: str, source_id: str) -> str:
    return hashlib.sha256(f"{source}:{source_id}".encode()).hexdigest()[:32]


def content_hash(record: dict[str, Any]) -> str:
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_page(page: int, per_page: int) -> None:
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 1000:
        raise ValueError("page must be an integer from 1 to 1000")
    if isinstance(per_page, bool) or not isinstance(per_page, int) or not 1 <= per_page <= 100:
        raise ValueError("per_page must be an integer from 1 to 100")


def public_url(value: Any, fallback: str) -> str:
    """Validate a display link. This function never requests that URL."""
    if not isinstance(value, str):
        return fallback
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password:
            return value.strip()
    except ValueError:
        pass
    return fallback


def text_field(record: dict[str, Any], key: str, required: bool = False) -> str:
    value = record.get(key)
    if value is None:
        value = ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ConnectorDataError(f"invalid field type: {key}")
    result = str(value).strip()
    if required and not result:
        raise ConnectorDataError(f"required field missing: {key}")
    return result


async def get_json(
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, str | int],
    client: httpx.AsyncClient | None,
    trust_environment: bool = False,
) -> dict[str, Any]:
    """No redirects, no retries, bounded response, no credential-bearing error text."""
    async def request(http: httpx.AsyncClient) -> dict[str, Any]:
        async with http.stream("GET", url, headers=headers, params=params, timeout=20, follow_redirects=False) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise ConnectorDataError("response exceeds size limit")
                chunks.append(chunk)
            try:
                payload = json.loads(b"".join(chunks))
            except (ValueError, UnicodeDecodeError) as exc:
                raise ConnectorDataError("response is not JSON") from exc
            if not isinstance(payload, dict):
                raise ConnectorDataError("response is not a JSON object")
            return payload

    if client is not None:
        return await request(client)
    async with httpx.AsyncClient(follow_redirects=False, trust_env=trust_environment) as owned:
        return await request(owned)


def failure_message(exc: Exception) -> str:
    """Do not relay remote error bodies, request headers, URLs, or API keys."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code in {401, 403}:
            return f"인증 또는 접근 권한을 확인하세요 (HTTP {code}). 원문 오류는 저장하지 않았습니다."
        if code == 429:
            return "호출 한도에 도달했습니다 (HTTP 429). 잠시 후 다시 실행하세요."
        if 300 <= code < 400:
            return "API가 다른 주소로 이동을 요청하여 중단했습니다. 연결 사양을 확인하세요."
        return f"외부 API 요청에 실패했습니다 (HTTP {code})."
    if isinstance(exc, httpx.TimeoutException):
        return "외부 API 응답 제한 시간 20초를 초과했습니다."
    if isinstance(exc, httpx.RequestError):
        return "외부 API에 연결하지 못했습니다. 네트워크 설정을 확인하세요."
    return "외부 응답의 데이터 형식이 문서화된 계약과 다릅니다. 데이터를 등록하지 않았습니다."
