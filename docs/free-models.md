# 무료 모델을 찾고 실제 연결을 확인하는 방식

작성·공식 자료 확인: **2026-12-01**. 무료 모델 이름·가격·가용성은 실행 시점의 응답으로 확인한다. 이 문서에 특정 모델을 영구 무료 또는 최고 성능이라고 고정하지 않는다. 계정 연결과 자동 설정의 전체 흐름은 [automatic-setup.md](automatic-setup.md)에 있다.

## 사용자 대신 처리하는 일

앱은 모델 목록을 읽고, 현재 작업에 필요한 조건을 확인하고, 주소와 모델 ID를 선택한다. 무료 경로의 입출력 단가를 설정한 뒤 개인정보 없는 작은 JSON 요청으로 실제 추론도 검사한다. 이용자는 모델 목록·단가 네 항목·API 주소를 서로 맞춰 입력할 필요가 없다.

| 경로 | 현재 구현한 확인·실행 | 비용의 범위 |
|---|---|---|
| `openrouter_free` | 공식 공개 목록에서 무료 변형·텍스트·JSON 조건 확인, 계정 연결 후 실제 Chat Completions 호출 | 확인된 무료 토큰 가격, 추가 요금 상한 0 요청, 제공자 보고 비용 대조 |
| `ollama` | 앱이 실행되는 기기의 설치 모델 조회, 고정 loopback 주소에서 실제 JSON 호출 | 로컬 API 이용료 0. 기기 구입비·전기요금은 미측정 |
| `custom` | 기존 사용자 정의 HTTPS 모델 연결, 설정된 단가·환율·금액 예산 사용 | 설정값에 따른 비용 계산. 제공자 보고 비용이 있으면 그것을 우선 기록 |

Ollama 조회는 앱 서버에서 실행된다. Docker 안의 `127.0.0.1`은 그 컨테이너이므로 다른 기기의 Ollama를 자동 발견했다고 표시하지 않는다. 원격 서버 주소로 바꾸거나 모델을 다운로드하는 기능은 제공하지 않는다.

## 목록 확인과 추론 성공을 구분한다

