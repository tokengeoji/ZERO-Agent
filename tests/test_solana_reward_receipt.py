"""Synthetic RPC metadata only. The fixed public signature is not a user receipt."""

import copy
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zero_agent.solana_rewards.solana_receipt import (
    MAINNET_GENESIS_HASH,
    TOKEN_PROGRAM,
    USDC_MINT,
    ReceiptVerificationError,
    verify_usdc_receipt,
)

SIGNATURE = "5Y6xF51Unw2P1LtmhesSgpG2se73gWkxyioEmFfqU6c9qo3sa2WfwE6T2ubpS5jtYMKXVcm3nsK9D4QqDbEzWRT7"
OWNER = "5Zs2Gi9kKvMzzRxmXc5TPEhGBhon2TdMMRAqRx26B4aC"
OTHER = "So11111111111111111111111111111111111111112"
KEYS = [OWNER, OTHER, USDC_MINT, "11111111111111111111111111111111"]


def balance(index, amount, *, owner=OWNER, mint=USDC_MINT, decimals=6):
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": owner,
        "programId": TOKEN_PROGRAM,
        "uiTokenAmount": {
            "amount": str(amount),
            "decimals": decimals,
            "uiAmount": 99999999.0,
        },
    }


@pytest.fixture
def transaction():
    return {
        "slot": 476871084,
        "blockTime": 1796279452,
        "transaction": {
            "signatures": [SIGNATURE],
            "message": {"accountKeys": [{"pubkey": key} for key in KEYS]},
        },
        "meta": {
            "err": None,
            "preTokenBalances": [
                balance(0, 10000000, owner=OTHER),
                balance(1, 5000000),
                balance(2, 10000000),
            ],
            "postTokenBalances": [
                balance(0, 8500000, owner=OTHER),
                balance(1, 7000000),
                balance(2, 9500000),
            ],
        },
    }


def client_for(transaction, calls, *, genesis=MAINNET_GENESIS_HASH):
    def handle(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert request.method == "POST"
        assert payload["method"] in {"getGenesisHash", "getTransaction"}
        result = genesis if payload["method"] == "getGenesisHash" else transaction
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": payload["id"], "result": result}
        )

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_verifies_finalized_owner_net_change_across_accounts_using_integer_amounts(
    transaction,
):
    calls = []
    with client_for(transaction, calls) as client:
        result = verify_usdc_receipt(client, SIGNATURE, OWNER)
    assert (
        result["verified"] is True
        and result["asset"] == "USDC"
        and result["mint"] == USDC_MINT
    )
    assert result["amount_atomic"] == "1500000" and result["amount"] == "1.500000"
    assert result["owner"] == OWNER and result["signature"] == SIGNATURE
    assert result["evidence"]["account_indices"] == [1, 2]
    assert result["evidence"]["pre_amount_atomic"] == "15000000"
    assert result["evidence"]["post_amount_atomic"] == "16500000"
    assert result["evidence"]["genesis_hash"] == MAINNET_GENESIS_HASH
    assert (
        result["slot"] == transaction["slot"]
        and result["block_time"] == transaction["blockTime"]
    )
    assert result["block_time_utc"].endswith("+00:00")
    assert result["verification_scope"] == "owner_net_balance_in_finalized_transaction"
    assert calls[1]["params"][1] == {
        "commitment": "finalized",
        "encoding": "jsonParsed",
        "maxSupportedTransactionVersion": 0,
    }


def test_one_atomic_unit_above_javascript_safe_integer_is_not_lost(transaction):
    before = 2**53 + 1
    transaction["meta"]["preTokenBalances"] = [balance(1, before)]
    transaction["meta"]["postTokenBalances"] = [balance(1, before + 1)]
    with client_for(transaction, []) as client:
        result = verify_usdc_receipt(client, SIGNATURE, OWNER)
    assert result["amount_atomic"] == "1" and result["amount"] == "0.000001"


def test_new_token_account_can_receive_without_a_pre_balance_entry(transaction):
    transaction["meta"]["preTokenBalances"] = []
    transaction["meta"]["postTokenBalances"] = [balance(1, 1000000)]
    transaction["blockTime"] = None
    with client_for(transaction, []) as client:
        result = verify_usdc_receipt(client, SIGNATURE, OWNER)
    assert result["amount"] == "1.000000" and result["block_time_utc"] is None


def test_wrong_cluster_never_queries_the_transaction(transaction):
    calls = []
    with (
        client_for(transaction, calls, genesis="synthetic-devnet-genesis") as client,
        pytest.raises(ReceiptVerificationError),
    ):
        verify_usdc_receipt(client, SIGNATURE, OWNER)
    assert [call["method"] for call in calls] == ["getGenesisHash"]


