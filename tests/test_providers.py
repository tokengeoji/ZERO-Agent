"""Synthetic protocol fixtures; these names are not live recommendations or availability claims."""

from copy import deepcopy

import httpx
import pytest

from zero_agent.providers import OLLAMA_TAGS_URL, OPENROUTER_MODELS_URL, ProviderCatalog


def catalog_model(model_id="fixture/model:free", context=8192):
    return {
        "id": model_id, "name": "테스트 전용 모델", "context_length": context,
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
        "pricing": {"prompt": "0", "completion": "0.0", "request": "0", "image": "0"},
        "supported_parameters": ["response_format", "max_tokens"],
        "top_provider": {"max_completion_tokens": 2048},
    }


async def test_catalog_uses_public_fixed_endpoint_without_inheriting_auth_or_cookies():
    calls = []
    def handler(request):
        calls.append(str(request.url))
        assert request.method == "GET"
        assert "Authorization" not in request.headers
        assert "Cookie" not in request.headers
        return httpx.Response(200, json={"data": [
            catalog_model("fixture/b:free", 16000), catalog_model("fixture/a:free", 16000),
            catalog_model("fixture/c:free", 8192),
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=("unused", "secret"),
                                headers={"Authorization": "must-not-leak"}, cookies={"session": "private"}) as client:
        result = await ProviderCatalog(client).openrouter_models()
    assert calls == [OPENROUTER_MODELS_URL]
    assert result["status"] == "ok"
    assert [model["id"] for model in result["models"]] == ["fixture/a:free", "fixture/b:free", "fixture/c:free"]
    assert result["source"] == OPENROUTER_MODELS_URL
    assert result["fetched_at"]
    assert all(model["pricing_verified"] and model["capabilities_verified"] for model in result["models"])


@pytest.mark.parametrize("field,value", [
    ("prompt", None), ("completion", None), ("request", None),
    ("prompt", "0.000001"), ("request", "0.01"), ("input_cache_read", "0.001"),
    ("internal_reasoning", "1"), ("image", "1"), ("new_fee", "1"),
    ("completion", "NaN"), ("completion", "Infinity"), ("completion", ""),
    ("request", "-1"), ("prompt", True), ("prompt", {"amount": 0}),
])
async def test_unknown_or_nonzero_price_never_becomes_free(field, value):
    model = catalog_model()
    model["pricing"][field] = value
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [model]})
    )) as client:
        result = await ProviderCatalog(client).openrouter_models()
    assert result["status"] == "ok"
    assert result["models"] == []


@pytest.mark.parametrize("missing", ["prompt", "completion"])
async def test_missing_required_prices_are_unknown(missing):
    model = catalog_model()
    del model["pricing"][missing]
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [model]})
    )) as client:
        assert (await ProviderCatalog(client).openrouter_models())["models"] == []


async def test_current_optional_fee_shape_preserves_absent_price_without_inventing_zero():
    model = catalog_model()
    model["pricing"] = {"prompt": "0", "completion": "0"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [model]})
    )) as client:
        listing = await ProviderCatalog(client).openrouter_models()
    selected = listing["models"][0]
    assert selected["pricing"] == {"prompt": "0", "completion": "0"}
    assert selected["request_price_reported"] is False
    assert "absent_ancillary_prices_unknown" in selected["pricing_scope"]


async def test_only_verified_text_json_free_variants_and_router_are_eligible():
    models = [catalog_model("openrouter/free"), catalog_model("fixture/structured:free")]
    models[1]["supported_parameters"] = ["structured_outputs"]
    for changes in [
        {"id": "fixture/paid"}, {"supported_parameters": ["temperature"]},
        {"architecture": {"input_modalities": ["image"], "output_modalities": ["text"]}},
        {"architecture": {"input_modalities": ["text"], "output_modalities": ["image"]}},
        {"architecture": {"modality": "text->text"}},
        {"endpoints": ["/api/v1/embeddings"]}, {"id": "https://untrusted.example/model:free"},
    ]:
        value = catalog_model()
        value.update(changes)
        models.append(value)
    models += [None, [], {"id": "fixture/incomplete:free"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": models})
    )) as client:
        result = await ProviderCatalog(client).openrouter_models()
    assert {item["id"] for item in result["models"]} == {"openrouter/free", "fixture/structured:free"}


async def test_conflicting_duplicate_model_ids_are_excluded():
    free = catalog_model()
    paid = deepcopy(free)
    paid["pricing"]["prompt"] = "0.001"
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"data": [free, paid]})
    )) as client:
        assert (await ProviderCatalog(client).openrouter_models())["models"] == []


@pytest.mark.parametrize("failure", ["timeout", "redirect", "http", "html", "shape", "oversize"])
async def test_catalog_failures_are_explicit_without_seeded_fallback(failure, monkeypatch):
    calls = []
    def handler(request):
        calls.append(str(request.url))
        if failure == "timeout":
            raise httpx.ReadTimeout("private failure body", request=request)
        if failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://untrusted.example"})
        if failure == "http":
            return httpx.Response(429, json={"error": "private failure body"})
        if failure == "html":
            return httpx.Response(200, content=b"<html>private failure body</html>")
        if failure == "shape":
            return httpx.Response(200, json={"data": None})
        monkeypatch.setattr("zero_agent.providers.MAX_CATALOG_BYTES", 16)
        return httpx.Response(200, content=b" " * 17)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        result = await ProviderCatalog(client).openrouter_models()
    assert result["status"] == "error"
    assert result["models"] == []
    assert calls == [OPENROUTER_MODELS_URL]
    assert "private failure body" not in result["message"]


async def test_ollama_only_lists_installed_local_models_without_downloading():
    calls = []
    def handler(request):
        calls.append((request.method, str(request.url)))
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"models": [
            {"name": "fixture-local:latest", "model": "fixture-local:latest", "size": 5_000_000_000},
            {"name": "fixture-cloud:latest", "size": 100},
            {"name": "fixture:cloud", "size": 100},
            {"name": "fixture:20b-cloud", "size": 100},
            {"name": "fixture-alias", "size": 100, "remote_model": "hosted"},
            {"name": "fixture-remote", "size": 100, "remote_host": "https://ollama.com"},
            {"name": "fixture-empty", "size": 0},
            {"name": "fixture-unknown-size"},
            {"name": "fixture-incomplete", "size": True},
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), headers={"Authorization": "secret"}) as client:
        result = await ProviderCatalog(client).ollama_models()
    assert result["status"] == "ok"
    assert [item["id"] for item in result["models"]] == ["fixture-local:latest"]
    assert result["models"][0]["capabilities_verified"] is False
    assert "hardware_and_electricity_not_measured" in result["models"][0]["cost_scope"]
    assert calls == [("GET", OLLAMA_TAGS_URL)]
