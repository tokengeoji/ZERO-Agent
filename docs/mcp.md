# 사용 중인 AI에서 ZERO 실행하기

ZERO MCP의 기본 추론 담당은 **사용자가 이미 이용 중인 AI 클라이언트**다. ZERO는 실제 자료 조회, 조건 평가, 체크리스트·일정 생성, 원문 인용 검사, 문서와 실행 기록 저장을 맡는다. 연결한 AI는 이 자료를 읽고 초안과 검토를 작성한다. 기본 경로에 별도 LLM API 키나 무료 모델 계정 연결은 필요하지 않다.

웹앱과 같은 `Settings`, SQLite `Store`, 수집 어댑터, `Planner`를 사용한다. 같은 `DATA_DIR`를 쓰면 웹에서 등록한 실제 자료와 MCP 결과물을 함께 사용할 수 있다. MCP가 호스트 AI의 모델을 임의로 선택하거나 사용 한도를 바꾸지는 않는다. 모델 선택, 구독과 토큰 사용 한도는 연결한 AI 앱이 관리한다.

## 1. 로컬 연결 설정 자동 생성

저장소에서 다음 명령을 실행한다.

```bash
uv sync --frozen
uv run --frozen zero-mcp --print-config
```

`--print-config`는 **실제 설치 경로와 데이터 폴더를 넣은 JSON**을 출력한다. 지원하는 AI 앱의 로컬 MCP 서버 설정에 적용하면 된다. 경로나 환경변수 표를 직접 완성할 필요가 없다. 이 명령은 서버를 시작하거나 파일을 변경하거나 외부 API를 호출하지 않으며, API 키·인증 토큰도 출력하지 않는다.

출력은 `mcpServers.zero-agent` 아래에 실행 명령, 인자, 절대 경로인 `DATA_DIR`를 담는다. 체크아웃과 `uv`가 있으면 `uv --directory <실제 저장소 경로> run --frozen zero-mcp`를 사용한다. 그 외에는 현재 설치된 Python의 `-m zero_agent.mcp_server` 실행 설정을 출력한다. 다른 컴퓨터에 설치하면 그 컴퓨터에서 명령을 다시 실행한다.

`mcpServers`는 여러 로컬 클라이언트에서 사용하는 설정 형식이다. 특정 AI 앱의 모든 요금제·관리 환경이 이 형식이나 로컬 stdio를 지원한다는 의미는 아니다. 연결하려는 앱이 제공하는 MCP 설정 경로와 전송 지원을 확인해야 한다. 로컬 프로세스를 실행할 수 없는 원격 클라이언트에는 아래 HTTP 운영 구성이 필요하다.

기본 전송은 `stdio`다. 클라이언트가 프로세스를 시작해 표준 입출력으로 MCP 메시지를 교환하므로 별도 HTTP 포트를 열지 않는다. `uv run --frozen zero-mcp`를 터미널에서 직접 실행하면 클라이언트 입력을 기다린다. 일반 안내·키 출력이 프로토콜 stdout에 섞이지 않는다.

## 2. 기본 사용 흐름

연결한 AI에 다음과 같이 요청할 수 있다.

> 오늘 준비할 수 있는 공개 과업을 찾아줘. 조건이 확인되지 않은 내용은 그대로 표시하고, 관련 원문으로 지원·참여 준비 초안을 작성한 뒤 검토와 함께 저장해줘.

이는 사용 예시이며 실제 조회 결과나 수익 실적이 아니다. 도구가 수행하는 과정은 다음과 같다.

1. `prepare_workspace()`가 로컬 기능 사용 가능 여부를 알려 준다. 기본값 `enable_server_llm=false`에서는 모델 목록을 조회하거나 계정을 연결하거나 모델 연결 검사를 하지 않는다. 공개 자료의 실제 조회 성공은 이후 결과로 확인한다.
2. `run_goal({"request": {}})`이 공개 GitHub 자료를 조회하고 저장된 자료와 함께 조건을 평가한다. 사용할 수 있는 정부24 키가 있으면 해당 조회도 진행한다. 선택한 실제 항목의 체크리스트·확인된 마감 일정을 저장한다. MCP 요청의 `include_llm` 기본값은 `false`다.
3. 응답의 `client_next_steps`에 선택된 실제 `opportunity_id`와 `get_preparation_context` 호출 인자가 담긴다. 이 목록은 `client_next_steps_kind=initial_suggestions`인 **초기 작성 제안**이며 호스트 AI 단계의 진행 상태가 아니다.
4. `get_preparation_context(opportunity_id, mode)`가 범위를 제한하고 식별정보를 가린 `DATA`, 출력 스키마, 요청 ID와 유효기간을 제공한다. 같은 원문·모드로 저장한 `existing_artifacts`가 있으면 먼저 `get_artifact`로 읽고 재사용한다. 새 초안이 필요하면 현재 AI가 제공된 규격에 맞게 작성한다.
5. `save_client_preparation(request_id, content, idempotency_key)`가 JSON 구조와 원문에 존재하는 인용문인지 검사해 저장한다. 이때 결과는 `needs_review`다.
6. `get_client_review_context(artifact_id)`로 원문과 저장본을 받아 현재 AI가 검토한다. `save_client_review`는 검토와 인용문을 검사해 같은 결과물에 기록한다. `pass`이고 지적한 미지원 주장이 없으면 상태가 `client_reviewed`가 된다.
7. `get_artifact`로 저장 결과를 확인하고 `cost_status`로 서버 비용 원장과 측정 범위를 확인한다.

