# ZERO MCP 연결과 도구 계약

기준: 2026-12-02 KST, v0.4.0. 이 저장소는 **MCP 서버만 실행**한다. 사용자가 연결한 AI가 요청 해석·문서 작성·재검토를 맡고, ZERO는 실제 자료 조회·조건 평가·계산·문서 검증·기록을 수행한다. 별도 웹앱, 서버 LLM 호출, 제공자 가입·OAuth·모델 라우팅 경로는 포함하지 않는다.

## 1. 로컬 시작과 연결

Python 3.11–3.13과 uv가 설치된 환경에서 저장소 루트에 들어가 실행한다.

```bash
uv sync --frozen
uv run --frozen zero-mcp --check
uv run --frozen zero-mcp --print-config
```

`--check`는 비밀값 없이 로컬 설정과 기능 범위를 확인한다. 외부 API 연결이나 OCR 실행을 시험한 결과로 표시하지 않는다. `--print-config`는 실제 설치 위치, 실행 파일, 절대 `DATA_DIR`를 반영한 `mcpServers` JSON을 출력한다. 두 명령 모두 서버를 시작하거나 인증 파일을 새로 만들거나 외부 요청을 하지 않는다.

출력된 설정을 로컬 stdio를 지원하는 AI 클라이언트에 등록한다. Codex·Claude Code 등록 절차는 [README](../README.md)의 클라이언트 연결 항목을 따른다. AI 클라이언트의 명령 설치·로그인은 해당 클라이언트에서 완료되어 있어야 한다. ZERO에 별도 LLM 키를 추가하지 않는다.

`uv run --frozen zero-mcp`는 stdio 프로세스를 시작한다. AI 클라이언트가 이 프로세스를 관리하고 표준 입출력으로 메시지를 교환한다. 일반 안내나 토큰이 프로토콜 stdout에 섞이지 않는다. 로컬 stdio는 HTTP용 Bearer 토큰을 요구하거나 자동 생성하지 않는다.

설정 출력은 현재 컴퓨터의 경로를 사용한다. 다른 컴퓨터에서는 명령을 다시 실행한다. 일반 `mcpServers` 형식이 모든 AI 앱의 모든 플랜·관리 정책에서 지원된다고 가정하지 않는다.

## 2. 기본 사용 흐름

연결한 AI에 실제 과업 탐색과 준비를 요청한다. 예시 요청은 실제 실행 결과나 수익 실적이 아니다.

> 오늘 준비할 수 있는 공개 과업을 찾아줘. 미확인 조건을 그대로 표시하고, 원문을 근거로 참여 준비 문서를 작성·검토해서 저장해줘. 이미 저장한 결과가 있으면 먼저 읽고 이어서 진행해줘.

특정 공개 GitHub 이슈를 검토할 때는 `prepare_github_issue({"issue_url": "https://github.com/소유자/저장소/issues/번호"})`를 사용한다. 공개 API에서 열려 있는 `bounty` 라벨 이슈를 읽고 원문과 연결된 평가 및 체크리스트를 반환한다. 기본 호출은 `next_tool`과 `next_arguments`로 초안 준비 단계를 안내한다.

초안도 필요하면 `prepare_draft=true`를 함께 전달한다. 새 문서의 `preparation`에는 작성 자료, 스키마와 요청 ID가 들어 있다. 호스트 AI가 문서를 작성한 뒤 `next_arguments`의 요청 ID에 `content`와 `idempotency_key`를 더해 저장한다. 같은 원문으로 아직 저장하지 않은 요청이 유효하면 같은 요청을 돌려주며, 저장본이 있으면 `get_artifact`로 이동한다. 원문·출처·보상 조건이 실제로 바뀌면 새 맥락을 제공한다.

조회가 실패하면 `source_error`를 반환한다. `cached_history`가 있으면 이전에 확인한 원문 시각과 문서 참조를 제공한다. 현재 참여 여부가 미확인인 상태에서 과거에 쓴 문서를 읽는 데 사용할 수 있다.

1. `prepare_workspace()`는 사용할 수 있는 도구 범위를 알려 준다. 추가 모델 연결이나 네트워크 요청을 하지 않는다.
2. `run_goal({"request": {}})`은 공개 GitHub 자료를 조회하고 저장된 자료와 함께 조건을 평가한다. 정부24 키가 있고 조회를 선택하면 해당 목록도 수집한다. 선택된 항목의 체크리스트와 확인된 마감 일정을 저장한다.
3. `client_next_steps`에 실제 후보 ID와 `get_preparation_context` 인자가 담긴다. 이 목록은 `initial_suggestions`이며 호스트 AI의 진행 상태를 추적하는 큐가 아니다.
4. `get_preparation_context`는 가린 원문 `DATA`, 출력 규격, 요청 ID·유효기간, 같은 원문·모드의 `existing_artifacts`를 반환한다. 기존 문서는 `get_artifact`로 읽고 적절하면 재사용한다.
5. 현재 AI가 문서를 작성하고 `save_client_preparation`으로 전달한다. ZERO는 형식·정확한 인용·원문 버전·만료·멱등키를 검사하고 저장한다.
6. `get_client_review_context`로 원문과 저장본을 받아 검토하고 `save_client_review`로 기록한다. 같은 AI가 작성·검토했을 수 있으므로 독립 검증 완료로 표시하지 않는다.
7. `list_artifacts`에서 결과물의 메타데이터를 찾고 `get_artifact`로 필요한 본문을 읽는다.

