# ZERO Agent

**쓰고 있는 AI에 실제 경제활동의 조회·조건 검토·준비·기록 기능을 연결하는 MCP.**

[GitHub 저장소](https://github.com/tokengeoji/ZERO-Agent) · [MCP 연결 안내](docs/mcp.md) · [대회 대응](docs/competition.md)

지원사업·유급 과업·상품권·이벤트·절약 항목은 하나의 `Opportunity`와 공통 실행 흐름을 사용합니다. LangGraph, 역할 분리, 원문 검토, OCR, 비용 관측을 결합하되, 기본 경로의 문장 작성과 판단은 **사용자가 이미 연결한 AI**가 맡습니다. ZERO는 실제 조회, 계산, 검증과 저장을 수행합니다.

## v0.3 — 사용 중인 AI에서 바로 이어가기

**MCP 기본 경로에는 별도 LLM 키·모델 이름·토큰 단가·환율 설정이 필요하지 않습니다.** ZERO가 맥락과 출력 형식을 제공하면 연결한 AI가 초안을 작성하고, ZERO가 JSON 형식·원문 인용·원문 버전을 검사한 뒤 결과를 저장합니다. 같은 원문으로 이미 만든 결과도 찾아볼 수 있습니다.

서버가 AI 앱의 모델을 변경하거나 기존 구독을 API 키처럼 사용하는 방식은 아닙니다. 모델 선택·추론·사용 한도는 연결한 AI 앱이 관리합니다. ZERO에서 별도 모델을 호출하지 않은 것과 전체 이용료가 무료인 것은 다릅니다. 호스트의 토큰·비용을 받지 못한 경우 **미확인**으로 표시합니다. [공식 MCP 구조 설명](https://modelcontextprotocol.io/docs/learn/architecture)

현재는 단일 이용자 워크스페이스입니다. 공개 과업 탐색, 조건 검토, 체크리스트·일정·초안 준비와 저장을 구현했습니다. **외부 신청·납품·환불·입금은 실행하지 않으며 실제 수익은 아직 검증하지 않았습니다.**

## MCP로 시작하기

Python 3.11–3.13과 [uv](https://docs.astral.sh/uv/getting-started/installation/)가 설치된 환경에서:

```bash
git clone https://github.com/tokengeoji/ZERO-Agent.git
cd ZERO-Agent
uv sync --frozen
uv run --frozen zero-mcp --print-config
```

마지막 명령은 현재 설치 경로에 맞는 로컬 MCP 연결 JSON을 출력합니다. 서버를 실행하거나 비밀값을 출력하지 않습니다. 출력된 설정을 **로컬 stdio MCP를 지원하는 AI 클라이언트**에 등록한 뒤 다음처럼 요청할 수 있습니다.

> ZERO로 오늘 준비할 수 있는 공개 과업을 찾아줘. 근거와 미확인 조건을 확인하고, 문서 초안을 작성해 저장해줘. 이미 준비한 문서가 있으면 읽고 이어서 검토해줘.

클라이언트마다 설정 형식·연결 권한·전송 방식이 다릅니다. 모든 AI 앱·요금제가 이 로컬 설정을 지원한다고 가정하지 않습니다. 원격 HTTP 연결과 인증은 [MCP 설계](docs/mcp.md)를 확인하세요.

### 연결한 AI와 ZERO가 함께 처리하는 흐름

| 단계 | 연결한 AI | ZERO MCP |
|---|---|---|
| 맡기기 | 요청을 해석하고 `run_goal` 호출 | 공개 과업 조회, 공통 계획, 체크리스트·확인된 일정 저장 |
| 작성 자료 확보 | 실제 후보의 `get_preparation_context` 호출 | 가린 원문·미확인 값·출력 스키마·원문 버전·기존 결과 안내 |
| 초안 작성 | 받은 근거로 JSON 초안 작성 | `save_client_preparation`에서 형식·정확한 인용·만료·원문 변경 검사 후 저장 |
| 다시 검토 | `get_client_review_context`의 원문과 후보 문서를 대조 | `save_client_review`에서 검토 근거와 대상 문서 버전을 검사 후 기록 |
| 조회·재개 | 저장된 문서를 읽고 필요한 다음 단계 선택 | 서버 실행 체크포인트와 저장 멱등키로 반복 요청 처리 |

초안과 검토는 `mcp_client_supplied` 출처로 남깁니다. 인용문 일치가 모든 주장이나 자격을 검증한 것은 아니며, 동일 AI가 수행한 검토를 독립 모델의 검토로 승격하지 않습니다. 서버 작업 완료와 호스트의 후속 작성·검토 완료도 구분합니다. [클라이언트 문서 준비 계약](docs/client-preparation.md)

## 무엇을 설정해야 하나

| 기능 | MCP 기본 사용 시 |
|---|---|
| 작성·검토 AI | 연결한 AI 앱 사용. ZERO의 별도 LLM 키 불필요 |
| 모델 선택·사용 한도 | 연결한 AI 앱에서 관리. ZERO가 임의 변경하지 않음 |
| GitHub 공개 과업 | 저장소 목록·토큰 없이 검색 가능. 외부 네트워크와 공개 API 한도는 필요 |
| 실행·결과물 기록 | 로컬 SQLite에 자동 저장 |
| 비용 표시 | ZERO의 별도 모델 비용과 호스트 비용 미확인을 구분 |
| 정부24 추가 조회 | 본인 활용 신청으로 발급된 키가 있을 때 선택 연결 |
| 로컬 OCR | 시스템 Tesseract와 한국어·영어 언어 데이터 설치 필요 |
| 원격 MCP 운영 | HTTPS·호스트·클라이언트 인증 구성 필요 |

처음 데이터베이스는 비어 있습니다. 실제 API 응답과 이용자가 제공한 원문만 저장하고, 조회 실패·빈 결과를 가짜 과업으로 채우지 않습니다. `bounty` 검색 결과는 보상이나 AI 활용이 보장된 과업이 아닌 검토 후보입니다.

## 웹 화면과 별도 서버 AI — 선택

```bash
uv run --frozen zero-agent --open
```

웹은 <http://127.0.0.1:8000>입니다. `.env` 없이 인증과 로컬 기록을 준비합니다. **오늘 할 일 실행**은 기본적으로 공개 탐색·조건 검토·로컬 문서를 만들며, 별도 서버 AI 옵션은 꺼져 있습니다. MCP 클라이언트에서 이어갈 때 추가 모델 연결은 필요하지 않습니다.

웹만 사용하면서 AI 문서를 작성하려면 해당 옵션을 켜고 **무료 AI 연결** 또는 설치된 Ollama를 선택할 수 있습니다. 기존 OpenRouter PKCE 로그인·키 보관·무료 모델 확인·실제 추론 시험·호출 횟수 제한을 유지합니다. MCP에서도 `prepare_workspace(enable_server_llm=true)`와 `run_goal(include_llm=true)`를 명시한 경우에만 이 경로를 사용합니다.

무료 모델의 공급·한도는 변할 수 있으며 실제 호출마다 무료 조건을 재확인합니다. 유료 경로로 자동 전환하지 않습니다. 서버 추론의 기본 생성·검토 모델 선택은 자동 온보딩으로 설정되지만, 성능을 학습하는 동적 라우터를 구현했다고 주장하지 않습니다. [자동 설정](docs/automatic-setup.md) · [무료 모델 정책](docs/free-models.md)

기존 환경변수와 [.env.example](.env.example)은 사용자 제공 모델·외부 관측·운영 설정을 위한 선택 사항입니다. 키는 채팅이나 GitHub에 붙이지 않습니다.

### 명령줄

```bash
# 설정 유무만 확인
uv run --frozen zero-agent doctor

# 별도 모델 없이 공개 탐색·로컬 문서 준비
uv run --frozen zero-agent run --no-llm --keyword documentation --max-items 3

# 저장된 서버 작업 이어서 실행
uv run --frozen zero-agent resume --goal-id <실행_기록_ID>

# 선택: 별도 무료 모델 연결 확인
uv run --frozen zero-agent setup
```

기존 CLI `run`은 `--no-llm`을 생략하면 서버 AI 준비도 요청합니다. MCP의 기본값과 구분합니다.

### 로컬 OCR

이미지는 메모리에서 처리하고 원본을 저장하거나 외부 모델에 보내지 않습니다.

```bash
# Ubuntu / Debian
sudo apt-get install tesseract-ocr tesseract-ocr-kor tesseract-ocr-eng
tesseract --list-langs
```

Windows에서는 Tesseract를 설치하고 실행 파일이 PATH에 보이도록 설정합니다. 필요한 언어 데이터가 없으면 설치 필요 상태를 반환합니다. 정규식 가림은 완전한 개인정보 제거를 보장하지 않습니다. [데이터 계약](docs/data-contracts.md)

## 구현과 실제 검증의 범위

| 기능 | 구현·확인 | 아직 필요한 검증 |
|---|---|---|
| MCP stdio·Streamable HTTP | 실제 SDK 초기화·도구 호출·인증 테스트 | 실제 AI 호스트·대회 빌더 연결 |
| 호스트 AI 초안 저장·검토 | 원문 버전·인용·만료·멱등성·출처 기록 | 실제 호스트의 문장 품질과 사용자 시간 측정 |
| GitHub 후보 탐색 | 무설정 조회; 실제 검색 응답 3건 재생 확인 | 앱의 직접 외부 HTTP·현재 과업 지급 조건 |
| 정부24 | 목록 어댑터·미설정·오류 처리 | 실키 연동 |
| LangGraph 조건·순가치 비교 | 규칙·Decimal·예산·미확인 보존 테스트 | 실제 사용자 판단 라벨 평가 |
| 체크리스트·ICS | 파일 생성·중복 요청 처리 | 실제 사용자의 활용 결과 |
| OCR | 이미지 입력·가림 테스트 | 동의받은 실이미지 정확도 |
| 별도 무료 AI·PKCE·비용 원장 | 모의 HTTP·실제 SDK 통합·동시성 테스트 | 실제 제공자 동의·품질·청구 대조 |
| 외부 신청·납품·환불·입금 | 미구현 | 공식 쓰기 API·권한·결과 조회·멱등성 구현 |

`source_stated`는 원문에 금액이 있다는 뜻이며 지급 완료가 아닙니다. 직접 등록한 자료와 성과는 `user_reported`입니다. 기대 금액·현금·포인트·절감을 임의로 합산하거나 모르는 확률·비용을 0으로 채우지 않습니다.

[검증 기록](docs/verification.md)에는 합성 fixture, 실제 응답 재생, 직접 네트워크 연결과 실제 성과를 구분해 기록합니다. 자동 테스트 통과만으로 실수익·실계정 연결·배포 완료를 주장하지 않습니다.

## 구조

```text
src/zero_agent/
  mcp_server.py          MCP 도구·호스트 AI 기본 경로·연결 설정 출력
  client_preparation.py 호스트 문서의 원문 대조·버전·멱등 저장·검토 출처
  goals.py               공통 목표 실행·체크포인트·재개
  models.py / engine.py  공통 자료·근거·LangGraph 규칙 검토
  economics.py           Decimal 순가치 계산
  connectors/            정부24·GitHub·로컬 OCR
  actions.py             체크리스트·마감 일정 파일
  store.py               SQLite 상태·원가·성과 기록
  providers.py / setup.py 선택적 서버 모델 탐색·PKCE·연결 시험
  managed.py / llm.py    비공개 설정·서버 모델 호출·캐시·비용 통제
  api.py / web/          선택적 REST API·한국어 대시보드
```

## 검증 명령

```bash
uv sync --frozen --extra dev --extra observability
uv run --frozen ruff check .
uv run --frozen pytest -q
node --check src/zero_agent/web/app.js

# 실제 원문과 사람의 판단 라벨을 확보한 뒤 실행
uv run --frozen python scripts/evaluate.py data/evaluation.jsonl --output artifacts/evaluation.json
```

## 원격 운영과 Docker

`zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001`의 경로는 `/mcp`입니다. 클라이언트는 워크스페이스 Bearer 인증을 지원해야 합니다. 이는 OAuth 인증 서버가 아니며, 클라이언트가 요구하는 인증 방식과 빌더 명세는 별도 확인합니다. 정확한 연결은 [MCP 설계](docs/mcp.md)를 참조하세요.

`docker compose up --build`로 웹을 실행하는 구성도 유지합니다. Docker bridge에서는 로컬 브라우저 자동 인증을 사용하지 않으므로 관리자 토큰 연결이 필요합니다. 본인 터미널의 `docker compose exec zero zero-agent access-token`으로 확인한 토큰은 공개하지 않습니다. Docker 빌드·운영은 이 개발 환경에서 실행 검증하지 않았습니다.

## 공모전 상태와 다음 작업

2026-12-02 공식 전용 페이지 기준 **AI Agent와 MCP 모두 출품 가능**하며, 최종 작품은 제공 빌더에 배포해야 합니다. 빌더는 **12월 4일 공개 예정**, 제출 마감은 **12월 11일 15:00 KST**입니다. 제공 양식 PDF·5분 이내 영상·빌더 운영 엔드포인트는 아직 완료하지 않았습니다. 참가 신청과 작품 제출은 별도 절차입니다. [공식 공지](https://arena.aifactory.space/bemyagent)

현재 제출 목표는 **기존 AI에서 실제 경제활동 자료를 찾아 근거 있는 준비 결과를 남기는 MCP**입니다. 자동 수익 수령을 완성한 것으로 제출하지 않습니다. 기존 출품작 제한과 기존·개선 부분의 구분도 [대회 대응 문서](docs/competition.md)에 기록합니다.

- [MCP 도구·클라이언트 연결](docs/mcp.md)
- [호스트 문서 준비·검토 계약](docs/client-preparation.md)
- [공통 아키텍처·데이터 계약](docs/architecture.md)
- [목표 실행과 재개](docs/goal-execution.md)
- [판단·금액 규칙](docs/decision-rules.md)
- [검증 결과](docs/verification.md)
- [개발 순서·완료 조건](docs/roadmap.md)
- [공식 출처](docs/sources.md)