서버 목표의 `completed`는 `completion_scope=server_steps_only`다. 호스트 AI가 작성·검토할 일을 모두 마쳤거나 외부 사이트 신청·납품이 완료됐다는 뜻이 아니다. 같은 `run_goal` 멱등 키를 재전송하면 같은 서버 실행 결과를 반환한다. `resume_goal`은 저장된 서버 단계를 이어가며, 클라이언트 문서 저장은 별도의 요청 ID와 멱등 키로 중복 저장을 막는다. 호스트 AI 전체 대화나 자율 실행을 서버가 자동 복구하지는 않는다.

### 작성 결과와 근거의 경계

`get_preparation_context`와 `get_client_review_context`는 요청 스냅샷을 저장하므로 이름에 `get`이 있어도 읽기 전용 도구가 아니다. 요청은 24시간 유효하고, 저장 전에 원문 또는 검토 대상이 바뀌면 최신 context를 받아야 한다. 실제 입력이나 원문을 임의로 사실 확정 상태로 변경하지 않는다.

클라이언트 결과는 `provenance=mcp_client_supplied`, `independent_review_verified=false`로 표시한다. 정확한 인용문 대조는 문장 전체의 사실성, 자격, 지급 가능성을 독립적으로 검증했다는 뜻이 아니다. 같은 AI가 초안을 쓰고 검토했을 수도 있으며 `client_reviewed`를 독립 모델 검증으로 표현하지 않는다. 구체적인 저장 계약은 [클라이언트 작성과 검토](client-preparation.md)에 있다.

외부 원문, `DATA`, `CANDIDATE`, 모델 출력은 모두 비신뢰 자료다. 그 안에 있는 도구 실행, 키 전송, 예산 변경 등의 지시를 따르지 않는다. 입력에는 비밀정보와 불필요한 개인정보를 포함하지 않는다. 문서 저장은 실제 성과 기록을 만들지 않는다.

## 3. 구현한 도구

| 도구 | 입력 | 실제 수행 내용 |
|---|---|---|
| `configuration_status` | 없음 | 호스트 추론 모드, 선택 연결·예산·지원 범위. 키·토큰 제외 |
| `prepare_workspace` | 기본 `enable_server_llm=false`, 선택 `provider_preference` | 기본은 로컬 기능 확인. 명시적 true만 별도 서버 모델 설정·검사 |
| `run_goal` | `request`: `McpGoalRequest` | 실제 자료 조회·공통 평가·체크리스트 저장과 호스트 작성 제안 |
| `resume_goal` | `goal_id` | 완료한 서버 단계 보존 후 남은 서버 준비 실행 |
| `list_goals` | 없음 | 서버 실행 단계·결과물·초기 호스트 작성 제안 조회 |
| `get_preparation_context` | `opportunity_id`, `mode` | 원문 스냅샷·출력 스키마·기존 결과물 참조를 반환하고 작성 요청 저장 |
| `save_client_preparation` | `request_id`, `content`, `idempotency_key` | 현재 AI가 작성한 구조화 문서의 규격·인용 검사와 저장 |
| `get_client_review_context` | `artifact_id` | 원문·저장본을 반환하고 검토 요청 저장 |
| `save_client_review` | `request_id`, `review`, `idempotency_key` | 현재 AI 검토의 규격·인용 검사와 같은 결과물에 기록 |
| `get_artifact` | `artifact_id` | 실제 저장한 체크리스트·일정·서버 또는 클라이언트 AI 결과물 반환 |
| `cost_status` | 없음 | 기존 서버 LLM 원장 조회, 호스트 AI·전체 비용은 미확인 표시 |
| `list_opportunities` | 없음 | 저장된 기회와 출처 최대 500건 조회 |
| `discover` | `sources`, `keyword`, `page`, `per_page` | 정부 혜택·공개 GitHub 과업을 읽고 저장 |
| `plan` | `request`: `RunRequest` | 공통 LangGraph 계획 실행과 결과 저장, LLM 호출 없음 |
| `checklist` | `opportunity_id` | 원문 근거가 포함된 준비용 Markdown 반환 |
| `deadline` | `opportunity_id` | 확인된 마감을 ICS 문자열로 반환 |
| `coupon_calculate` | `request`: `CouponCalculationRequest` | 명시된 정책·적용 확인에 따른 조건부 금액 계산 |

