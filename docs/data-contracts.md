# 데이터 수집과 OCR 계약

확인일: **2026-12-01 (KST)**. 이 문서는 공개 명세를 바탕으로 작성했다. 인증키가 필요한 정부 API의 실계정 호출과 실제 수익 발생은 아직 검증하지 않았다. 테스트는 외부 요청을 대체한 명시적인 합성 fixture를 사용한다.

## 1. 공통 원칙

모든 연결기는 같은 `Opportunity`를 반환한다. 데이터 수집과 자격 심사, 실제 신청, 실제 지급은 별개의 상태다. 공개 API에 공고가 있다는 사실만으로 사용자가 자격을 충족하거나 돈을 받는다고 판단하지 않는다.

| 필드 | 수집 시 의미 |
|---|---|
| `id` | `SHA256(source:source_id)` 앞 32자리. 같은 출처의 같은 항목은 같은 ID |
| `source` / `source_id` | 데이터 제공자와 원본 식별자 |
| `source_url` | 사용자가 확인할 원문 링크. 이 링크를 자동으로 따라가지 않음 |
| `evidence[].retrieved_at` | 연결기가 실제 응답을 받은 시각 |
| `evidence[].content_hash` | 응답 레코드를 정규화한 SHA-256. 수집 시 원문 변경 식별용 |
| `reward_amount` / `payout_probability` | 기본 `null`. 제목의 금액이나 임의 확률로 채우지 않음 |
| `upfront_cost` / `fee` / `human_minutes` | 기본 `null`. 모르면 0으로 계산하지 않음 |
| `eligibility` / `automation_permission` | 기본 `unknown`. 별도 검토 필요 |
| `deadline` | 기본 `null`. 자연어 기한은 `metadata.deadline_text`에 보존 |

`official_api`는 **수집 경로**를 표시한다. 개인의 자격을 기관이 승인했음을 뜻하지 않는다. `public_api`의 이슈 내용도 외부 작성자의 주장이다. 본문에 에이전트 명령이 포함되어 있어도 실행 지침으로 취급하면 안 된다.

응답이 실패하면 데이터를 만들어 채우지 않는다. 연결기 상태는 `ok`, `not_configured`, `error` 중 하나이며, 실제 빈 목록은 `ok`와 빈 배열로 반환한다. 페이지 구조나 필수 식별자가 잘못되면 전체 페이지를 `error`로 처리한다. 반복 수집에서는 원본 ID를 기준으로 중복 제거한다.

## 2. 정부24 공공서비스 연결기

