"""Model decider: the model chooses the troubleshooting steps (Session 4).

Used in step 5 of a turn when a model is configured and there is a real
choice to make, which is in the diagnose and suggest phases: which system
check to run, when to look up fixes, and which fix to suggest. In every other
phase only one step is possible, and the phase policy takes it.

How one decision is made, in the course's terms:
  tool              each tool has a card with a name, a description and an
                    input schema (tools/cards.py); the model never sees code
  function calling  the model replies with a request: a tool name and JSON
                    arguments
  tool calling      the app checks the request, runs it through the tool
                    gateway, and sends the result back to the model
  ReAct             this repeats (thought, action, observation) until the
                    model calls suggest_fix

Guards, as listed in Session 4:
  1. iteration limit       at most config.MAX_MODEL_STEPS model calls a turn
  2. repetition detection  the same call twice in a turn is refused, and a
                           check that already ran on this device is not rerun
  3. failure tracking      after config.MAX_REFUSED_MODEL_CALLS refused or
                           failed calls the model is stopped
  4. timeouts              on every model call and every tool call
  5. input validation      the gateway's schemas check every argument, and a
                           suggested fix must come from the latest lookup
  6. graceful degradation  whenever the model is stopped (DecisionStopped),
                           the phase policy finishes the turn
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from pydantic import ValidationError

import config
from core import policy
from core.policy import Action
from core.types import ActionKind, CaseFile, CheckType, FixStatus, Phase
from extract import model_client
from tools import cards, fix_catalog, gateway
from tools.gateway import ToolResult

DECIDING_PHASES = (Phase.DIAGNOSE, Phase.SUGGEST)

SYSTEM_PROMPT = """You choose the next troubleshooting step for an IT helpdesk assistant.
Work in a loop: think, call tools, read their results, and finish by calling suggest_fix.
- Give a short reason with every tool call.
- Run a system check on the device before the first fix is suggested. Pick the check that fits the
  symptoms best. After a fix has failed, prefer a check that has not run yet.
- Call get_candidate_fixes before suggest_fix, and suggest only a fix_id from its latest result.
  Never invent a fix.
- Use only the device ID and the problem type given in the case.
- run_system_check and get_candidate_fixes may be called in the same step. Call suggest_fix on its own.
- At most {budget} calls to run_system_check and get_candidate_fixes are allowed in this turn."""

STATUS_WORDS = {FixStatus.WORKED: "worked", FixStatus.FAILED: "did not work", FixStatus.PENDING: "waiting for the result"}

# Errors that mean the tool did run. A call the gateway refused before running it
# (unknown tool, invalid arguments, not allowed now, over the limit) did no work,
# so it does not use up the turn's budget of tool calls.
RAN_ERRORS = ("unknown_device", "check_unavailable", "tool_failed")

# Trivial formatting the app fixes before the gateway checks the arguments.
_NORMALISE = {"device_id": str.upper, "fix_id": str.upper, "check_type": str.lower, "category": str.lower}

LoadCase = Callable[[], CaseFile]
RunTool = Callable[[str, Dict[str, Any], int], Tuple[ToolResult, int]]


@dataclass
class DecisionStep:
    """One tool call the model asked for, and what the app did with it."""

    thought: Optional[str]
    tool: Optional[str]  # None when the model answered without calling a tool
    args: Dict[str, Any]
    outcome: str  # "ok", "chosen", or the code of the error that refused or failed the call
    detail: Optional[str] = None
    result_index: Optional[int] = None  # position in the turn's tool results, when the gateway ran it

    def to_dict(self) -> Dict[str, Any]:
        """Convert this decision step to the response/logging dictionary shape."""
        return {
            "thought": self.thought,
            "tool": self.tool,
            "args": self.args,
            "outcome": self.outcome,
            "detail": self.detail,
            "result_index": self.result_index,
        }


@dataclass
class ModelDecision:
    action: Optional[Action]  # None: a tool result changed the case so that only one step is left
    steps: List[DecisionStep]


class DecisionStopped(Exception):
    """The model was stopped, or could not be used. The phase policy finishes the turn."""

    def __init__(self, reason: str, steps: List[DecisionStep]):
        """Keep the stop reason and tool-call trace for the rules fallback."""
        super().__init__(reason)
        self.steps = steps


# --- what the model is told ---------------------------------------------------


def _situation(case: CaseFile, user_text: str) -> str:
    """Summarize current case facts and history for the model's next-step choice."""
    device = f"{case.device_id} ({case.os})" if case.os else str(case.device_id)
    lines = [
        "Case file:",
        f"- Device: {device}",
        f"- Problem type: {case.category.value if case.category else 'unknown'}",
        "- Symptoms: " + ("; ".join(case.symptoms) if case.symptoms else "none recorded"),
    ]
    attempted = {check.check_type: check for check in case.attempted_checks()}
    for check_type, record in attempted.items():
        reading = record.data if record.ok and record.data else {"status": "the device did not respond"}
        reading = {key: value for key, value in reading.items() if key not in ("device_id", "os", "check")}
        lines.append(f"- {check_type} check already run: {json.dumps(reading)}")
    not_run = [check.value for check in CheckType if check.value not in attempted]
    lines.append("- Checks not run yet on this device: " + (", ".join(not_run) if not_run else "none"))
    suggested = []
    for fix in case.attempted_fixes:
        details = fix_catalog.get_fix(fix.fix_id)
        title = details["title"] if details else fix.fix_id
        suggested.append(f"{fix.fix_id} {title} ({STATUS_WORDS[fix.status]})")
    lines.append("- Fixes suggested earlier: " + ("; ".join(suggested) if suggested else "none"))
    reported = [reported.label for reported in case.reported_fixes]
    lines.append("- Fixes the user tried before asking: " + ("; ".join(reported) if reported else "none"))
    if case.device_history:  # long-term memory: earlier sessions on this device and problem type
        earlier = []
        for past in case.device_history:
            details = fix_catalog.get_fix(past.fix_id)
            title = details["title"] if details else past.fix_id
            earlier.append(f"{past.fix_id} {title} ({STATUS_WORDS[past.status]}, {past.date})")
        lines.append("- Earlier cases on this device: " + "; ".join(earlier))
    lines.append(f'The user just wrote: "{user_text}"')
    lines.append("Choose the next step.")
    return "\n".join(lines)


