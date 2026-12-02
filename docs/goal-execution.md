# MCP 목표 실행과 재개

기준일: 2026-12-02 KST, v0.4.0. 지원 목표는 `income_preparation`, 즉 **실제 경제활동 후보를 조회하고 검토 가능한 자료를 준비하는 것**이다. 목표 제목은 이 고정 흐름의 이름이며 임의 사이트에서 결제·신청·메시지를 수행하는 코드로 해석하지 않는다.

## 한 번 실행하는 과정

1. 공개 GitHub의 열린 `bounty` 이슈를 조회한다. 저장소를 지정하지 않으면 공개 검색을 사용한다. API 오류·빈 결과를 실제 상태로 기록한다.
2. `include_gov24=true`이고 정부24 키가 있으면 정부24 목록도 읽는다. 키 미설정은 선택 연결 대기로 남으며 공개 과업 준비를 막지 않는다.
3. 새로 수집한 자료와 기존에 저장한 실제 자료를 같은 LangGraph 규칙 계획에 넣는다. 초기 자본 한도는 0원, 기본 직접 소요 시간 한도는 30분이다. 모르는 자격·보상·확률·비용을 추정해 채우지 않는다.
4. 차단되지 않은 후보를 기본 3건, 최대 5건까지 골라 체크리스트를 생성·저장한다. 확인된 마감 시각이 있는 경우 ICS도 저장한다.
5. 원문 ID·URL, 조회 시각, 판단 결과, 저장한 문서 ID와 상태를 목표 실행 기록에 남긴다. 외부 제출 건수는 0, 실제 수령액은 `null`이다.
6. MCP 응답은 호스트 AI가 이어갈 `get_preparation_context` 제안을 포함한다. AI는 원문을 읽고 문서를 작성해 별도 저장·검토 도구로 전달한다.

서버 LLM·무료 모델 탐색·OAuth 경로는 없다. 목표 계약에 `include_llm`을 넣으면 잘못된 입력으로 거절한다. 모델은 연결한 AI 앱에서 사용한다.

## MCP 요청 계약

```json
{
  "request": {
    "title": "오늘 가능한 경제활동 준비",
    "keyword": "documentation",
    "max_items": 3,
    "include_gov24": true,
    "assist_mode": "draft",
    "idempotency_key": "사용자가-생성한-동일작업-식별값"
  }
}
```

`title`과 `keyword`는 선택이며 키워드를 비우면 조회 페이지 전체를 사용한다. `assist_mode`는 호스트가 이어서 작성할 결과의 `draft` 또는 `checklist` 모드다. 서버 모델 선택이 아니다. 멱등키를 생략하면 새 UUID가 생기므로, 동일 요청 재시도 때는 최초 키를 다시 사용한다.

## 공개 탐색의 범위

GitHub 기본 쿼리는 `is:issue is:open label:bounty is:public`다. 토큰이 있더라도 기본 탐색은 공개 자료로 제한한다. 실제 저장소·이슈 번호·원문을 기록하며 예시 저장소나 가짜 금액을 넣지 않는다.

목표 실행의 기본 조회는 최근 갱신 순 첫 20건이다. 키워드는 받은 페이지의 제목·본문에 적용한다. 계획은 저장된 자료 중 키워드에 맞는 최근 최대 100건을 처리한다. 전체 GitHub 또는 모든 보상 시장을 조사했다고 표현하지 않는다. `bounty` 라벨은 검토 후보라는 의미이며 지급 능력·현재 모집·AI 사용 허용의 확인은 아니다.

- [GitHub Search API](https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests)
- [이슈 공개 저장소 필터](https://docs.github.com/en/search-github/searching-on-github/searching-issues-and-pull-requests#filter-by-repository-visibility)

위 API 문서 확인 기록은 [sources.md](sources.md)를 참조한다.

## 서버 완료와 호스트 완료

`run_goal`의 `completed`는 서버의 조회·계획·로컬 문서 단계가 완료됐다는 뜻이다. 응답은 `completion_scope=server_steps_only`로 범위를 표시한다.

`client_next_steps_kind=initial_suggestions`인 후속 목록은 호스트 AI에 제안하는 시작점이다. 서버가 호스트의 전체 대화·작성·검토 완료를 추적하는 큐가 아니다. `summary.host_documents_completion=tracked_by_client`로 구분한다.

같은 원문·모드의 기존 문서는 `get_preparation_context.existing_artifacts`로 찾고 `get_artifact`로 읽어 재사용한다. 문서 저장·검토에는 별도 요청 ID·멱등키를 사용한다. [클라이언트 문서 저장 계약](client-preparation.md)

## 중복 요청과 재개

`GoalRequest.idempotency_key`가 같은 요청은 기존 목표를 반환한다. 다른 내용을 같은 키로 보내면 거부한다. SQLite에서 목표 생성·실행 lease를 원자적으로 검사하므로 같은 목표의 동시 요청이 조회를 중복 시작하지 않는다.

각 서버 단계는 `queued`, `running`, `succeeded`, `waiting_user`, `failed`, `skipped` 상태를 갖는다. 완료한 조회·계획·문서는 `resume_goal`에서 반복하지 않는다. 실패·대기 중인 안전한 읽기·로컬 준비 단계는 다시 진행한다. 프로세스가 사라진 lease는 최대 10분 이후 회수할 수 있다. 단계별 체크포인트가 실행 중 lease를 갱신한다.

결과물 ID는 목표·기회·종류에서 결정하므로 같은 단계 재시도에 문서가 추가로 쌓이지 않는다. 조회 결과가 없거나 모든 후보가 차단되면 준비 완료라고 표시하지 않고 실제 자료 추가·검색어 변경을 안내한다. 후보 전체를 새롭게 갱신하거나 완료한 계획을 다시 평가하려면 새 목표를 실행한다.

v0.3 이전의 `include_llm` 요청이 남아 있는 DB는 조회를 보존한다. 해당 목표의 재개는 제거된 서버 모델 흐름으로 돌아가지 않고 새 MCP 목표를 생성하라는 오류를 반환한다. 과거 기록을 삭제하거나 조용히 다른 실행으로 바꾸지 않는다.

현재 목표 실행은 도구 요청 안에서 수행한다. 서버가 종료된 동안 작업을 계속하는 별도 worker나 자동 스케줄러는 없다.

## 실제 동작의 범위

조회·조건 평가·체크리스트·일정·클라이언트 문서 저장은 구현된 작업이다. 외부 신청·납품·환불·입금은 구현하지 않았다. 준비 결과를 실제 수익으로 집계하지 않는다. `record_outcome`은 실제 발생 이후 사용자가 제공한 금액과 증빙을 기록하는 별도 도구이며 자동 금융 검증이 아니다.

테스트는 격리된 합성 자료로 중복 키, 동시 요청, 실패 조회 재개, 중단 뒤 로컬 준비 재개, lease, 미확인 보존, 자본 초과 차단과 빈 자료 처리를 검사한다. 실제 성과와 호스트 문서 품질 검증은 [검증 기록](verification.md)에 별도로 기록한다.