`ProviderCatalog.openrouter_models()`는 인증정보 없이 고정된 [공식 모델 API](https://openrouter.ai/api/v1/models)를 조회한다. `status`, `models`, `fetched_at`, `source`, `message`를 반환하며 실패하면 빈 목록과 실패 이유를 반환한다. 장애 때 예시 모델을 넣어 사용할 수 있는 것처럼 표시하지 않는다.

OpenRouter 후보는 다음 조건을 모두 만족해야 한다.

1. 실제 목록의 ID가 `:free`로 끝나거나 공식 무료 라우터 `openrouter/free`이다.
2. `pricing.prompt`와 `pricing.completion`이 실제로 존재하며 유한한 숫자 0이다.
3. 추가로 보고된 요청·캐시·추론·이미지 등의 요금 항목도 모두 유한한 0이다. `null`, 빈 값, 음수, 숫자가 아닌 값은 확인된 무료로 취급하지 않는다.
4. 입력과 출력에 텍스트가 있고, 지원 매개변수에 `response_format` 또는 `structured_outputs`가 있다. 명시된 endpoint 목록이 Chat Completions를 제외하면 후보에서 제외한다.
5. 같은 ID의 중복 응답이 있으면 어느 값이 맞는지 임의로 선택하지 않는다.

실제 공개 응답은 `request` 같은 부가 요금 필드를 생략할 수 있다. 생략된 필드는 0으로 채우지 않고, 원래 `pricing` 사전과 `request_price_reported=false`를 보존한다. 그 대신 실제 호출에 공식 `provider.max_price.request=0` 조건을 보낸다. **카탈로그가 보고한 가격**과 **이번 요청에서 허용하는 상한**은 서로 다른 기록이다. [모델 API 문서](https://openrouter.ai/docs/api-reference/models/get-models), [제공자 가격 상한 문서](https://openrouter.ai/docs/guides/routing/provider-selection)

후보 순서는 공개된 문맥 길이 내림차순, 같은 길이면 ID 순으로 정한다. 이는 설정을 재현하기 위한 순서다. 벤치마크나 한국어 품질을 직접 측정한 순위가 아니다. 공개 문맥 길이가 없는 경우에는 미확인으로 남긴다.

`ProviderCatalog.ollama_models()`는 `http://127.0.0.1:11434/api/tags`에서 이름과 양의 모델 파일 크기를 받은 항목만 사용한다. `-cloud`, `:cloud`, `remote_model`, `remote_host` 등의 원격 모델 표시를 제외한다. 설치 목록만으로 해당 모델의 JSON 품질을 보증하지 않으며 `capabilities_verified=false`로 남긴다. [Ollama 목록 API](https://docs.ollama.com/api/tags), [공식 응답 타입](https://github.com/ollama/ollama/blob/main/api/types.go)

`LlmService.probe()`는 선택 모델에 `{"ok":true}` 형식의 응답을 요구하는 별도 요청을 보낸다. 원문·개인자료·가상 공고를 만들거나 전송하지 않는다. 모델 응답의 JSON 형식과 실제 사용량을 확인했을 때만 `status=completed`, `verified=true`를 반환한다. 목록 조회 성공, API 키 문자열 존재, HTTP 200만으로 연결 성공을 표시하지 않는다. 이 검사도 실제 모델 호출 1회로 계산한다.

무료·로컬 연결 검사에는 설정된 출력 한도와 1,600 중 작은 값을 상한으로 적용한다. 이는 그만큼의 토큰을 미리 소비한다는 뜻이 아니다. 추론 토큰도 출력 한도를 함께 사용하므로 너무 작은 한도로 정상 모델의 응답을 중단시키는 일을 줄이기 위한 설정이다. 사용자 정의 유료 연결의 검사는 32 토큰 상한을 유지한다. [추론 토큰과 출력 한도](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)

## 무료 조건은 호출 직전에도 확인한다

설정 당시에 무료였더라도 실제 작업 때 가격이나 지원 기능이 달라질 수 있다. 캐시를 쓰지 않는 각 호출 직전에 목록을 다시 조회한다. 초안과 독립 검토는 서로 다른 두 번의 추론이므로 둘 다 확인한다. 확인할 수 없는 경우 호출을 멈추고 연결 준비를 다시 실행할 일로 남긴다.

OpenRouter 요청에는 공식 매개변수를 다음과 같이 설정한다.

```json
{
  "provider": {
    "allow_fallbacks": false,
    "require_parameters": true,
    "max_price": {
      "prompt": 0,
      "completion": 0,
      "request": 0,
      "image": 0
    }
  }
}
```

`response_format` 지원을 확인한 모델에는 JSON object 형식을 요청한다. `structured_outputs`만 확인한 모델에는 JSON schema 형식을 요청한다. 선택한 형식을 지원하지 않는 제공자로 넘어가지 않도록 `require_parameters`를 함께 적용한다. 도구 호출·웹 검색 플러그인·유료 모델 대체 목록은 보내지 않는다. [제공자 선택 문서](https://openrouter.ai/docs/guides/routing/provider-selection), [Structured Outputs 문서](https://openrouter.ai/docs/guides/features/structured-outputs)

무료 라우터 자체는 현재 사용 가능한 무료 모델 중 요청 기능에 맞는 모델을 선택하는 서비스다. 어느 모델이 언제나 응답한다거나 동일한 품질을 낸다고 가정하지 않는다. [공식 무료 라우터 문서](https://openrouter.ai/docs/guides/routing/routers/free-router)

OpenRouter와 Ollama 호환 호출에는 `max_tokens`를 사용하고 기존 사용자 정의 경로에는 기존 `max_completion_tokens` 계약을 유지한다. 응답은 크기 제한 안에서 읽고, HTTP 리디렉션을 따라 인증정보를 다른 주소에 전달하지 않는다. 고정된 로컬 Ollama 요청에는 외부 API 키나 브라우저 쿠키를 붙이지 않는다. [OpenRouter 매개변수](https://openrouter.ai/docs/api/reference/parameters), [Ollama 호환 API](https://docs.ollama.com/openai)

## 금액 0과 요청 횟수는 별도로 관리한다

무료 경로의 앱 기본 한도는 **UTC 날짜별 40회**, **최근 60초 동안 10회**다. `LLM_FREE_DAILY_LIMIT`, `LLM_FREE_PER_MINUTE_LIMIT`로 관리하며 실제 요청 직전에 SQLite 트랜잭션으로 예약한다. 연결 검사, 초안, 별도 검토, timeout, HTTP 429 등 이미 시도한 요청이 모두 횟수를 사용한다. 동일 입력의 검증된 캐시를 반환하면 새 모델 호출이나 추가 횟수 차감이 없다.

이 값은 ZERO Agent 내부 한도다. 제공자 전체 계정 잔여량이나 다른 앱에서 사용한 횟수를 보증하지 않는다. 제공자의 실제 한도와 잔여량이 우선하며, 제한에 걸리면 자동 재시도·키 교체·다른 계정 우회·유료 전환을 하지 않는다. [OpenRouter 한도 문서](https://openrouter.ai/docs/api-reference/limits)

검증한 토큰 단가가 모두 0이면 API 토큰 비용은 환율 없이 0원으로 계산할 수 있다. 이를 위해 `USD_KRW=1` 같은 가짜 환율을 저장하지 않는다. USD로 표시된 보상의 원화 가치처럼 **0이 아닌 외화 금액**은 확인한 환율이 없으면 계속 미확인이다.

사용량이 없으면 사용량을 만들어 채우지 않는다. 원장에는 미확인 호출을 남기고 준비 결과도 재검토 상태로 반환한다. 제공자가 `usage.cost`를 보고하면 토큰 수와 설정 단가의 계산보다 해당 값을 우선한다. [OpenRouter 사용량·비용 문서](https://openrouter.ai/docs/use-cases/usage-accounting)

무료 호출에 0보다 큰 비용이 보고되면 즉시 중단하고 해당 제공자의 다음 무료 호출도 차단한다. 실제 USD 값을 별도 기록으로 보존하고, 환율이 있으면 KRW로 정산하며 없으면 KRW는 미확인으로 남긴다. 초안 검토를 추가 호출하거나 오류 결과를 성공 캐시로 저장하지 않는다. 비용 기록의 차단 사유와 제공자 계정 내역을 확인한 후 운영자가 원인을 해결해야 한다. 이 차단 기록은 자동 준비나 키 재연결만으로 지워지지 않는다.

## 검증의 범위

단위 테스트는 `httpx.MockTransport`의 명시적인 합성 응답으로 가격 누락·요금 변경·JSON 지원·리디렉션·비용 불일치·횟수 제한을 검증한다. 테스트 통과는 실제 계정 발급, 실제 기기 모델 설치, 현재 제공자 추론 성공 또는 사용자의 수익 발생을 뜻하지 않는다. 실제 연결 상태는 해당 사용자 환경에서 실행한 연결 검사 결과와 시각으로 확인한다.
