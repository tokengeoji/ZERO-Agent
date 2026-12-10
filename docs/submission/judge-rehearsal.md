# ZERO MCP 심사 재현

## 대표 요청

> https://github.com/tradermarketcap/tradermarketcap-open/issues/159 원문을 읽고, 개인 자격과 실제 보상 가운데 확인할 항목을 구분해 줘. 원문을 인용한 참여 준비 메모를 저장해 줘. 이전 초안이 있으면 먼저 읽어 줘.

2026-12-10 KST에 공개 GitHub 이슈와 API 응답을 확인했다. 조회 날짜에 따라 이슈의 상태와 내용이 바뀔 수 있다. [이슈 원문](https://github.com/tradermarketcap/tradermarketcap-open/issues/159) · [공식 GitHub API](https://api.github.com/repos/tradermarketcap/tradermarketcap-open/issues/159)

## 확인할 결과

1. `prepare_github_issue`에서 원문 주소, `source_kind=public_api`, 체크리스트, 다음 도구의 이름과 인자를 확인한다. 예시 원문의 보상 규칙은 공고에 적힌 정보다. 개인 자격과 돈 수령은 별도 확인 대상으로 남긴다.
2. `get_preparation_context`의 원문에서 정확한 문장을 가져와 AI가 작성한 메모에 인용한다. `save_client_preparation`과 검토 단계를 거쳐 저장한 문서 ID를 확인한다. 수정한 입력이 원문 인용과 불일치할 경우 저장 실패를 확인한다.
3. 원문이 그대로면 다시 조회해도 `existing_artifacts`에 저장한 문서가 표시된다. `get_artifact`로 준비 메모를 읽고 기존 초안을 재사용한다. 원문 조건이 바뀐 경우에는 새 작성 요청으로 평가를 갱신한다.
4. 이슈가 닫혔거나 bounty 라벨이 없음을 원문에서 확인하면 `no_open_bounty`가 나온다. 기존 후보는 계획의 차단 상태로 바뀌고 저장 문서는 그대로 조회할 수 있다. 일시적인 조회 오류나 검색 결과에 이슈가 빠진 경우에는 `source_error` 등의 안내를 확인한다. 사용자가 적법하게 확보한 원문이 있으면 `add_opportunity`로 등록하되 출처는 `user_provided`로 보관한다.

## 실행 환경

```bash
git clone --branch be-my-agent/final --single-branch https://github.com/tokengeoji/ZERO-Agent.git zero-mcp-contest
cd zero-mcp-contest
uv sync --frozen
uv run --frozen zero-mcp --check
```

제출 문서에 적힌 커밋을 재현할 때는 설치 전 `git checkout --detach`에 그 커밋을 지정한다. [MCP 연결 방법](../mcp.md)에는 로컬 호스트에 등록할 실행 명령과 HTTP 인증 방법이 있다. 공식 심사 환경의 운영 주소와 권한은 참가자 화면의 빌더 배포에서 확인한다. [공식 전용 페이지](https://arena.aifactory.space/bemyagent) · [공식 빌더](https://builder.be-myagent.ai/)
