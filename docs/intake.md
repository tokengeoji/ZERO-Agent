# 실제 원문 입력·판단 기록·OCR

기준: 2026-12-02 KST. `src/zero_agent/intake.py`는 MCP에서 호출하는 로컬 서비스다. 외부 사이트에 신청하거나 금융기관의 입금을 조회하지 않는다.

## 1. 실제 원문 등록

`add_opportunity(request)`는 이용자가 제공한 원문을 공통 `Opportunity`로 저장한다.

| 필드 | 입력 |
|---|---|
| `kind` | `grant`, `bounty`, `coupon`, `event`, `saving` |
| `title`, `source_url` | 제목과 실제 원문의 HTTP(S) 주소 |
| `idempotency_key` | 동일 등록을 재시도할 때 재사용할 8~100자 키 |
| `summary` | 원문에서 확보한 내용. 모르는 조건을 보충하지 않음 |
| `evidence` | 선택. `{url, title, excerpt}` 목록, 최대 20개 |
| `reward_amount`, `currency` | 선택. 사용자가 확인해 입력한 보상과 통화. 미확인은 `null` |
| `upfront_cost`, `fee`, `human_minutes`, `estimated_execution_cost_krw` | 선택. 근거가 있는 입력만 제공 |
| `deadline` | 선택. 시간대가 포함된 실제 마감 |

입력에서 `source`, ID, 출처 등급, 검증 완료 표시는 지정할 수 없다. 자료는 항상 `source=manual`, 증빙은 `source_kind=user_provided`로 기록한다. 입력한 금액은 `user_reported`이며 자격·자동화 허용·지급 확률은 처음에 미확인 상태다. 원문 발췌가 없고 요약이 있으면 요약을 사용자 제공 증빙으로 보관한다.

개인식별자·알려진 비밀정보 패턴·본문 URL은 문서 준비 기능과 같은 규칙으로 가린다. 별도의 원문·증빙 URL에는 계정 인증정보, 알려진 인증 query·fragment 항목, AWS·Azure·Google의 서명 매개변수를 넣을 수 없다. 일반 공고의 조회 조건과 문서 앵커는 유지한다. 패턴 기반 처리가 모든 개인정보를 식별한다는 뜻은 아니므로 공개해도 되는 원문만 입력한다.

## 2. 원문 대조와 판단 기록

`assess_opportunity(opportunity_id, request)`는 등록·수집된 자료에 MCP 클라이언트가 제공한 판단을 기록한다. 필수 입력은 `idempotency_key`, `evidence_index`, `source_quote`, `confirmed_against_source=true`, `reward_amount`이다. 확인 필드는 클라이언트의 진술이며, 서버가 사람이 직접 확인한 사실을 관측하거나 검증했다는 뜻이 아니다.

- 인용문은 선택한 저장 원문에 정확하게 존재해야 한다.
- 보상액은 해당 자료의 통화 표기가 붙은 금액과 일치해야 한다. 단순 인원수·날짜·다른 통화의 숫자를 보상으로 처리하지 않는다.
- 원·₩·KRW, 달러·$·USD, 유로·€·EUR, 엔·¥·JPY와 일반 통화 코드를 대조한다. 한국어 천·만·억 단위의 단순 표기도 처리한다. 복합 표현이나 모호한 금액은 임의로 계산해 통과시키지 않는다.
- 지급 확률을 입력하려면 근거가 필요하다. 모르면 `null`로 둔다.
- 자격과 자동화 허용 여부를 미확인 이외의 값으로 입력하려면 각각 판단 근거가 필요하다.

검사 후 금액의 `reward_basis`는 `source_stated`가 된다. 이는 **저장된 인용문에 해당 통화의 금액이 표기되어 있음을 코드가 대조했다**는 뜻이다. 지급 약속의 진위, 자격, 수행 권한, 지급 확률을 ZERO가 독립적으로 검증한 것은 아니다. 기존 자료가 사용자 제공이면 그 출처를 유지하며 금융 사실 독립 검증 플래그도 `false`다. 판단 기록만으로 성과 원장에 돈을 추가하지 않는다.

새 판단은 `metadata.client_assessment`에 저장하며 `provenance=mcp_client_supplied`, `user_confirmation=client_declared`, `human_confirmation_verified=false`, `source_authenticity=not_independently_verified`를 명시한다. 구버전 자료의 `metadata.human_assessment`는 과거 기록 그대로 보존하며 새 호출로 갱신하지 않는다. 최신 MCP 판단을 사람이 새로 확인한 기록으로 표시하지 않는다.

같은 트랜잭션 안에서 현재 원문 대조, 기회 갱신, 판단 이력과 멱등 응답 저장을 처리한다. 원문·사실 갱신 전에 만든 문서 준비 요청은 버전이 달라지므로 저장할 때 최신 맥락을 다시 받아야 한다.

## 3. 실제 성과의 사용자 신고

`record_outcome(request)`는 **이미 발생했다고 사용자가 신고한 성과**를 기록한다. 실제 기회 ID, 양수 금액, 통화, `income/recovered/saved`, 증빙 설명, 시간대가 있는 수령 시각, 멱등키가 필요하다. 미래 시각은 거부한다.

결과의 검증 출처는 `user_reported`다. 자동 금융 조회나 실제 입금 검증이 아니며, 이 도구가 지급을 실행하지도 않는다. 같은 기회의 성과를 두 번 추가해 합산하는 요청을 거부한다. 원문 보상이나 초안에 적힌 예상 금액으로 이 도구를 호출하지 않는다.

## 4. 로컬 OCR

`ocr_document(image_base64)`는 5 MiB 이하 PNG/JPEG 이미지를 strict base64 문자열로 받는다. URL·로컬 파일 경로·data URI를 입력받거나 외부 주소에서 이미지를 내려받지 않는다. OCR 엔진은 기존의 로컬 Tesseract다.

이미지 형식·픽셀 수·언어·실행 시간을 검사하고 가린 텍스트만 반환한다. 원본 이미지나 OCR 결과를 자동으로 저장하거나 외부 모델에 보내지 않는다. MCP 호스트가 전달하는 이미지가 그 호스트에서 어떻게 처리되는지는 해당 호스트의 정책과 별개다.

Tesseract 또는 요청한 언어 데이터가 없으면 `not_available`, 잘못된 이미지나 OCR 실패면 `error`다. 설치되어 있지 않은 상태에서 추출 결과를 만들어 반환하지 않는다. 금액·날짜·상품권 종류는 원본과 직접 대조한 뒤 별도로 등록한다.

## 5. 재시도와 검증

등록과 판단 기록은 같은 키·같은 입력이면 최초 저장 응답을 그대로 반환한다. 같은 키를 다른 내용이나 다른 작업에 사용하면 거부한다. 이후 원문이 바뀌어도 과거 멱등 응답은 바꾸지 않으므로 최신 상태는 기회 조회로 확인한다.

`tests/test_intake.py`는 출처 위조 차단, 미확인 보존, 민감정보 가리기, 통화 금액 대조, 원자적 저장·동시 요청·롤백, 문서 버전 무효화, 사용자 신고 중복 차단, OCR 크기·입력·설치 상태를 검증한다. 모든 테스트의 공고와 수령 입력은 격리된 합성 fixture이며 실제 과업·성과를 나타내지 않는다.
