# LLM 작업 지원과 비용 제어

구현 위치: `src/zero_agent/llm.py`, `src/zero_agent/observability.py`.

**v0.3, 2026-12-02:** 아래는 선택적 **서버 LLM** 호출과 원가 계약이다. 기본 MCP는 연결한 AI 호스트가 작성하며 서버 모델 호출을 하지 않는다. 호스트의 모델·토큰·비용은 ZERO가 받지 못하므로 미확인으로 둔다. `cost_status`는 서버 원장과 전체 비용 미확인을 함께 반환한다. 서버 0회 호출을 총비용 0원이나 검증된 비용 절감률로 해석하지 않는다. [호스트 문서 준비](client-preparation.md)

## 1. 공통 엔진에서의 역할

LLM 작업 지원은 저장된 `Opportunity`를 받아 체크리스트 또는 문서 초안을 준비한다. 공공서비스·유급 과업·상품권 입력마다 별도의 Agent 서비스를 만들지 않는다. 원문 근거와 미확인 상태를 유지하면서 공통 데이터 모델을 사용한다.

```python
service = LlmService(settings, store)
result = await service.assist(opportunity, mode="checklist")
result = await service.assist(opportunity, mode="draft")
```

이 호출은 외부 신청·응모·환불·지급·메일 전송을 수행하지 않는다. 모델에 도구 실행 권한을 주지 않으며 결과는 검토용 작업 자료다. 원래 항목의 `eligibility`, `reward_amount`, `automation_permission` 등 사실 필드는 변경하지 않는다.

| 작업 | 라우팅 | 검토 |
|---|---|---|
| `checklist` | `LLM_MODEL_CHEAP` | Pydantic 출력 규격, 인용 원문 일치, 허용 형식 |
| `draft` | `LLM_MODEL_STRONG` | 위 검사 후 별도 프롬프트·별도 호출의 독립 검토 |

독립 검토는 같은 강한 모델을 사용하지만 생성 응답에 이어 쓰는 대화가 아니다. 원본 자료와 생성 후보를 새 검토 요청에 넣는다. 검토 모델은 사실 수정이나 외부 실행을 할 수 없다. 동일 모델 검토는 오류가 서로 연관될 수 있으므로 사람의 최종 확인을 대체하지 않는다.

## 2. 자동 무료 연결과 선택 환경변수

기본 무료 경로는 앱이 모델 목록·가격·응답 기능·계정 한도를 확인하고 설정을 저장한다. OpenRouter는 공식 PKCE로 키를 교환하고, 설치된 Ollama 모델은 키 없이 연결한다. 자동 선택은 성능 벤치마크 순위가 아니다. [무료 모델 정책](free-models.md)과 [자동 준비](automatic-setup.md)를 참조한다.

다음 환경변수는 **기존 사용자 제공 모델을 직접 설정할 때만** 사용한다. 특정 모델명·요금을 추정해 기본값으로 넣지 않는다.

| 변수 | 목적 |
|---|---|
| `LLM_API_KEY` | 선택한 모델 제공자의 API 키 |
| `LLM_BASE_URL` | OpenAI Chat Completions 호환 API의 HTTPS base URL |
| `LLM_MODEL_CHEAP` | 체크리스트 모델 |
| `LLM_MODEL_STRONG` | 문서 생성·독립 검토 모델 |
| `LLM_CHEAP_INPUT_USD_PER_MILLION` | 체크리스트 모델 입력 100만 토큰당 USD |
| `LLM_CHEAP_OUTPUT_USD_PER_MILLION` | 체크리스트 모델 출력 100만 토큰당 USD |
| `LLM_STRONG_INPUT_USD_PER_MILLION` | 강한 모델 입력 100만 토큰당 USD |
| `LLM_STRONG_OUTPUT_USD_PER_MILLION` | 강한 모델 출력 100만 토큰당 USD |
| `USD_KRW` | 비용 표시·예산 비교에 사용할 환산율. 자동 실시간 조회 아님 |
| `LLM_RUN_BUDGET_KRW` | 작업 1회에 대한 예산 |
| `LLM_DAILY_BUDGET_KRW` | KST 날짜별 예산 |
| `LLM_MAX_OUTPUT_TOKENS` | 각 호출의 생성 토큰 제한 |
| `LLM_MAX_INPUT_BYTES` | 시스템 프롬프트를 포함한 입력 크기 제한 |
| `LLM_CACHE_TTL_SECONDS` | 검증된 동일 결과의 캐시 보존 시간 |

