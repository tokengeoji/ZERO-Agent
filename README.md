# ZERO Agent

GitHub 저장소: [tokengeoji/ZERO-Agent](https://github.com/tokengeoji/ZERO-Agent)

**실제 경제적 기회를 찾고, 근거와 비용을 검토하고, 신청·작업 준비를 이어주는 통합 Agent.**

지원사업·유급 과업·상품권·이벤트·절약 항목은 하나의 `Opportunity`와 공통 실행 흐름을 사용합니다. 기존에 경험한 LangGraph, 역할 분리, 독립 검토, OCR, 모델 라우팅, 비용 관측을 새 서비스에 결합했습니다.

## v0.2 — 설정도 Agent의 일

**환경변수를 채우는 일부터 맡길 수 있도록 바꿨습니다.** 앱이 접속 인증과 로컬 기록을 준비하고, 현재 사용 가능한 무료 모델의 가격·응답 기능을 확인해 선택합니다. **오늘 할 일 실행**은 공개 과업 탐색, 공통 조건 검토, 체크리스트·마감 일정·AI 초안 준비를 실제로 수행하고 결과를 저장합니다.

단일 이용자의 로컬 워크스페이스입니다. 실제 수익·환불·외부 제출은 완료했다고 표시하지 않습니다. 모델 품질과 수익 성과는 아직 실측하지 않았습니다.

## 바로 실행

Python 3.11–3.13과 [uv](https://docs.astral.sh/uv/getting-started/installation/)가 설치된 환경에서:

```bash
git clone https://github.com/tokengeoji/ZERO-Agent.git
cd ZERO-Agent
uv sync --frozen
uv run zero-agent --open
```

`.env` 파일을 만들 필요가 없습니다. 웹 화면은 <http://127.0.0.1:8000>입니다. `--open`을 생략하면 브라우저를 직접 열 수 있습니다.

1. **오늘 할 일 실행**을 누릅니다. 관심 키워드는 선택 사항입니다.
2. 이미 실행 중인 Ollama의 설치된 로컬 모델이 있으면 자동으로 확인합니다. 없으면 **무료 AI 연결**에서 OpenRouter 공식 로그인·동의를 한 번 진행합니다. 앱이 키 교환·보관·모델 선택·가격 설정·실제 연결 시험을 처리합니다.
3. 로그인 전에도 공개 과업 탐색과 로컬 체크리스트 생성은 진행합니다. 연결을 마치고 돌아오면 남은 AI 준비를 이어갑니다. 완료한 결과물과 단계별 상태는 화면에 남습니다.

처음에는 데이터가 비어 있습니다. 공개 API에서 받은 실제 원문을 저장하고, 조회가 실패하거나 결과가 없으면 그대로 표시합니다. 샘플 과업·가짜 수령액을 서비스 데이터로 채우지 않습니다.

## 이전에 직접 입력하던 항목은 어떻게 바뀌었나

| 항목 | 앱이 처리하는 일 | 사용자가 필요한 순간 |
|---|---|---|
| GitHub 저장소 목록 | 공개 `bounty` 이슈 검색, 실제 저장소·출처 기록 | 필요 없음. 특정 저장소로 좁히는 설정은 선택 |
| GitHub 토큰 | 공개 조회는 토큰 없이 수행 | 추가 권한이 필요한 작업은 이번 버전의 범위 밖 |
| LLM 키·API 주소 | OpenRouter PKCE 연결 후 자동 교환·저장; 로컬 Ollama는 키 없음 | 제공자 로그인·동의 |
| 작업별 모델 | 현재 공식 모델 목록에서 조건에 맞는 모델 선택 | 모델 이름 입력 불필요 |
| 모델 단가·환율 | 명시된 무료 토큰 가격 확인, 무료 전용 요청 상한 적용 | 무료 모델 호출에는 환율 입력 불필요. USD 보상의 KRW 환산은 미확인 유지 |
| 사용 예산 | 무료 연결은 금액 예산 0원; 앱 호출 한도 기본 40회/UTC일·10회/분 | 무료 한도 소진 시 기다리거나 준비 결과 검토 |
| Langfuse | 로컬 SQLite에 단계·결과물·모델 비용 기본 기록 | 외부 관측을 원할 때만 선택 연결 |
| 앱 접속 토큰 | 자동 생성·보관, 이 컴퓨터의 화면은 안전한 로컬 세션으로 자동 연결 | 원격 API/MCP 운영 시 관리자 연결 설정 |
| 정부24 | 발급 키의 실제 API 확인·저장, 기존 키 자동 점검 | 본인 계정의 공공데이터포털 활용 신청·발급은 필요. 앱의 추가 연결 화면에 한 번 연결 |

무료 외부 모델의 공급·한도는 바뀔 수 있습니다. 실제 모델 호출마다 무료 조건을 다시 확인하며 유료 모델로 자동 전환하지 않습니다. 설치된 로컬 모델도 API 사용료 0원만 뜻하며 장비·전기 비용을 측정한 것은 아닙니다. [자동 설정](docs/automatic-setup.md) · [무료 모델 정책과 공식 근거](docs/free-models.md)

### 어떤 일을 실제로 실행하나

- **준비:** 접속 인증 생성, 모델·가격 탐색, 계정 연결, 실제 추론 시험, 로컬 기록 준비.
- **탐색:** GitHub 공개 과업 조회, 선택적으로 정부24 조회, 원문 URL·수집 시각·내용 저장.
- **판단:** 같은 LangGraph 엔진으로 자본·시간·자격·근거·미확인 조건 검토.
- **결과물:** 체크리스트 Markdown, 확인된 마감의 ICS, 무료 AI 초안과 별도 호출의 검토 결과 저장.
- **재개:** 동일 실행 키는 중복 실행하지 않고, 연결 전 남은 작업을 이어서 수행. 완료 여부가 불명확한 모델 호출은 자동으로 반복하지 않음.

자동 광고 시청·임의 이벤트 응모·코인 거래·외부 신청·납품·환불·지급은 구현되어 있지 않습니다. 준비 자료를 만든 것과 돈을 받거나 외부 제출한 것을 구분합니다. [실행 상태와 재개 설계](docs/goal-execution.md)

### 명령줄에서도 실행

```bash
# 비밀값 없이 설정 상태 확인
uv run zero-agent doctor

# 무료 모델과 연결 조건 확인
uv run zero-agent setup

# 실제 공개 탐색부터 준비 결과까지 한 번에 실행
uv run zero-agent run --keyword documentation --max-items 3

# 모델 연결 없이 공개 탐색·로컬 문서만 준비
uv run zero-agent run --no-llm

# 저장된 작업 이어서 실행
uv run zero-agent resume --goal-id <실행_기록_ID>
```

키는 채팅이나 GitHub에 붙이지 않습니다. 자동 연결값은 앱이 비공개로 저장합니다. 기존 환경변수 방식은 선택한 사용자 제공 모델·외부 관측·운영 설정을 위한 고급 기능으로 유지합니다. [.env.example](.env.example)은 필수 입력표가 아닙니다.

### 로컬 OCR

이미지는 메모리에서 처리하고 원본을 저장하거나 외부 모델로 보내지 않습니다. 시스템에 Tesseract와 한국어·영어 언어 데이터가 필요합니다.

```bash
# Ubuntu / Debian
sudo apt-get install tesseract-ocr tesseract-ocr-kor tesseract-ocr-eng
tesseract --list-langs
```

Windows에서는 Tesseract를 설치하고 `tesseract.exe`가 PATH에 보이도록 설정해야 합니다. `OCR_LANGUAGE=kor+eng` 기본값에 필요한 언어 데이터가 없으면 설치 필요 상태를 반환합니다. OCR 식별자 가림은 완전한 개인정보 제거를 보장하지 않습니다. [데이터 처리 계약](docs/data-contracts.md)

## 구현한 흐름

1. **입력:** 정부24·GitHub API의 실제 응답 또는 이용자가 직접 제공한 원문을 수집합니다.
2. **공통 분석:** 출처·자격·금액·기한·자동화 허용·미확인 항목을 검토합니다.
3. **계획:** 자본·시간·작업 수 한도 내에서 조건부 순가치를 비교합니다. 근거 없는 지급 확률은 추정하지 않습니다.
4. **실행 준비:** 체크리스트, 마감 ICS, 선택적 AI 문서 초안과 독립 검토를 제공합니다.
5. **기록:** 계획·도구 결과·모델 비용을 SQLite에 저장합니다. 성과는 실제 발생 후 이용자가 증빙 요약과 함께 기록합니다.

| 기능 | 코드 상태 | 실서비스 검증 상태 |
|---|---|---|
| 통합 웹·REST API·SQLite | 구현 및 자동 테스트 | API 로컬 확인; 웹 시각 검수 미완료 |
| LangGraph 공통 계획·독립 규칙 검토 | 구현 및 자동 테스트 | 실제 사용자 평가 데이터 필요 |
| 정부24·GitHub 수집 | 공개 GitHub 무설정 조회·선택 정부24 구현 | 실행 환경의 외부망 제한으로 실제 수집 실증 미완료 |
| OCR·식별자 가림 | 구현·모의/이미지 입력 테스트 | 실제 사용자 상품권 데이터 필요 |
| 무료 모델 선택·PKCE·추론 시험·초안·별도 검토 | 구현·HTTP 모의 통합 테스트 | 실제 계정 동의 및 모델 품질 실증 필요 |
| 비용 예약·캐시·토큰 집계 | 구현·동시성/실패 테스트 | 실제 청구 및 절감 비교 필요 |
| Langfuse | 선택적 연동 코드 | 실계정 전송 확인 필요 |
| MCP stdio·Streamable HTTP | SDK 초기화·도구 호출·인증 테스트 | 대회 빌더 호환은 미확인 |
| 상품권 환불액 | 근거와 적용 조건을 입력받는 계산 구현 | 정책 자동 판정·실제 환불은 미지원 |
| 광고 시청·외부 신청·납품·환불 자동 실행 | 미구현 | 공식 권한·API·약관 확인 필요 |
| VLM 이미지 분석 | 설계만 | 원본 이미지의 외부 전송은 현재 기능에 없음 |

실제 지급액과 소멸 방지 추정액을 합산하지 않습니다. 서로 다른 통화도 임의로 합산하지 않습니다. `source_stated`는 공고에 금액이 적혀 있다는 의미이며 지급 완료라는 뜻이 아닙니다. 직접 등록한 자료는 `user_reported`로 표시합니다.

항목 상세의 **원문 대조 · 판단 결과 기록**에서 직접 확인한 수치와 근거를 입력할 수 있습니다. 저장된 인용문과 금액이 일치할 때 조건부 순가치 계산에 사용하며, 원문 자체가 공식 검증된 것으로 승격되지는 않습니다. 지급 확률 등 하나라도 모르면 그대로 `review`에 남겨둡니다.

## 프로젝트 구성

```text
src/zero_agent/
  models.py              공통 데이터·증빙·계획 계약
  engine.py              LangGraph 검증·평가·우선순위·독립 검토
  economics.py           Decimal 순가치 계산
  coupons.py             근거 입력 기반 환불액 계산
  connectors/            정부24·GitHub·로컬 OCR
  providers.py           실제 무료 모델 목록·설치된 로컬 모델 확인
  managed.py / setup.py   비공개 자동 설정·PKCE·실제 연결 시험
  goals.py               목표 실행·단계별 결과·중복 방지·재개
  llm.py                 모델 라우팅·원문 검증·캐시·비용 통제
  observability.py       내용 없는 Langfuse 관측
  actions.py             체크리스트·마감 일정 파일
  store.py               SQLite 상태·원가·성과 기록
  api.py                 FastAPI 엔드포인트
  mcp_server.py          공통 기능을 제공하는 MCP 서버
  web/                   한국어 웹 대시보드
docs/                    세부설계·출처·검증·대회 대응
scripts/evaluate.py      실제 데이터와 사람의 판단 라벨을 이용한 평가
tests/                   격리된 회귀·동시성·MCP·HTTP 모의 테스트
```

## Docker 실행 — 선택 운영 방식

Docker Compose가 설치된 환경에서 `.env` 없이 시작할 수 있습니다.

```bash
docker compose up --build
```

호스트의 `127.0.0.1:8000`에만 포트를 공개하고 인증정보는 컨테이너가 자동 생성합니다. Docker bridge를 통한 접속은 네이티브 로컬 세션으로 취급하지 않으므로, 이 운영 방식은 관리자 토큰 연결이 필요합니다. 본인 터미널에서 다음 명령으로 확인한 토큰을 앱의 **추가 연결 → 다른 컴퓨터에서 접속하는 경우**에 입력합니다.

```bash
docker compose exec zero zero-agent access-token
```

토큰은 공개 문서·로그에 올리지 않습니다. 데이터는 `zero-data` 볼륨에 저장됩니다. Docker 빌드와 브라우저 OAuth 왕복은 이 개발 환경에서 실행 검증하지 않았습니다. 가장 적은 설정으로 시작하는 지원 경로는 위의 네이티브 실행입니다.

## MCP 실행

```bash
# stdio: 로컬 MCP 클라이언트가 이 프로세스를 시작
uv run zero-mcp

# HTTP: 자동 생성한 워크스페이스 토큰으로 클라이언트 인증
uv run zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

HTTP 경로는 `/mcp`입니다. 클라이언트가 `Authorization: Bearer <API_AUTH_TOKEN>`을 전달해야 합니다. 워크스페이스의 정적 Bearer 인증입니다. OpenRouter 계정 연결과 MCP 서버 인증은 서로 다른 기능입니다. 정확한 공개 호스트 설정, 도구 목록과 빌더 연결 조건은 [MCP 설계](docs/mcp.md)를 확인하세요.

## 테스트와 실제 데이터 평가

```bash
uv run --frozen ruff check .
uv run --frozen pytest -q
node --check src/zero_agent/web/app.js

# 실제 원문·사람의 판단 라벨을 확보한 뒤에만 실행
uv run python scripts/evaluate.py data/evaluation.jsonl --output artifacts/evaluation.json
```

검증 범위와 데이터 형식은 [검증 문서](docs/verification.md)에 정리합니다. 테스트 통과는 실제 수익, 외부 API 허용, 대회 배포 완료를 의미하지 않습니다.

## 설계와 다음 작업

- [자동 연결과 사용자가 필요한 단계](docs/automatic-setup.md)
- [무료 모델의 선택·요금·한도 정책](docs/free-models.md)
- [목표 실행·결과물·재개](docs/goal-execution.md)
- [상세 아키텍처·공통 모델·API](docs/architecture.md)
- [판단·금액 계산 규칙](docs/decision-rules.md)
- [실제 데이터와 API 계약](docs/data-contracts.md)
- [LLM·비용 최적화](docs/llm-costs.md)
- [대회 공지·채점표 대응](docs/competition.md)
- [검증 결과와 남은 작업](docs/verification.md)
- [개발 순서·완료 조건](docs/roadmap.md)
- [공식 출처](docs/sources.md)

2026-12-01 기준 빌더 공개 예정일은 12월 4일, 제출 마감은 12월 11일 15:00 한국 시간입니다. 빌더 명세는 공개 후 확인해야 하며, 이 저장소를 만들었다고 참가 신청이나 제출까지 완료되는 것은 아닙니다. 기존 출품작 재제출 제한이 있어 새 서비스로 작성했으며, 출품작 소스의 단순 복사·수정을 하지 않습니다. [공식 공고](https://aifactory.space/ko/competitions/9323)
