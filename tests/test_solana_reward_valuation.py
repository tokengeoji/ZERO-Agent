"""Valuation evidence must preserve the verified receipt and never assume a peg."""

import pytest

from zero_agent import solana_rewards


@pytest.mark.parametrize(
    "quote, expected",
    [
        ({"valuation_usable": True, "price_usd": "0.9986571"}, "0.74974182"),
        ({"valuation_usable": False, "price_usd": None}, None),
    ],
)
async def test_valuation_keeps_credit_and_its_unlinked_opportunity(quote, expected, monkeypatch):
    receipt = {"amount": "0.750750", "signature": "public_tx_fixture"}
    monkeypatch.delenv("COINGECKO_PRO_API_KEY", raising=False)
    monkeypatch.setattr(solana_rewards, "verify_usdc_receipt", lambda *args: receipt)
    async def quote_source(*args, **kwargs):
        return quote

    monkeypatch.setattr(solana_rewards, "fetch_usdc_quote", quote_source)

    result = await solana_rewards.check_receipt("public_tx_fixture", "public_owner_fixture")

    assert result["receipt"] == receipt
    assert result["estimated_usd"] == expected
    assert result["associated_opportunity_id"] is None


async def test_invalid_ledger_proof_never_fetches_a_market_quote(monkeypatch):
    def invalid_receipt(*_):
        raise ValueError("잘못된 공개 거래 서명입니다.")

    def unexpected_quote(*_, **__):
        pytest.fail("market request after an invalid Solana proof")

    monkeypatch.setattr(solana_rewards, "verify_usdc_receipt", invalid_receipt)
    monkeypatch.setattr(solana_rewards, "fetch_usdc_quote", unexpected_quote)
    with pytest.raises(ValueError, match="공개 거래 서명"):
        await solana_rewards.check_receipt("invalid", "public_owner_fixture")
