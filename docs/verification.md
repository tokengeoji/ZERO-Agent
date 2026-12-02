# 검증 기록과 남은 확인

최신 검증일: **2026-12-02 KST, v0.4.0**. 실행 환경은 Linux·Python 3.12.16이다. 이 문서는 코드 검사, 실제 자료 재생, 실제 호스트 연결, 외부 업무 실행을 각각 기록한다.

## 1. 현재 MCP 버전의 코드 검증

잠금 파일로 가상환경을 새로 설치한 뒤 실행했다. 아래 결과는 현재 MCP 전용 소스의 결과이며 이전 웹·서버 LLM 테스트 수를 포함하지 않는다.

| 검증 | 실제 결과 | 확인한 범위 |
|---|---|---|
| `uv sync --frozen --extra dev --default-index https://pypi.org/simple` | 성공, 65개 패키지 설치·ZERO 0.4.0 빌드 | 잠금 버전의 Linux 설치 |
| `uv run --frozen pytest -q` | **284 passed in 8.80s** | 현재 전체 자동 테스트 |
| `uv run --frozen ruff check .` | All checks passed | Python 정적 검사 |
| `uv lock --check --offline --default-index https://pypi.org/simple` | 성공, 68개 잠금 패키지 확인 | 잠금 파일과 프로젝트 의존성 일치 |
| `zero-mcp --check` | 성공 | 비밀값 없는 설정·기능 상태. 외부 연결은 시험하지 않음 |
| Codex·Claude 등록 스크립트 미리보기 | 성공 | 실제 경로·DATA_DIR·argv 생성, 설정 변경 없음 |
| MCP stdio | 실제 SDK subprocess 초기화·도구 탐색·호출·문서 왕복 통과 | 격리된 합성 원문·문서 입력 |
| MCP HTTP | SDK 초기화·호출·인증 회귀 통과 | Bearer, Host·Origin, DNS rebinding 경계 |
| 문서·변경 형식 | 상대 링크 누락 0건, `git diff --check` 통과 | README·docs 21개 Markdown 파일 |

자동 테스트는 격리된 합성 fixture와 모의 HTTP를 사용한다. 기본 DB에 fixture를 넣지 않는다. 테스트 수는 실제 사용자 수·유급 과업 수·금융 성과를 의미하지 않는다.

주요 회귀는 미확인 값, 정확한 인용과 통화, 마감·자격·자동화 금지, 합계 자본·시간, 원문 버전·요청 만료, 동시 저장·롤백·멱등키 충돌, 중복 성과, 달력 줄바꿈 삽입, 민감정보·서명 URL, HTTP 인증이다. MCP SDK가 잘못된 인자 값 자체를 오류에 포함하던 경로도 원문 없는 오류로 바꾸고 실제 stdio에서 재검증했다.

KST 일별 원장 날짜는 표준 `datetime.timezone`의 UTC+09:00으로 계산한다. 시스템 IANA 시간대 DB가 없는 환경에서도 한국 날짜 경계를 계산하며 기존 `day_kst` 기록은 변경하지 않는다. Windows는 별도 CI 결과로 확인한다.

## 2. 실제 GitHub 응답 3건으로 검증한 흐름

2026-12-01 GitHub 연결 도구로 실제 검색 응답을 확보했던 공개 원문은 다음과 같다.

