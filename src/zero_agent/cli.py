import argparse

import uvicorn

from .config import Settings


def main():
    parser = argparse.ArgumentParser(description="ZERO Agent: 근거 기반 경제활동 준비")
    parser.add_argument("command", choices=["serve", "doctor"], nargs="?", default="serve")
    args = parser.parse_args()
    settings = Settings()
    if args.command == "doctor":
        import json
        import shutil
        status = settings.public_status()
        status["tesseract_installed"] = bool(shutil.which("tesseract"))
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return
    if settings.app_host not in {"127.0.0.1", "::1", "localhost"} and not settings.api_auth_token.get_secret_value():
        parser.error("외부 바인딩에는 API_AUTH_TOKEN을 설정해야 합니다.")
    from .api import create_app
    uvicorn.run(create_app(settings), host=settings.app_host, port=settings.app_port, access_log=False)


if __name__ == "__main__":
    main()
