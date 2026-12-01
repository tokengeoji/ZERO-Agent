# 공통 엔진의 MCP 연결

MCP 서버는 별도 경제활동 서비스를 만들지 않는다. 웹앱과 같은 `Settings`, SQLite `Store`, 수집 어댑터, `Planner`, 체크리스트·일정·상품권 계산 코드를 호출한다. 같은 `DATA_DIR`를 설정하면 웹앱에서 등록한 입력을 MCP에서도 조회할 수 있다.

## 구현한 도구

| 도구 | 입력 | 실제 수행 내용 |
|---|---|---|
| `configuration_status` | 없음 | 연결 여부·예산·지원 범위 표시. 키·토큰 제외 |
| `prepare_workspace` | 선택 `provider_preference` | 무료 모델·인증·기록 자동 준비. 본인 계정 동의는 웹에서 진행 |
| `run_goal` | `GoalRequest` | 탐색·공통 계획·문서 준비·무료 모델 초안 실행 |
| `resume_goal` | `goal_id` | 완료한 단계 보존 후 남은 준비 실행 |
| `list_goals` | 없음 | 실행 단계·결과물·다음 사용자 행동 조회 |
| `get_artifact` | `artifact_id` | 저장된 실제 결과물 반환 |
| `list_opportunities` | 없음 | 저장된 기회와 출처 최대 500건 조회 |
| `discover` | `sources`, `keyword`, `page`, `per_page` | 정부 혜택·공개 GitHub 과업을 읽고 저장 |
| `plan` | `request`: `RunRequest` | 공통 LangGraph 계획 실행과 결과 저장 |
| `checklist` | `opportunity_id` | 원문 근거가 포함된 준비용 Markdown 반환 |
| `deadline` | `opportunity_id` | 확인된 마감을 ICS 문자열로 반환 |
| `coupon_calculate` | `request`: `CouponCalculationRequest` | 명시된 정책·적용 확인에 따른 금액 계산 |

`discover`는 외부 데이터를 읽고 로컬 저장소에 쓴다. 신청이나 유급 과업 납품은 하지 않는다. 검색어는 API에서 받은 해당 페이지 안에 적용되며, 전체 지원사업 또는 전체 GitHub 보상 시장을 검색했다는 의미가 아니다. 정부24 키가 없으면 해당 연결만 `not_configured`다. GitHub는 저장소 목록 없이 공개 탐색을 수행하며 오류·빈 응답을 구별한다.

`plan`은 저장된 데이터가 없으면 명시적인 오류를 반환한다. 미확인 조건은 검토 상태로 남기며 가짜 금액이나 테스트 공고로 대체하지 않는다. 체크리스트나 ICS를 만들었다는 사실은 신청·환불·외부 캘린더 등록이 완료되었다는 뜻이 아니다.

MCP의 목표 실행은 동일한 무료 전용 실행 서비스와 원장을 사용한다. `plan` 단독 도구는 LLM을 호출하지 않는다. 자동 제출, 외부 메시지 발송, 자동 환불, 코인 거래 도구는 제공하지 않는다.

## 1. 로컬 stdio

저장소 루트에서 의존성을 설치한 뒤 실행한다. 기본 경로는 `.env`가 필요하지 않다.

```bash
uv sync --extra dev
uv run zero-mcp
```

기본 전송 방식은 `stdio`다. MCP 클라이언트가 이 프로세스를 시작하여 표준 입출력으로 JSON-RPC 메시지를 교환한다. 터미널에서 직접 실행하고 화면이 조용한 것은 HTTP 서버가 열린 상태라는 뜻이 아니라 클라이언트 입력을 기다리는 상태다.

stdio 클라이언트 설정 예시의 경로를 실제 체크아웃 경로로 바꾼다.

```json
{
  "mcpServers": {
    "zero-agent": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/ZERO-Agent",
        "run",
        "zero-mcp"
      ]
    }
  }
}
```

위 명령은 해당 저장소를 작업 디렉터리로 사용하므로 `.env`와 `DATA_DIR`가 웹앱과 같은 기준으로 해석된다. 웹에서 연결한 비공개 자동 설정도 공유한다. 키를 Git에 올리지 않는다. stdio 연결 자체는 사용자 계정에서 시작한 로컬 프로세스이며 별도 HTTP 포트를 열지 않는다.

## 2. Streamable HTTP

