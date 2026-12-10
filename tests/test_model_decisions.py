"""Model decisions (Session 4): with a model configured, it chooses the tools and the fix.

A local stand-in for the chat-completions API plays the model. Requests that
carry tool cards are decision requests and get scripted replies. Requests
without them are requests to read the message; they are refused, so the rules
read every message and these tests only vary the decisions.
"""
import itertools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import config
from app import transcript
from tools import cards

_ids = itertools.count(1)


def reply_without_tool_call(text="I think you should restart the router."):
    return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))
        server = self.server
        if "tools" in body:
            server.decision_requests.append(body)
            status, payload = server.script.pop(0) if server.script else (200, reply_without_tool_call())
        else:
            server.reading_requests.append(body)
            # A permanent refusal (400), so it is not retried and does not
            # count as the provider being down for the circuit breaker.
            status, payload = 400, {"error": "reading messages is not part of these tests"}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def model(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    server.script = []
    server.decision_requests = []
    server.reading_requests = []
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("MODEL_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "3")
    yield server
    server.shutdown()
    server.server_close()


def call(name, reason="because", call_id=None, **args):
    arguments = dict(args)
    if reason is not None:
        arguments["reason"] = reason
    return {
        "id": call_id or f"call_{next(_ids)}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
        "extra_content": {"google": {"thought_signature": f"signature-for-{name}"}},
    }


def step(*calls):
    """One model reply that calls the given tools."""
    return 200, {
        "choices": [{"message": {"role": "assistant", "tool_calls": list(calls)}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }


WIFI = "The wifi is down on DEV-1001"
CHECK_DNS = {"device_id": "DEV-1001", "check_type": "dns"}


def dns_then_net_02():
    return [
        step(call("run_system_check", reason="pages fail to load, so check name lookups", **CHECK_DNS)),
        step(call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", reason="the dns check failed", fix_id="NET-02")),
    ]


def _keys(node):
    if isinstance(node, dict):
        return set(node) | {key for value in node.values() for key in _keys(value)}
    if isinstance(node, list):
        return {key for value in node for key in _keys(value)}
    return set()


# --- who decides ----------------------------------------------------------------


def test_without_a_model_the_rules_decide(chat):
    result = chat(WIFI)
    assert result.decider == "rules" and result.decider_note is None
    assert result.decision_steps == [] and result.reply.fix_id == "NET-01"


def test_the_model_chooses_the_check_and_the_fix(model, chat):
    model.script = dns_then_net_02()
    result = chat(WIFI)
    assert result.decider == "model" and result.decider_note is None
    assert [call.args for call in result.tool_calls] == [CHECK_DNS, {"category": "network"}]  # no reason in them
    assert result.reply.fix_id == "NET-02"  # the rules would have run the network check and chosen NET-01
    assert [step.outcome for step in result.decision_steps] == ["ok", "ok", "chosen"]
    assert result.decision_steps[0].thought == "pages fail to load, so check name lookups"
    assert chat.case().pending_fix.fix_id == "NET-02"


def test_the_model_is_only_asked_when_there_is_a_choice(model, chat):
    first = chat("the wifi keeps dropping")  # the device is missing: the only step is to ask for it
    assert first.decider == "rules" and first.decider_note == "only one step was possible"
    model.script = [
        step(
            call("run_system_check", device_id="DEV-1001", check_type="network"),
            call("get_candidate_fixes", category="network"),
        ),
        step(call("suggest_fix", fix_id="NET-01")),
    ]
    assert chat("DEV-1001").decider == "model"
    last = chat("that fixed it")  # the case closes: there is nothing to choose
    assert last.decider == "rules" and last.phase == "resolved"
    assert len(model.decision_requests) == 2


def test_model_decisions_can_be_turned_off(model, chat, monkeypatch):
    monkeypatch.setenv("MODEL_DECIDES", "false")
    result = chat(WIFI)
    assert result.decider == "rules" and result.decider_note is None
    assert model.decision_requests == [] and result.reply.fix_id == "NET-01"


# --- function calling and tool calling ---------------------------------------------


def test_the_model_reads_tool_cards_and_gets_every_result_back(model, chat):
    model.script = [
        step(call("run_system_check", call_id="c1", **CHECK_DNS)),
        step(call("get_candidate_fixes", call_id="c2", category="network")),
        step(call("suggest_fix", call_id="c3", fix_id="NET-02")),
    ]
    chat(WIFI)
    first, second, third = model.decision_requests
    assert [tool["function"]["name"] for tool in first["tools"]] == ["run_system_check", "get_candidate_fixes", "suggest_fix"]
    assert "tool_choice" not in first
    assert "DEV-1001" in first["messages"][1]["content"]  # the case file is in the prompt
    echoed, observation = second["messages"][-2], second["messages"][-1]
    assert echoed["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "signature-for-run_system_check"}}
    assert observation == {"role": "tool", "tool_call_id": "c1", "content": observation["content"]}
    assert json.loads(observation["content"])["status"] == "fail"  # the dns check on DEV-1001
    candidates = json.loads(third["messages"][-1]["content"])["candidates"]
    assert candidates[0]["fix_id"] == "NET-02" and "why" in candidates[0]


def test_two_data_tools_in_one_step_run_in_order(model, chat):
    model.script = [
        step(call("run_system_check", **CHECK_DNS), call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-02")),
    ]
    result = chat(WIFI)
    assert [call.tool for call in result.tool_calls] == ["run_system_check", "get_candidate_fixes"]
    assert result.tool_calls[1].data[0]["fix_id"] == "NET-02"  # ranked after the dns result was stored
    assert result.reply.fix_id == "NET-02" and len(model.decision_requests) == 2


def test_tool_cards_use_portable_schemas_built_from_the_gateway_models():
    for card in cards.all_cards():
        assert not _keys(card) & {"$ref", "$defs", "title", "pattern", "additionalProperties", "allOf"}
        parameters = card["function"]["parameters"]
        fields = set(cards.ARG_MODELS[card["function"]["name"]].model_fields) | {"reason"}
        assert set(parameters["properties"]) == fields and set(parameters["required"]) == fields
    check_type = cards.card("run_system_check")["function"]["parameters"]["properties"]["check_type"]
    assert check_type["enum"] == ["network", "dns", "disk", "memory_cpu", "service"] and check_type["description"]


# --- what the app refuses ------------------------------------------------------------


def test_a_fix_must_come_from_a_lookup(model, chat):
    model.script = [
        step(call("run_system_check", **CHECK_DNS)),
        step(call("suggest_fix", fix_id="NET-02")),  # refused: no lookup yet
        step(call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-02")),
    ]
    result = chat(WIFI)
    assert [(step.tool, step.outcome) for step in result.decision_steps] == [
        ("run_system_check", "ok"),
        ("suggest_fix", "not_allowed_now"),
        ("get_candidate_fixes", "ok"),
        ("suggest_fix", "chosen"),
    ]
    refusal = json.loads(model.decision_requests[2]["messages"][-1]["content"])
    assert refusal["error"] == "not_allowed_now" and "get_candidate_fixes" in refusal["detail"]
    assert result.decider == "model" and result.reply.fix_id == "NET-02"


def test_a_fix_the_user_already_tried_or_an_invented_one_is_refused(model, chat):
    model.script = [
        step(call("run_system_check", **CHECK_DNS), call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-01")),  # the user already tried it, so it is not in the list
        step(call("suggest_fix", fix_id="NET-04")),
    ]
    result = chat("The wifi is down on DEV-1001. I already restarted the wifi adapter.")
    assert [step.outcome for step in result.decision_steps][-2:] == ["invalid_arguments", "chosen"]
    assert "not in the latest candidate list" in result.decision_steps[-2].detail
    assert result.reply.fix_id == "NET-04"


def test_no_fix_before_a_system_check(model, chat):
    model.script = [
        step(call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-01")),  # refused: nothing has been checked yet
        step(call("run_system_check", device_id="DEV-1001", check_type="network")),
        step(call("suggest_fix", fix_id="NET-01")),
    ]
    result = chat(WIFI)
    assert result.decision_steps[1].outcome == "not_allowed_now" and "system check" in result.decision_steps[1].detail
    assert result.decider == "model" and result.reply.fix_id == "NET-01"


def test_suggest_fix_must_be_called_on_its_own(model, chat):
    model.script = [
        step(call("run_system_check", **CHECK_DNS)),
        step(call("get_candidate_fixes", category="network"), call("suggest_fix", fix_id="NET-02")),
        step(call("suggest_fix", fix_id="NET-02")),
    ]
    result = chat(WIFI)
    assert [step.outcome for step in result.decision_steps] == ["ok", "ok", "not_allowed_now", "chosen"]


def test_a_check_on_another_device_is_refused_and_does_not_use_the_budget(model, chat):
    model.script = [
        step(call("run_system_check", device_id="DEV-1002", check_type="network")),
        step(
            call("run_system_check", device_id="DEV-1001", check_type="network"),
            call("get_candidate_fixes", category="network"),
        ),
        step(call("suggest_fix", fix_id="NET-01")),
    ]
    result = chat(WIFI)
    assert [call.error for call in result.tool_calls] == ["not_allowed_now", None, None]
    assert chat.case().device_id == "DEV-1001"  # a wrong device in the model's call leaves the case's device alone
    assert result.decider == "model" and result.reply.fix_id == "NET-01"


def test_repeated_calls_and_checks_already_run_are_not_run_again(model, chat):
    model.script = [
        step(call("run_system_check", **CHECK_DNS), call("run_system_check", **CHECK_DNS)),
        step(call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-02")),
    ]
    first = chat(WIFI)
    assert [step.outcome for step in first.decision_steps][:2] == ["ok", "repeated_call"]
    assert [call.tool for call in first.tool_calls].count("run_system_check") == 1

    model.script = [
        step(call("run_system_check", **CHECK_DNS)),  # refused: the dns check already ran on this device
        step(
            call("run_system_check", device_id="DEV-1001", check_type="network"),
            call("get_candidate_fixes", category="network"),
        ),
        step(call("suggest_fix", fix_id="NET-01")),
    ]
    second = chat("that did not help")
    assert second.decision_steps[0].outcome == "already_run"
    refusal = json.loads(model.decision_requests[4]["messages"][-1]["content"])
    assert refusal["previous_result"]["status"] == "fail"
    assert second.decider == "model" and second.reply.fix_id == "NET-01"


# --- guards and falling back to the rules ------------------------------------------------


def test_the_rules_take_over_after_two_refused_calls(model, chat):
    model.script = [
        step(call("restart_router")),  # not one of the tools
        step(call("run_system_check", device_id="DEV-1001", check_type="battery")),  # not a check type
    ]
    result = chat(WIFI)
    assert [step.outcome for step in result.decision_steps] == ["tool_not_allowed", "invalid_arguments"]
    assert result.decider == "rules" and result.decider_note.startswith("model stopped: 2 tool calls were refused")
    assert result.reply.fix_id == "NET-01"  # the rules finished the turn with their own tool calls


def test_the_step_limit_hands_the_turn_to_the_rules(model, chat, monkeypatch):
    monkeypatch.setattr(config, "MAX_REFUSED_MODEL_CALLS", 10)
    model.script = [step(call("get_candidate_fixes", category="network"))] + [
        (200, reply_without_tool_call()) for _ in range(5)
    ]
    result = chat(WIFI)
    assert len(model.decision_requests) == config.MAX_MODEL_STEPS
    assert result.decider == "rules" and "no fix was chosen after 4 model calls" in result.decider_note
    assert result.reply.fix_id == "NET-01"


def test_a_reply_without_a_tool_call_is_refused_and_the_model_asked_to_continue(model, chat):
    model.script = [
        (200, reply_without_tool_call()),
        step(call("run_system_check", **CHECK_DNS), call("get_candidate_fixes", category="network")),
        step(call("suggest_fix", fix_id="NET-02")),
    ]
    result = chat(WIFI)
    assert result.decision_steps[0].tool is None and result.decision_steps[0].outcome == "no_tool_call"
    assert model.decision_requests[1]["messages"][-1] == {"role": "user", "content": "Continue by calling one of the tools."}
    assert result.decider == "model" and result.reply.fix_id == "NET-02"


def test_a_provider_error_hands_the_turn_to_the_rules(model, chat):
    rate_limited = (429, {"error": {"message": "rate limit"}})
    model.script = [rate_limited, rate_limited]  # the first call and its one retry
    result = chat(WIFI)
    assert result.decider == "rules"
    assert result.decider_note == "model not used: HTTP 429 (rate limited), again after 1 retry"
    assert result.decision_steps == [] and result.reply.fix_id == "NET-01"


def test_one_rate_limit_is_retried_and_the_model_still_decides(model, chat):
    model.script = [(429, {"error": {"message": "rate limit"}})] + dns_then_net_02()
    result = chat(WIFI)
    assert result.decider == "model" and result.reply.fix_id == "NET-02"
    assert result.model_usage["retries"] == 1 and len(model.decision_requests) == 4


def test_a_wrong_device_found_by_the_model_is_asked_for_again(model, chat):
    model.script = [step(call("run_system_check", device_id="DEV-9999", check_type="service"))]
    result = chat("The printer won't print on DEV-9999")
    assert result.tool_calls[0].error == "unknown_device"
    assert chat.case().device_id is None
    assert result.reply.action.value == "ask_question" and "DEV-9999" in result.reply.message
    assert result.decider == "model" and len(model.decision_requests) == 1


def test_escalation_when_the_model_finds_no_untried_fix(model, chat):
    model.script = [
        step(
            call("run_system_check", device_id="DEV-1003", check_type="service"),
            call("get_candidate_fixes", category="printing"),
        )
    ]
    result = chat(
        "The printer won't print on DEV-1003. I already restarted the spooler, cleared the queue and reinstalled the printer."
    )
    assert result.tool_calls[-1].data == []
    assert result.reply.action.value == "escalate" and result.phase == "escalated"
    assert result.decider == "model"


# --- evidence ----------------------------------------------------------------------


def test_the_turn_log_records_the_decision_and_its_cost(model, chat):
    model.script = dns_then_net_02()
    chat(WIFI)
    entry = json.loads(chat.orchestrator.turn_log.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["decider"] == "model"
    assert [step["tool"] for step in entry["decision_steps"]] == ["run_system_check", "get_candidate_fixes", "suggest_fix"]
    assert entry["model_usage"] == {"calls": 3, "input_tokens": 300, "output_tokens": 30}


def test_the_transcript_shows_the_model_steps(model, chat):
    model.script = dns_then_net_02()
    lines = transcript.exchange_lines(1, WIFI, chat(WIFI))
    text = "\n".join(lines)
    assert "decided by: model" in text
    assert "model thought: pages fail to load, so check name lookups" in text
    assert "tool call: run_system_check(device_id=DEV-1001, check_type=dns)" in text
    assert "model chose: suggest_fix(fix_id=NET-02)" in text


def test_the_api_reports_the_decision_and_the_model_steps(model, orchestrator):
    from fastapi.testclient import TestClient

    from app.main import create_app

    client = TestClient(create_app(orchestrator))
    session_id = client.post("/sessions").json()["session_id"]
    model.script = dns_then_net_02()
    body = client.post("/chat", json={"session_id": session_id, "message": WIFI}).json()
    assert body["decider"] == "model" and body["fix_id"] == "NET-02"
    assert [step["outcome"] for step in body["model_steps"]] == ["ok", "ok", "chosen"]
    assert body["model_steps"][0]["thought"] == "pages fail to load, so check name lookups"
    assert body["model_steps"][0]["result_index"] == 0
