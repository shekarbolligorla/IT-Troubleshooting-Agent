"""Orchestrator: runs the seven steps of one turn, in order.

  1. check input            (input guard)
  2. load state             (memory READ)
  3. understand turn        (extractor: model if configured, else rules)
  4. record facts           (memory UPDATE 1)
  5. decide and act         (model decider if configured, else phase policy;
                             every tool runs through the gateway; memory UPDATE 2)
  6. build and check reply  (reply builder + output validator)
  7. save turn              (memory UPDATE 3)

Steps 4 to 7 run in one database transaction, so a turn that fails leaves
the case file exactly as it was.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import config
from core import input_guard, output_validator, policy, replies
from core.policy import Action
from core.replies import TurnContext
from core.types import ActionKind, Intent, Phase, Reply, TERMINAL_PHASES
from extract import extractor
from memory.store import MemoryStore
from tools import fix_catalog, gateway, model_decider
from tools.gateway import ToolResult
from tools.model_decider import DecisionStep

ONLY_ONE_STEP = "only one step was possible"


def _hidden(text: Any) -> str:
    return f"[not logged: {len(text) if isinstance(text, str) else 0} characters]"


def _redact(entry: Dict[str, Any]) -> None:
    """Keep what the user typed out of the turn log (Session 5, slide 25; Session 3, slide 16).

    The user's message, the symptoms and the user's own words about fixes
    they tried are replaced by their length. Device ID, problem type,
    actions, tool calls and timings stay, because those are what the log is
    for: debugging, cost and audit.
    """
    if entry.get("user_text") is not None:
        entry["user_text"] = _hidden(entry["user_text"])
    facts = entry.get("facts")
    if isinstance(facts, dict):
        for key in ("symptoms", "tried_before"):
            if isinstance(facts.get(key), list):
                facts[key] = [_hidden(item) for item in facts[key]]
    changes = entry.get("changes")
    if isinstance(changes, dict):
        for key in ("symptoms", "reported_fixes"):
            if isinstance(changes.get(key), list):
                changes[key] = [_hidden(item) for item in changes[key]]


class UnknownSessionError(KeyError):
    """The session ID does not exist."""


class TurnFlowError(RuntimeError):
    """The turn reached a state the policy does not expect. The turn is rolled back."""


@dataclass
class Decision:
    """Who chose the action in step 5, and what the model did when it took part."""

    decider: str = "rules"  # "model" or "rules"
    note: Optional[str] = None  # with a model configured: why the rules decided
    steps: List[DecisionStep] = field(default_factory=list)


@dataclass
class TurnResult:
    reply: Reply
    phase: str
    turn_no: Optional[int] = None
    extractor: Optional[str] = None
    extractor_note: Optional[str] = None
    tool_calls: List[ToolResult] = field(default_factory=list)
    rejected: Optional[str] = None  # input guard reason, when the input was refused
    violation: Optional[str] = None  # validator rule or internal error, when the fallback was sent
    decider: Optional[str] = None  # who chose the action: "model" or "rules"
    decider_note: Optional[str] = None
    decision_steps: List[DecisionStep] = field(default_factory=list)
    model_usage: Dict[str, int] = field(default_factory=dict)  # model calls and tokens in this turn


class Orchestrator:
    def __init__(
        self, store: Optional[MemoryStore] = None, turn_log: Optional[Path] = None, log_text: Optional[bool] = None
    ):
        self.store = store or MemoryStore()
        self.turn_log = Path(turn_log) if turn_log is not None else config.turn_log_path()
        # Whether the turn log may keep what the user typed. Off unless asked for.
        self.log_text = config.log_text() if log_text is None else log_text
        self._lock = threading.Lock()
        with self._lock:
            self.store.purge_expired(config.retention_days())

    # The store's SQLite connection is shared by every request thread, and a
    # turn holds an open transaction on it. Anything else that touches the
    # connection therefore takes the same lock: otherwise a new session could
    # join another turn's transaction and vanish if that turn rolled back,
    # and a read could show facts that were never committed.

    def start_session(self) -> str:
        with self._lock:
            self.store.purge_expired(config.retention_days())  # a long-running service expires old cases too
            return self.store.create_session()

    def forget_session(self, session_id: str) -> bool:
        """Erase a session on the user's request. False if it did not exist."""
        with self._lock:
            return self.store.delete_session(session_id)

    def case_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        """The stored case file as a dict, or None for an unknown session."""
        with self._lock:
            return self.store.summary(session_id)

    # --- step 4 (second part) ----------------------------------------------

    def _record_reported_fixes(self, session_id: str, statements: List[str], turn_no: int) -> List[str]:
        """Store the fixes the user says they already tried, named against the catalogue."""
        if not statements:
            return []
        case = self.store.load(session_id)
        category = case.category.value if case.category else None
        attempts = [
            attempt for statement in statements for attempt in fix_catalog.describe_attempts(statement, category)
        ]
        return self.store.record_reported_fixes(session_id, attempts, turn_no)

    # --- step 5 ------------------------------------------------------------

    def _decide_and_act(
        self, session_id: str, intent: Intent, turn_no: int, user_text: str, usage: Dict[str, int]
    ) -> Tuple[Action, List[ToolResult], Decision]:
        """Choose this turn's action, running tools on the way.

        With a model configured, the model chooses whenever there is a real
        choice (the diagnose and suggest phases). The phase policy chooses
        when there is no model, when only one step is possible, and whenever
        the model is stopped, so a turn always ends with a valid action.
        """
        results: List[ToolResult] = []
        decision = Decision()
        settings = config.model_settings()
        if settings is not None and settings.decides:
            case = self.store.load(session_id)
            if intent == Intent.TROUBLESHOOT and policy.current_phase(case) in model_decider.DECIDING_PHASES:

                def run_tool(name: str, args: Dict[str, Any], calls_this_turn: int) -> Tuple[ToolResult, int]:
                    result = self._run_tool(session_id, turn_no, name, args, results, calls_this_turn)
                    return result, len(results) - 1

                try:
                    outcome = model_decider.decide(
                        lambda: self.store.load(session_id), run_tool, user_text, settings, usage
                    )
                except model_decider.DecisionStopped as stop:
                    decision.steps = stop.steps
                    decision.note = (
                        f"model stopped: {stop}; the rules finished the turn" if stop.steps else f"model not used: {stop}"
                    )
                else:
                    decision = Decision("model", None, outcome.steps)
                    action = outcome.action or self._only_step(session_id, intent, turn_no, results)
                    return action, results, decision
            else:
                decision.note = ONLY_ONE_STEP
        action = self._rules_decide(session_id, intent, turn_no, results)
        return action, results, decision

    def _rules_decide(self, session_id: str, intent: Intent, turn_no: int, results: List[ToolResult]) -> Action:
        """The phase policy chooses, running tools until a reply action is reached.

        It has its own budget of tool calls, so it can always finish a turn the
        model started.
        """
        own_calls = 0
        while True:
            case = self.store.load(session_id)
            action = policy.next_action(case, intent)

            if action.kind == ActionKind.RUN_CHECK:
                args = {"device_id": case.device_id, "check_type": action.check_type.value}
                result = self._run_tool(session_id, turn_no, "run_system_check", args, results, own_calls)
                own_calls += 1
                if result.ok or result.error == "check_unavailable":
                    continue  # an unavailable check is logged as attempted; carry on without the reading
                if gateway.is_device_error(result):
                    return self._device_error_action(result)
                raise TurnFlowError(f"run_system_check failed with {result.error}: {result.detail}")

            if action.kind == ActionKind.SUGGEST_FIX:
                result = self._run_tool(
                    session_id, turn_no, "get_candidate_fixes", {"category": case.category.value}, results, own_calls
                )
                own_calls += 1
                if not result.ok:
                    raise TurnFlowError(f"get_candidate_fixes failed with {result.error}: {result.detail}")
                if not result.data:
                    continue  # _run_tool marked the case as escalated
                action.fix = result.data[0]
                return action

            return action

    def _only_step(self, session_id: str, intent: Intent, turn_no: int, results: List[ToolResult]) -> Action:
        """The model's last tool result left only one possible step."""
        last = results[-1] if results else None
        if last is not None and gateway.is_device_error(last) and self.store.load(session_id).device_id is None:
            return self._device_error_action(last)
        return self._rules_decide(session_id, intent, turn_no, results)

    def _run_tool(
        self,
        session_id: str,
        turn_no: int,
        name: str,
        args: Dict[str, Any],
        results: List[ToolResult],
        calls_this_turn: int,
    ) -> ToolResult:
        """Run one tool call through the gateway, log it, and apply what it means for the case."""
        case = self.store.load(session_id)
        result = gateway.call(name, args, case, calls_this_turn)
        self.store.record_tool_call(session_id, turn_no, result)  # memory UPDATE 2
        results.append(result)
        if name == "run_system_check":
            if result.ok:
                self.store.fill_os(session_id, (result.data or {}).get("os"))
            elif gateway.is_device_error(result) and args.get("device_id") == case.device_id:
                self.store.clear_device(session_id)  # the stored device ID is wrong: forget it and ask again
        elif name == "get_candidate_fixes" and result.ok and not result.data:
            self.store.set_phase(session_id, Phase.ESCALATED)  # nothing left to suggest: a technician takes over
        return result

    @staticmethod
    def _device_error_action(result: ToolResult) -> Action:
        slot = "device_unknown" if result.error == "unknown_device" else "device_invalid"
        return Action(ActionKind.ASK_QUESTION, slot=slot, detail=result.args.get("device_id"))

    # --- the turn ----------------------------------------------------------

    def handle_turn(self, session_id: str, text: Any) -> TurnResult:
        with self._lock:
            started = time.perf_counter()

            guard = input_guard.check(text)  # step 1
            case = self.store.load(session_id)  # step 2 (READ)
            if case is None:
                raise UnknownSessionError(session_id)
            if not guard.ok:
                result = TurnResult(
                    reply=Reply(action=ActionKind.REJECT_INPUT, message=guard.message or ""),
                    phase=case.phase.value,
                    rejected=guard.reason,
                )
                self._log(session_id, result, started, user_text=None)
                return result

            turn_no = case.turn_count + 1
            stored_phase = case.phase
            source: Optional[str] = None
            note: Optional[str] = None
            facts_dump: Any = None
            changes: Any = None
            usage: Dict[str, int] = {}
            try:
                extraction = extractor.extract(guard.text, case)  # step 3
                source, note = extraction.source, extraction.note
                usage.update(extraction.usage)
                facts_dump = extraction.facts.model_dump(mode="json")
                # Facts are stored only for a troubleshooting message on an open
                # case. A closed case never changes, and a message that is
                # declined or only asks for a summary leaves the case as it was.
                record = stored_phase not in TERMINAL_PHASES and extraction.facts.intent == Intent.TROUBLESHOOT
                with self.store.transaction():
                    changes = {}
                    if record:
                        changes = self.store.record_facts(session_id, extraction.facts, turn_no)  # step 4 (UPDATE 1)
                        reported = self._record_reported_fixes(session_id, extraction.facts.tried_before, turn_no)
                        if reported:
                            changes["reported_fixes"] = reported
                    action, tool_results, decision = self._decide_and_act(  # step 5 (UPDATE 2)
                        session_id, extraction.facts.intent, turn_no, guard.text, usage
                    )
                    case = self.store.load(session_id)
                    phase = policy.current_phase(case)
                    ctx = TurnContext(
                        changes=changes,
                        tool_results=tool_results,
                        first_time=stored_phase not in TERMINAL_PHASES,
                    )
                    draft = replies.build(action, case, ctx)  # step 6
                    violation = output_validator.validate(draft, case, phase)
                    reply = draft if violation is None else replies.fallback()
                    new_phase = policy.phase_after(phase, reply)
                    self.store.save_turn(session_id, turn_no, guard.text, reply, new_phase)  # step 7 (UPDATE 3)
            except Exception as exc:
                # The transaction was rolled back. Tell the user and keep the evidence.
                result = TurnResult(
                    reply=replies.fallback(),
                    phase=stored_phase.value,
                    extractor=source,
                    extractor_note=note,
                    violation=f"internal error: {type(exc).__name__}: {exc}",
                    model_usage=usage,
                )
                self._log(session_id, result, started, user_text=guard.text, error=traceback.format_exc())
                return result

            result = TurnResult(
                reply=reply,
                phase=new_phase.value,
                turn_no=turn_no,
                extractor=source,
                extractor_note=note,
                tool_calls=tool_results,
                violation=violation,
                decider=decision.decider,
                decider_note=decision.note,
                decision_steps=decision.steps,
                model_usage=usage,
            )
            self._log(
                session_id,
                result,
                started,
                user_text=guard.text,
                facts=facts_dump,
                changes=changes,
                phase_before=stored_phase.value,
            )
            return result

    # --- turn log ----------------------------------------------------------

    def _log(self, session_id: str, result: TurnResult, started: float, user_text: Optional[str], **extra: Any) -> None:
        """Append one JSON line per turn. A logging failure never breaks the chat."""
        entry = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "session_id": session_id,
            "turn_no": result.turn_no,
            "user_text": user_text,
            "rejected": result.rejected,
            "extractor": result.extractor,
            "extractor_note": result.extractor_note,
            "decider": result.decider,
            "decider_note": result.decider_note,
            "decision_steps": [step.to_dict() for step in result.decision_steps],
            "action": result.reply.action.value,
            "fix_id": result.reply.fix_id,
            "phase_after": result.phase,
            "tool_calls": [
                {
                    "tool": call.tool,
                    "args": call.args,
                    "ok": call.ok,
                    "error": call.error,
                    "duration_ms": call.duration_ms,
                }
                for call in result.tool_calls
            ],
            "model_usage": result.model_usage,
            "violation": result.violation,
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }
        entry.update(extra)
        if not self.log_text:
            _redact(entry)
        try:
            self.turn_log.parent.mkdir(parents=True, exist_ok=True)
            with self.turn_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
        except OSError:
            pass
