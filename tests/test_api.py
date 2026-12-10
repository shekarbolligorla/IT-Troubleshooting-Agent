"""The HTTP layer."""
import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def client(orchestrator):
    return TestClient(create_app(orchestrator))


def start(client) -> str:
    response = client.post("/sessions")
    assert response.status_code == 200
    body = response.json()
    assert "DEV-1234" in body["greeting"] and body["mode"] == "rules only"
    return body["session_id"]


def test_chat_flow_and_stored_case(client):
    session_id = start(client)
    response = client.post("/chat", json={"session_id": session_id, "message": "The wifi is down on DEV-1001"})
    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "suggest_fix" and body["fix_id"] == "NET-01" and body["phase"] == "verify"
    assert [call["tool"] for call in body["tool_calls"]] == ["run_system_check", "get_candidate_fixes"]

    case = client.get(f"/sessions/{session_id}").json()
    assert case["device_id"] == "DEV-1001" and case["category"] == "network"
    assert case["attempted_fixes"][0] == {
        "fix_id": "NET-01",
        "status": "pending",
        "suggested_turn_no": 1,
        "outcome_turn_no": None,
    }


def test_unknown_session_is_404(client):
    assert client.post("/chat", json={"session_id": "missing", "message": "hello"}).status_code == 404
    assert client.get("/sessions/missing").status_code == 404


def test_non_text_message_is_refused_by_the_request_schema(client):
    session_id = start(client)
    assert client.post("/chat", json={"session_id": session_id, "message": 12345}).status_code == 422
    assert client.post("/chat", json={"session_id": session_id}).status_code == 422


def test_empty_message_gets_the_input_guard_reply(client):
    session_id = start(client)
    body = client.post("/chat", json={"session_id": session_id, "message": ""}).json()
    assert body["rejected"] == "empty" and body["action"] == "reject_input" and body["turn_no"] is None


def test_health_and_demo_page(client):
    assert client.get("/health").json() == {"status": "ok", "mode": "rules only"}
    page = client.get("/")
    assert page.status_code == 200 and "IT Troubleshooting Agent" in page.text
