# Solana USDC 수령 확인

2026년 12월 3일 KST에 ZERO에 추가한 CoinGecko Long Tail AI Agents 트랙용 기능이다. ZERO는 공개 공고와 사용자가 신고한 성과를 기록한다. 이 기능은 수령 주소의 실제 원장 순증가와 현재 시장 추정액을 조회한다.

[40초 시연](solana-demo/receipt-demo.mp4) · [조회 결과 JSON](solana-demo/public-example.json) · [공개 입력](solana-demo/public-input.png) · [원장 근거](solana-demo/receipt-proof.png) · [시장 추정액](solana-demo/market-value.png)

## 실행

저장소 루트에서 아래 명령으로 실존하는 공개 거래 예제를 확인한다. 예제 수령인은 ZERO 사용자와 무관한 공개 원장 계정이다.

```bash
uv sync --frozen
uv run --frozen python -m zero_agent.solana_rewards --demo
```

본인 입금에 대해서는 공개 거래 서명과 수령 지갑 주소를 사용한다.

```bash
uv run --frozen python -m zero_agent.solana_rewards --signature '<공개 거래 서명>' --owner '<Solana 공개 수령 주소>'
```

동일 조회를 MCP 도구 `verify_solana_usdc_receipt`의 `signature`, `owner` 인자로 실행할 수 있다. 주소와 서명은 원래 공개된 원장 식별자다. 조회에는 지갑 연결·개인 키·거래 서명이 필요 없다.

## 확인 기준

Solana 메인넷 제네시스 해시와 `finalized` 거래를 확인한다. Circle의 메인넷 USDC mint에서 같은 소유자의 토큰 계정 잔액을 확인해 정수 최소 단위로 입금 순증가를 계산한다. 공개 거래 서명, 슬롯, 수령 주소, 민트와 pre/post 수량을 남긴다. [Solana 거래 조회](https://solana.com/developers/docs/rpc/http/gettransaction) · [Circle 공식 USDC 주소](https://developers.circle.com/stablecoins/usdc-contract-addresses#mainnet)

가격은 CoinGecko 온체인 시장 데이터로 확인한다. `COINGECKO_PRO_API_KEY`가 설정돼 있으면 Pro API를 사용한다. 공개 게코터미널 조회가 가능한 환경에서는 그 응답도 사용할 수 있다. 응답에 표시되는 출처를 확인한다. 정해진 SOL/USDC 풀에서 동일 USDC mint의 최근 거래와 유동성을 확인하고, 120초 이내 체결과 풀 유동성 최소 10만 달러를 만족할 때만 USD 추정액을 계산한다. 공개 시연은 CoinGecko의 GeckoTerminal 응답으로 실행했다. [CoinGecko 온체인 API](https://docs.coingecko.com/reference/pool-trades-contract-address) · [GeckoTerminal 공개 데이터](https://www.geckoterminal.com/dex-api)

공개 입력으로 검증한 원장 순증가가 어느 보상 공고의 지급인지 알려면 지급처가 남긴 거래 서명 또는 별도의 증거가 필요하다. 시장 추정액은 조회 시점 가격을 곱한 값이다. 원화로 정산된 금액은 별도로 확인한다.
