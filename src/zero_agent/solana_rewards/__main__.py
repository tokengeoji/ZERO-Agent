"""Interactive and reproducible first-party verification for the Long Tail demo."""

import argparse
import asyncio
import json

import httpx

from . import check_receipt

DEMO_SIGNATURE = "5Y6xF51Unw2P1LtmhesSgpG2se73gWkxyioEmFfqU6c9qo3sa2WfwE6T2ubpS5jtYMKXVcm3nsK9D4QqDbEzWRT7"
DEMO_OWNER = "5Zs2Gi9kKvMzzRxmXc5TPEhGBhon2TdMMRAqRx26B4aC"


def main() -> None:
    parser = argparse.ArgumentParser(description="Solana 메인넷 USDC 입금과 현재 시장 추정액 검증")
    parser.add_argument("--demo", action="store_true", help="공개 거래 예제를 검증")
    parser.add_argument("--signature", help="검증할 공개 거래 서명")
    parser.add_argument("--owner", help="수령 지갑의 공개 주소")
    args = parser.parse_args()
    if args.demo and not (args.signature or args.owner):
        signature, owner = DEMO_SIGNATURE, DEMO_OWNER
    elif not args.demo and args.signature and args.owner:
        signature, owner = args.signature, args.owner
    else:
        parser.error("--demo 또는 --signature와 --owner를 지정하세요.")
    try:
        result = asyncio.run(check_receipt(signature, owner))
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except httpx.HTTPError:
        parser.exit(1, "공개 원장 응답을 확인할 수 없습니다. 잠시 후 조회하세요.\n")
    print(json.dumps({**result, "public_example": args.demo}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
