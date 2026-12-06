"""Execute five required P7 troubleshooting use cases and two negative inputs."""

import io
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient

from src import conversation_manager as main
from src.memory_manager import StateStore


def create_session(client):
    """Create one isolated test session and return the backend-generated ID."""
    response = client.post("/sessions")
    response.raise_for_status()
    return response.json()["session_id"]


def send(client, session_id, text):
    """Send one message to an existing session and fail on HTTP errors."""
    response = client.post(
        f"/sessions/{session_id}/messages",
        json={"text": text},
    )
    response.raise_for_status()
    return response.json()


def show_turn(utterance, result):
    """Print the user/assistant exchange, saved facts, and optional tool result."""
    print(f"  USER: {utterance}")
    print(f"  ASSISTANT: {result['reply']}")
    print(
        "  RETAINED STATE: "
        + json.dumps(
            {
                "service": result["state"]["service"],
                "symptoms": result["state"]["symptoms"],
                "attempted_fixes": result["state"]["attempted_fixes"],
            },
            ensure_ascii=False,
        )
    )
    if result.get("tool_result"):
        print("  TOOL RESULT: " + json.dumps(result["tool_result"], ensure_ascii=False))


def run_case(client, title, turns):
    """Run an ordered list of turns in a new session and return its final result."""
    print(f"\n{title}")
    session_id = create_session(client)
    last_result = None
    for text in turns:
        last_result = send(client, session_id, text)
        show_turn(text, last_result)
    return session_id, last_result


def main_demo():
    """Execute the five required scenarios and two negative-input examples.

    The demo uses FastAPI's in-process TestClient, but it exercises the same
    route handlers and SQLite store as the running server. Its database is
    recreated for a clean, repeatable run. All diagnostics are synthetic.
    """
    # Keep demo records separate from the app's normal memory/session.db file.
    evidence_directory = PROJECT_ROOT / "evidence"
    evidence_directory.mkdir(parents=True, exist_ok=True)
    database_path = str(evidence_directory / "demo.db")
    if os.path.exists(database_path):
        os.remove(database_path)
    main.store = StateStore(database_path)

    with TestClient(main.app) as client:
        print("P7 IT TROUBLESHOOTING AGENT - EXECUTED TRANSCRIPT")
        print("FastAPI routes + SQLite; deterministic synthetic diagnostics only.")

        # UC1 deliberately spans three turns to demonstrate retained memory.
        run_case(
            client,
            "UC1 - Wi-Fi issue with multi-turn attempted-fix memory",
            [
                "My laptop cannot connect to Wi-Fi.",
                "Yes, I restarted the router.",
                "Check Wi-Fi status.",
            ],
        )

        # The remaining cases cover each supported service requested in P7.
        run_case(
            client,
            "UC2 - Printer issue",
            ["Printer is not printing.", "Check printer status."],
        )

        run_case(
            client,
            "UC3 - Slow computer / disk check",
            ["Laptop is very slow.", "Check system resources."],
        )

        run_case(
            client,
            "UC4 - Application crash",
            ["VS Code keeps crashing.", "Analyze application status."],
        )

        session_id, _ = run_case(
            client,
            "UC5 - Login failure and credential-safe recovery",
            ["Cannot login to my account.", "Check authentication status."],
        )
        remediation = client.post(
            f"/sessions/{session_id}/remediations",
            json={"action_id": "official-password-reset", "approved": True},
        )
        remediation.raise_for_status()
        print(
            "  APPROVED SAFE ACTION: "
            + json.dumps(remediation.json(), ensure_ascii=False)
        )
        audit = client.get(f"/sessions/{session_id}/audit")
        audit.raise_for_status()
        print("  AUDIT EVENTS: " + json.dumps(
            [row["event_type"] for row in audit.json()["audit"]],
            ensure_ascii=False,
        ))

        # Negative cases confirm errors/fallbacks do not call the mock tool.
        print("\nNEGATIVE 1 - Empty input")
        session_id = create_session(client)
        empty_result = client.post(
            f"/sessions/{session_id}/messages",
            json={"text": ""},
        )
        print(f"  INPUT: empty string; HTTP {empty_result.status_code}")
        print(f"  ACTUAL: {empty_result.json()['detail']}")

        print("\nNEGATIVE 2 - Random text")
        random_result = send(client, session_id, "asdasdasdasdas")
        print("  INPUT: asdasdasdasdas")
        print(f"  ACTUAL: {random_result['reply']}")
        print(f"  TOOL CALLED: {random_result['tool_result'] is not None}")


if __name__ == "__main__":
    transcript = io.StringIO()
    with redirect_stdout(transcript):
        main_demo()
    output = transcript.getvalue()
    print(output, end="")
    transcript_path = PROJECT_ROOT / "evidence" / "transcripts" / "scenario-transcript.txt"
    transcript_path.parent.mkdir(parents=True, exist_ok=True)
    transcript_path.write_text(output, encoding="utf-8")
