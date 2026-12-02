"""Generate or install the local ZERO MCP entry using the client's official CLI."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from zero_agent.mcp_server import local_client_configuration

SERVER_NAME = "zero-agent"


def registration_command(client: str, launch: dict, *, scope: str = "local") -> list[str]:
    """Build argv, never shell text; paths with spaces remain single arguments."""
    executable = shutil.which(client) or client
    env = launch.get("env", {})
    if set(env) != {"DATA_DIR"}:
        raise ValueError("연결 설정에는 DATA_DIR만 전달할 수 있습니다.")
    if client == "codex":
        command = [executable, "mcp", "add", SERVER_NAME, "--env", "DATA_DIR=" + env["DATA_DIR"]]
    elif client == "claude":
        if scope not in {"local", "user"}:
            raise ValueError("지원하지 않는 Claude 설정 범위입니다.")
        command = [executable, "mcp", "add", "--scope", scope, "--env", "DATA_DIR=" + env["DATA_DIR"],
                   "--transport", "stdio", SERVER_NAME]
    else:
        raise ValueError("codex 또는 claude를 선택하세요.")
    return command + ["--", launch["command"], *launch["args"]]


def main() -> None:
    parser = argparse.ArgumentParser(description="현재 ZERO 설치를 Codex / Claude Code에 등록")
    parser.add_argument("client", choices=["codex", "claude"])
    parser.add_argument("--install", action="store_true", help="공식 클라이언트 CLI를 실행해 설정에 등록")
    parser.add_argument("--scope", choices=["local", "user"], default="local",
                        help="Claude Code 범위. local은 이 프로젝트, user는 모든 프로젝트")
    args = parser.parse_args()
    launch = local_client_configuration()["mcpServers"][SERVER_NAME]
    command = registration_command(args.client, launch, scope=args.scope)
    if not args.install:
        print(json.dumps({"client": args.client, "server": SERVER_NAME, "argv": command,
                          "installed": False, "next_step": "등록하려면 같은 명령에 --install을 추가하세요."},
                         ensure_ascii=False, indent=2))
        return
    if shutil.which(args.client) is None:
        parser.error(f"{args.client} 실행 파일이 PATH에 없습니다. 해당 클라이언트를 먼저 설치하세요.")
    project = Path(__file__).resolve().parents[1]
    try:
        subprocess.run(command, cwd=project, check=True, shell=False)
    except subprocess.CalledProcessError as exc:
        parser.exit(exc.returncode, "클라이언트가 MCP 등록을 완료하지 못했습니다. 위 오류를 확인하세요.\n")
    print("ZERO MCP 설정을 등록했습니다. AI 클라이언트에서 /mcp 연결 상태를 확인하세요.")
    print("등록 성공은 도구 실행·외부 데이터 조회·AI 문장 품질 검증 완료를 뜻하지 않습니다.")


if __name__ == "__main__":
    main()