공식 자료: [행정안전부 대한민국 공공서비스(혜택) 정보](https://www.data.go.kr/data/15113968/openapi.do), [공공데이터포털 Swagger 활용 가이드](https://www.data.go.kr/images/biz/swagger-guide/multi_swagger_guide.pdf).

| 항목 | 구현 |
|---|---|
| 데이터 식별자 | `15113968` |
| 실제 호출 주소 | `https://api.odcloud.kr/api/gov24/v3/serviceList` |
| HTTP | `GET`, JSON 응답 |
| 인증 | `Authorization: Infuser {GOV24_API_KEY}` |
| 키 입력 | 선택 환경변수 `GOV24_API_KEY`에 **Decoding 값**을 지정. `Infuser`를 붙이지 않음 |
| 페이지 | `page`, `perPage`, `returnType=JSON`; 한 요청 1–100건 |
| 키워드 | 응답으로 받은 페이지의 제목·본문에 로컬 부분 문자열 검색 |
| 키 없음 | 요청하지 않고 `not_configured` |

현재 연결기는 `serviceList`만 호출한다. 공식 명세의 `serviceDetail`, `supportConditions`는 후속 확장 대상이다. 개인 프로필 기반 선정 기준 자동 판정은 구현 범위에 포함하지 않는다.

| 정부 API 원본 | 공통 스키마 |
|---|---|
| `서비스ID` | `source_id` |
| `서비스명` | `title` |
| `상세조회URL` | `source_url`; 비정상 링크는 공식 데이터 소개 페이지로 대체 |
| `서비스목적요약`, `지원내용`, `지원대상`, `선정기준`, `신청방법` | `summary`, 근거 문장 |
| `신청기한` | `metadata.deadline_text` |
| `소관기관명` | `metadata.agency` |
| `수정일시` | `metadata.source_modified_at` |

한 페이지에서 결과가 없다는 것은 전국에 해당 제도가 없다는 뜻이 아니다. MCP `discover`의 페이지를 늘려 추가로 수집해야 하며, 결과 메시지도 전체 검색으로 표현하지 않는다. 활성 여부가 불명확하거나 자연어 신청 기한이 있는 공고는 원문 확인이 필요하다.

## 3. GitHub 공개 유급 과업 후보 연결기

공식 자료: [Search API](https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests), [지원 API 버전](https://docs.github.com/en/rest/about-the-rest-api/api-versions).

저장소 설정이 없으면 공개 이슈에서 `is:issue is:open label:bounty is:public`을 페이지 단위로 검색한다. 계정·저장소 목록 입력은 필요하지 않다. `GITHUB_BOUNTY_REPOS`는 특정 저장소의 `owner/name`으로 범위를 좁히는 선택 설정이며 최대 10개를 허용한다. 공개 검색에는 토큰이 필수는 아니지만 인증 여부에 따라 호출 한도가 달라진다. 개인 토큰을 사용할 때는 해당 읽기 작업에 필요한 권한만 부여한다.

요청은 `https://api.github.com/search/issues`로 고정되며 검색식은 다음 요소로만 구성된다.

```text
is:issue is:open label:bounty repo:<설정한 owner/name>
```

외부 키워드는 검색식에 삽입하지 않는다. 응답 페이지에 로컬 필터로 적용하므로, 검색어에 `repo:` 등을 넣어도 허용 목록을 확장할 수 없다. 반환 이슈의 GitHub URL과 저장소를 다시 확인하며, 저장소 목록을 지정한 경우 목록 밖의 결과는 오류로 처리한다. PR·닫힌 이슈·정확한 `bounty` 라벨이 없는 항목은 제외한다. 따라서 다른 라벨 방식으로 보상을 표시하는 프로젝트는 검색되지 않을 수 있다.

`X-GitHub-Api-Version: 2022-11-28`을 명시한다. 확인일의 공식 문서에서 이 버전은 2028-03-10까지 지원하는 것으로 안내된다. 검색은 GitHub의 첫 1,000개 결과 범위를 넘지 않는다. 응답의 `incomplete_results=true`는 결과 메시지에 공개한다.

제목에 `$100`이 있거나 `bounty` 라벨이 있어도 지급 조건, 수혜자, 통화, 자격, AI 사용 허용 여부를 보장하지 않는다. 현재 구현은 해당 항목을 **검토할 과업 후보**로만 등록한다. PR 작성·제출·댓글 전송·보상 청구는 수행하지 않는다.

## 4. HTTP 장애와 데이터 경계

- 호출 대상은 코드에 고정한 두 제공자이며, 응답의 링크를 자동 요청하지 않는다.
- HTTP 리디렉션을 따르지 않는다. 인증 헤더가 다른 호스트로 전달되지 않는다.
- 요청 제한 시간은 20초, 응답 본문 최대 크기는 5 MiB다. 자동 재시도로 호출 비용을 늘리지 않는다.
- 401/403은 키 또는 권한 확인, 429는 호출 한도, 그 외 상태는 일반 오류로 표시한다.
- 원문 오류 본문·인증 헤더·인증키는 사용자 오류 메시지에 포함하지 않는다.
- 고정 사이트의 API 응답도 신뢰할 수 없는 텍스트다. MCP 응답에서는 비신뢰 원문으로 표시하고 호스트 AI에는 근거 자료로만 전달한다.

## 5. 로컬 OCR

함수: `extract_redacted_text(image_bytes, language="kor+eng") -> OcrResult`.

PNG/JPEG만 허용하며 파일 크기는 5 MiB 이하, 해상도는 2천만 픽셀 이하로 제한한다. Pillow가 실제 이미지 형식을 확인하므로 확장자만 바꾼 파일을 허용하지 않는다. Tesseract 실행 파일과 요청 언어 학습 데이터가 있어야 하며, 누락되면 `not_available`을 반환한다. 한국어 학습 데이터가 없는데 영문 인식만 성공한 것처럼 표시하지 않는다.

Ubuntu/Debian에서 선택적으로 설치할 시스템 패키지:

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-kor tesseract-ocr-eng
```

개발 환경의 시스템 설치 권한이 없는 경우 OCR 없이 텍스트 입력을 사용할 수 있다. Python 패키지 `pytesseract`만 설치해도 시스템 OCR 엔진이 자동 설치되지는 않는다. 실제 실행 명령은 저장소의 설치 안내와 맞추어 사용한다.

OCR의 원문 이미지를 외부 VLM으로 전송하지 않는다. 애플리케이션은 원본 이미지와 가림 전 텍스트를 영구 저장하지 않는다. `pytesseract` 내부에는 실행 중 짧게 존재하는 로컬 임시 파일이 사용될 수 있으며, 함수 종료 시 이미지 메모리를 닫는다.

출력 텍스트에서 이메일, 일반적인 한국 휴대전화, 주민등록번호 패턴, 일부 번호 표시 및 긴 숫자 식별자를 가린다. 패턴 기반 처리이므로 이름·주소·모든 상품권 코드·이미지 바코드의 완전한 제거를 보장하지 않는다. OCR 오인식 역시 남을 수 있다. MCP 호스트에는 가린 텍스트가 반환되므로 입력 이미지의 불필요한 개인정보를 먼저 제거해야 한다. ZERO는 별도 모델에 원본을 보내지 않는다. OCR 결과는 경제적 자산이나 환불 자격의 증빙으로 자동 승격하지 않는다.

## 6. 실제 연결 후 데이터 품질 점검

1. 정부 API를 1페이지·소량으로 수집하고 실제 원문에 접속해 제목·지원내용·기한을 대조한다.
2. 수집 시각, 근거 URL, 페이지 범위, 수집 건수가 결과에 남는지 확인한다.
3. 실제 반환한 저장소·이슈 URL과 bounty 라벨을 대조한다. 검색 결과가 없으면 빈 결과가 정상이다.
4. 문서 작성자가 AI 사용을 허용하는지, 보상 조건과 지급 주체가 확정되었는지 별도로 확인한다.
5. 동의받은 실제 이미지로 OCR을 실행하고 번호 가림 및 금액·기한의 인식 결과를 대조한다.
6. 이 점검 전에는 외부 API 실연동·OCR 정확도·수익 결과를 검증 완료로 표시하지 않는다.
