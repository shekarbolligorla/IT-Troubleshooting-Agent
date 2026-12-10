"""L5 memory: the SQLite case file."""
import sqlite3

import pytest

import config
from core.types import ActionKind, Category, FixStatus, Phase, Reply
from extract.schemas import Facts
from memory.store import MemoryStore


@pytest.fixture
def store():
    memory = MemoryStore(":memory:")
    yield memory
    memory.close()


def suggest(fix_id: str) -> Reply:
    return Reply(action=ActionKind.SUGGEST_FIX, message=f"try {fix_id}", fix_id=fix_id)


def test_case_file_survives_reopening_the_database(tmp_path):
    path = tmp_path / "memory.db"
    first = MemoryStore(path)
    session_id = first.create_session()
    first.record_facts(session_id, Facts(device_id="DEV-1001", category="network", symptoms=["wifi drops"]), 1)
    first.save_turn(session_id, 1, "wifi drops on DEV-1001", suggest("NET-01"), Phase.VERIFY)
    first.close()

    second = MemoryStore(path)
    case = second.load(session_id)
    second.close()
    assert case.device_id == "DEV-1001"
    assert case.category == Category.NETWORK
    assert case.symptoms == ["wifi drops"]
    assert case.pending_fix.fix_id == "NET-01"
    assert case.phase == Phase.VERIFY
    assert case.turn_count == 1


def test_unknown_session_loads_as_none(store):
    assert store.load("missing") is None


def test_first_clear_statement_wins(store):
    session_id = store.create_session()
    store.record_facts(session_id, Facts(device_id="DEV-1001", category="network"), 1)
    changes = store.record_facts(session_id, Facts(device_id="DEV-1002", category="printing"), 2)
    case = store.load(session_id)
    assert case.device_id == "DEV-1001" and case.category == Category.NETWORK
    # The second device is not stored, but it is reported so the reply can say so.
    assert changes == {"device_kept": {"kept": "DEV-1001", "ignored": "DEV-1002"}}


def test_symptoms_accumulate_without_duplicates(store):
    session_id = store.create_session()
    store.record_facts(session_id, Facts(symptoms=["Wifi drops"]), 1)
    changes = store.record_facts(session_id, Facts(symptoms=["wifi drops", "pages time out"]), 2)
    assert store.load(session_id).symptoms == ["Wifi drops", "pages time out"]
    assert changes == {"symptoms": ["pages time out"]}


def test_outcome_is_recorded_against_the_pending_fix(store):
    session_id = store.create_session()
    store.save_turn(session_id, 1, "wifi drops", suggest("NET-01"), Phase.VERIFY)
    changes = store.record_facts(session_id, Facts(fix_outcome="failed"), 2)
    fix = store.load(session_id).attempted_fixes[0]
    assert fix.status == FixStatus.FAILED and fix.outcome_turn_no == 2
    assert changes == {"fix_outcome": {"fix_id": "NET-01", "status": "failed"}}


def test_database_refuses_the_same_fix_twice(store):
    session_id = store.create_session()
    store.save_turn(session_id, 1, "wifi drops", suggest("NET-01"), Phase.VERIFY)
    with pytest.raises(sqlite3.IntegrityError):
        store.save_turn(session_id, 2, "still drops", suggest("NET-01"), Phase.VERIFY)


def test_failed_transaction_leaves_no_partial_state(store):
    session_id = store.create_session()
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.record_facts(session_id, Facts(device_id="DEV-1001", symptoms=["wifi drops"]), 1)
            raise RuntimeError("turn failed half-way")
    case = store.load(session_id)
    assert case.device_id is None and case.symptoms == []


def test_recent_turns_are_limited_and_in_order(store):
    session_id = store.create_session()
    plain = Reply(action=ActionKind.ASK_QUESTION, message="question")
    for number in range(1, 6):
        store.save_turn(session_id, number, f"user {number}", plain, Phase.INTAKE)
    case = store.load(session_id)
    assert case.turn_count == 5
    assert len(case.recent_turns) == config.RECENT_TURNS
    assert [turn.turn_no for turn in case.recent_turns] == [3, 3, 4, 4, 5, 5]
    assert case.recent_turns[-1].role == "agent"
