"""Model reliability (Session 3, slide 48): retry with backoff and jitter, and a circuit breaker.

A local stand-in for the chat-completions API answers from a script. No real
provider is contacted.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import config
from core.types import CaseFile, Phase
from extract import extractor, model_client

FACTS = {
    "device_id": "DEV-1001",
    "os": None,
    "category": "network",
    "symptoms": ["wifi drops"],
    "tried_before": [],
    "fix_outcome": None,
    "intent": "troubleshoot",
}
OK = (200, {"choices": [{"message": {"role": "assistant", "content": json.dumps(FACTS)}}]}, {})
TEXT = "the wifi keeps dropping on DEV-1001"


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls += 1
        status, payload, headers = self.server.script.pop(0) if self.server.script else OK
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def provider(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.script, server.calls = [], 0
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "3")
    monkeypatch.setenv("MODEL_DECIDES", "false")
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def waits(monkeypatch):
    """The retry waits the client would have slept."""
    made = []
    monkeypatch.setattr(model_client, "_sleep", made.append)
    return made


def failing(status, retry_after=None):
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
    return (status, {"error": "scripted failure"}, headers)


def read():
    return extractor.extract(TEXT, CaseFile(session_id="t", phase=Phase.INTAKE))


# --- retry ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_a_temporary_failure_is_retried_once(provider, waits, status):
    provider.script = [failing(status)]
    extraction = read()
    assert extraction.source == "model" and provider.calls == 2
    assert extraction.usage["retries"] == 1 and extraction.usage["calls"] == 1
    assert len(waits) == 1 and 0.25 <= waits[0] <= 0.75  # backoff 0.5 s with jitter


def test_waits_differ_because_of_jitter(provider, waits):
    for _ in range(8):
        provider.script = [failing(503)]
        read()
    assert len(set(waits)) > 1


def test_a_second_failure_hands_the_step_to_the_rules(provider, waits):
    provider.script = [failing(503), failing(503)]
    extraction = read()
    assert extraction.source == "rules" and provider.calls == 2
    assert extraction.note == "model not used: HTTP 503 (provider error), again after 1 retry"


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_permanent_failure_is_not_retried(provider, waits, status):
    provider.script = [failing(status)]
    extraction = read()
    assert extraction.source == "rules" and provider.calls == 1 and waits == []
    assert extraction.note == f"model not used: HTTP {status} (request rejected)"


def test_a_short_retry_after_is_respected(provider, waits):
    provider.script = [failing(429, retry_after=1.5)]
    assert read().source == "model"
    assert waits == [1.5]


def test_a_long_retry_after_is_not_waited_for(provider, waits):
    provider.script = [failing(429, retry_after=30)]
    extraction = read()
    assert extraction.source == "rules" and provider.calls == 1 and waits == []


def test_a_refused_connection_is_retried(monkeypatch, waits):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens on port 9
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "3")
    extraction = read()
    assert extraction.source == "rules" and "could not reach the model" in extraction.note
    assert "again after 1 retry" in extraction.note and len(waits) == 1


def test_a_timeout_is_not_retried(monkeypatch, waits):
    listener = __import__("socket").socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)  # accepts the connection but never answers
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", f"http://127.0.0.1:{listener.getsockname()[1]}/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "0.5")
    try:
        extraction = read()
    finally:
        listener.close()
    assert extraction.source == "rules" and "could not reach the model" in extraction.note
    assert waits == [] and "retry" not in extraction.note


def test_no_retry_when_the_time_budget_is_nearly_spent():
    exc = model_client.ModelError("HTTP 503", status=503, unavailable=True, retryable=True)
    assert model_client._retry_wait(exc, 0, time_left=5.0) is not None
    assert model_client._retry_wait(exc, 0, time_left=1.2) is None
    assert model_client._retry_wait(exc, 1, time_left=5.0) is None  # only one retry


# --- circuit breaker -----------------------------------------------------------------


def test_three_failed_calls_in_a_row_open_the_breaker(provider, waits):
    provider.script = [failing(503)] * 6  # three calls, each with its retry
    for _ in range(3):
        assert read().source == "rules"
    assert provider.calls == 6 and model_client.BREAKER.state() == "open"

    extraction = read()  # the provider is not contacted while the breaker is open

    assert provider.calls == 6
    assert extraction.source == "rules"
    assert "model paused after 3 failed calls in a row (circuit open, next try in 60s)" in extraction.note


def test_a_success_resets_the_count(provider, waits):
    provider.script = [failing(503)] * 4 + [OK[:2] + ({},)] + [failing(503)] * 4
    for _ in range(2):
        read()
    assert read().source == "model"  # the third call works
    for _ in range(2):
        read()
    assert model_client.BREAKER.state() == "closed" and model_client.BREAKER.failures == 2


def test_permanent_failures_and_bad_replies_do_not_open_the_breaker(provider, waits):
    provider.script = [failing(400)] * 3 + [(200, {"unexpected": "shape"}, {})] * 3
    for _ in range(6):
        assert read().source == "rules"
    assert model_client.BREAKER.state() == "closed" and model_client.BREAKER.failures == 0


def test_after_the_pause_one_trial_call_decides():
    now = [0.0]
    breaker = model_client.CircuitBreaker(clock=lambda: now[0])
    for _ in range(config.MODEL_BREAKER_FAILURES):
        breaker.record(ok=False)
    assert breaker.state() == "open"
    with pytest.raises(model_client.ModelError):
        breaker.before_call()

    now[0] = config.MODEL_BREAKER_COOLDOWN_S + 1
    assert breaker.state() == "half-open"
    breaker.before_call()  # the trial goes through
    breaker.record(ok=False)  # and fails: open again at once
    assert breaker.state() == "open"
    with pytest.raises(model_client.ModelError, match="next try in 60s"):
        breaker.before_call()

    now[0] += config.MODEL_BREAKER_COOLDOWN_S + 1
    breaker.before_call()
    breaker.record(ok=True)  # the trial works: closed
    assert breaker.state() == "closed" and breaker.failures == 0


def test_an_open_breaker_also_stops_model_decisions(provider, chat, monkeypatch):
    monkeypatch.setenv("MODEL_DECIDES", "true")
    for _ in range(config.MODEL_BREAKER_FAILURES):
        model_client.BREAKER.record(ok=False)
    result = chat("The wifi keeps dropping on DEV-1001")
    assert provider.calls == 0
    assert result.extractor == "rules" and result.decider == "rules"
    assert "circuit open" in result.decider_note
    assert result.reply.fix_id == "NET-01"  # the user still gets an answer from the rules


def test_health_reports_the_breaker_when_a_model_is_configured(provider, orchestrator):
    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app(orchestrator))
    assert client.get("/health").json()["model_circuit"] == "closed"
    for _ in range(config.MODEL_BREAKER_FAILURES):
        model_client.BREAKER.record(ok=False)
    assert client.get("/health").json()["model_circuit"] == "open"
