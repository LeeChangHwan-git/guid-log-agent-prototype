"""GUID 거래 로그 대응 에이전트 웹 UI 실행 스크립트.

실행:
    .venv/bin/python run_web.py
접속:
    http://127.0.0.1:8000
"""

import argparse
import uvicorn

from src.web.server import create_web_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run GUID Log Agent Web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    app = create_web_app(port=args.port)
    print(f"🚀 GUID Log Agent Web UI 시작: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