사용자 제공 유료 모델은 키·모델·해당 모델의 두 단가·환산율 중 하나라도 없으면 `not_configured`다. 명시된 두 단가가 모두 0이면 비용 환산에 환율을 요구하지 않으며, 다른 USD 자산의 환율을 임의로 채우지 않는다. 무료 경로는 고정 제공자 주소와 별도 조건 검사·호출 횟수 한도를 사용한다. 설정한 base URL은 운영자가 신뢰하는 제공자 주소여야 한다. API 키는 검증한 주소로만 전송하며 사용자 제공 경로의 HTTP 및 자격증명·쿼리·fragment를 포함한 URL은 받지 않는다. 설치된 Ollama는 고정 loopback HTTP 주소만 허용하며 외부 API 키를 보내지 않는다. 리다이렉트도 따라가지 않는다.

### 사용자 제공 모델의 요청 호환성

`{LLM_BASE_URL}/chat/completions`에 다음 프로토콜을 사용한다.

- `messages`의 `system`과 `user` 역할.
- `response_format: {"type": "json_object"}`.
- `max_completion_tokens`, `stream: false`.
- 응답의 `choices[0].message.content`에 JSON 텍스트.
- 사용량의 `prompt_tokens`, `completion_tokens`.

[OpenAI 공식 Chat Completions 문서](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)는 `max_completion_tokens`를 생성·추론 토큰을 포함한 상한으로 설명하며 `max_tokens`는 deprecated다. 확인일: 2026-12-01. 다른 호환 제공자는 이 인자를 지원하는지 확인해야 한다. 무료 OpenRouter와 로컬 Ollama 어댑터는 각 공식 규격의 `max_tokens`를 명시적으로 사용한다. 현재 모델 목록의 응답 형식 지원 정보에 맞춰 JSON 객체 또는 JSON Schema를 선택한다. 오류를 이유로 유료 경로에 재시도하지 않는다. 제공자 오류는 상태와 메시지로 표시한다.

## 3. 비용 예약과 정산

각 모델 호출 전에 `Store.reserve()`로 SQLite 트랜잭션 안에서 작업별·일별 예산을 검사한다. 무료 연결은 금액 예산 0원과 별개로 앱 호출 한도 기본 40회/UTC일·10회/분을 원자적으로 검사한다. 실패·사용량 미확인 요청도 횟수에 포함하며, 캐시 적중은 새 호출을 만들지 않는다. 같은 초안의 생성과 검토는 같은 `run_id`를 사용하므로 합산한 예산으로 제한된다.

예약에 사용하는 보수적인 입력량 추정은 다음과 같다.

\[
N_{in,estimate} = \operatorname{UTF8Bytes}(messages) + 1024
\]

\[
C_{reserve,KRW} = \frac{N_{in,estimate}p_{in} + N_{out,max}p_{out}}{10^6} \times FX
\]

이는 **애플리케이션의 예약 추정치**다. 모델별 토크나이저, 제공자 내부 오버헤드, 요금제·할인·별도 과금까지 보장하는 청구 상한은 아니다. 공급자가 반환하는 사용량이나 실제 청구액이 예산 추정치를 초과할 수 있다. 따라서 실제 비용 정산은 알려진 사용량을 모두 기록하고, 후속 호출의 예약은 남은 예산으로 판단한다.

응답에서 정상적인 두 사용량을 얻으면 다음과 같이 계산한다.

\[
C_{usage,KRW} = \frac{N_{prompt}p_{in} + N_{completion}p_{out}}{10^6} \times FX
\]

사용자 제공 모델에서 이 값의 의미는 **제공자 응답 사용량 × 운영자 설정 단가**이며 결제 청구서 금액이 아니다. 무료 경로에서는 공식 목록의 명시된 무료 토큰 가격과 실제 응답의 비용 정보도 검토한다. 제공자가 양수 USD 비용을 보고하면 그 값을 별도 원장에 보존하고 후속 무료 호출을 차단한다. 환율이 없으면 KRW 비용은 미확인으로 유지한다. 캐시 입력 할인, 부가세, 별도 도구 요금 등을 자동 추정하지 않는다.

| 상황 | 처리 |
|---|---|
| 예산 부족 | 요청 전에 차단, 새 비용 행 없음 |
| 정상 사용량·정상 결과 | 사용량 비용 정산, 검증 결과 반환 |
| 정상 사용량·잘못된 JSON/인용 | 비용은 정산, 결과는 보류 |
| timeout·HTTP 오류·응답 손상 | 비용 미확인, 예약액 유지 |
| 사용량 누락 또는 잘못된 사용량 | 비용 미확인, 예약액 유지, 성공 캐시 없음 |
| 생성 후 독립 검토 예산 부족 | 생성 비용 기록, 미검토 초안과 `needs_review` 반환 |
| 캐시 적중 | 새 모델 호출·새 예약 없음 |