서버 목표의 `completed`는 `completion_scope=server_steps_only`다. 호스트의 작성·검토나 외부 신청·납품·입금 완료를 뜻하지 않는다. 서버 단계의 재개와 개별 문서 저장 멱등성을 제공하며 호스트 AI 전체 대화의 자동 복구는 제공하지 않는다. [목표 실행 계약](goal-execution.md)

## 3. MCP 도구 목록

| 도구 | 입력 | 실제 수행 내용 |
|---|---|---|
| `configuration_status` | 없음 | 설정 유무·호스트 추론·지원 범위. 키·토큰 제외 |
| `prepare_workspace` | 없음 | 로컬 기능 범위 확인. 모델·네트워크 검사 없음 |
| `run_goal` | `request`: `GoalRequest` | 공개 자료 조회·규칙 평가·체크리스트·일정 저장 |
| `resume_goal` | `goal_id` | 실패하거나 대기 중인 서버 단계 재개 |
| `list_goals` | 없음 | 서버 단계·결과물 참조·호스트 후속 제안 조회 |
| `get_preparation_context` | `opportunity_id`, `mode=draft/checklist` | 원문 스냅샷·규격·기존 문서 참조와 작성 요청 저장 |
| `save_client_preparation` | `request_id`, `content`, `idempotency_key` | 호스트가 작성한 문서 검사·저장 |
| `get_client_review_context` | `artifact_id` | 원문·후보 문서와 검토 요청 저장 |
| `save_client_review` | `request_id`, `review`, `idempotency_key` | 호스트의 검토 근거 검사·기록 |
| `list_artifacts` | 선택 `opportunity_id`, `limit=20` | 결과물 ID·종류·상태·시각. 본문 제외, 최대 100개 |
| `get_artifact` | `artifact_id` | 실제 저장된 결과물 본문 조회 |
| `list_opportunities` | 없음 | 저장된 기회와 출처 최대 500건 조회 |
| `discover` | `sources`, 선택 `keyword/page/per_page` | 정부24·공개 GitHub 응답 수집·저장 |
| `prepare_github_issue` | `issue_url`, 선택 `prepare_draft` | 공개 GitHub 과업 한 건 저장·평가, 체크리스트, 작성 맥락 또는 저장본 참조 |
| `add_opportunity` | `request`: `OpportunityInput` | 사용자가 제공한 실제 원문을 `user_provided`로 등록 |
| `assess_opportunity` | `opportunity_id`, `request`: `AssessmentRequest` | 원문 대조 인용·금액·조건을 클라이언트 진술로 기록 |
| `plan` | `request`: `RunRequest` | LangGraph로 조건·자본·시간을 검토하고 계획 저장 |
| `checklist` | `opportunity_id` | 원문 근거가 포함된 Markdown 문자열 생성 |
| `deadline` | `opportunity_id` | 확인된 마감의 ICS 문자열 생성. 외부 캘린더 등록 없음 |
| `ocr_document` | `image_base64` | 메모리에서 로컬 OCR·식별자 가리기. 원본 저장 없음 |
| `coupon_calculate` | `request`: `CouponCalculationRequest` | 사용자 제공 정책과 적용 조건으로 조건부 환불액 계산 |
| `record_outcome` | `request`: `OutcomeRequest` | 실제 발생 이후 사용자가 제공한 성과·증빙 기록 |
| `list_outcomes` | 없음 | 사용자 신고 성과 조회. 자동 금융 검증 아님 |
| `cost_status` | 없음 | 과거 서버 모델 원장과 호스트·전체 비용 미확인 표시 |

`include_llm`과 서버 모델 선택 인자는 존재하지 않는다. 과거 버전의 서버 추론 목표는 조회만 보존하고 새 실행은 거부한다. 새 MCP 목표를 생성하면 현재 계약을 사용한다.

### 원문 등록과 조건 대조

`add_opportunity`는 종류·제목·출처 URL·멱등키를 필수로 받고 원문 요약·증거를 선택 입력한다. 실제로 확보한 자료만 전달한다. 원본 등록만으로 자격·자동화 허용·지급 확률을 확인 상태로 바꾸지 않는다.

`assess_opportunity`는 원문을 대조한 조건만 입력한다. 인용문과 금액을 대조하되 사용자 자료를 공식 API 자료로 승격하지 않는다. `confirmed_against_source=true`는 클라이언트의 진술이며, 사람이 직접 확인했다는 독립 검증은 아니다. 새 판단에는 `client_assessment`와 `provenance=mcp_client_supplied`, `human_confirmation_verified=false`를 표시한다. 돈·자격·지급 가능성을 자동 검증하거나 실제 지급을 보증하지 않는다. 별도 설명 없이 숫자나 확률을 만들어 넣지 않는다. 자세한 필드는 MCP 입력 스키마와 [데이터 계약](data-contracts.md)을 따른다.

