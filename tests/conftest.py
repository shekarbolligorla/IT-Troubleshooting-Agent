"""Shared fixtures. Every test runs in rules-only mode with its own database and log."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    # A developer's own .env is loaded when config is imported; remove its settings for every test.
    for name in (
        "MODEL_BASE_URL",
        "MODEL_NAME",
        "MODEL_API_KEY",
        "MODEL_JSON_MODE",
        "MODEL_TIMEOUT_S",
        "MODEL_REASONING_EFFORT",
        "MODEL_DECIDES",
        "TOOL_TIMEOUT_S",
        "HELPDESK_LOG_TEXT",
        "HELPDESK_RETENTION_DAYS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HELPDESK_DB", str(tmp_path / "helpdesk.db"))
    monkeypatch.setenv("HELPDESK_TURN_LOG", str(tmp_path / "turn_log.jsonl"))


@pytest.fixture(autouse=True)
def fresh_model_breaker(monkeypatch):
    """The circuit breaker lives for the whole process, so every test starts with it closed.

    Retry waits are skipped to keep the suite fast; test_model_reliability.py
    checks the waits that would have been made.
    """
    from extract import model_client

    model_client.BREAKER.reset()
    monkeypatch.setattr(model_client, "_sleep", lambda seconds: None)
    yield
    model_client.BREAKER.reset()


@pytest.fixture
def orchestrator(tmp_path):
    from core.orchestrator import Orchestrator
    from memory.store import MemoryStore

    orch = Orchestrator(MemoryStore(":memory:"), turn_log=tmp_path / "turn_log.jsonl")
    yield orch
    orch.store.close()


@pytest.fixture
def chat(orchestrator):
    """send(text) -> TurnResult, in one fresh session."""
    session_id = orchestrator.start_session()

    def send(text):
        return orchestrator.handle_turn(session_id, text)

    send.session_id = session_id
    send.orchestrator = orchestrator
    send.case = lambda: orchestrator.store.load(session_id)
    return send
