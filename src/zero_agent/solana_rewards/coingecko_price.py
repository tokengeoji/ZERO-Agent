"""Read-only native Solana USDC quote from a verified SOL/USDC pool."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WSOL_MINT = "So11111111111111111111111111111111111111112"
ORCA_POOL = "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE"
SOLANA_PAIR = frozenset({USDC_MINT, WSOL_MINT})
PRO_API = "https://pro-api.coingecko.com/api/v3/onchain"
PUBLIC_API = "https://api.geckoterminal.com/api/v2"
MIN_LIQUIDITY_USD = Decimal(100000)
MAX_TRADE_AGE = timedelta(seconds=120)
MAX_FUTURE_SKEW = timedelta(seconds=5)
MAX_RESPONSE_BYTES = 1024 * 1024


def _usd(value: object, *, allow_zero: bool = False) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise TypeError("invalid decimal")
    if len(str(value)) > 180:
        raise ValueError("invalid decimal")
    result = Decimal(value)
    if (
        not result.is_finite() or result < 0 or (not allow_zero and result == 0)
        or not -150 <= result.as_tuple().exponent <= 40 or result > Decimal("1e40")
    ):
        raise ValueError("invalid decimal")
    return result


async def _read(client: httpx.AsyncClient, url: str, api_key: str | None) -> dict:
    headers = {"Accept": "application/json"}
    if api_key is not None:
        headers["x-cg-pro-api-key"] = api_key
    async with asyncio.timeout(8):
        async with client.stream("GET", url, headers=headers, auth=None, follow_redirects=False, timeout=6) as response:
            response.raise_for_status()
            body = bytearray()
            async for block in response.aiter_bytes():
                if len(body) + len(block) > MAX_RESPONSE_BYTES:
                    raise ValueError("response too large")
                body.extend(block)
    data = json.loads(body, parse_float=Decimal)
    if not isinstance(data, dict):
        raise TypeError("invalid payload")
    return data


def _liquidity(payload: dict) -> Decimal:
    pool = payload["data"]
    info = pool["attributes"]
    instruments = pool["relationships"]
    token_ids = {
        instruments["base_token"]["data"]["id"],
        instruments["quote_token"]["data"]["id"],
    }
    if (
        pool["id"] != f"solana_{ORCA_POOL}" or info["address"] != ORCA_POOL
        or token_ids != {f"solana_{mint}" for mint in SOLANA_PAIR}
        or instruments["dex"]["data"]["id"] != "orca"
    ):
        raise ValueError("unverified pool identity")
    return _usd(info["reserve_in_usd"], allow_zero=True)


def _latest_trade(payload: dict) -> tuple[datetime, Decimal]:
    rows = payload["data"]
    if not isinstance(rows, list) or len(rows) > 500:
        raise ValueError("invalid trades")
    valid_trades: list[tuple[datetime, Decimal]] = []
    for row in rows:
        try:
            trade = row["attributes"]
            from_mint, to_mint = trade["from_token_address"], trade["to_token_address"]
            if {from_mint, to_mint} != SOLANA_PAIR or trade.get("is_anomalous") is True:
                continue
            timestamp = trade["block_timestamp"]
            if not isinstance(timestamp, str) or len(timestamp) > 40:
                continue
            at = datetime.fromisoformat(timestamp)
            if at.utcoffset() is None:
                continue
            usd_field = "price_from_in_usd" if from_mint == USDC_MINT else "price_to_in_usd"
            valid_trades.append((at.astimezone(UTC), _usd(trade[usd_field])))
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
            continue
    if not valid_trades:
        raise ValueError("no timestamped same-mint trade")
    return max(valid_trades, key=lambda trade: trade[0])


async def _quote(
    client: httpx.AsyncClient, api: str, source: str, api_key: str | None, now: datetime | None,
) -> dict:
    pool_url = f"{api}/networks/solana/pools/{ORCA_POOL}"
    trade_url = f"{pool_url}/trades"
    requests = await asyncio.gather(_read(client, pool_url, api_key), _read(client, trade_url, api_key),
                                    return_exceptions=True)
    checked = now if now is not None else datetime.now(UTC)
    result = {
        "status": "unavailable",
        "source": source,
        "source_url": trade_url,
        "liquidity_source_url": pool_url,
        "network": "solana",
        "token_mint": USDC_MINT,
        "pool_address": ORCA_POOL,
        "currency": "USD",
        "price_usd": None,
        "observed_price_usd": None,
        "quoted_at": None,
        "checked_at": checked.isoformat(),
        "liquidity_usd": None,
        "minimum_liquidity_usd": str(MIN_LIQUIDITY_USD),
        "freshness_window_seconds": int(MAX_TRADE_AGE.total_seconds()),
        "valuation_usable": False,
    }
    for response in requests:
        if isinstance(response, asyncio.CancelledError):
            raise response
        if isinstance(response, httpx.HTTPStatusError):
            return {**result, "reason": "provider_http_error", "http_status": response.response.status_code}
        if isinstance(response, (httpx.HTTPError, TimeoutError)):
            return {**result, "reason": "provider_connection_failed"}
        if isinstance(response, Exception):
            return {**result, "reason": "invalid_response"}
    try:
        liquidity = _liquidity(requests[0])
        result["liquidity_usd"] = format(liquidity, "f")
        quoted, price = _latest_trade(requests[1])
    except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError):
        return {**result, "reason": "invalid_pool_or_missing_timestamped_trade"}

    result.update(observed_price_usd=format(price, "f"), quoted_at=quoted.isoformat())
    if checked - quoted > MAX_TRADE_AGE or quoted - checked > MAX_FUTURE_SKEW:
        return {**result, "status": "stale", "reason": "quote_outside_freshness_window"}
    if liquidity < MIN_LIQUIDITY_USD:
        return {**result, "status": "low_liquidity", "reason": "pool_reserve_below_minimum"}
    return {**result, "status": "ok", "price_usd": format(price, "f"), "valuation_usable": True}


async def fetch_usdc_quote(
    client: httpx.AsyncClient, *, api_key: str | None = None, now: datetime | None = None,
) -> dict:
    """Read an indicative USDC price. A missing, stale or illiquid quote has no usable value."""
    if now is not None:
        if now.utcoffset() is None:
            raise ValueError("now requires a timezone")
        now = now.astimezone(UTC)
    if api_key:
        pro_quote = await _quote(client, PRO_API, "coingecko_pro", api_key, now)
        if pro_quote["status"] != "unavailable":
            return pro_quote
        return {
            **await _quote(client, PUBLIC_API, "geckoterminal_public", None, now),
            "primary_provider_status": pro_quote["reason"],
            "primary_provider_http_status": pro_quote.get("http_status"),
        }
    return await _quote(client, PUBLIC_API, "geckoterminal_public", None, now)
