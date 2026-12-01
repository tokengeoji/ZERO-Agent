# ZERO Agent

GitHub 저장소: [tokengeoji/ZERO-Agent](https://github.com/tokengeoji/ZERO-Agent)

**실제 경제적 기회를 찾고, 근거와 비용을 검토하고, 신청·작업 준비를 이어주는 통합 Agent.**

지원사업·유급 과업·상품권·이벤트·절약 항목은 하나의 `Opportunity`와 공통 실행 흐름을 사용합니다. 기존에 경험한 LangGraph, 역할 분리, 독립 검토, OCR, 모델 라우팅, 비용 관측을 새 서비스에 결합했습니다.

> 상태: 실행 가능한 초기 구현 `0.1.0`. 실제 API 키와 이용자의 자료를 연결하는 단계입니다. 자동 수익·환불 성공·정확도·절감률을 실증했다고 주장하지 않습니다. 저장소에 표시되는 단위 테스트는 모의 입력으로 코드 동작을 검증한 결과입니다.

## 빠른 시작

Python 3.11–3.13과 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 사용합니다.

```bash
git clone https://github.com/tokengeoji/ZERO-Agent.git
cd ZERO-Agent
cp .env.example .env
uv sync --frozen --extra dev --extra observability
uv run zero-agent doctor
uv run zero-agent serve
```

Windows PowerShell에서는 `cp` 대신 `Copy-Item .env.example .env`를 사용할 수 있습니다. 압축파일로 받았다면 압축을 푼 폴더에서 `.env.example` 복사 단계부터 진행합니다.

- 웹 화면: <http://127.0.0.1:8000>
- API 명세: <http://127.0.0.1:8000/docs>
- API 스키마: <http://127.0.0.1:8000/openapi.json>
- 상태 확인: <http://127.0.0.1:8000/health>

처음 시작할 때 데이터는 비어 있습니다. 실제 공고를 직접 등록하면 키 없이 계획·체크리스트·ICS 생성을 사용할 수 있습니다. 설정되지 않은 수집기와 LLM은 `not_configured`를 반환합니다. 가짜 기회·수령 금액·성공 기록을 채워 넣지 않습니다.

## 환경변수 입력 순서

전체 항목과 설명은 [.env.example](.env.example)에 있습니다. **키는 `.env`에만 입력하고 GitHub에는 올리지 마세요.**

| 기능 | 설정 | 비고 |
|---|---|---|
| 정부24 공공서비스 수집 | `GOV24_API_KEY` | [공공데이터포털](https://www.data.go.kr/data/15113968/openapi.do) 활용 신청 후 Decoding 키 |
| GitHub 유급 과업 후보 | `GITHUB_BOUNTY_REPOS` | 쉼표로 구분한 실제 `owner/repo`; 열린 `bounty` 라벨 이슈만 조회 |
| GitHub 인증 | `GITHUB_TOKEN` | 공개 검색은 생략 가능; 읽기 권한만 사용 |
| AI 근거 정리 | `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL_CHEAP` | JSON 응답과 `max_completion_tokens` 지원 Chat Completions 제공자 |
| AI 초안·독립 검토 | `LLM_MODEL_STRONG` | 별도 모델 호출로 검토하며 같은 작업 예산 적용 |
| AI 비용 검사 | 저비용/강한 모델의 입력·출력 `USD_PER_MILLION` 네 값, `USD_KRW` | 제공자의 현재 단가와 확인한 환산율 입력; 임의 단가 없음 |
| 비용 관측 | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` | 선택; 문서 본문 전송 안 함 |
| 외부 접속·Docker·HTTP MCP | `API_AUTH_TOKEN` | 임의의 긴 앱 접속 토큰; 제공자 키와 별도 |

`LLM_DAILY_BUDGET_KRW=1000`, `LLM_RUN_BUDGET_KRW=100`은 기본 앱 예산입니다. 비용을 측정하지 못한 호출도 예약액을 유지합니다. 토큰 사용량 × 입력한 단가를 계산하므로 제공자 청구서와 동일함을 보장하지는 않습니다. [비용 설계](docs/llm-costs.md)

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
| 정부24·GitHub 수집 | 구현·HTTP 모의 테스트 | 키·대상 저장소 설정 후 실응답 확인 필요 |
| OCR·식별자 가림 | 구현·모의/이미지 입력 테스트 | 실제 사용자 상품권 데이터 필요 |
| LLM 라우팅·초안·별도 모델 검토 | 구현·모의 API 테스트 | 실키 설정 후 모델 품질 확인 필요 |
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

## Docker 실행

Docker가 설치된 환경에서:

```bash
cp .env.example .env
# .env의 API_AUTH_TOKEN을 임의의 긴 문자열로 설정
docker compose up --build
```

웹 포트는 호스트의 `127.0.0.1:8000`에 연결합니다. 화면에서 `.env`의 `API_AUTH_TOKEN`으로 연결하세요. 데이터는 `zero-data` 볼륨에 저장됩니다. 컨테이너 빌드는 개발 환경에 Docker가 없어 아직 실행 검증하지 않았습니다.

## MCP 실행

```bash
# stdio: 로컬 MCP 클라이언트가 이 프로세스를 시작
uv run zero-mcp

# HTTP: API_AUTH_TOKEN 필수, 기본 로컬 주소
uv run zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

HTTP 경로는 `/mcp`입니다. 클라이언트가 `Authorization: Bearer <API_AUTH_TOKEN>`을 전달해야 합니다. 정적 Bearer 인증이며 OAuth 서버는 아닙니다. 정확한 공개 호스트 설정, 도구 목록과 빌더 연결 조건은 [MCP 설계](docs/mcp.md)를 확인하세요.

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

- [상세 아키텍처·공통 모델·API](docs/architecture.md)
- [판단·금액 계산 규칙](docs/decision-rules.md)
- [실제 데이터와 API 계약](docs/data-contracts.md)
- [LLM·비용 최적화](docs/llm-costs.md)
- [대회 공지·채점표 대응](docs/competition.md)
- [검증 결과와 남은 작업](docs/verification.md)
- [개발 순서·완료 조건](docs/roadmap.md)
- [공식 출처](docs/sources.md)

2026-12-01 기준 빌더 공개 예정일은 12월 4일, 제출 마감은 12월 11일 15:00 한국 시간입니다. 빌더 명세는 공개 후 확인해야 하며, 이 저장소를 만들었다고 참가 신청이나 제출까지 완료되는 것은 아닙니다. 기존 출품작 재제출 제한이 있어 새 서비스로 작성했으며, 출품작 소스의 단순 복사·수정을 하지 않습니다. [공식 공고](https://aifactory.space/ko/competitions/9323)