### OCR

`ocr_document`는 이미지의 base64 데이터만 받는다. 임의 로컬 파일 경로·원격 URL을 받아 읽지 않는다. 이미지 크기·형식을 검사하고 Tesseract로 로컬 처리한다. 시스템에 Tesseract와 `OCR_LANGUAGE`의 언어 데이터가 필요하며 없으면 설치 필요 상태를 반환한다. 원본을 저장하거나 외부 모델에 전송하지 않는다. 정규식 가림은 완전한 개인정보 제거를 보장하지 않는다.

### 실제 성과 기록

`record_outcome`은 사용자 확인에 따른 기록 도구다. 과업의 실제 지급을 조회하거나 돈을 수령하는 도구가 아니다. 미래 수령 시각·잘못된 금액·중복 성과를 거부하고 `user_reported`로 보관한다. 초안이나 계획을 만들었다는 이유로 성과를 자동 생성하지 않는다.

## 4. 모델과 비용

모델 선택·추론·사용 한도는 연결한 AI 앱에서 관리한다. ZERO 서버에는 LLM API 호출 기능이 없고, 호스트 모델을 임의 변경하거나 구독을 별도 API 키로 전환하지 않는다.

`host_inference_cost_krw`와 `total_workflow_cost_krw`는 `null`이다. 호스트의 구독료·토큰, 호스팅비·전기료를 측정하지 못했으므로 전체 비용을 0원으로 표현하지 않는다. `cost_status.server_llm`은 이전 버전에서 기록한 원장을 읽기 위해 남긴 데이터이며 `cost_scope=historical_server_llm_ledger_only`로 표시한다. 새 서버 추론을 허용하는 기능이 아니다.

결과 재사용, 필요한 문서의 개별 조회, 제한된 원문 맥락으로 중복 작업을 줄인다. 실제 절감률은 동일 입력의 비용·품질·사용자 시간을 측정한 후에만 제시한다.

## 5. Streamable HTTP 운영

원격 클라이언트나 빌더가 HTTP 연결을 요구하면 다음 전송을 사용한다. 공개 HTTPS 구성과 클라이언트 인증 지원은 운영 환경에서 확인한다.

```bash
uv run --frozen zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

엔드포인트는 `http://127.0.0.1:8001/mcp`다. HTTP 시작 시 `API_AUTH_TOKEN`이 없으면 소유자 전용 파일로 생성·보관한다. 운영자가 본인 터미널에서 다음 명령을 명시적으로 실행해 연결용 값을 확인한다.

```bash
uv run --frozen zero-mcp --print-access-token
```

토큰은 AI 대화·공개 문서·영상에 넣지 않는다. 클라이언트의 비밀 설정으로 `Authorization: Bearer …`를 전달한다. 인증되지 않은 GET·POST·DELETE는 401이다. 정확한 Host를 검사하고 Origin이 있으면 허용 목록 및 요청 Host 일치를 확인한다. SDK의 DNS rebinding 보호도 유지한다.

외부 HTTPS 프록시는 정확한 DNS 이름을 허용 목록에 추가한다.

```bash
uv run --frozen zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001 --public-host agent.example.com
```

`agent.example.com`은 명령 형식 설명용 주소이며 실제 운영 엔드포인트가 아니다. 와일드카드 호스트는 허용하지 않는다. 프록시에서 Host와 Authorization을 보존해야 한다. 현재 인증은 정적 Bearer이며 OAuth 서버가 아니다. OAuth만 지원하는 클라이언트나 빌더와의 호환을 미리 주장하지 않는다.

단일 사용자 워크스페이스다. 여러 사람의 비밀자료를 같은 토큰·DB에 섞어 운영하지 않는다. 대회 빌더의 전송·인증·실행 제한은 공식 가이드 공개 후 검증한다.

## 6. 검증과 제출 범위

자동 테스트는 실제 SDK stdio 프로세스의 도구 탐색·문서 저장·검토 왕복, HTTP 초기화·도구 호출·인증, 실제 어댑터에 주입한 HTTP 응답, 원문 등록·판단·성과 출처를 확인한다. 합성 fixture는 격리된 테스트에서만 사용한다. 테스트 통과는 실제 호스트 AI 문장 품질·공고 지급·입금·대회 배포 완료를 의미하지 않는다. [검증 기록](verification.md)

ZERO는 실제 데이터 조회와 준비 작업을 수행한다. 신청·납품·환불·코인 거래·광고 시청·메시지 발송·입금 실행 도구는 제공하지 않는다. 해당 기능을 완료한 것으로 제출하지 않는다.

공식 기술 근거:

- [MCP 구조](https://modelcontextprotocol.io/docs/learn/architecture), 2026-12-02 확인. 호스트와 서버 역할을 참조하며 최신 명세와 설치 SDK의 지원 버전은 구분한다.
- [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). 잠금 파일에 설치한 SDK로 전송·도구 계약을 검증한다.
- [Be My Agent 전용 공지](https://arena.aifactory.space/bemyagent), 2026-12-02 확인. MCP 출품과 최종 빌더 배포는 별개 조건이다.
