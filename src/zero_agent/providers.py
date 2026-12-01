"""Discover usable free providers from current responses, never a seeded model list."""

from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal, InvalidOperation

import httpx

from .models import utcnow

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODELS_URL = OPENROUTER_BASE_URL + "/models"
OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
MAX_CATALOG_BYTES = 8 * 1024 * 1024
MAX_CATALOG_MODELS = 10000
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:-]{0,254}\Z")
_CLOUD_MODEL = re.compile(r"(?:^|[-/:])cloud(?:$|[-:])", re.IGNORECASE)


def nonnegative_decimal(value: object) -> Decimal | None:
    """Missing, boolean, non-finite or malformed money is unknown, never zero."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    if len(str(value)) > 128:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _positive_int(value: object) -> int | None:
    return value if type(value) is int and 0 < value <= 1_000_000_000 else None


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and "://" not in value and _MODEL_ID.fullmatch(value) is not None


def _free_model(value: object) -> dict | None:
    if not isinstance(value, dict) or not _valid_id(value.get("id")):
        return None
    model_id = value["id"]
    if model_id != "openrouter/free" and not model_id.endswith(":free"):
        return None
    pricing = value.get("pricing")
    # The live API may omit ancillary fee fields. Never fabricate them as zero: the runtime
    # separately enforces request/image price caps, while all actually published fees must be zero.
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= pricing.keys():
        return None
    prices = {key: nonnegative_decimal(amount) for key, amount in pricing.items()}
    # Reject unknown values and any published nonzero surcharge, including cache/reasoning/image fees.
    if any(amount is None or amount != 0 for amount in prices.values()):
        return None
    architecture = value.get("architecture")
    parameters = value.get("supported_parameters")
    if not isinstance(architecture, dict) or not isinstance(parameters, list):
        return None
    inputs, outputs = architecture.get("input_modalities"), architecture.get("output_modalities")
    if not isinstance(inputs, list) or not isinstance(outputs, list) or "text" not in inputs or "text" not in outputs:
        return None
    capabilities = sorted({item for item in parameters if isinstance(item, str)})
    if not {"response_format", "structured_outputs"}.intersection(capabilities):
        return None
    endpoints = value.get("endpoints")
    if endpoints is not None and (
        not isinstance(endpoints, list) or "/api/v1/chat/completions" not in endpoints
    ):
        return None
    name = value.get("name")
    top_provider = value.get("top_provider")
    top_provider = top_provider if isinstance(top_provider, dict) else {}
    return {
        "id": model_id, "name": name[:300] if isinstance(name, str) and name else model_id,
        "provider": "openrouter_free", "context_length": _positive_int(value.get("context_length")),
        "max_completion_tokens": _positive_int(top_provider.get("max_completion_tokens")),
        "input_price_usd_per_million": "0", "output_price_usd_per_million": "0",
        "pricing": {key: str(amount) for key, amount in prices.items()},
        "pricing_scope": "published_prices_only; absent_ancillary_prices_unknown; request_price_caps_required",
        "request_price_reported": "request" in prices,
        "pricing_verified": True, "capabilities": capabilities,
        "capabilities_verified": True, "source_url": OPENROUTER_MODELS_URL,
        "availability": "catalog_listed_not_inference_tested",
    }


def _local_model(value: object) -> dict | None:
    if not isinstance(value, dict) or not _valid_id(value.get("name")):
        return None
    name = value["name"]
    model = value.get("model", name)
    if not _valid_id(model) or _CLOUD_MODEL.search(name) or _CLOUD_MODEL.search(model):
        return None
    if value.get("remote_model") or value.get("remote_host") or value.get("cloud"):
        return None
    size = value.get("size")
    if type(size) is not int or size <= 0:
        return None
    return {
        "id": name, "name": name, "provider": "ollama", "context_length": None,
        "max_completion_tokens": None, "input_price_usd_per_million": "0",
        "output_price_usd_per_million": "0", "pricing_verified": True,
        "capabilities": [], "capabilities_verified": False, "size_bytes": size,
        "source_url": OLLAMA_TAGS_URL, "availability": "installed_not_inference_tested",
        "cost_scope": "local_api_fee_only; hardware_and_electricity_not_measured",
    }


class CatalogFailure(Exception):
    """Safe error text only; provider response bodies and credentials are excluded."""


class ProviderCatalog:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client

    async def _read(self, source: str, key: str) -> list:
        own_client = self.client is None
        client = self.client or httpx.AsyncClient(follow_redirects=False, trust_env=False)
        response = None
        timeout = 3 if source == OLLAMA_TAGS_URL else 15
        try:
            # Construct a fresh request to avoid inheriting client credentials/cookies on public discovery.
            request = httpx.Request("GET", source, headers={"Accept": "application/json"}, extensions={
                "timeout": {part: timeout for part in ("connect", "read", "write", "pool")},
            })
            response = await client.send(request, stream=True, follow_redirects=False, auth=None)
            if response.status_code != 200:
                raise CatalogFailure(f"모델 목록 조회가 HTTP {response.status_code}로 실패했습니다.")
            body = bytearray()
            async for part in response.aiter_bytes():
                body.extend(part)
                if len(body) > MAX_CATALOG_BYTES:
                    raise CatalogFailure("모델 목록 응답이 허용 크기를 초과했습니다.")
            try:
                payload = json.loads(body, parse_float=Decimal)
            except (ValueError, UnicodeError, RecursionError):
                raise CatalogFailure("모델 목록 응답을 해석할 수 없습니다.") from None
            if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
                raise CatalogFailure("모델 목록 응답 형식이 올바르지 않습니다.")
            if len(payload[key]) > MAX_CATALOG_MODELS:
                raise CatalogFailure("모델 목록이 허용 개수를 초과했습니다.")
            return payload[key]
        except httpx.HTTPError:
            raise CatalogFailure("모델 목록에 연결할 수 없거나 응답 시간이 초과되었습니다.") from None
        finally:
            if response is not None:
                await response.aclose()
            if own_client:
                await client.aclose()

    async def _catalog(self, source: str, key: str, normalize) -> dict:
        result = {"status": "error", "models": [], "source": source, "fetched_at": utcnow().isoformat(),
                  "message": ""}
        try:
            records = await self._read(source, key)
            id_key = "id" if key == "data" else "name"
            counts = Counter(item[id_key] for item in records if isinstance(item, dict) and _valid_id(item.get(id_key)))
            models = [model for item in records if (model := normalize(item)) is not None
                      and counts[model["id"]] == 1]
            # A stable setup choice, not a quality ranking or benchmark.
            models.sort(key=lambda item: (-(item["context_length"] or 0), item["id"]))
            result.update(status="ok", models=models,
                          message="현재 응답에서 사용 조건을 확인했습니다. 실제 추론 성공을 뜻하지 않습니다."
                          if models else "조건을 확인할 수 있는 모델이 없습니다. 임의 모델을 추가하지 않았습니다.")
        except CatalogFailure as exc:
            result["message"] = str(exc)
        result["fetched_at"] = utcnow().isoformat()
        return result

    async def openrouter_models(self) -> dict:
        return await self._catalog(OPENROUTER_MODELS_URL, "data", _free_model)

    async def ollama_models(self) -> dict:
        return await self._catalog(OLLAMA_TAGS_URL, "models", _local_model)