- [relayhop/sn-monetization-runtime #1452](https://github.com/relayhop/sn-monetization-runtime/issues/1452)
- [fitzss/valun-open #9](https://github.com/fitzss/valun-open/issues/9)
- [fitzss/valun-open #8](https://github.com/fitzss/valun-open/issues/8)

2026-12-02 v0.4 소스로 원본 JSON 바이트를 수정 없이 `httpx.MockTransport`에 주입하고, **빈 임시 DB에서 in-process `FastMCP.call_tool`**을 호출했다. 직접 네트워크는 차단했다. 이 실험은 현재 이슈의 공급·지급 조건을 재확인한 조회가 아니다.

| 단계 | 관측 결과 |
|---|---|
| `discover` | 실제 저장 응답의 이슈 3건 정규화 |
| `plan` | 3건 모두 `review`, 예상 순가치 모두 `null` |
| `run_goal` | 체크리스트 3개 저장, 서버 단계 완료 |
| 원문 맥락 → 초안 → 검토 저장 | 3건 성공, 검토는 모두 `revise` |
| 결과 재조회·재사용 후보 | 3건 모두 저장본과 기존 문서 ID 확인 |
| 결과물 수 | 체크리스트 3개 + 검증용 문서 3개 = 6개 |
| 목표·초안·검토 재전송, 완료 목표 재개 | 최초 응답 유지, 추가 조회·중복 결과 생성 없음 |
| 원문 사실 | 계획·문서·검토 전후 자격·보상 등 원본 값 불변 |
| 모델 호출·외부 제출·성과 기록 | 모두 0건, 호스트·전체 비용은 `null` |

초안과 검토는 **수작업 프로토콜 검증용 fixture**다. 실제 호스트 AI가 작성한 결과나 문장 품질·실수익 실험으로 사용하지 않는다. 이 실험의 범위는 MCP 도구 디스패치이며 Codex·Claude Code·빌더 연결 성공을 의미하지 않는다. SDK stdio/HTTP 검증은 앞 절의 별도 자동 테스트 결과다.

## 3. 실제 외부 조회 시도

같은 날 별도 빈 DB에서 기본 GitHub 어댑터의 실제 httpx transport로 공개 검색 첫 페이지 3건을 요청했다. 토큰과 응답 대체는 사용하지 않았다.

- 실제 네트워크 요청 1회: `GET https://api.github.com/search/issues`.
- 결과: `ConnectError`; 도구는 안전한 `status=error`를 반환했다.
- 기회 저장 0건, 모델 호출 0회, 성과 기록 0건, 가상 자료 대체 없음.

이 개발 환경의 직접 GitHub 조회는 **성공을 확인하지 못했다**. 구체적인 DNS·인증서·네트워크 정책 원인을 이번 기록으로 확정하지 않는다. 설치 네트워크 성공과 공개 API 연결 성공은 별개의 결과다. 실제 정부24는 API 키가 없어 직접 검증하지 않았으며 정상·빈 응답·인증 실패는 모의 응답으로 검사했다.

## 4. Codex·Claude Code 확인 범위

공식 문서와 로컬 `codex-cli 0.172.0-alpha.2` 도움말로 등록 형식을 대조했다. `codex mcp list --json`에 임시 `mcp_servers` 설정을 전달하여 ZERO 검증 서버 1개만 구성되는 것을 확인했다. 사용자 기본 설정·인증·신뢰·승인 파일은 변경하지 않았다.

실제 Codex app-server 연결은 최초 초기화 응답을 받지 못했고, 문서화된 stdio·startup client 정보로 보완 시도했을 때도 **initialize 응답 전에 종료 코드 1로 종료**했다. 구체 원인은 미확인이다. 따라서 실제 Codex의 도구 목록·호출 성공으로 표시하지 않는다. 모델 turn이나 추론 요청은 실행하지 않았고 종료 뒤 자식 프로세스가 남지 않았음을 확인했다.

Claude Code 실행 파일은 이 환경에 없어 실제 실행을 검증하지 않았다. 등록 스크립트의 argv·경로·scope·비밀값 제외는 자동 테스트와 미리보기로 확인했다. 실제 AI 호스트의 문서 품질·토큰·준비 시간도 미측정이다. [연결 절차와 공식 근거](clients.md)

## 5. 배포·제출 및 실제 성과

| 항목 | 상태 |
|---|---|
| GitHub Actions | Linux·Windows의 새 설치·Ruff·pytest·MCP 점검을 설정. 해당 커밋의 [Actions 결과](https://github.com/tokengeoji/ZERO-Agent/actions)를 기준으로 판단 |
| Docker build/run | Docker 실행기가 없어 미검증. 구성 파일만 작성 |
| 실제 사용자 이미지 OCR 정확도 | 동의한 실이미지 평가 자료 미확보. 입력 경계·실패 처리는 자동 테스트 |
| 대회 빌더 배포 | 2026-12-04 예정 기술 공개 후 실제 전송·인증·운영 확인 필요 |
| 공식 제공 양식 PDF | 제안서 본문 작성. 서식 파일 확보·이식·렌더링 검수 미완료 |
| 시연 영상·운영 엔드포인트·작품 접수 | 대본·재현 절차 준비, 실제 촬영·배포·접수 미완료 |
| 실제 외부 신청·납품·환불·지급 | 현재 구현 범위에 없음 |
| 실제 수익·시간 절감·전체 비용 절감률 | 미측정. 가상 실적을 기재하지 않음 |

## 6. 실제 데이터 평가 방법

`scripts/evaluate.py`는 사람이 마련한 JSONL을 받는다. 각 행은 `data_origin=real_user_or_public_source`, 증빙을 포함한 `opportunity`, 선택 `request`, 사람이 대조한 `expected_decision`을 갖는다. 선언값만으로 자료 진위를 독립 확인하지 않는다.

```bash
uv run --frozen python scripts/evaluate.py data/evaluation.jsonl --as-of 2026-12-02T12:00:00+09:00 --output artifacts/evaluation.json
```

같은 기준 시각으로 실제 확보한 자료의 정답 일치·오류·측정 시간을 비교한다. 공급이 없으면 0건을 그대로 기록한다. 원문 URL·조회 시각·직접 조회 또는 재생 여부를 남기고, 호스트 문장의 정확도와 금융 성과는 별도로 평가한다. [심사 재현 절차](submission/test-scenarios.md)

## 7. 과거 버전 기록

v0.3의 347개 테스트는 웹·선택 서버 LLM 등 당시 기능을 포함한 결과다. [커밋 2622993](https://github.com/tokengeoji/ZERO-Agent/commit/26229937bb664e4cf0570ac6de56ae68192eb90f)과 [당시 성공 CI](https://github.com/tokengeoji/ZERO-Agent/actions/runs/46785425711)에 보존한다. 현재 MCP 버전의 결과로 합산하지 않는다.

v0.4는 MCP 전용으로 범위를 정리하고 원문 입력·OCR·성과 기록을 MCP에 연결했다. 판단 출처, 입력 오류 가림, 서명 URL, 클라이언트 등록과 현재 계약에 대한 검증을 추가했다. 삭제된 실행 경로는 Git 이력에서 확인할 수 있다.
