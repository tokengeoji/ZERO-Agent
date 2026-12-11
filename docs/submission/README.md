# ZERO MCP 공모전 제출 자료

공모전 릴리즈 **v0.4.2**의 코드 기준은 [3857b4e](https://github.com/tokengeoji/ZERO-Agent/commit/3857b4e7dd965a8f502ff8b47ef742497b911ffd)이다. 2026년 12월 11일 운영 의존성만 설치한 환경에서 공지 등록, 마감 일정 생성, 잘못된 인용 거부, 준비 문서 저장과 동일 요청 재전송 후 재조회를 확인했다. 자동 테스트 308개와 [GitHub Actions](https://github.com/tokengeoji/ZERO-Agent/actions/runs/48732766666)를 통과했다.

| 제출 자료 | 내려받기 |
|---|---|
| 기획서 · 3쪽 PDF | [기획서 PDF 다운로드](https://raw.githubusercontent.com/tokengeoji/ZERO-Agent/111c7de743e0449bddec0a718490889da8c88821/docs/submission/ZERO-MCP-proposal.pdf) |
| 외부 기술·자료 증빙 · 1쪽 PDF | [증빙 PDF 다운로드](https://raw.githubusercontent.com/tokengeoji/ZERO-Agent/111c7de743e0449bddec0a718490889da8c88821/docs/submission/ZERO-MCP-sources.pdf) |
| 시연 · 1분 48초 | [공개 이슈 처리 시연 영상](https://github.com/tokengeoji/ZERO-Agent/blob/31619c7997e3fa2050878c0c15c8dc1a866bad85/docs/submission/zero-mcp-refined-demo.mp4) |

영상은 공개 이슈 원문을 사용한 기존 MCP SDK 실행 기록이다. 기획서에는 제출 버전으로 별도 실행한 마감 변경 공지 사례를 담았다.

## 두 차례의 제품 검토

| 검토 관점 | 확인한 문제 | 반영 및 검증 |
|---|---|---|
| 1차 · MCP 엔지니어 | 텍스트 처리에 필요 없는 이미지 의존성이 운영 환경에 함께 설치됨 | OCR을 선택 설치로 분리. 운영 환경에서 Pillow와 pytesseract 미설치를 확인한 뒤 24개 도구 조회와 텍스트 처리를 실행 |
| 1차 · 공모전 심사위원 | 코드 기본 브랜치와 실제 공개 이슈 재사용 시연의 기능 차이 | 이슈 한 건의 조회·재개·종료 상태 처리를 제출 소스에 통합. 문서의 현재 상태와 과거 기록을 구분 |
| 2차 · 첫 사용자 | 체크리스트에서 마감 시각과 공고별 준비물을 바로 읽기 어려움 | 한국시간 마감과 공고 유형별 준비 항목, 한국어 미확인 상태를 출력. UTC로 입력한 시각과 기한 누락에 대한 회귀 검사 |
| 2차 · 근거 검토자 | 인용이 없는 날짜를 쓴 문서와 정상 저장을 구분하는 증거가 필요 | 마감이 12일인 공지에서 13일 인용은 거부, 정확한 인용은 저장. 재시도 후 문서 한 건과 같은 ID를 실측 |

참고한 설계는 [GitHub MCP Server](https://github.com/github/github-mcp-server)의 작업 중심 도구 사용법, [Cite-Before-Act MCP](https://huggingface.co/spaces/MCP-1st-Birthday/cite-before-act-mcp)의 실행 전 근거 표시, [Hugging Face Agents Course](https://huggingface.co/learn/agents-course/en/unit4/introduction)의 과제 단위 검증 방식이다. 확인일은 2026년 12월 11일이다. 이번 검토는 개발 과정의 자체 평가다.

## 자료 위치

| 자료 | 용도 | 현재 상태 |
|---|---|---|
| [제안서 본문](proposal.md) | 문제·이용 대상·목적·기능·구성·사용법·검증 설명 | 현재 구현 범위에 맞춘 원고 준비 |
| [심사 실행 가이드](judge-ready.md) | 공식 배점 대응, 빌더 지침, 실제 원문 두 가지, 측정 및 접수 기준 | 작성 완료, 빌더 실행 미확인 |
| [양식 참고와 항목 대응](format-reference.md) | 카테캠 기획/과제 구조와 이번 공식 필수 항목의 대응 | 실제 보관 원문을 읽고 구조만 반영 |
| [시연 구성](demo-script.md) | 5분 이내 영상 촬영 순서·보여줄 증거 | 촬영 대본 및 [기존 리허설 MP4](zero-mcp-refined-demo.mp4) 존재, 108초, 무음, 실행 기록 재생 확인. 빌더 촬영 미완료 |
| [재현 시나리오](test-scenarios.md) | 심사자가 실제 입력으로 기능·실패·재시도를 확인하는 절차 | 실행 절차 준비, 환경별 실행 결과는 별도 기록 |
| [제출·운영 점검](release-checklist.md) | 공식 서식·빌더·접근 정보·제출 버전 확인 | 외부 제출 작업 대기 |
| [외부 기술·데이터](third-party.md) | 사용 기술과 자료의 출처·권리 확인 근거 | 의존성 메타데이터와 출처 기록 |
| [코드 검증 기록](../verification.md) | 실행한 테스트와 실제 데이터 검증의 구분 | 해당 문서의 최신 실행 결과 기준 |

