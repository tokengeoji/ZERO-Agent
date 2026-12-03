"""Read-only evidence for finalized Solana USDC receipts."""

import asyncio
import os
from decimal import Decimal, localcontext

import httpx

from .coingecko_price import fetch_usdc_quote
from .solana_receipt import verify_usdc_receipt


def _ledger_receipt(signature: str, owner: str) -> dict:
    with httpx.Client(timeout=12, follow_redirects=False) as client:
        return verify_usdc_receipt(client, signature, owner)


async def check_receipt(signature: str, owner: str) -> dict:
    """Verify an incoming USDC amount and attach a fresh market valuation."""
    receipt = await asyncio.to_thread(_ledger_receipt, signature, owner)
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
        quote = await fetch_usdc_quote(client, api_key=os.getenv("COINGECKO_PRO_API_KEY") or None)

    estimated_usd = None
    if quote["valuation_usable"]:
        with localcontext() as context:
            context.prec = 100
            estimated_usd = format(
                Decimal(receipt["amount"]) * Decimal(quote["price_usd"]),
                ".8f",
            )

    return {
        "receipt": receipt,
        "market_quote": quote,
        "estimated_usd": estimated_usd,
        "scope": "on_chain_credit",
        "associated_opportunity_id": None,
    }