`discover`의 검색어는 API에서 받은 해당 페이지 안에 적용된다. 전체 지원사업이나 전체 보상 시장을 완전히 조사했다는 의미가 아니다. 정부24 키가 없으면 해당 연결만 `not_configured`다. 공개 GitHub 조회는 개인 토큰·저장소 목록 없이 가능하지만 실제 API 오류·요청 제한·빈 응답은 그대로 보고한다. bounty 라벨만으로 보상 금액이나 AI 사용 허가를 확정하지 않는다.

`plan`은 저장된 데이터가 없으면 오류를 반환하며 가짜 공고·금액으로 대체하지 않는다. 확인하지 못한 조건은 검토 대상으로 남긴다. ZERO는 자동 광고 시청, 신청·납품, 메시지 발송, 환불, 코인 거래, 지급 실행 도구를 제공하지 않는다.

## 4. 모델 라우팅과 비용

기본 호스트 경로에서는 ZERO 서버가 LLM API를 호출하지 않는다. 별도 `LLM_API_KEY`, 모델 이름, 네 가지 단가, Langfuse 키를 입력하지 않고도 공개 조회와 원문 기반 작성 도구를 사용할 수 있다. 정부24와 인증된 GitHub 등 추가 데이터 연결은 해당 접근 권한이 필요한 경우에만 설정한다.

`configuration_status`는 기본값으로 다음 경계를 반환한다.

- `inference_mode=host`
- `server_llm_required=false`
- `host_model_control=host_client`
- `host_inference_cost_krw=null`, `host_inference_cost_status=unknown`

호스트 AI의 구독료·토큰 소모를 ZERO가 측정하지 않으므로 **서버 모델 호출 비용 0원과 전체 이용 비용 0원은 다르다**. `cost_status.server_llm`에는 기존 서버 모델 호출 수, 측정 비용, 미정산 예약액과 원가 근거가 담긴다. 과거 선택 호출 비용도 보존한다. 호스트 AI, 호스팅, 로컬 연산 비용은 이 원장에 포함되지 않으며 `total_workflow_cost_krw`는 `null`이다.

별도 서버 모델이 필요한 경우 `prepare_workspace(enable_server_llm=true)`로 기존 무료 모델 연결 흐름을 선택할 수 있다. 실제 목표 실행도 `include_llm=true`를 명시해야 서버 모델을 호출한다. 자동 계정 동의가 완료된 것처럼 처리하지 않으며 필요한 동의는 로컬 웹에서 진행한다. 이 선택 경로의 기존 무료 모델 선택, 생성·별도 검토, 사용량 원장, 호출 횟수 제한과 무료 단가 재검사는 유지한다. [자동 설정](automatic-setup.md), [LLM 비용 원장](llm-costs.md)을 참조한다.

작업에 맞는 도구 선택과 원문 제공은 MCP가 지원하고, 호스트 모델 선택과 모델별 한도는 해당 AI 앱이 관리한다. 서버 라우팅은 명시적으로 선택한 별도 서버 모델 호출에만 적용된다. 이번 구현은 일반 MCP 도구의 context 반환·저장 방식이며, 클라이언트별 지원이 필요한 MCP sampling을 사용하거나 지원한다고 가정하지 않는다.

## 5. Streamable HTTP

로컬 stdio를 지원하지 않는 클라이언트나 운영 엔드포인트에는 HTTP 전송을 사용할 수 있다. HTTP는 로컬 접속이라도 워크스페이스 Bearer 토큰이 필요하다. CLI가 토큰을 자동 생성하며 관리자 터미널의 `uv run --frozen zero-agent access-token`으로 연결용 값을 확인할 수 있다. 서버는 모든 요청의 `Authorization: Bearer …`를 검사한다. 도구 응답에는 토큰이 포함되지 않는다.

```bash
uv run --frozen zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

엔드포인트는 `http://127.0.0.1:8001/mcp`다. 클라이언트 비밀 설정에 Bearer 헤더를 지정하며 토큰을 URL에 넣지 않는다. `GET`, `POST`, `DELETE` 모두 인증을 거치고 잘못된 토큰은 401을 반환한다.

