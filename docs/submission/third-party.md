# 외부 기술·데이터와 이용조건 확인 기록

기준: **2026-12-02 KST, v0.4.0**. MCP 서버가 사용하는 직접 Python 의존성과 자료 출처를 정리한다. 버전은 [uv.lock](../../uv.lock), 직접 의존성 범위는 [pyproject.toml](../../pyproject.toml)과 대조했다. 아래 라이선스 표기는 로컬에 설치된 배포본의 `METADATA`와 동봉 라이선스 파일을 직접 읽은 결과다.

## 1. 직접 의존성

| 패키지 | 확인 버전 | 배포본 표기 | 사용 목적·공식 원본 |
|---|---|---|---|
| mcp | 1.30.0 | MIT | [Python SDK](https://github.com/modelcontextprotocol/python-sdk), MCP 도구·stdio·HTTP |
| langgraph | 1.2.24 | MIT | [LangGraph](https://github.com/langchain-ai/langgraph/tree/main/libs/langgraph), 서버 계획 단계 |
| pydantic | 2.14.4 | MIT | [Pydantic](https://github.com/pydantic/pydantic), 입력·출력 검증 |
| pydantic-settings | 2.16.3 | MIT | [Settings](https://github.com/pydantic/pydantic-settings), 환경 설정 |
| httpx | 0.29.0 | BSD-3-Clause | [HTTPX](https://github.com/encode/httpx), 원문 API 조회 |
| uvicorn | 0.55.0 | BSD-3-Clause | [Uvicorn](https://github.com/Kludex/uvicorn), 선택 HTTP 전송 |
| starlette | 1.10.0 | BSD-3-Clause | [Starlette](https://github.com/Kludex/starlette), HTTP 인증·전송 |
| Pillow | 12.3.0 | MIT-CMU | [Pillow](https://github.com/python-pillow/Pillow), 이미지 입력 확인 |
| pytesseract | 0.3.13 | Apache License 2.0 | [pytesseract](https://github.com/madmaze/pytesseract), 로컬 OCR 연결 |

개발 의존성은 pytest 9.2.0(MIT), pytest-asyncio 1.5.0(Apache-2.0), Ruff 0.17.6(MIT)로 확인했다. 각각 [pytest](https://github.com/pytest-dev/pytest), [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio), [Ruff](https://github.com/astral-sh/ruff)의 배포본 메타데이터와 라이선스 파일을 대조했다.

MIT·BSD 계열은 각 배포본의 `licenses/LICENSE` 또는 `licenses/LICENSE.md`, pytesseract는 `.dist-info/LICENSE`에서 본문을 확인했다. 라이선스 이름만 적는 것으로 배포 의무 이행을 대신하지 않으며, 빌더·컨테이너 배포에도 해당 저작권 고지와 라이선스 파일을 보존한다.

이 표는 **직접 의존성 확인 목록**이다. 전이 의존성·운영체제 패키지 전체를 조사한 SBOM은 아니다. OCR의 시스템 Tesseract 실행 파일·언어 데이터와 Python 런타임·컨테이너 기본 이미지의 실제 배포본도 최종 빌더 환경에서 별도로 확인한다. 배포 환경이 바뀌면 잠금 파일·설치 버전·라이선스 보존 여부를 다시 대조한다.

메타데이터를 다시 확인할 때는 다음을 실행할 수 있다. 아래 Python 코드는 설치된 배포본만 읽는다. `uv run`은 필요한 경우 잠금 파일의 환경을 동기화한다.

```bash
uv run --frozen python - <<'PY'
from importlib.metadata import distribution
names = (
    "mcp", "langgraph", "pydantic", "pydantic-settings", "httpx",
    "uvicorn", "starlette", "Pillow", "pytesseract",
    "pytest", "pytest-asyncio", "ruff",
)
for name in names:
    package = distribution(name)
    license_name = package.metadata.get("License-Expression") or package.metadata.get("License")
    print(name, package.version, license_name)
PY
```

## 2. 조회 자료와 사용자 제공 자료

| 자료 | 출처·이용조건 확인 | 저장·제출 범위 |
|---|---|---|
| 공공서비스 정보 | [행정안전부 데이터](https://www.data.go.kr/data/15113968/openapi.do), 2026-12-02 페이지의 무료·이용허락범위 표시 확인 | 활용 키와 실제 응답 조건 확인. 기관 원문 URL·필요 필드 사용 |
| 공개 GitHub 이슈 | [GitHub 검색 API](https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests), 2026-12-02 기술 문서 확인 | 검색 허용이 이슈 본문·첨부 코드 전체의 재배포 허락을 의미하지 않음. 관련 발췌·원문 링크 사용 |
| 상품권·공고·정책 원문 | 사용자가 실제로 확보하고 제공한 출처 | 자료별 이용조건·적용 시점 확인. 민감정보·번호·바코드 공개 제외 |
| OCR 이미지 | 사용 권한이 있는 사용자 이미지 | 로컬 OCR. 서버가 원본을 보관하거나 외부 모델로 전송하지 않음 |
| 호스트 AI 작성물 | 사용자가 연결한 AI 클라이언트·모델의 실제 출력 | 시연 시 실제 호스트·모델과 적용 조건 기록. ZERO가 모델 이용권을 제공하지 않음 |

공고를 읽거나 문서를 작성하는 권한과 외부 과업을 수행·제출·수령하는 권한은 별개다. 지급 보장·AI 사용 허용·환급 가능성을 자료의 공개 여부만으로 확정하지 않는다. [데이터 근거](../sources.md)

## 3. 기존 자료와 AI 지원 개발

카테캠 기획·과제 자료에서는 문서 설명 순서만 참고했다. 개인 자료의 본문·인물 정보·성과 수치·기존 출품작 코드는 이번 공개 저장소나 제출 원고에 옮기지 않았다. 참고 범위는 [양식 대응](format-reference.md)에 설명한다.

코드·문서 작성에 AI 도구를 사용했으며, 구현과 자동화 검증의 실제 결과는 저장소 이력과 [검증 기록](../verification.md)으로 설명한다. 합성 입력은 격리된 자동 테스트의 fixture다. 실제 사용자 원문이나 실제 금융 성과처럼 제시하지 않는다.

## 4. 최종 배포 증빙

제출 패키지에는 잠금 파일과 최종 코드 버전, 실제 배포 환경의 의존성·라이선스 고지 보존 기록, 시연에 사용한 자료의 비식별 출처를 포함한다. 외부 코드·데이터·도구의 이용조건 설명이 필요한 공식 요건은 [대회 규칙](https://aifactory.space/ko/competitions/9323/rules)의 2026-12-02 공개 내용을 기준으로 했다. 현재 문서는 확인한 근거와 남은 대조 범위를 기록하며, 전체 권리 검토가 완료됐다는 증명서가 아니다.