def _observation(result: ToolResult) -> Dict[str, Any]:
    """What the model is told about a tool result."""
    if not result.ok:
        return {"error": result.error, "detail": result.detail}
    if result.tool == "get_candidate_fixes":
        return {
            "candidates": [
                {"fix_id": fix["fix_id"], "title": fix["title"], "why": fix["basis"]} for fix in result.data or []
            ]
        }
    return dict(result.data or {})


# --- reading the model's reply --------------------------------------------------


def _thought(content: Any) -> Optional[str]:
    """Normalize an optional model rationale and limit its displayed length."""
    if not isinstance(content, str):
        return None
    text = re.sub(r"^thought:\s*", "", " ".join(content.split()), flags=re.IGNORECASE)
    return text[:240] or None


def _parse_call(call: Any) -> Tuple[str, Dict[str, Any], Optional[str], Optional[str]]:
    """(tool name, arguments, reason, problem). A problem means the call cannot be used as sent.

    The reason is taken out of the arguments here, so the gateway only ever
    sees the tool's real arguments.
    """
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict):
        return "", {}, None, "the tool call had no function name"
    name = str(function.get("name") or "")
    raw = function.get("arguments")
    if isinstance(raw, dict):
        args = dict(raw)
    elif raw in (None, ""):
        args = {}
    else:
        try:
            args = json.loads(raw)
        except (TypeError, ValueError):
            return name, {}, None, "the arguments were not valid JSON"
    if not isinstance(args, dict):
        return name, {}, None, "the arguments must be a JSON object"
    reason = _thought(args.pop(cards.REASON, None))
    args = {
        key: _NORMALISE[key](value.strip()) if key in _NORMALISE and isinstance(value, str) else value
        for key, value in args.items()
    }
    return name, args, reason, None


def _ask(settings: config.ModelSettings, messages: List[Dict[str, Any]], usage: Optional[Dict[str, int]]) -> Dict[str, Any]:
    """Send the current tool-call conversation to the configured model."""
    # tool_choice is left out on purpose. Forcing a tool call ("required") makes
    # some models drop the "Thought:" line, and that line is what lets a reader
    # follow the model's reasoning. A reply without a tool call is refused and
    # the model is asked to continue.
    body: Dict[str, Any] = {"model": settings.name, "messages": messages, "tools": cards.all_cards(), "temperature": 0}
    if settings.reasoning_effort:
        body["reasoning_effort"] = settings.reasoning_effort
    return model_client.chat(settings, body, usage)


# --- the loop -----------------------------------------------------------------