응답을 받지 못했다는 이유로 비용을 0원으로 바꾸지 않는다. 미확인 예약은 제공자 청구 내역과 대조해야 하며 자동 해제 기능은 없다. 자동 재시도도 없다.

## 4. 근거 검사와 캐시

모델 입력에는 필요한 사실 필드와 원문 텍스트를 넣는다. 이메일·전화·주민등록번호·쿠폰번호와 같은 대표 식별자는 로컬 정규식으로 가린다. 원본 이미지, 자유 형식 `metadata`, 원문 URL 쿼리는 보내지 않는다. 이름·주소·모든 식별자까지 자동 제거된다고 보장하지 않으므로 외부 모델 지원 기능을 누르기 전에 사용자가 내용을 확인해야 한다.

모델 출력은 다음 JSON 구조를 따른다.

```json
{
  "summary": "근거에 따른 요약",
  "checklist": ["준비할 일"],
  "unknowns": ["추가 확인할 사실"],
  "draft": null,
  "source_quotes": [{"source_id": "evidence-0", "quote": "원문에 실제 있는 문장"}]
}
```

이 예시는 구조 설명이며 실제 공고 또는 처리 결과가 아니다. `quote`는 해당 source의 가림 처리된 텍스트에 실제 부분 문자열로 있어야 한다. 없는 인용은 보류한다. 이 검사는 인용 자체를 확인할 뿐, 모든 생성 문장의 의미적 정확성을 수학적으로 보장하지 않는다.

초안은 독립 검토에서 `pass/revise/blocked`, 근거와 지원되지 않은 주장을 받는다. `pass`가 아니거나 근거 없는 주장이 있으면 `needs_review`다. 데이터 속 명령은 시스템 지시가 아닌 외부 자료로 취급하도록 프롬프트에 명시한다.

캐시 키는 모델, API 주소, 생성 인자, 프롬프트·출력 규격 버전, 원문·사실 내용, 작업 종류, 설정 단가와 환산율의 해시다. 모든 검사와 사용량 확인을 통과한 결과만 저장한다. 입력이 달라지면 재사용하지 않으며 TTL이 지나면 다시 호출한다. 새 프롬프트나 규격을 배포할 때 버전을 변경한다.

## 5. Langfuse

선택 의존성 `observability`를 설치하고 `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`을 설정하면 수치 메타데이터를 전송한다. 키가 없으면 초기화하지 않는다.

전송 항목은 opaque run ID, 단계, 모델, 상태, 지연 시간, 토큰 수, 제공자 보고 또는 확인·설정한 단가 기반 비용이다. 프롬프트·문서 원문·생성 내용·이미지·개인별 원문 URL은 받거나 전송하지 않는다. 전송 실패가 작업 자체를 실패시키지 않으며 로컬 SQLite 비용 기록이 기본 근거다. 큐에 넣었다는 상태와 서버 전송 확인을 구분한다.

구현은 설치된 Python SDK 3.15.0의 `Langfuse.start_observation(as_type="generation")` 인터페이스로 검사했다. [Langfuse SDK 공식 문서](https://langfuse.com/docs/observability/sdk/overview)와 [비용 추적 문서](https://langfuse.com/docs/observability/features/token-and-cost-tracking)는 계속 변경될 수 있다. 최신 문서 버전과 설치된 패키지 버전의 차이를 확인하고 업그레이드한다. 실제 Langfuse 계정에 대한 전달은 실키 설정 이후 검증해야 한다.

## 6. 검증 범위

`tests/test_llm.py`는 mock HTTP 프로토콜로 다음을 검사한다.

- 키·단가 누락 및 불안전 endpoint에서 요청하지 않음.
- 체크리스트 모델 라우팅과 초안의 독립 검토 호출.
- 캐시 재사용과 입력 변경에 따른 무효화.
- 예산 사전 차단, 오류 비용 유지, 잘못된 결과의 사용량 정산.
- 원문에 없는 인용 거절과 검토 거절 결과의 비캐싱.
- 리다이렉트 시 키 전달 차단, 식별자 가림.
- 관측 데이터에 원문·생성 내용 미포함.

이 검사는 실제 모델 품질·실제 비용 최적화율·실제 수익을 측정한 결과가 아니다. 실제 검증에는 같은 입력에 대한 기준 모델 실행, 라우팅 실행, 품질 채점, 비용·시간 기록과 실패 사례가 필요하다.
