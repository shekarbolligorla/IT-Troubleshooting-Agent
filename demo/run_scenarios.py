"""Execute five required P7 troubleshooting use cases and two negative inputs."""

import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient

from app import main
from app.state_store import StateStore


def create_session(client):
    response = client.post("/sessions")
    response.raise_for_status()
    return response.json()["session_id"]


def send(client, session_id, text):
    response = client.post(
        f"/sessions/{session_id}/messages",
        json={"text": text},
    )
    response.raise_for_status()
    return response.json()


def show_turn(utterance, result):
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
    print(f"\n{title}")
    session_id = create_session(client)
    last_result = None
    for text in turns:
        last_result = send(client, session_id, text)
        show_turn(text, last_result)
    return session_id, last_result


def main_demo():
    os.makedirs("evidence", exist_ok=True)
    database_path = os.path.abspath(os.path.join("evidence", "demo.db"))
    if os.path.exists(database_path):
        os.remove(database_path)
    main.store = StateStore(database_path)

    with TestClient(main.app) as client:
        print("P7 IT TROUBLESHOOTING AGENT - EXECUTED TRANSCRIPT")
        print("FastAPI routes + SQLite; deterministic synthetic diagnostics only.")

        run_case(
            client,
            "UC1 - Wi-Fi issue with multi-turn attempted-fix memory",
            [
                "My laptop cannot connect to Wi-Fi.",
                "Yes, I restarted the router.",
                "Check Wi-Fi status.",
            ],
        )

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
    main_demo()