HTTP는 로컬 접속이라도 워크스페이스 Bearer 토큰이 필요하다. CLI가 토큰을 자동 생성하며 관리자 터미널의 `uv run zero-agent access-token`으로 클라이언트 연결에 사용할 값을 확인할 수 있다. 서버는 모든 요청에서 `Authorization: Bearer …`를 검사한 뒤 MCP 메시지를 처리한다. 토큰 값은 응답에 포함하지 않는다.

```bash
uv run zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001
```

엔드포인트는 `http://127.0.0.1:8001/mcp`이다. 클라이언트의 비밀 설정에 Bearer 헤더를 지정한다. 토큰을 URL 쿼리스트링에 넣지 않는다. `GET`, `POST`, `DELETE` 모두 인증을 거치며, 잘못된 토큰은 401 응답을 반환한다.

인증에 성공해도 정확한 허용 Host를 확인한다. `Origin` 헤더가 있으면 허용 목록에 있고 요청 Host와 일치해야 한다. SDK의 DNS rebinding 보호도 활성화한다. 기본 허용 대상은 지정한 포트의 `localhost`, `127.0.0.1`, `[::1]`이다.

외부 HTTPS 프록시를 운영하는 경우 해당 DNS 이름만 명시적으로 추가한다.

```bash
uv run zero-mcp --transport streamable-http --host 127.0.0.1 --port 8001 --public-host agent.example.com
```

`agent.example.com`은 설명용 주소다. 실제 소유한 프록시 호스트로 바꿔야 한다. `--public-host`는 DNS·인증서·터널을 생성하지 않는다. HTTPS 프록시는 원래 Host와 Authorization을 보존해야 한다. 허용 목록을 `*`로 열거나 인증을 끄는 옵션은 제공하지 않는다. 다른 포트가 필요한 공개 호스트는 `agent.example.com:8443`처럼 정확히 입력한다.

MCP 인증은 워크스페이스의 정적 Bearer 토큰이다. 무료 모델을 연결하는 OpenRouter PKCE와 별개이며, 다중 사용자 MCP OAuth 서버나 계정별 권한 분리·토큰 폐기 서비스가 구현되어 있다는 의미가 아니다. 그런 기능이 필요한 공개 서비스는 별도의 인증 계층을 설계해야 한다.

## 3. 호출 형식

다음은 도구 인자 구조 예시다. 실제 데이터 수집 결과나 보상 실적이 아니다.

공식 수집 어댑터:

```json
{
  "sources": ["gov24", "github"],
  "keyword": "청년",
  "page": 1,
  "per_page": 20
}
```

공통 계획:

```json
{
  "request": {
    "opportunity_ids": [],
    "max_upfront_krw": "0",
    "max_human_minutes": "30",
    "time_value_per_hour_krw": "0",
    "max_actions": 5
  }
}
```

`opportunity_ids=[]`는 저장된 현재 기회를 대상으로 한다. 목록이 비어 있으면 먼저 수집하거나 웹앱에서 실제 공고를 등록해야 한다. 특정 항목만 계획할 때는 `list_opportunities`에서 반환된 실제 ID를 사용한다.

## 4. 검증 범위와 빌더 연결

현재 구현은 프로젝트의 `mcp>=1.20,<2` 의존성 범위를 따른다. 로컬에서 설치된 MCP SDK 1.30 계열을 사용하여 실제 stdio 클라이언트의 초기화·도구 목록·도구 호출, HTTP 초기화·도구 호출, 인증과 Host/Origin 거부 동작을 테스트한다. 구체적인 실행 결과는 최신 테스트 실행 기록을 기준으로 한다.

대회 빌더가 이 SDK와 같은 프로토콜·전송 방식·인증 헤더를 지원하는지는 아직 확인되지 않았다. 따라서 MCP 서버가 작동하는 것과 빌더에 배포 및 등록이 완료된 것을 구분한다. 빌더 공개 후 다음 항목을 실제로 확인해야 한다.

- Streamable HTTP 또는 다른 전송 방식 지원 여부.
- Bearer 헤더를 안전하게 저장·전달할 수 있는지.
- MCP 프로토콜 버전 협상과 JSON Schema 지원 범위.
- 외부 엔드포인트 호출, 요청 제한, 네트워크 제한, 토큰 지원 범위.
- 테스트 계정, 심사 시 접근 방법, 운영 엔드포인트 발급 절차.

공식 기술 근거:

- MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
- 전송 방식 설명: https://modelcontextprotocol.io/specification/latest/basic/transports (2026-12-01 확인. 최신 문서의 프로토콜과 이 프로젝트가 고정한 SDK의 차이를 확인해야 함)
- 공모전 공지와 제출 방식: https://aifactory.space/ko/competitions/9323 (2026-12-01 확인)
