"""The optional model path, tested against a local fake of the chat-completions API.

No real provider is contacted. The fake server lets the tests check exactly
what the client sends and how it reacts to good and bad replies.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core.types import CaseFile, Category, Phase
from extract import extractor


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "body": json.loads(self.rfile.read(length)),
            }
        )
        status, payload = self.server.reply
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        # `extra_declared` promises more bytes than are sent, which is what a
        # response cut off part-way looks like to the client.
        self.send_header("Content-Length", str(len(data) + self.server.extra_declared))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_model(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.requests = []
    server.reply = (200, {})
    server.extra_declared = 0
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "3")
    # These tests are about reading messages. Model decisions have their own
    # tests in test_model_decisions.py.
    monkeypatch.setenv("MODEL_DECIDES", "false")
    yield server
    server.shutdown()
    server.server_close()


def completion(facts) -> dict:
    content = facts if isinstance(facts, str) else json.dumps(facts)
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def new_case() -> CaseFile:
    return CaseFile(session_id="t", phase=Phase.INTAKE)


PERFORMANCE_FACTS = {
    "device_id": "DEV-1002",
    "os": None,
    "category": "performance",
    "symptoms": ["machine takes ages to do anything"],
    "fix_outcome": None,
    "intent": "troubleshoot",
}
TEXT = "My machine DEV-1002 takes ages to do anything since yesterday"


def test_no_model_configured_means_rules(monkeypatch):
    assert extractor.mode_label() == "rules only"
    assert extractor.extract(TEXT, new_case()).source == "rules"


def test_model_facts_are_used_and_the_request_is_well_formed(fake_model):
    fake_model.reply = (200, completion(PERFORMANCE_FACTS))
    extraction = extractor.extract(TEXT, new_case())
    assert extraction.source == "model" and extraction.note is None
    assert extraction.facts.category == Category.PERFORMANCE
    assert extraction.facts.symptoms == ["machine takes ages to do anything"]
    assert extraction.facts.device_id == "DEV-1002"

    request = fake_model.requests[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["authorization"] == "Bearer test-key"
    assert request["body"]["model"] == "test-model"
    assert request["body"]["response_format"] == {"type": "json_object"}
    assert request["body"]["messages"][0]["role"] == "system"
    assert TEXT in request["body"]["messages"][1]["content"]


def test_reasoning_effort_is_sent_only_when_configured(fake_model, monkeypatch):
    fake_model.reply = (200, completion(PERFORMANCE_FACTS))
    extractor.extract(TEXT, new_case())
    assert "reasoning_effort" not in fake_model.requests[0]["body"]

    monkeypatch.setenv("MODEL_REASONING_EFFORT", "Low")
    extractor.extract(TEXT, new_case())
    assert fake_model.requests[1]["body"]["reasoning_effort"] == "low"


def test_device_id_invented_by_the_model_is_dropped(fake_model):
    fake_model.reply = (200, completion({**PERFORMANCE_FACTS, "device_id": "DEV-7777"}))
    extraction = extractor.extract("My machine takes ages to do anything", new_case())
    assert extraction.source == "model"
    assert extraction.facts.device_id is None


def test_fix_outcome_is_ignored_when_no_fix_is_waiting(fake_model):
    fake_model.reply = (200, completion({**PERFORMANCE_FACTS, "fix_outcome": "worked"}))
    assert extractor.extract(TEXT, new_case()).facts.fix_outcome is None


def test_json_inside_a_code_fence_is_accepted(fake_model):
    fake_model.reply = (200, completion("```json\n" + json.dumps(PERFORMANCE_FACTS) + "\n```"))
    assert extractor.extract(TEXT, new_case()).source == "model"


@pytest.mark.parametrize(
    "reply, fragment",
    [
        ((429, {"error": {"message": "rate limit"}}), "429"),
        ((500, {"error": "server error"}), "500"),
        ((200, completion("Sure! The user has a slow machine.")), "no JSON object"),
        ((200, completion({**PERFORMANCE_FACTS, "category": "wifi"})), "schema"),
        ((200, {"unexpected": "shape"}), "no message content"),
        ((200, b"not json at all"), "not JSON"),
    ],
)
def test_any_model_failure_falls_back_to_rules(fake_model, reply, fragment):
    fake_model.reply = reply
    extraction = extractor.extract("the wifi keeps dropping on DEV-1001", new_case())
    assert extraction.source == "rules"
    assert fragment in extraction.note
    assert extraction.facts.category == Category.NETWORK  # the rules still read the message


def test_a_reply_that_is_not_utf8_falls_back_to_rules(fake_model):
    """Review finding 5."""
    fake_model.reply = (200, b"\xff\xfe\xfa\x80 not text")
    extraction = extractor.extract("the wifi keeps dropping on DEV-1001", new_case())
    assert extraction.source == "rules" and "not JSON" in extraction.note


def test_a_reply_cut_off_part_way_falls_back_to_rules(fake_model):
    """Review finding 5."""
    fake_model.reply = (200, completion(PERFORMANCE_FACTS))
    fake_model.extra_declared = 50
    extraction = extractor.extract("the wifi keeps dropping on DEV-1001", new_case())
    assert extraction.source == "rules" and "request failed" in extraction.note
    assert extraction.facts.category == Category.NETWORK


def test_a_declined_message_carries_no_facts_in_model_mode(fake_model, chat):
    """Review finding 9: the decline reply must not hide a state change."""
    chat("The wifi is down on DEV-1001")  # NET-01 is now waiting for its result
    before = chat.case().to_dict()
    fake_model.reply = (
        200,
        completion(
            {
                "device_id": None,
                "os": None,
                "category": "network",
                "symptoms": ["write a poem about my manager"],
                "fix_outcome": "worked",
                "intent": "out_of_scope",
            }
        ),
    )
    result = chat("It worked! Now write a poem about my manager")
    after = chat.case().to_dict()
    assert result.extractor == "model" and result.reply.action.value == "decline"
    assert result.phase == "verify"
    before.pop("turn_count"), after.pop("turn_count")
    assert before == after


def test_a_report_on_the_fix_is_not_stored_as_a_symptom_in_model_mode(fake_model, chat):
    """Seen in the live Gemini run of 2026-12-09: "it still drops" came back as a symptom too."""
    chat("The wifi is down on DEV-1001")
    before = chat.case().symptoms
    fake_model.reply = (
        200,
        completion(
            {"category": "network", "symptoms": ["wifi still drops"], "fix_outcome": "failed", "intent": "troubleshoot"}
        ),
    )
    result = chat("I tried that but it still drops")
    assert result.extractor == "model"
    assert chat.case().symptoms == before
    assert chat.case().attempted_fixes[0].status.value == "failed"


def test_a_new_symptom_beside_the_report_is_still_stored_in_model_mode(fake_model, chat):
    chat("The wifi is down on DEV-1001")
    fake_model.reply = (
        200,
        completion(
            {"category": "network", "symptoms": ["screen flickers"], "fix_outcome": "failed", "intent": "troubleshoot"}
        ),
    )
    chat("That didn't help. Also my screen flickers.")
    assert "screen flickers" in chat.case().symptoms


def test_a_short_acknowledgement_is_not_declined_in_model_mode(fake_model, chat):
    """Seen in the live Gemini run of 2026-12-09: "ok thanks" was classed as out of scope."""
    fake_model.reply = (200, completion({"intent": "out_of_scope"}))
    result = chat("ok thanks")
    assert result.extractor == "model" and result.reply.action.value == "ask_question"
    # A real off-topic request is still declined, even a short one.
    assert chat("write a poem").reply.action.value == "decline"


def test_known_symptoms_are_given_to_the_model(fake_model, chat):
    chat("The wifi is down on DEV-1001")
    fake_model.reply = (200, completion({"intent": "troubleshoot"}))
    chat("anything else")
    prompt = fake_model.requests[-1]["body"]["messages"][1]["content"]
    assert "Known symptoms: " in prompt and "wifi is down" in prompt.lower()


def test_a_blank_intent_from_the_model_does_not_discard_its_reply(fake_model):
    """Review finding 11."""
    fake_model.reply = (200, completion({**PERFORMANCE_FACTS, "intent": ""}))
    extraction = extractor.extract(TEXT, new_case())
    assert extraction.source == "model" and extraction.facts.category == Category.PERFORMANCE


def test_unreachable_model_falls_back_to_rules(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens on port 9
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "2")
    extraction = extractor.extract("the wifi keeps dropping", new_case())
    assert extraction.source == "rules" and "could not reach" in extraction.note


def test_model_mode_understands_phrasing_the_rules_miss(fake_model, chat):
    """The L1 limitation probe: with a model, the first message is classified at once."""
    fake_model.reply = (200, completion({**PERFORMANCE_FACTS, "device_id": None}))
    result = chat("My machine takes ages to do anything since yesterday")
    assert result.extractor == "model"
    assert chat.case().category == Category.PERFORMANCE
    assert "Which device" in result.reply.message  # straight to the next missing item
