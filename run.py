"""Single entry point for the IT Troubleshooting Dialogue Agent.

    python run.py chat        chat in the terminal
    python run.py serve       start the API and the demo chat page (http://127.0.0.1:8000)
    python run.py scenarios   run the five use cases and the negative tests, and write evidence/
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

USAGE = __doc__


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "help"
    rest = sys.argv[2:]
    if command == "chat":
        from app.cli import main as chat_main

        return chat_main(rest)
    if command == "serve":
        import argparse

        import uvicorn

        from app.main import app

        parser = argparse.ArgumentParser(prog="run.py serve")
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        options = parser.parse_args(rest)
        uvicorn.run(app, host=options.host, port=options.port)
        return 0
    if command == "scenarios":
        from app.scenarios import main as scenarios_main

        return scenarios_main(rest)
    print(USAGE)
    return 0 if command in ("help", "-h", "--help") else 2


if __name__ == "__main__":
    raise SystemExit(main())
