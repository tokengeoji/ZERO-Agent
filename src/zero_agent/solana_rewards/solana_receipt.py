"""Read-only verification of a recipient's net native-USDC change on Solana.

Evidence is from the selected RPC, not an independent consensus proof. A caller
using a custom RPC must trust that provider as well as checking the genesis pin.
No keys, signing, account creation, transfers, or local receipt persistence.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"
MAINNET_GENESIS_HASH = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
# https://developers.circle.com/stablecoins/usdc-contract-addresses
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
DECIMALS = 6
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BASE58_VALUES = {character: index for index, character in enumerate(_BASE58)}
_INTEGER = re.compile(r"(?:0|[1-9][0-9]{0,19})\Z")


class ReceiptVerificationError(ValueError):
    """A safe message that never includes RPC errors, bodies, or request URLs."""


def _base58_size(value: object, size: int) -> bool:
    if not isinstance(value, str) or not size <= len(value) <= (
        44 if size == 32 else 88
    ):
        return False
    number = 0
    try:
        for character in value:
            number = number * 58 + _BASE58_VALUES[character]
    except KeyError:
        return False
    leading = len(value) - len(value.lstrip("1"))
    return leading + (number.bit_length() + 7) // 8 == size


def _rpc(client: httpx.Client, url: str, method: str, params: list, identifier: int):
    try:
        with client.stream(
            "POST",
            url,
            json={
                "jsonrpc": "2.0",
                "id": identifier,
                "method": method,
                "params": params,
            },
            follow_redirects=False,
            timeout=15,
        ) as response:
            response.raise_for_status()
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise ReceiptVerificationError(
                        "RPC 응답이 허용 크기를 초과했습니다."
                    )
                raw.extend(chunk)
        payload = json.loads(raw)
    except ReceiptVerificationError:
        raise
    except (httpx.HTTPError, ValueError, UnicodeError, RecursionError):
        raise ReceiptVerificationError(
            "Solana RPC 응답을 안전하게 확인하지 못했습니다."
        ) from None
    if (
        not isinstance(payload, dict)
        or payload.get("jsonrpc") != "2.0"
        or type(payload.get("id")) is not int
        or payload["id"] != identifier
        or payload.get("error") is not None
        or "result" not in payload
    ):
        raise ReceiptVerificationError(
            "Solana RPC가 확인 가능한 결과를 반환하지 않았습니다."
        )
    return payload["result"]


def _token_balances(rows: object, count: int) -> dict[int, tuple[str, str, int]]:
    if not isinstance(rows, list) or len(rows) > count:
        raise ReceiptVerificationError("거래의 토큰 잔액 정보가 충분하지 않습니다.")
    balances = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ReceiptVerificationError(
                "거래의 토큰 잔액 형식을 확인하지 못했습니다."
            )
        index = row.get("accountIndex")
        mint, owner, amount = (
            row.get("mint"),
            row.get("owner"),
            row.get("uiTokenAmount"),
        )
        if (
            type(index) is not int
            or not 0 <= index < count
            or index in balances
            or not _base58_size(mint, 32)
            or not _base58_size(owner, 32)
            or not isinstance(amount, dict)
            or not isinstance(amount.get("amount"), str)
            or not _INTEGER.fullmatch(amount["amount"])
            or int(amount["amount"]) > 2**64 - 1
            or type(amount.get("decimals")) is not int
            or not 0 <= amount["decimals"] <= 255
        ):
            raise ReceiptVerificationError(
                "거래의 토큰 계정·소유자·정수 잔액을 확인하지 못했습니다."
            )
        if mint == USDC_MINT and (
            amount["decimals"] != DECIMALS
            or (row.get("programId") is not None and row["programId"] != TOKEN_PROGRAM)
        ):
            raise ReceiptVerificationError(
                "Circle USDC의 토큰 규격과 일치하지 않습니다."
            )
        balances[index] = mint, owner, int(amount["amount"])
    return balances


def verify_usdc_receipt(
    client: httpx.Client,
    signature: str,
    owner: str,
    *,
    rpc_url: str = DEFAULT_RPC_URL,
) -> dict:
    """Verify a positive owner-wide USDC net change in one finalized transaction.

    This proves neither the intended payer nor the purpose of a payment. A caller
    must bind the signature and recipient to its own invoice and deduplicate it.
    """
    if not _base58_size(signature, 64) or not _base58_size(owner, 32):
        raise ReceiptVerificationError(
            "정규 Solana 거래 서명과 공개 수령 주소를 입력하세요."
        )
    if not isinstance(rpc_url, str):
        raise ReceiptVerificationError("신뢰하는 HTTPS Solana 메인넷 RPC를 사용하세요.")
    try:
        endpoint = urlsplit(rpc_url)
        valid_endpoint = (
            endpoint.scheme == "https"
            and bool(endpoint.hostname)
            and endpoint.username is None
            and endpoint.password is None
            and not endpoint.fragment
        )
    except (TypeError, ValueError):
        valid_endpoint = False
    if not valid_endpoint:
        raise ReceiptVerificationError("신뢰하는 HTTPS Solana 메인넷 RPC를 사용하세요.")
    if _rpc(client, rpc_url, "getGenesisHash", [], 1) != MAINNET_GENESIS_HASH:
        raise ReceiptVerificationError(
            "Solana 메인넷의 genesis hash와 일치하지 않습니다."
        )
    result = _rpc(
        client,
        rpc_url,
        "getTransaction",
        [
            signature,
            {
                "commitment": "finalized",
                "encoding": "jsonParsed",
                "maxSupportedTransactionVersion": 0,
            },
        ],
        2,
    )
    if result is None:
        raise ReceiptVerificationError(
            "거래가 아직 finalized 결과로 조회되지 않습니다."
        )
    if not isinstance(result, dict):
        raise ReceiptVerificationError("거래 결과의 형식을 확인하지 못했습니다.")
    meta, transaction, slot, block_time = (
        result.get("meta"),
        result.get("transaction"),
        result.get("slot"),
        result.get("blockTime"),
    )
    if not isinstance(meta, dict) or "err" not in meta or meta["err"] is not None:
        raise ReceiptVerificationError("성공적으로 확정된 거래가 아닙니다.")
    if type(slot) is not int or slot <= 0:
        raise ReceiptVerificationError("거래의 확정 슬롯을 확인하지 못했습니다.")
    if block_time is not None and (
        type(block_time) is not int or not 0 <= block_time <= 253402300799
    ):
        raise ReceiptVerificationError("거래의 블록 시각을 확인하지 못했습니다.")
    if not isinstance(transaction, dict):
        raise ReceiptVerificationError("서명에 연결된 거래 내용을 확인하지 못했습니다.")
    signatures = transaction.get("signatures")
    message = transaction.get("message")
    if (
        not isinstance(signatures, list)
        or not signatures
        or signatures[0] != signature
        or not isinstance(message, dict)
    ):
        raise ReceiptVerificationError("조회한 거래와 요청한 서명이 일치하지 않습니다.")
    raw_keys = message.get("accountKeys")
    if not isinstance(raw_keys, list) or not 1 <= len(raw_keys) <= 256:
        raise ReceiptVerificationError("거래 계정 목록을 확인하지 못했습니다.")
    keys = [key.get("pubkey") if isinstance(key, dict) else key for key in raw_keys]
    if any(not _base58_size(key, 32) for key in keys) or len(set(keys)) != len(keys):
        raise ReceiptVerificationError("거래 계정 목록이 올바르지 않습니다.")
    before = _token_balances(meta.get("preTokenBalances"), len(keys))
    after = _token_balances(meta.get("postTokenBalances"), len(keys))
    for index in before.keys() & after.keys():
        pre, post = before[index], after[index]
        if USDC_MINT in (pre[0], post[0]) and pre[:2] != post[:2]:
            raise ReceiptVerificationError(
                "USDC 계정의 mint 또는 소유자가 거래 전후에 다릅니다."
            )
    indices = sorted(
        {
            index
            for balances in (before, after)
            for index, (mint, holder, _) in balances.items()
            if mint == USDC_MINT and holder == owner
        }
    )
    previous = sum(
        amount
        for mint, holder, amount in before.values()
        if mint == USDC_MINT and holder == owner
    )
    current = sum(
        amount
        for mint, holder, amount in after.values()
        if mint == USDC_MINT and holder == owner
    )
    delta = current - previous
    if not indices or delta <= 0:
        raise ReceiptVerificationError(
            "해당 소유자에게 증가한 Circle USDC 순수령액이 없습니다."
        )
    whole, fraction = divmod(delta, 10**DECIMALS)
    return {
        "verified": True,
        "chain": "solana",
        "cluster": "mainnet-beta",
        "asset": "USDC",
        "mint": USDC_MINT,
        "signature": signature,
        "owner": owner,
        "amount_atomic": str(delta),
        "amount": f"{whole}.{fraction:06d}",
        "decimals": DECIMALS,
        "slot": slot,
        "block_time": block_time,
        "block_time_utc": datetime.fromtimestamp(block_time, UTC).isoformat()
        if block_time is not None
        else None,
        "verification_scope": "owner_net_balance_in_finalized_transaction",
        "evidence": {
            "commitment": "finalized",
            "genesis_hash": MAINNET_GENESIS_HASH,
            "rpc_host": endpoint.hostname,
            "transaction_url": f"https://explorer.solana.com/tx/{signature}",
            "account_indices": indices,
            "pre_amount_atomic": str(previous),
            "post_amount_atomic": str(current),
        },
    }
