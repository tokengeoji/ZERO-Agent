import argparse
import asyncio
import json

import uvicorn

from .config import Settings
from .managed import ensure_local_auth, load_managed_settings


def main():
    parser = argparse.ArgumentParser(description="ZERO Agent: 자동 연결부터 오늘 할 일 실행까지")
    parser.add_argument("command", choices=["serve", "doctor", "setup", "run", "resume", "access-token"],
                        nargs="?", default="serve")
    parser.add_argument("--provider", choices=["auto", "openrouter_free", "ollama"], default="auto")
    parser.add_argument("--keyword", default="", help="찾을 과업 키워드 (생략 가능)")
    parser.add_argument("--max-items", type=int, default=3)
    parser.add_argument("--goal-id", help="이어서 실행할 작업 ID")
    parser.add_argument("--idempotency-key", help="같은 요청의 중복 실행 방지 키")
    parser.add_argument("--no-llm", action="store_true", help="공개 탐색과 로컬 결과물만 준비")
    parser.add_argument("--open", action="store_true", help="서버 시작 시 이 컴퓨터의 웹 화면 열기")
    args = parser.parse_args()
    settings = load_managed_settings(Settings())
    if args.command == "doctor":
        import shutil
        status = settings.public_status()
        status["tesseract_installed"] = bool(shutil.which("tesseract"))
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return
    settings = ensure_local_auth(settings)
    if args.command == "access-token":
        # Explicit administrator command only; never included in doctor, startup logs or API status.
        print(settings.api_auth_token.get_secret_value())
        return
    if args.command in {"setup", "run", "resume"}:
        from .goals import GoalRequest, GoalService
        from .setup import SetupManager
        from .store import Store

        store = Store(settings.data_dir / "zero.sqlite3")
        setup = SetupManager(settings, store)
        async def execute():
            if args.command == "setup":
                return await setup.prepare(args.provider)
            service = GoalService(settings, store, setup=setup)
            if args.command == "resume":
                if not args.goal_id:
                    parser.error("resume에는 --goal-id가 필요합니다.")
                return await service.resume(args.goal_id)
            values = {"keyword": args.keyword, "max_items": args.max_items, "include_llm": not args.no_llm}
            if args.idempotency_key:
                values["idempotency_key"] = args.idempotency_key
            return await service.run(GoalRequest(**values))
        print(json.dumps(asyncio.run(execute()), ensure_ascii=False, indent=2))
        return
    from .api import create_app
    if args.open:
        import threading
        import webbrowser
        host = "localhost" if settings.app_host in {"0.0.0.0", "::", "::1"} else settings.app_host
        threading.Timer(1, lambda: webbrowser.open(f"http://{host}:{settings.app_port}")).start()
    uvicorn.run(create_app(settings), host=settings.app_host, port=settings.app_port, access_log=False)


if __name__ == "__main__":
    main()
