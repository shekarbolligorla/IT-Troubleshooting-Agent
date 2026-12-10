"""Privacy controls (Session 5, slide 25; Session 3, slide 16).

Erase on request, expire old cases, and keep what the user typed out of the turn log.
"""
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import create_app
from core.orchestrator import Orchestrator
from memory.store import MemoryStore

TEXT = "The wifi keeps dropping on DEV-1001 since my flatmate changed the router"


def rows(store, table, session_id):
    return store.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id = ?", (session_id,)).fetchone()[0]


# --- erase on request ----------------------------------------------------------------


def test_forgetting_a_session_erases_everything_stored_for_it(chat):
    chat(TEXT)
    chat("I already restarted the laptop")
    chat("That did not help")
    store = chat.orchestrator.store
    for table in MemoryStore._SESSION_TABLES:  # every table holds something for this session
        assert rows(store, table, chat.session_id) > 0, table

    assert chat.orchestrator.forget_session(chat.session_id) is True

    for table in MemoryStore._SESSION_TABLES:
        assert rows(store, table, chat.session_id) == 0, table
    assert store.load(chat.session_id) is None
    assert chat.orchestrator.forget_session(chat.session_id) is False  # already gone


def test_forgetting_one_session_leaves_the_others(orchestrator):
    first, second = orchestrator.start_session(), orchestrator.start_session()
    orchestrator.handle_turn(first, TEXT)
    orchestrator.handle_turn(second, "Outlook crashes on DEV-1002")
    orchestrator.forget_session(first)
    assert orchestrator.store.load(second).device_id == "DEV-1002"


def test_a_forgotten_case_is_not_recalled_as_device_history(orchestrator):
    earlier = orchestrator.start_session()
    orchestrator.handle_turn(earlier, "The wifi keeps dropping on DEV-1001")
    orchestrator.handle_turn(earlier, "That worked")  # NET-01 worked
    orchestrator.forget_session(earlier)

    later = orchestrator.start_session()
    orchestrator.handle_turn(later, "The wifi keeps dropping on DEV-1001")
    assert orchestrator.store.load(later).device_history == []


def test_the_api_erases_a_case_on_request(orchestrator):
    client = TestClient(create_app(orchestrator))
    session_id = client.post("/sessions").json()["session_id"]
    client.post("/chat", json={"session_id": session_id, "message": TEXT})

    response = client.delete(f"/sessions/{session_id}")

    assert response.status_code == 200 and response.json() == {"session_id": session_id, "deleted": True}
    assert client.get(f"/sessions/{session_id}").status_code == 404
    assert client.post("/chat", json={"session_id": session_id, "message": "hello"}).status_code == 404
    assert client.delete(f"/sessions/{session_id}").status_code == 404


def test_the_chat_client_forget_command_erases_the_case(monkeypatch, capsys, tmp_path):
    from app import cli

    created = []
    real_start = Orchestrator.start_session

    def start_and_record(self):
        session_id = real_start(self)
        created.append((self, session_id))
        return session_id

    monkeypatch.setattr(Orchestrator, "start_session", start_and_record)
    inputs = iter([TEXT, "/forget", "/quit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))

    assert cli.main(["--no-save"]) == 0

    orchestrator, erased = created[0]
    _, fresh = created[1]
    assert orchestrator.store.load(erased) is None
    assert orchestrator.store.load(fresh) is not None
    assert "Your case and its messages have been erased" in capsys.readouterr().out


# --- retention -----------------------------------------------------------------------


def _age(store, session_id, days):
    old = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    store.conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (old, session_id))


def test_sessions_past_the_retention_limit_are_erased(tmp_path):
    store = MemoryStore(":memory:")
    old, recent = store.create_session(), store.create_session()
    _age(store, old, 31)
    _age(store, recent, 29)
    assert store.purge_expired(30) == 1
    assert store.load(old) is None and store.load(recent) is not None
    store.close()


def test_zero_days_keeps_everything():
    store = MemoryStore(":memory:")
    old = store.create_session()
    _age(store, old, 3650)
    assert store.purge_expired(0) == 0 and store.load(old) is not None
    store.close()


def test_the_service_expires_old_sessions_when_it_starts_and_on_each_new_session(monkeypatch, tmp_path):
    monkeypatch.setenv("HELPDESK_RETENTION_DAYS", "7")
    store = MemoryStore(":memory:")
    stale_at_start = store.create_session()
    _age(store, stale_at_start, 8)

    orchestrator = Orchestrator(store, turn_log=tmp_path / "log.jsonl")
    assert store.load(stale_at_start) is None  # erased when the service started

    stale_later = orchestrator.start_session()
    _age(store, stale_later, 8)
    orchestrator.start_session()
    assert store.load(stale_later) is None  # erased when the next session started
    store.close()


# --- no raw text in the turn log -----------------------------------------------------


def _last_entry(orchestrator):
    return json.loads(orchestrator.turn_log.read_text(encoding="utf-8").splitlines()[-1])


def test_the_turn_log_does_not_keep_what_the_user_typed(chat):
    chat(TEXT)
    chat("I already tried turning the router off and on")
    raw = chat.orchestrator.turn_log.read_text(encoding="utf-8")
    assert "flatmate" not in raw and "turning the router off" not in raw

    entry = _last_entry(chat.orchestrator)
    assert entry["user_text"] == "[not logged: 45 characters]"
    assert all(item.startswith("[not logged: ") for item in entry["facts"]["tried_before"])
    assert all(item.startswith("[not logged: ") for item in entry["changes"]["reported_fixes"])


def test_what_the_log_is_for_is_still_there(chat):
    chat(TEXT)
    entry = _last_entry(chat.orchestrator)
    assert entry["facts"]["device_id"] == "DEV-1001" and entry["facts"]["category"] == "network"
    assert entry["changes"]["device_id"] == "DEV-1001"
    assert [item.startswith("[not logged: ") for item in entry["changes"]["symptoms"]] == [True] * len(
        entry["changes"]["symptoms"]
    )
    assert entry["action"] == "suggest_fix" and entry["fix_id"] == "NET-01"
    assert [call["tool"] for call in entry["tool_calls"]] == ["run_system_check", "get_candidate_fixes"]


def test_the_text_can_be_logged_when_asked_for(monkeypatch, tmp_path):
    monkeypatch.setenv("HELPDESK_LOG_TEXT", "true")
    orchestrator = Orchestrator(MemoryStore(":memory:"), turn_log=tmp_path / "log.jsonl")
    orchestrator.handle_turn(orchestrator.start_session(), TEXT)
    assert _last_entry(orchestrator)["user_text"] == TEXT
    orchestrator.store.close()


def test_the_scenario_runner_keeps_its_synthetic_text_in_its_log(tmp_path):
    from app.scenarios import SCENARIOS, run_scenario

    log = tmp_path / "turn_log.jsonl"
    run_scenario(SCENARIOS[0], log)
    first = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert first["user_text"] == SCENARIOS[0].steps[0].text
