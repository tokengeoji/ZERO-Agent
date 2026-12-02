# Codex와 Claude Code 연결

확인 기준: 2026-12-02 KST. 대상은 로컬 **Codex CLI/IDE**와 **Claude Code**다. ChatGPT 웹이나 모든 AI 앱이 로컬 MCP 설정 파일을 읽는다는 뜻은 아니다.

## 1. 공통 설치

Python 3.11–3.13, uv, 사용할 AI 클라이언트를 설치하고 해당 AI 계정의 정상 로그인 상태를 준비한다. ZERO의 별도 모델 계정은 필요하지 않다.

```bash
git clone https://github.com/tokengeoji/ZERO-Agent.git
cd ZERO-Agent
uv sync --frozen
uv run --frozen zero-mcp --check
```

명령은 Windows PowerShell과 macOS/Linux에서 동일하다. 경로는 등록 스크립트가 Python으로 계산하며, 공백이 있는 폴더도 shell 문자열로 재해석하지 않는다. GitHub 공개 탐색에는 외부 네트워크가 필요하고, OCR만 별도 Tesseract 설치가 필요하다.

## 2. Codex CLI

```bash
uv run --frozen python scripts/connect_client.py codex --install
codex mcp list
codex
```

Codex의 `/mcp`에서 ZERO 연결 상태를 확인한다. 등록 스크립트는 다음 공식 CLI 형태를 현재 컴퓨터 경로에 맞춰 호출한다.

```text
codex mcp add zero-agent --env DATA_DIR=<절대 데이터 경로> -- <실행 파일> <실행 인자>
```

실행 파일은 현재 uv 또는 Python이며 프로젝트 경로가 자동 반영된다. 별도 LLM 키와 인증 토큰을 등록 명령에 전달하지 않는다. Codex CLI/IDE의 설정과 ChatGPT 웹의 플러그인 설치는 다른 경로다.

## 3. Claude Code

```bash
uv run --frozen python scripts/connect_client.py claude --install
claude
```

현재 프로젝트 범위로 등록한다. `/mcp`에서 연결과 클라이언트가 요청하는 승인을 확인한다. 모든 프로젝트에서 사용할 경우에는 다음과 같이 범위를 지정한다.

```bash
uv run --frozen python scripts/connect_client.py claude --scope user --install
```

스크립트는 `claude mcp add --scope ... --env DATA_DIR=... --transport stdio zero-agent -- ...`를 사용한다. `--` 이후는 서버 실행 인자다. 사용자의 AI 모델·로그인·권한 설정을 변경하지 않는다.

## 4. 설정을 먼저 확인하거나 다른 클라이언트에 연결

`--install` 없이 실행하면 실제 argv와 미설치 상태만 출력한다.

```bash
uv run --frozen python scripts/connect_client.py codex
uv run --frozen zero-mcp --print-config
```

첫 명령은 Codex 등록 계획, 둘째는 일반 `mcpServers` JSON이다. `--install`은 클라이언트 설정에 `zero-agent`라는 서버를 등록/갱신하는 명시적 동작이다. 같은 이름의 다른 구성이 있다면 출력 계획과 기존 구성을 먼저 대조한다.

## 5. 연결 후 실제 도구 확인

먼저 조회만 수행한다.

> ZERO의 configuration_status와 prepare_workspace를 호출해서 사용할 수 있는 기능을 확인해줘.

이후 실제 API 또는 실제로 제공한 원문으로 작업한다.

> ZERO로 공개 과업을 조회하고 미확인 조건을 유지해줘. 실제로 가져온 자료로 체크리스트를 준비하고, 근거 있는 초안을 작성해서 검토와 함께 저장해줘. 기존 문서가 있으면 먼저 읽어줘.

모델이 답변만 만들고 도구를 호출하지 않았다면 저장된 결과가 있다고 표시하면 안 된다. `list_artifacts`로 ID를 조회하고 `get_artifact`로 실제 저장본을 확인한다. `configuration_status`가 준비됨인 것과 외부 API 조회 성공은 다르다.

## 6. 연결이 안 될 때

| 증상 | 확인할 내용 |
|---|---|
| `codex` / `claude`를 찾을 수 없음 | 해당 클라이언트가 설치되어 있고 PATH에 노출되는지 확인 |
| uv/Python 실행 오류 | `uv sync --frozen`, `zero-mcp --check`를 같은 저장소에서 실행 |
| 도구가 목록에 없음 | 클라이언트를 다시 시작하고 `/mcp`에서 활성 상태·프로젝트 범위 확인 |
| 공개 조회 오류 | 제공자 API 오류·인터넷·요청 한도. 0건과 오류를 구분 |
| 정부24 `not_configured` | 선택 키를 연결하지 않은 상태. GitHub/직접 원문 등록은 사용 가능 |
| OCR `not_available` | Tesseract 실행 파일·요청 언어 데이터 설치 여부 |
| 원문 변경/만료 오류 | 최신 context를 다시 받아 문서를 작성/검토 |
| HTTP 연결 실패 | `/mcp` 경로, Bearer 인증, Host/Origin, 정확한 HTTPS 호스트 설정 |

## 7. 근거와 확인 범위

- [OpenAI 공식 MCP 안내](https://developers.openai.com/codex/mcp/): stdio/HTTP, `codex mcp add`, CLI/IDE 설정과 웹의 구분. 2026-12-02 확인.
- [Claude Code 공식 MCP 안내](https://code.claude.com/docs/en/mcp): stdio 등록, 환경변수, scope, `--` 구분자, `/mcp`. 2026-12-02 확인.
- 이 개발 환경에서 설치된 `codex-cli 0.172.0-alpha.2`의 `mcp add --help`를 직접 확인했다.
- Codex 임시 MCP 설정 파싱은 성공했지만, 이 환경의 app-server가 초기화 응답 전에 종료해 실제 호스트의 도구 실행은 확인하지 못했다.
- Claude Code 실행 파일은 이 환경에 없으므로 실제 Claude Code 실행을 통과했다고 주장하지 않는다.
- SDK 왕복·클라이언트 등록 계획·실제 호스트 연결·호스트 추론 품질의 검증 결과는 [verification.md](verification.md)에 각각 기록한다.