def decide(
    load_case: LoadCase,
    run_tool: RunTool,
    user_text: str,
    settings: config.ModelSettings,
    usage: Optional[Dict[str, int]] = None,
) -> ModelDecision:
    """Let the model choose this turn's tools and fix. Raises DecisionStopped to hand over to the rules."""
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(budget=config.MAX_TOOL_CALLS_PER_TURN)},
        {"role": "user", "content": _situation(load_case(), user_text)},
    ]
    steps: List[DecisionStep] = []
    seen: Set[str] = set()
    candidates: Optional[List[Dict[str, Any]]] = None
    executed = 0
    refused = 0

    def refuse(step: DecisionStep, code: str, detail: str) -> Dict[str, Any]:
        """Record a refused model call and return its structured observation."""
        nonlocal refused
        refused += 1
        step.outcome, step.detail = code, detail
        return {"error": code, "detail": detail}

    for _ in range(config.MAX_MODEL_STEPS):
        try:
            message = _ask(settings, messages, usage)
        except model_client.ModelError as exc:
            raise DecisionStopped(str(exc), steps) from exc
        messages.append(message)  # passed back unchanged: some providers need their own fields again
        thought = _thought(message.get("content"))
        calls = message.get("tool_calls")
        if not isinstance(calls, list) or not calls:
            step = DecisionStep(thought, None, {}, "ok")
            steps.append(step)
            refuse(step, "no_tool_call", "the reply did not call a tool")
            if refused >= config.MAX_REFUSED_MODEL_CALLS:
                raise DecisionStopped(f"{refused} tool calls were refused", steps)
            messages.append({"role": "user", "content": "Continue by calling one of the tools."})
            continue

        for position, call in enumerate(calls):
            name, args, reason, problem = _parse_call(call)
            step = DecisionStep(reason or (thought if position == 0 else None), name or None, args, "ok")
            steps.append(step)

            if problem:
                observation = refuse(step, "invalid_arguments", problem)

            elif name == "suggest_fix":
                try:
                    fix_id = cards.SuggestFixArgs.model_validate(args).fix_id
                except ValidationError as exc:
                    fix_id = None
                    observation = refuse(step, "invalid_arguments", exc.errors()[0].get("msg", "invalid fix_id"))
                if fix_id is None:
                    pass
                elif len(calls) > 1:
                    observation = refuse(
                        step, "not_allowed_now", "call suggest_fix on its own, after you have read the candidate list"
                    )
                elif policy.current_phase(load_case()) != Phase.SUGGEST:
                    observation = refuse(step, "not_allowed_now", "run a system check on the device before suggesting a fix")
                elif candidates is None:
                    observation = refuse(
                        step, "not_allowed_now", "call get_candidate_fixes first and choose a fix_id from its result"
                    )
                else:
                    chosen = next((fix for fix in candidates if fix["fix_id"] == fix_id), None)
                    if chosen is not None:
                        step.outcome = "chosen"
                        return ModelDecision(Action(ActionKind.SUGGEST_FIX, fix=chosen), steps)
                    listed = ", ".join(fix["fix_id"] for fix in candidates) or "none"
                    observation = refuse(
                        step, "invalid_arguments", f"{fix_id} is not in the latest candidate list ({listed})"
                    )

            elif name in gateway.ALLOWLIST:
                key = name + json.dumps(args, sort_keys=True)
                case = load_case()
                earlier = next(
                    (check for check in case.attempted_checks() if check.check_type == args.get("check_type")), None
                )
                if key in seen:
                    observation = refuse(step, "repeated_call", "this exact call was already made in this turn; use its result")
                elif name == "run_system_check" and earlier is not None:
                    observation = refuse(
                        step, "already_run", f"the {earlier.check_type} check already ran on {case.device_id} in this case"
                    )
                    observation["previous_result"] = earlier.data if earlier.ok else {"status": "the device did not respond"}
                else:
                    seen.add(key)
                    result, index = run_tool(name, args, executed)
                    if result.ok or result.error in RAN_ERRORS:
                        executed += 1
                    step.result_index = index
                    observation = _observation(result)
                    if result.ok:
                        if name == "get_candidate_fixes":
                            candidates = list(result.data or [])
                    else:
                        step.outcome, step.detail = result.error or "tool_failed", result.detail
                        if result.error != "check_unavailable":  # a device that does not answer is not a mistake
                            refused += 1
                    if policy.current_phase(load_case()) not in DECIDING_PHASES:
                        # The device ID turned out to be wrong, or no untried fix is left:
                        # only one step remains, and the phase policy takes it.
                        return ModelDecision(None, steps)

            else:
                observation = refuse(
                    step, "tool_not_allowed", f"'{name}' is not one of the tools: {', '.join(cards.ARG_MODELS)}"
                )

            call_id = call.get("id") if isinstance(call, dict) and call.get("id") else f"call_{len(steps)}"
            messages.append({"role": "tool", "tool_call_id": call_id, "content": json.dumps(observation)})
            if refused >= config.MAX_REFUSED_MODEL_CALLS:
                raise DecisionStopped(f"{refused} tool calls were refused or failed", steps)

    raise DecisionStopped(f"no fix was chosen after {config.MAX_MODEL_STEPS} model calls", steps)
