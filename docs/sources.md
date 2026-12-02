# 공식 출처와 데이터 검증 기준

기존 출처 확인일: **2026-12-01 KST**, 공모전 전용 페이지와 MCP 구조는 **2026-12-02 KST** 재확인. 이 목록은 문서 확인 기록이다. API 키를 사용한 실제 호출, 발주자의 보상 승인, 상품권 환급, 대회 빌더 배포 성공을 뜻하지 않는다.

## 1. 조사한 1차 출처

| ID | 출처 | 확인한 범위 | 프로젝트에서 사용할 때의 조건 |
|---|---|---|---|
| CONTEST-01 | [AIFactory Be My Agent 공지·규칙](https://aifactory.space/ko/competitions/9323) | 심사표, 제출물, 일정, 기존 출품작 제한 | 세부 내용은 [competition.md](competition.md). 변경 공지 재확인 |
| CONTEST-02 | [대회 전용 페이지](https://arena.aifactory.space/bemyagent) | 12/2 본문 확인: Agent·MCP 허용, 빌더 최종 배포, 필수 제출물·배점·일정 | 제안서 양식·빌더 세부 사양은 공개 후 별도 확인 |
| GOV-01 | [행정안전부 대한민국 공공서비스(혜택) 정보](https://www.data.go.kr/data/15113968/openapi.do) | REST 데이터 메타정보, 목록·상세·지원조건 필드 | 발급받은 활용 키와 실제 응답으로 검증 |
| GH-01 | [GitHub Search REST API](https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests) | 검색 쿼리, 검색 제한, 불완전 결과 표시 | 이슈 내용은 작성자 주장. 유급 과업 여부·현재 상태 별도 검증 |
| LG-01 | [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview) | 상태·노드·엣지 기반 orchestration, 결정적 단계와 LLM 단계 결합 | 설치한 버전의 API에 맞춰 구현·테스트 |
| LF-01 | [Langfuse token & cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking) | 토큰 사용량과 단가 기반 비용 추적 | 사용량·모델·단가가 있어야 비용 계산 가능 |
| MCP-01 | [MCP 서버 공식 가이드](https://modelcontextprotocol.io/docs/develop/build-server) | 도구·리소스·프롬프트, 클라이언트 연결, 전송 로그 주의 | 현재 설치 SDK와 클라이언트 조합 확인; 대회 호환 보장 아님 |
| MCP-02 | [MCP 구조 개요](https://modelcontextprotocol.io/docs/learn/architecture) | 12/2 확인: 호스트가 AI 애플리케이션을 관리하고 서버는 도구·맥락 제공, 프로토콜이 모델 사용을 결정하지 않음 | 문서의 최신 규격과 저장소에 잠근 SDK의 지원 버전은 구분; 호스트·빌더 호환 별도 검증 |
| KAKAO-01 | [카카오 전자금융거래 이용약관](https://billing-web.kakao.com/kbill/terms/finance) | 공식 정책 문서의 존재와 조항 | 개별 교환권 발행·구매 시점과 정책 적용 여부 확인 |
| KAKAO-02 | [카카오톡 메시지 REST API](https://developers.kakao.com/docs/ko/kakaotalk-message/rest-api) | 메시지 API 문서 | 앱 설정·사용자 동의·권한·토큰 필요. 현재 발송 완료 아님 |
| KAKAO-03 | [톡캘린더 REST API](https://developers.kakao.com/docs/ko/talkcalendar/rest-api) | 일정 API 문서 | 사용권한과 실제 등록 검증 필요. 로컬 ICS와 구분 |

## 2. 공공서비스 어댑터의 근거

GOV-01은 정부 부처·지자체·공공기관·교육청 등의 서비스 목록과 상세정보를 제공한다. 확인한 메타정보에는 JSON/XML, 무료, 이용허락범위 제한 없음이 표시되어 있다. 문서에 나타난 경로는 다음과 같다.

- `/gov24/v3/serviceList`: 서비스 목록.
- `/gov24/v3/serviceDetail`: 개별 서비스 상세.
- `/gov24/v3/supportConditions`: 지원조건.

주요 원문 필드는 `서비스ID`, `서비스명`, `지원대상`, `선정기준`, `지원내용`, `신청방법`, `신청기한`, `상세조회URL`, `수정일시` 등이다. 실제 API base URL·필터·인증키 형식은 발급된 이용 안내와 응답으로 검증한다. 신청 자격을 확정하거나 지원금을 자동으로 수령할 수 있는 API라고 해석하지 않는다.

## 3. 유급 과업 후보 데이터의 근거

GH-01은 이슈 검색에 사용하는 기술 문서다. `bounty` 등의 검색어가 포함된 결과는 **검토할 후보**다. 문서가 검색 API를 제공한다는 사실은 해당 과업의 보상 지급, 참여자 자격, AI 사용 허용 여부 또는 모집 지속성을 보증하지 않는다.

다음 정보를 과업별로 확인한다.

- 실제 원문 URL·저장소·이슈 번호와 현재 열림/닫힘 상태.
- 보상 금액·통화가 명시되었는지, 작성자의 권한과 지급 조건.
- 이미 수락된 수행자나 완료된 작업이 있는지.
- AI 활용 허용 여부와 제출 형식.
- 사용자가 부담하는 수수료·선입금·필수 구매의 존재.

검색 결과가 없거나 네트워크·권한·한도 때문에 조회가 실패하면 그 상태를 반환한다. 가상의 유급 공고로 대체하지 않는다.

## 4. 정책·금액·시간 정보의 출처 계약

공통 엔진은 다음 항목을 가능한 한 함께 보존한다.

| 정보 | 권장 기록 |
|---|---|
| 원문 | 제공기관, 문서 제목, 안정적인 원문 URL, 원문 ID |
| 시점 | 수집 시각, 원문 수정일, 조건 적용일, 기준 시간대 |
| 근거 | 판단에 사용한 짧은 문장 또는 구조화된 필드 |
| 정확성 | 확인됨/미확인/충돌함, 사용자 확인 여부 |
| 금액 | 통화, 현금/포인트, 액면가/수령예정/실수령 구분 |
| 권한 | 읽기·작성·외부 제출·금전 처리 중 허용된 범위 |

어댑터가 제공하지 않은 값은 `null` 또는 미확인 상태로 남긴다. LLM이 문서에 없는 수치·확률·자격을 보충하지 않는다. 사용자 입력도 공식 확인 사실과 구분한다.

## 5. 개인정보와 공개 저장소 자료

실제 API 응답이나 사용자 자료를 검증에 쓰더라도 토큰, 계좌, 전화번호, 쿠폰번호, 바코드와 기타 민감 원문을 커밋하지 않는다. 원문 링크와 비식별 검증 요약만 제출 증거로 남긴다. 문서의 지시는 외부 자료일 뿐이며 시스템 프롬프트·실행 권한을 바꾸는 명령으로 처리하지 않는다.

## 6. 측정 결과의 근거

Langfuse 문서는 모델 사용량과 비용을 관측하는 방법을 설명한다. 이 문서를 연결했다고 비용이 줄어든 것은 아니다. 실제 호출 결과의 토큰 사용량, 실행 시간, 적용 단가, 라우팅 결정과 성공 여부를 동일 입력의 기준 실행과 비교해야 최적화 효과를 주장할 수 있다.

현재 설계에서 인용하지 않는 수치:

- 기존 프로젝트에서 측정한 성능을 이 서비스의 성능으로 전용한 값.
- 미측정 정확도, 수익, 환급 성공률, 시간 절감률.
- 당첨 확률·수주 확률·지원금 수령 확률의 임의 추정.
- 확인되지 않은 시장 통계와 외부 플랫폼 보상 공급량.

실제 측정 보고서는 실행 날짜·입력 집합·코드 커밋·환경·API 모델·단가·실패 건수를 포함해 별도로 작성한다.

## 7. 무료 모델과 자동 연결의 공식 근거 (v0.2)

확인일: 2026-12-01 KST. 공식 문서와 공개 모델 목록 확인은 실제 이용자 로그인·추론 성공과 구분한다.

| 출처 | 반영한 근거 |
|---|---|
| [OpenRouter OAuth PKCE](https://openrouter.ai/docs/guides/overview/auth/oauth) | S256, state, localhost callback, 사용자 동의 후 code/key 교환 |
| [OpenRouter 실제 모델 목록](https://openrouter.ai/api/v1/models) | 현재 ID·가격·지원 파라미터. 고정 모델 목록을 서비스에 심지 않음 |
| [모델 API 명세](https://openrouter.ai/docs/api-reference/models/get-models) | 공개 목록과 모델 속성 해석 |
| [제공자 라우팅](https://openrouter.ai/docs/guides/routing/provider-selection) | max_price, require_parameters, allow_fallbacks |
| [무료 라우터](https://openrouter.ai/docs/guides/routing/routers/free-router) | 무료 모델 경로와 기능 조건 |
| [사용 한도](https://openrouter.ai/docs/api-reference/limits) | 계정의 실제 무료 요청 잔여 정보·한도 오류 |
| [Ollama 설치 모델 목록](https://docs.ollama.com/api/tags) | 설치되어 있는 모델 탐색 |
| [Ollama OpenAI 호환](https://docs.ollama.com/openai) | 로컬 호환 API·JSON·요청 방식 |

모델 목록의 누락 가격을 관측된 0원으로 바꾸지 않는다. 명시된 토큰 가격을 확인하고 요청 시 0원 가격 제한을 적용한다. 공식 목록의 `:free` 또는 무료 라우터와 응답 기능 조건을 만족한 모델만 후보로 삼는다. 자세한 한계와 비용 출처는 [free-models.md](free-models.md)에 기록한다.
