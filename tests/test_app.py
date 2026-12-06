"""Automated functional and negative tests for P7.

The tests exercise HTTP behavior, SQLite memory, tool validation, audit output,
and the approved-remediation boundary.  They are intentionally independent
of real operating-system services.
"""

import os
import gc
import time

import pytest
from fastapi.testclient import TestClient

from src import conversation_manager as main
from src.diagnostics import check_application, check_disk, check_login, check_printer, check_wifi, mock_system_check
from src.memory_manager import StateStore


@pytest.fixture
def client():
    """Provide each test with an isolated FastAPI client and SQLite database.

    Setup removes the prior temporary database and points the app at a fresh
    store. Teardown closes the client, releases SQLite handles, and deletes
    only that test database so tests cannot depend on one another's records.
    """
    os.makedirs("test-data", exist_ok=True)
    path = os.path.abspath(os.path.join("test-data", "test.db"))
    if os.path.exists(path):
        os.remove(path)
    main.store = StateStore(path)
    with TestClient(main.app) as test_client:
        yield test_client
    gc.collect()
    if os.path.exists(path):
        os.remove(path)


def create_session(client):
    """Call the create-session route and return its generated session ID."""
    response = client.post("/sessions")
    assert response.status_code == 200
    return response.json()["session_id"]


def send(client, session_id, text):
    """Send a message through the HTTP route and return its decoded response."""
    response = client.post(
        f"/sessions/{session_id}/messages",
        json={"text": text},
    )
    assert response.status_code == 200
    return response.json()


def test_s1_wifi_symptom_collection(client):
    """T1: collect a Wi-Fi symptom across the first turn."""
    session_id = create_session(client)
    result = send(client, session_id, "Wi-Fi isn\u2019t working.")
    assert result["state"]["service"] == "wifi"
    assert "Service not working" in result["state"]["symptoms"]


def test_s2_attempted_fix_retention(client):
    """T2: retain an attempted fix and show it on a later turn."""
    session_id = create_session(client)
    send(client, session_id, "My Wi-Fi keeps disconnecting.")
    result = send(client, session_id, "I restarted the route.")
    assert "Restarted router/modem" in result["state"]["attempted_fixes"]
    assert "Restarted router/modem" in result["reply"]


def test_s3_validated_mock_tool(client):
    """T3: invoke the tool and record its result for a known service."""
    session_id = create_session(client)
    send(client, session_id, "Wi-Fi is disconnected on my laptop.")
    send(client, session_id, "I tried restarting the router.")
    result = send(client, session_id, "Please run diagnostic.")
    assert result["tool_result"]["source"] == "mock_system_check"
    assert result["tool_result"]["status"] == "router_restart_already_attempted"
    assert result["tool_result"]["side_effects"] is False


def test_s4_multi_turn_sqlite_continuity(client):
    """T4: retain printer context and return the validated printer mock check."""
    session_id = create_session(client)
    send(client, session_id, "Printer is not printing.")
    send(client, session_id, "I already reinstalled the printer.")
    stored = client.get(f"/sessions/{session_id}").json()
    result = send(client, session_id, "Check printer status.")
    assert stored["service"] == "printer"
    assert "not printing" in " ".join(stored["symptoms"]).lower()
    assert "Reinstalled printer" in result["state"]["attempted_fixes"]
    assert result["tool_result"]["status"] == "offline"


def test_s5_slow_computer_disk_check(client):
    """T5: route slow-computer symptoms to the synthetic disk diagnostic."""
    session_id = create_session(client)
    result = send(client, session_id, "My laptop is very slow.")
    assert result["state"]["service"] == "slow"
    assert result["state"]["symptoms"] == ["Slow computer performance"]
    checked = send(client, session_id, "Check system resources.")
    assert checked["tool_result"]["status"] == "check_complete"
    assert checked["tool_result"]["evidence"] == {"free_space": "3GB"}


def test_s6_application_crash_check(client):
    """T6: classify an application crash and call its mock diagnostic."""
    session_id = create_session(client)
    first_turn = send(client, session_id, "VS Code keeps crashing.")
    assert first_turn["state"]["symptoms"] == [
        "Application crashes or closes unexpectedly"
    ]
    result = send(client, session_id, "Analyze application status.")
    assert result["state"]["service"] == "application"
    assert result["tool_result"]["evidence"] == {"status": "high_memory_usage"}


def test_s7_login_failure_safe_guidance(client):
    """T7: diagnose login failure without requesting credentials."""
    session_id = create_session(client)
    send(client, session_id, "Cannot login to my account.")
    result = send(client, session_id, "Check authentication status.")
    assert result["state"]["service"] == "login"
    assert result["tool_result"]["evidence"]["status"] == "authentication_failed"
    assert "never share credentials" in result["reply"].lower()


def test_mock_diagnostic_functions_are_deterministic():
    """Verify all five named classroom mock checks return synthetic values."""
    assert check_wifi() == {"status": "working", "signal_strength": "80%"}
    assert check_printer() == {"status": "offline", "paper": "available"}
    assert check_disk() == {"free_space": "3GB"}
    assert check_application() == {"status": "high_memory_usage"}
    assert check_login()["status"] == "authentication_failed"


def test_s8_audit_and_safe_remediation(client):
    """T8: approved remediation is logged but never executed."""
    session_id = create_session(client)
    send(client, session_id, "VPN has no service.")
    result = client.post(
        f"/sessions/{session_id}/remediations",
        json={"action_id": "vpn-reconnect", "approved": True},
    )
    assert result.status_code == 200
    body = result.json()
    assert body["executed"] is False
    assert body["status"] == "approved_and_logged"
    audit = client.get(f"/sessions/{session_id}/audit").json()["audit"]
    assert any(item["event_type"] == "remediation" for item in audit)


def test_n1_blank_input_validation(client):
    """N1: reject a blank HTTP message with a 422 response."""
    session_id = create_session(client)
    result = client.post(
        f"/sessions/{session_id}/messages",
        json={"text": "   "},
    )
    assert result.status_code == 422
    assert result.json()["detail"] == "Input cannot be empty."


def test_n2_unknown_service_tool_validation():
    """N2: reject unsupported tool input before the mock tool is run."""
    with pytest.raises(ValueError, match="Unsupported diagnostic service"):
        mock_system_check(
            "session-1",
            "nuclear-service",
            ["Unknown symptom"],
            [],
        )


def test_n3_unknown_remediation(client):
    """N3: reject an action outside the approved remediation catalog."""
    session_id = create_session(client)
    result = client.post(
        f"/sessions/{session_id}/remediations",
        json={"action_id": "format-disk", "approved": True},
    )
    assert result.status_code == 400


def test_n4_missing_session(client):
    """N4: return 404 rather than creating or leaking state for unknown IDs."""
    result = client.get("/sessions/not-a-real-session")
    assert result.status_code == 404


def test_n5_random_text_requests_clearer_issue_description(client):
    """N5: random text gets a clear fallback without invoking a diagnostic."""
    session_id = create_session(client)
    result = send(client, session_id, "asdasdasdasdas")
    assert result["reply"].startswith("Please describe your issue more clearly.")
    assert result["tool_result"] is None


def test_response_latency_under_three_seconds(client):
    """Verify local message processing meets the stated sub-three-second target."""
    session_id = create_session(client)
    started = time.perf_counter()
    result = send(client, session_id, "My laptop is very slow.")
    elapsed = time.perf_counter() - started
    assert result["state"]["service"] == "slow"
    assert elapsed < 3.0
