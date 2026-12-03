"""Synthetic official-payload fixtures for the read-only USDC adapter."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from zero_agent.solana_rewards.coingecko_price import ORCA_POOL, USDC_MINT, WSOL_MINT, fetch_usdc_quote

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 3, 6, 30, tzinfo=UTC)
PRICE = "1.00050844358957927137924453040185212958047632"


def liquidity_payload(reserve="18257350.9071", mint=USDC_MINT):
    return {
        "data": {
            "id": f"solana_{ORCA_POOL}",
            "attributes": {"address": ORCA_POOL, "reserve_in_usd": reserve},
            "relationships": {
                "base_token": {"data": {"id": f"solana_{WSOL_MINT}"}},
                "quote_token": {"data": {"id": f"solana_{mint}"}},
                "dex": {"data": {"id": "orca"}},
            },
        },
    }


def trade(*, at=NOW, mint=USDC_MINT, anomalous=False, price=PRICE):
    return {
        "attributes": {
            "from_token_address": WSOL_MINT,
            "to_token_address": mint,
            "block_timestamp": at.isoformat() if at else None,
            "price_from_in_usd": "68.4090246922",
            "price_to_in_usd": price,
            "is_anomalous": anomalous,
        },
    }


async def test_pro_observes_exact_usdc_trade_and_keeps_key_out_of_quote():
    calls = []

    async def respond(request):
        calls.append(request.url.path)
        assert request.method == "GET"
        assert request.url.host == "pro-api.coingecko.com"
        assert request.headers["x-cg-pro-api-key"] == "synthetic-key"
        assert not request.url.query
        if request.url.path.endswith("/trades"):
            return httpx.Response(200, json={"data": [
                trade(mint="another-mint", price="5"),
                trade(anomalous=True, price="2"),
                trade(at=NOW - timedelta(seconds=1)),
            ]})
        return httpx.Response(200, json=liquidity_payload())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await fetch_usdc_quote(client, api_key="synthetic-key", now=NOW)
    assert len(calls) == 2
    assert result["status"] == "ok"
    assert result["source"] == "coingecko_pro"
    assert result["price_usd"] == result["observed_price_usd"] == PRICE
    assert result["liquidity_usd"] == "18257350.9071"
    assert result["quoted_at"] == (NOW - timedelta(seconds=1)).isoformat()
    assert result["valuation_usable"] is True
    assert "synthetic-key" not in json.dumps(result)


@pytest.mark.parametrize(("at", "reserve", "mint", "status"), [
    (NOW - timedelta(minutes=3), "100500", USDC_MINT, "stale"),
    (NOW + timedelta(seconds=6), "100500", USDC_MINT, "stale"),
    (NOW, "99999", USDC_MINT, "low_liquidity"),
    (None, "100500", USDC_MINT, "unavailable"),
    (NOW, "100500", "unverified-mint", "unavailable"),
])
async def test_unusable_quotes_never_fall_back_to_the_peg(at, reserve, mint, status):
    async def respond(request):
        assert request.method == "GET"
        assert request.url.host == "api.geckoterminal.com"
        assert "x-cg-pro-api-key" not in request.headers
        payload = {"data": [trade(at=at)]} if request.url.path.endswith("/trades") else liquidity_payload(reserve, mint)
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await fetch_usdc_quote(client, now=NOW)
    assert result["source"] == "geckoterminal_public"
    assert result["status"] == status
    assert result["price_usd"] is None
    assert result["valuation_usable"] is False


async def test_primary_rejection_falls_back_to_public_without_forwarding_key():
    requests = []

    async def respond(request):
        requests.append(request.url.host)
        if request.url.host == "pro-api.coingecko.com":
            return httpx.Response(403, text="synthetic-key")
        assert request.url.host == "api.geckoterminal.com"
        assert "x-cg-pro-api-key" not in request.headers
        payload = {"data": [trade()]} if request.url.path.endswith("/trades") else liquidity_payload()
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await fetch_usdc_quote(client, api_key="synthetic-key", now=NOW)
    assert set(requests) == {"pro-api.coingecko.com", "api.geckoterminal.com"}
    assert result["primary_provider_http_status"] == 403
    assert result["source"] == "geckoterminal_public" and result["price_usd"] == PRICE
    assert "synthetic-key" not in json.dumps(result)
