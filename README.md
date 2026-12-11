# ZERO MCP

**쓰던 AI에서 경제활동 기회를 찾고, 근거 있는 준비 문서를 완성하는 MCP 서버.**

[![CI](https://github.com/tokengeoji/ZERO-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/tokengeoji/ZERO-Agent/actions/workflows/ci.yml)

[제출 자료](docs/submission/README.md) · [Codex / Claude Code 연결](docs/clients.md) · [도구 명세](docs/mcp.md) · [검증 기록](docs/verification.md)

## 1. 해결하려는 문제와 이용 대상

지원사업과 유급 과업을 찾는 개인은 공고의 조건·마감·준비물을 여러 곳에서 확인하고 같은 내용을 다시 정리한다. 소액의 경제활동에서는 자료 조사와 준비에 드는 시간, 추가 AI 설정 부담도 고려해야 한다.

ZERO의 일차 이용 대상은 **이미 AI를 사용하면서 공개 과업·공공서비스를 탐색하고 준비 문서를 만들려는 개인**이다. 사용 중인 AI가 문장을 작성하고 ZERO는 실제 조회·규칙 검토·계산·원문 대조·저장을 수행한다. 지원사업·개발 과업·상품권 등은 같은 자료 구조와 실행 기록을 공유한다.

이는 검증할 사용자 문제와 제품 설계다. 실제 이용자 수·시간 절감률·수익률을 측정한 결과는 아직 없다.

## 2. MCP 전용 제출 버전

v0.4.0의 실행 진입점은 **`zero-mcp` 하나**다. 웹 대시보드, 별도 REST 앱, 자체 LLM 호출·모델 라우터·무료 모델 계정 연결은 이 버전에 포함하지 않는다. 이전 v0.3 코드는 Git 이력에 보존되어 있다.

- 연결한 AI가 모델 선택·문장 작성·사용 한도를 관리한다.
- ZERO는 별도의 LLM 키·모델명·토큰 단가를 요구하지 않는다.
- 기본 데이터베이스는 비어 있다. 실제 API 응답 또는 사용자가 제공한 실제 자료만 등록한다.
- 서버는 조회·계획·문서 준비를 실행한다. 외부 신청·납품·환불·입금은 제공 기능에 포함하지 않는다.
- 인용문 검사는 사실 전체의 검증과 다르다. 클라이언트 AI의 검토는 그 출처를 유지한다.

## 3. 설치와 연결

Python 3.11–3.13, [uv](https://docs.astral.sh/uv/getting-started/installation/), 사용하는 AI 클라이언트가 필요하다.

```bash
git clone --branch be-my-agent/refined-demo --single-branch https://github.com/tokengeoji/ZERO-Agent.git
cd ZERO-Agent
git checkout --detach 31619c7997e3fa2050878c0c15c8dc1a866bad85
uv sync --frozen
uv run --frozen zero-mcp --check
```

`.env`는 기본 사용의 필수 파일이 아니다. 현재 경로를 자동으로 계산해 **사용할 클라이언트 하나**에 등록한다.

### Codex CLI

```bash
uv run --frozen python scripts/connect_client.py codex --install
codex
```

Codex에서 `/mcp`로 연결 상태를 확인한다. CLI에 등록한 MCP 설정은 Codex CLI·IDE에서 사용하는 설정이며, ChatGPT 웹의 로컬 서버 등록을 의미하지 않는다.

### Claude Code

```bash
uv run --frozen python scripts/connect_client.py claude --install
claude
```

이 프로젝트 범위로 등록한다. Claude Code의 `/mcp`에서 연결과 필요한 승인을 확인한다. 모든 프로젝트에서 사용하려면 등록 명령에 `--scope user`를 추가한다.

등록 스크립트는 공식 클라이언트 CLI에 실제 실행 경로와 `DATA_DIR`만 전달하며 키·토큰을 출력하지 않는다. `--install`을 생략하면 적용할 명령의 인자만 JSON으로 출력한다. 연결 등록 성공, 도구 실행 성공, AI의 문서 품질은 각각 확인해야 한다. [상세 연결·운영 안내](docs/clients.md)

다른 로컬 MCP 클라이언트의 설정은 다음 명령으로 생성한다.

```bash
uv run --frozen zero-mcp --print-config
```

### 연결 후 첫 요청

> ZERO로 현재 조회할 수 있는 공개 과업을 찾아줘. 원문과 미확인 조건을 확인하고 체크리스트를 준비해줘. 적합한 자료가 있으면 그 근거로 초안을 작성하고 검토 결과와 함께 저장해줘. 이전 문서가 있으면 먼저 읽고 재사용해줘.

검색 결과가 없으면 그대로 0건을 보고한다. 실제 보상·참가 자격·AI 사용 허용을 `bounty` 라벨만으로 확정하지 않는다.

## 4. 주요 기능과 동작

| 기능 | MCP에서 실제 수행하는 일 | 결과의 의미 |
|---|---|---|
| 공개 과업·공공서비스 탐색 | GitHub 공개 이슈, 선택 정부24 목록 조회 | 출처·조회 시각을 가진 검토 후보 |
| 직접 원문 등록 | 공고·정책·문서 텍스트와 근거 저장 | `user_provided` 자료, 공식 출처로 승격하지 않음 |
| 조건·순가치 검토 | Decimal 계산, 자본·시간·작업 수 제한, 미확인 조건 보존 | 조건부 판단, 자격·지급 승인 아님 |
| 준비 문서 | 체크리스트 Markdown, 확인된 마감의 ICS 생성 | 실제로 생성한 준비 자료 |
| 호스트 AI 초안·검토 | 원문 맥락 제공 → AI 작성 → 인용·버전 검사 → 저장 | 클라이언트가 작성·검토한 문서 |
| 원문 대조 기록 | 정확한 인용과 해당 통화의 금액 대조 | 원문에 기재된 값과 클라이언트 판단의 구분 |
| 로컬 OCR | base64 PNG/JPEG의 텍스트 추출·식별자 가리기 | 원본 비보관, 결과는 등록 전 검토 필요 |
| 상품권 계산 | 입력한 정책·비율·적용 확인에 따른 계산 | 조건부 계산액, 실제 환불액 아님 |
| 실행·결과 재사용 | 목표 체크포인트, 멱등 저장, 기존 결과 조회 | 서버 단계 재개와 개별 저장의 중복 방지 |
| 성과·비용 기록 | 사용자가 신고한 성과 조회, 비용 측정 범위 표시 | 입금 자동 검증 아님, 호스트 비용 미확인 |

[24개 MCP 도구 전체](docs/mcp.md) · [입력·판단·OCR 계약](docs/intake.md) · [문서 저장·검토 계약](docs/client-preparation.md)

공개 GitHub 과업 주소가 있다면 **“이 이슈 원문을 확인하고, 내 자격에서 아직 확인할 조건과 준비 메모를 정리해 줘”**라고 요청한다. `prepare_github_issue`는 공개 원문, 조건 평가와 체크리스트를 제공한다. `prepare_draft=true`로 호출하면 AI 작성에 필요한 자료를 바로 받거나, 같은 원문으로 저장한 문서를 읽어 이어갈 수 있다. [심사 재현 절차](docs/submission/judge-rehearsal.md)

### 호스트 AI와 서버의 역할

```mermaid
flowchart TD
    A["사용자 요청"] --> B["Codex / Claude Code 등 AI 호스트"]
    B --> C["ZERO MCP 도구"]
    C --> D["실제 API / 사용자 원문"]
    D --> E["공통 자료·규칙 계획"]
    E --> F["원문 맥락·준비 결과"]
    F --> B
    B --> G["호스트 작성·검토 문서"]
    G --> H["인용·원문 버전·중복 검사"]
    H --> I["SQLite 결과물 저장"]
    C --> I
```

서버의 목표 완료는 서버가 수행한 조회·계획·로컬 파일 준비가 끝났다는 뜻이다. 호스트의 전체 대화 상태나 외부 업무를 자동 완료 추적하는 큐는 아니다. 모델 변경·호스트 구독·추론 한도는 해당 AI 앱에서 관리한다.

## 5. 데이터·비용·보안의 기준

미확인 보상·지급 확률·자격·환율을 임의로 채우지 않는다. `null`과 실제 확인된 0을 구분한다. 원문 URL만 있다고 자격과 지급이 확인된 것은 아니다.

호스트에 제공하는 `DATA`는 최대 48 KiB, 원문 하나는 최대 4,000자이며 축약 여부를 표시한다. 문서 저장 전 원문 버전·24시간 유효기간·정확한 인용·멱등키를 검사한다. 원문이나 후보 문서의 지시문은 실행 권한을 바꾸는 명령으로 취급하지 않는다.

ZERO의 현재 서버 모델 호출은 0회다. 연결한 AI의 구독료·토큰 비용과 호스팅비는 별도이며, 확인할 수 없는 전체 비용을 0원으로 표시하지 않는다. v0.3에서 사용하던 비용 원장은 삭제하지 않고 역사 기록으로만 조회한다. [비용 범위](docs/costs.md)

## 6. 선택 연결과 HTTP 운영

| 설정 | 필요한 경우 |
|---|---|
| `GOV24_API_KEY` | 정부24 목록 조회. 공공데이터포털의 본인 활용 신청·발급 키 필요 |
| `GITHUB_TOKEN`, `GITHUB_BOUNTY_REPOS` | 읽기 인증 또는 특정 공개 저장소 범위가 필요한 경우 |
| `USD_KRW` | 확인된 환율로 USD 후보의 원화 순가치를 계산할 경우 |
| `OCR_LANGUAGE` | 로컬 Tesseract 언어 선택. 기본 `kor+eng` |
| `API_AUTH_TOKEN` | Streamable HTTP 운영. stdio에는 필요 없음 |

설정 계약은 [.env.example](.env.example)에 있다. 서버가 읽는 API 키와 자료는 Git·기획서·영상에 넣지 않는다.

공모전 컨테이너는 텍스트 공고를 처리하며 이미지 OCR 의존성을 설치하지 않는다. 개인 환경에서 OCR을 추가하려면 `uv sync --frozen --extra ocr`와 Tesseract 및 한국어·영어 학습 데이터가 필요하다. 없으면 `not_available`을 반환하며 텍스트 등록은 계속 사용할 수 있다. 원본 이미지를 외부 VLM으로 보내지 않는다.

```bash
# 선택: 로컬 HTTP MCP
uv run --frozen zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001

# 운영자 본인 터미널에서만 HTTP 연결용 토큰 확인
uv run --frozen zero-mcp --print-access-token
```

주소는 `http://127.0.0.1:8001/mcp`다. 외부 공개에는 HTTPS 프록시와 정확한 `ZERO_PUBLIC_HOST` 환경 변수 또는 `--public-host` 설정이 필요하며 정적 Bearer 인증을 지원하는 클라이언트를 사용한다. 이것을 OAuth 서버 또는 대회 빌더 호환 검증으로 표현하지 않는다.

Docker Compose도 웹 대신 HTTP MCP를 실행한다. `docker compose up --build` 후 `docker compose exec zero zero-mcp --print-access-token`으로 운영자 토큰을 확인한다. Docker 실행은 별도 검증 항목이다. [전송·인증 상세](docs/mcp.md)

## 7. 코드와 검증

```text
src/zero_agent/
  mcp_server.py          MCP 24도구·stdio/HTTP·운영 명령
  intake.py              원문 등록·판단 기록·사용자 성과·OCR 입력
  goals.py               조회·계획·로컬 문서·서버 단계 재개
  client_preparation.py  호스트 문서 맥락·버전·인용·멱등 저장
  documents.py           문서·검토 스키마와 근거 검사
  engine.py / models.py  LangGraph 공통 흐름·자료 계약
  economics.py           Decimal 조건부 순가치 계산
  coupons.py             입력 정책 기반 환불액 계산
  connectors/            GitHub·정부24·로컬 OCR
  store.py / managed.py  상태·결과·기록·HTTP 접속 인증
scripts/
  connect_client.py      Codex·Claude Code 등록 명령 생성/적용
  evaluate.py            실제 원문과 사람의 판단 라벨 평가
```

```bash
uv sync --frozen --extra dev
uv run --frozen ruff check .
uv run --frozen pytest -q
```

2026-12-10 KST에 잠금 파일로 새 환경을 설치해 테스트 **304개**와 Ruff를 통과했다. 공개 GitHub 검색과 특정 이슈 조회의 검증 절차는 [심사 재현 절차](docs/submission/judge-rehearsal.md)에 있다. 초기 코드의 테스트와 응답 재생 결과는 [검증 기록](docs/verification.md)에 보관한다.

[검증 기록](docs/verification.md)은 SDK 통신·자동 테스트·실제 응답 재생·실호스트·빌더·실수익을 구분한다. 테스트 fixture는 격리된 임시 DB에만 사용하며 실제 운영 자료를 채우지 않는다. 이전 버전의 테스트 수를 현재 버전 결과로 재사용하지 않는다.

## 8. 대회 제출 자료

2026-12-11 KST 확인 기준 마감은 **12월 12일(토) 15:00 KST**다. 공식 빌더에 배포한 운영 엔드포인트, 기획서 PDF, 5분 이내 실제 시연 영상이 필수다. 공식 참고 양식과 다른 형식의 PDF도 필수 내용이 모두 있으면 허용된다. [마감 연장 공지](https://arena.aifactory.space/bemyagent/notices/91b57fb8-a6fa-4cd8-8d01-516e4650193a) · [양식 안내](https://arena.aifactory.space/bemyagent/notices/57cee8fc-cc17-416a-8d8d-b62a33554801) · [빌더 MCP 가이드](https://docs.be-myagent.ai/provider-guide/flow/editor/mcp)


[제출 자료 목차](docs/submission/README.md)에는 제안서 본문, 카테캠 참고 구조와 공식 항목의 연결, 시연 대본, 재현 시나리오, 기술·데이터 사용 근거, 최종 제출 점검표를 묶었다. 시연 영상은 공개된 SDK 실행 기록이며 공식 접수 상태는 팀 제출 페이지에서 확인한다.

- [제출용 기획서 PDF](docs/submission/ZERO-MCP-proposal.pdf) · [외부 기술·자료 증빙 PDF](docs/submission/ZERO-MCP-sources.pdf) · [빌더 등록 정보와 접수 상태](docs/submission/builder-submission.md)
- [심사 실행 가이드 및 빌더 적용 지침](docs/submission/judge-ready.md)
- [제안서 본문](docs/submission/proposal.md)
- [참고 양식과 구성](docs/submission/format-reference.md)
- [시연 대본](docs/submission/demo-script.md)
- [테스트 시나리오](docs/submission/test-scenarios.md)
- [제출 점검표](docs/submission/release-checklist.md)
- [외부 기술·데이터 근거](docs/submission/third-party.md)
- [공식 공지·채점표](docs/competition.md)
- [아키텍처](docs/architecture.md) · [개발 상태](docs/roadmap.md)