@pytest.mark.parametrize(
    "case",
    [
        "failed",
        "missing_success",
        "native_only",
        "other_mint",
        "no_net_receipt",
        "different_owner",
        "owner_changed",
        "mint_changed",
        "duplicate_index",
        "negative_index",
        "outside_index",
        "boolean_index",
        "missing_owner",
        "wrong_decimals",
        "boolean_decimals",
        "wrong_program",
        "float_amount",
        "negative_amount",
        "overflow_amount",
        "noncanonical_amount",
        "wrong_signature",
        "duplicate_keys",
        "missing_token_metadata",
    ],
)
def test_refuses_unproven_or_ambiguous_receipts(transaction, case):
    meta = transaction["meta"]
    post = meta["postTokenBalances"][1]
    if case == "failed":
        meta["err"] = {"InstructionError": [0, "SYNTHETIC_RPC_SECRET"]}
    elif case == "missing_success":
        del meta["err"]
    elif case == "native_only":
        meta.update(
            preTokenBalances=[],
            postTokenBalances=[],
            preBalances=[0] * 4,
            postBalances=[1000000000] * 4,
        )
    elif case == "other_mint":
        for row in meta["preTokenBalances"] + meta["postTokenBalances"]:
            row["mint"] = OTHER
    elif case == "no_net_receipt":
        meta["postTokenBalances"] = copy.deepcopy(meta["preTokenBalances"])
    elif case == "different_owner":
        for row in meta["preTokenBalances"] + meta["postTokenBalances"]:
            row["owner"] = OTHER
    elif case == "owner_changed":
        post["owner"] = OTHER
    elif case == "mint_changed":
        post["mint"] = OTHER
    elif case == "duplicate_index":
        meta["postTokenBalances"].append(copy.deepcopy(post))
    elif case == "negative_index":
        post["accountIndex"] = -1
    elif case == "outside_index":
        post["accountIndex"] = 4
    elif case == "boolean_index":
        post["accountIndex"] = True
    elif case == "missing_owner":
        del post["owner"]
    elif case == "wrong_decimals":
        post["uiTokenAmount"]["decimals"] = 9
    elif case == "boolean_decimals":
        post["uiTokenAmount"]["decimals"] = True
    elif case == "wrong_program":
        post["programId"] = OTHER
    elif case == "float_amount":
        post["uiTokenAmount"]["amount"] = 7000000.0
    elif case == "negative_amount":
        post["uiTokenAmount"]["amount"] = "-1"
    elif case == "overflow_amount":
        post["uiTokenAmount"]["amount"] = str(2**64)
    elif case == "noncanonical_amount":
        post["uiTokenAmount"]["amount"] = "07000000"
    elif case == "wrong_signature":
        transaction["transaction"]["signatures"] = ["1" * 64]
    elif case == "duplicate_keys":
        transaction["transaction"]["message"]["accountKeys"][1] = {"pubkey": OWNER}
    elif case == "missing_token_metadata":
        del meta["postTokenBalances"]
    with (
        client_for(transaction, []) as client,
        pytest.raises(ReceiptVerificationError) as error,
    ):
        verify_usdc_receipt(client, SIGNATURE, OWNER)
    assert "SYNTHETIC_RPC_SECRET" not in str(error.value)


def test_indexing_delay_is_unverified_instead_of_a_zero_receipt():
    with client_for(None, []) as client, pytest.raises(ReceiptVerificationError):
        verify_usdc_receipt(client, SIGNATURE, OWNER)


@pytest.mark.parametrize(
    "failure", ["rpc_error", "http_error", "invalid_json", "timeout"]
)
def test_rpc_errors_never_echo_provider_data_or_url_credentials(failure):
    secret = "synthetic-private-api-value"

    def handle(request):
        payload = json.loads(request.content)
        if failure == "rpc_error":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": payload["id"],
                    "error": {"message": secret},
                },
            )
        if failure == "http_error":
            return httpx.Response(403, text=secret)
        if failure == "invalid_json":
            return httpx.Response(200, text=secret)
        raise httpx.ReadTimeout(secret, request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(handle)) as client,
        pytest.raises(ReceiptVerificationError) as error,
    ):
        verify_usdc_receipt(
            client,
            SIGNATURE,
            OWNER,
            rpc_url=f"https://rpc.example/?api-key={secret}",
        )
    assert secret not in str(error.value) and "rpc.example" not in str(error.value)


@pytest.mark.parametrize(
    "signature,owner,url",
    [
        ("not-a-signature", OWNER, "https://api.mainnet-beta.solana.com"),
        (SIGNATURE, "not-an-owner", "https://api.mainnet-beta.solana.com"),
        (SIGNATURE, OWNER, "http://rpc.example"),
        (SIGNATURE, OWNER, "https://user:pass@rpc.example"),
    ],
)
def test_invalid_inputs_never_reach_rpc(signature, owner, url):
    def forbidden(request):
        raise AssertionError("Input validation must precede RPC")

    with (
        httpx.Client(transport=httpx.MockTransport(forbidden)) as client,
        pytest.raises(ReceiptVerificationError),
    ):
        verify_usdc_receipt(client, signature, owner, rpc_url=url)