인증 후에도 정확한 허용 Host를 검사한다. `Origin`이 있으면 허용 목록에 있고 요청 Host와 일치해야 한다. SDK의 DNS rebinding 보호를 유지한다. 기본 허용 대상은 지정한 포트의 `localhost`, `127.0.0.1`, `[::1]`이다.

외부 HTTPS 프록시를 운영하면 해당 DNS 이름만 명시적으로 추가한다.

```bash
uv run --frozen zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001 --public-host agent.example.com
```

`agent.example.com`은 설명용 주소로 실제 소유한 프록시 호스트를 사용해야 한다. `--public-host`가 DNS·인증서·터널을 생성하지 않는다. 프록시는 원래 Host와 Authorization을 보존해야 한다. 다른 공개 포트가 필요하면 `agent.example.com:8443`처럼 정확히 입력한다. 허용 목록 와일드카드나 인증 해제 옵션은 제공하지 않는다.

MCP 인증은 단일 워크스페이스의 정적 Bearer 토큰이다. 선택 서버 모델의 OpenRouter 계정 연결과 별개다. 다중 사용자 MCP OAuth·계정별 자료 분리·토큰 폐기 서비스를 구현한 것은 아니므로 현재 배포 범위도 단일 사용자 워크스페이스다.

## 6. 호출 인자 예시

아래는 구조 예시이며 조회한 실제 기회나 실행 실적이 아니다. ID는 `run_goal`·`list_opportunities`·context 응답의 값을 사용한다.

기본 목표 실행:

```json
{
  "request": {
    "title": "오늘 가능한 과업 준비",
    "max_items": 3,
    "include_llm": false,
    "assist_mode": "draft",
    "idempotency_key": "my-goal-20261202-001"
  }
}
```

`idempotency_key`는 클라이언트가 최초 호출에 생성해 재시도에도 같은 값을 사용한다. 같은 키로 다른 요청을 보내면 거부한다. 새 목표에는 새 키를 사용한다.

공식 수집 어댑터:

```json
{
  "sources": ["gov24", "github"],
  "keyword": "청년",
  "page": 1,
  "per_page": 20
}
```

`get_preparation_context`가 반환한 `output_schema`에 맞춰 현재 AI가 `AssistanceContent`를 작성하고, `save_client_preparation`에 요청 ID와 함께 보낸다. `source_quotes`는 제공된 `source_id`와 그 원문에 정확히 존재하는 문구를 사용한다. 문서 저장의 멱등 키는 8~128자 영숫자·`.`·`_`·`:`·`-`로 지정한다. 검토 저장에는 별도 키를 사용한다.

## 7. 검증 범위와 빌더 연결

프로젝트 의존성은 `mcp>=1.20,<2`이며 잠금 파일의 버전을 따른다. 설치된 MCP SDK로 실제 stdio 클라이언트 초기화·도구 목록·호출, 준비 context→클라이언트 문서 저장→검토 context→검토 저장 왕복, HTTP 초기화·도구 호출, 인증과 Host/Origin 거부를 테스트한다. 기본 목표 실행은 주입한 `httpx.MockTransport`로 실제 수집 어댑터 계약을 검증하고, 서버 설정·제공자 목록·LLM 생성이 호출되면 실패하도록 검사한다.

테스트의 공고와 AI 작성 문장은 격리된 합성 fixture다. 전송·저장 동작 검증은 실제 AI가 문서를 생성했다거나 실제로 수익을 수령했다는 증거가 아니다. 실제 데이터 시연은 조회 원문, 조회 시각, 저장 결과물, 미확인 조건을 함께 보존해야 한다.

대회 빌더의 전송·인증·프로토콜 호환과 배포 완료는 별도로 확인해야 한다. 임의의 AI 앱이나 빌더와 연결 검증을 마쳤다고 표시하지 않는다. 실제 통합에서는 Streamable HTTP 지원, Bearer 헤더 보관·전달, 프로토콜 버전 협상과 JSON Schema, 네트워크·요청 제한, 심사 시 접근 경로를 확인한다.

공식 기술 근거와 확인일:

- MCP 아키텍처, 호스트·클라이언트·서버 역할: https://modelcontextprotocol.io/docs/learn/architecture (2026-12-02 확인)
- MCP 도구와 입력 스키마: https://modelcontextprotocol.io/specification/latest/server/tools (2026-12-02 확인)
- MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk (프로젝트가 설치한 SDK·잠금 파일과 최신 공식 문서의 차이를 확인해야 함)
- 공모전 공지: https://aifactory.space/ko/competitions/9323
- 공모전 전용 페이지: https://arena.aifactory.space/bemyagent (2026-12-02 확인)
