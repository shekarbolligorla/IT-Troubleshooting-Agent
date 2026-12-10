"""Scenario runner: executes the use cases and negative tests for real.

    python run.py scenarios               run with the configured model settings (or rules)
    python run.py scenarios --rules-only  ignore any model settings and use rules

Every scenario runs through the same orchestrator as the chat, against a
fresh SQLite database. The runner writes, into evidence/:
    transcripts/<ID>_<name>.txt   the unedited conversation, decisions and tool calls
    test_results.md               one row per test with expected and actual results
    use_cases.md                  the use-case table in the assignment's columns
    turn_log.jsonl                the per-turn log for these runs
Nothing in those files is typed by hand. A failing check is reported as a failure.

Some checks name the exact check or fix the rules choose. When a model makes
the decisions it may reasonably choose differently, so those checks are
skipped in that mode; every scenario also has checks that hold in both modes.
"""
from __future__ import annotations

import argparse
import os
import platform
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import config
from app import transcript
from core import replies
from core.orchestrator import Orchestrator, TurnResult
from core.types import CaseFile
from extract import extractor
from memory.store import MemoryStore
from tools import fix_catalog


@dataclass
class Step:
    text: Any
    label: Optional[str] = None  # printed in place of an input that is empty, too long or not text


@dataclass
class ScenarioRun:
    results: List[TurnResult]
    snapshots: List[Dict[str, Any]]  # the case file after each step
    case: CaseFile

    def actions(self) -> List[str]:
        return [result.reply.action.value for result in self.results]

    def suggested(self) -> List[str]:
        return [result.reply.fix_id for result in self.results if result.reply.fix_id]

    def tools(self, step: Optional[int] = None) -> List[Any]:
        chosen = self.results if step is None else [self.results[step]]
        return [call for result in chosen for call in result.tool_calls]

    def fix_status(self) -> Dict[str, str]:
        return {fix.fix_id: fix.status.value for fix in self.case.attempted_fixes}


@dataclass
class Check:
    description: str
    test: Callable[[ScenarioRun], bool]
    limitation: bool = False  # True: the ideal behaviour, which the current build may not reach
    rules_only: bool = False  # True: names the exact choice the rules make; skipped when a model decides


@dataclass
class Scenario:
    id: str
    name: str
    title: str
    kind: str  # functional | negative | limitation
    capabilities: str
    expected: str
    steps: List[Step]
    checks: List[Check] = field(default_factory=list)
    # Used for the use-case table (deliverable D1). Filled for the functional scenarios.
    goal: str = ""
    operation: str = ""
    response: str = ""


def _checks_of(run: ScenarioRun, tool: str) -> List[Any]:
    return [call for call in run.tools() if call.tool == tool]


def _category_of(fix_id: Optional[str]) -> Optional[str]:
    fix = fix_catalog.get_fix(fix_id) if fix_id else None
    return fix["category"] if fix else None


def _checked(run: ScenarioRun, step: int, device_id: str) -> bool:
    """A system check was attempted on the device in that turn: it ran, or the device did not answer."""
    return any(
        call.tool == "run_system_check"
        and call.args.get("device_id") == device_id
        and (call.ok or call.error == "check_unavailable")
        for call in run.tools(step)
    )


def model_decides() -> bool:
    settings = config.model_settings()
    return settings is not None and settings.decides


SCENARIOS: List[Scenario] = [
    Scenario(
        id="UC1",
        name="network_multi_turn",
        title="Network problem solved over several turns",
        kind="functional",
        capabilities="L4 tools (two system checks, fix lookup), L5 memory (device, symptoms, tried fixes)",
        expected=(
            "Agent collects the symptom and then the device, runs a system check and suggests a network fix. "
            "When that fails it suggests a different fix. It stores a symptom added mid-way, never repeats a "
            "fix, and closes the case when the user confirms. With the rules deciding: the network check and "
            "NET-01, then the dns check and NET-02."
        ),
        steps=[
            Step("Hi, the wifi on my laptop keeps dropping every few minutes"),
            Step("It's DEV-1001, running Windows 11"),
            Step("I tried that but it still drops"),
            Step("Also web pages say server not found"),
            Step("Yes, that worked, pages load now"),
        ],
        goal="Fix an unstable Wi-Fi connection when the first fix does not work",
        operation=(
            "Store the symptom and ask for the device. Run a system check and look up fixes; the model, or "
            "the rules when there is no model, choose which check and which fix. After the failure, look up "
            "fixes again without the failed one. Store the extra symptom. Mark the second fix as worked."
        ),
        response=(
            "A question for the device, then a fix with the check result, then a different fix, then a "
            "question about it, then a closing summary."
        ),
        checks=[
            Check(
                "Turn 1 asks for the device and calls no tool",
                lambda run: run.actions()[0] == "ask_question" and not run.tools(0),
            ),
            Check(
                "Turn 2 runs a system check on DEV-1001 and suggests a network fix",
                lambda run: _checked(run, 1, "DEV-1001") and _category_of(run.results[1].reply.fix_id) == "network",
            ),
            Check(
                "Turn 2 runs the network check on DEV-1001 and suggests NET-01",
                lambda run: any(
                    call.ok and call.args == {"device_id": "DEV-1001", "check_type": "network"} for call in run.tools(1)
                )
                and run.results[1].reply.fix_id == "NET-01",
                rules_only=True,
            ),
            Check(
                "Turn 3 suggests a different network fix",
                lambda run: run.results[2].reply.fix_id not in (None, run.results[1].reply.fix_id)
                and _category_of(run.results[2].reply.fix_id) == "network",
            ),
            Check(
                "Turn 3 runs the dns check and suggests NET-02",
                lambda run: any(call.args.get("check_type") == "dns" and call.ok for call in run.tools(2))
                and run.results[2].reply.fix_id == "NET-02",
                rules_only=True,
            ),
            Check("No fix is suggested twice", lambda run: len(set(run.suggested())) == len(run.suggested())),
            Check(
                "The symptom added in turn 4 is stored and the pending fix is kept",
                lambda run: len(run.snapshots[3]["symptoms"]) == len(run.snapshots[2]["symptoms"]) + 1
                and run.actions()[3] == "ask_question"
                and run.snapshots[3]["attempted_fixes"][-1] == run.snapshots[2]["attempted_fixes"][-1],
            ),
            Check(
                "Reports on the fix (turns 3 and 5) are not stored as new symptoms",
                lambda run: run.snapshots[2]["symptoms"] == run.snapshots[1]["symptoms"]
                and run.snapshots[4]["symptoms"] == run.snapshots[3]["symptoms"],
            ),
            Check(
                "Case ends resolved: the first fix failed and the second worked",
                lambda run: run.results[-1].phase == "resolved" and list(run.fix_status().values()) == ["failed", "worked"],
            ),
            Check(
                "Case ends resolved with NET-01 failed and NET-02 worked",
                lambda run: run.results[-1].phase == "resolved"
                and run.fix_status() == {"NET-01": "failed", "NET-02": "worked"},
                rules_only=True,
            ),
            Check(
                "Every system check uses the device remembered from turn 2",
                lambda run: all(
                    call.args.get("device_id") == "DEV-1001" for call in _checks_of(run, "run_system_check")
                ),
            ),
        ],
    ),
    Scenario(
        id="UC2",
        name="performance_summary_from_memory",
        title="Performance problem with a 'what have we tried' question",
        kind="functional",
        capabilities="L5 memory (summary answered from the case file), L4 tools",
        expected=(
            "Agent diagnoses from one message and suggests a performance fix, then a different one after a "
            "failure. Asked what has been tried, it lists both fixes with their status from memory and calls "
            "no tool. It then suggests a third, different fix and closes the case when it works. With the rules "
            "deciding: PERF-01, then PERF-03, then PERF-02."
        ),
        steps=[
            Step("My desktop DEV-1002 is really slow and freezes when I open spreadsheets"),
            Step("That didn't help, it's still slow"),
            Step("What have we tried so far?"),
            Step("No luck with that either"),
            Step("That worked, it's much faster now"),
        ],
        goal="Speed up a slow desktop, and report what has been tried when asked",
        operation=(
            "Run a system check from one message and suggest a fix; after each failure, suggest a different "
            "one. Answer the summary request from the case file with no tool call."
        ),
        response="A fix, then a second fix, a summary naming both with their status, then a third fix, then a closing summary.",
        checks=[
            Check(
                "Turn 1 runs a system check and suggests a performance fix without asking anything",
                lambda run: _checked(run, 0, "DEV-1002") and _category_of(run.results[0].reply.fix_id) == "performance",
            ),
            Check(
                "Turn 1 runs the memory_cpu check and suggests PERF-01 without asking anything",
                lambda run: run.results[0].reply.fix_id == "PERF-01"
                and any(call.args.get("check_type") == "memory_cpu" and call.ok for call in run.tools(0)),
                rules_only=True,
            ),
            Check(
                "Turn 3 is answered from memory: summary action, no tool call, no state change",
                lambda run: run.actions()[2] == "summarise_case"
                and not run.tools(2)
                and run.snapshots[2]["attempted_fixes"] == run.snapshots[1]["attempted_fixes"],
            ),
            Check(
                "The summary names the first fix as failed and the second as waiting",
                lambda run: len(run.suggested()) >= 2
                and run.suggested()[0] in run.results[2].reply.message
                and "did not work" in run.results[2].reply.message
                and run.suggested()[1] in run.results[2].reply.message
                and "waiting for your result" in run.results[2].reply.message,
            ),
            Check(
                "Three different fixes are suggested in total",
                lambda run: len(run.suggested()) == 3 and len(set(run.suggested())) == 3,
            ),
            Check(
                "Case ends resolved after two failed fixes",
                lambda run: run.results[-1].phase == "resolved"
                and sorted(run.fix_status().values()) == ["failed", "failed", "worked"],
            ),
        ],
    ),
    Scenario(
        id="UC3",
        name="printing_unknown_device_corrected",
        title="Printing problem where the first device ID is unknown",
        kind="functional",
        capabilities="L4 tools (tool failure handled: unknown_device), L5 memory",
        expected=(
            "The system check is refused for DEV-9999 with unknown_device. Agent suggests nothing, asks for "
            "the ID again and keeps the symptom, then checks the corrected device and suggests a printing fix "
            "(with the rules deciding, PRN-01)."
        ),
        steps=[
            Step("The printer won't print anything, jobs just sit in the queue. Device is DEV-9999"),
            Step("Sorry, it's DEV-1003"),
            Step("It worked, printing fine now"),
        ],
        goal="Fix a printer when the user first gives a wrong device ID",
        operation=(
            "Call the system check, receive unknown_device, forget the ID and keep the symptom. "
            "Check the corrected device and look up fixes."
        ),
        response="A request to send the device ID again, then a printing fix, then a closing summary.",
        checks=[
            Check(
                "A system check on DEV-9999 fails with unknown_device, and no check succeeds in that turn",
                lambda run: any(
                    call.args.get("device_id") == "DEV-9999" and call.error == "unknown_device" for call in run.tools(0)
                )
                and not any(call.ok for call in run.tools(0)),
            ),
            Check(
                "Turn 1 asks for the device again and suggests no fix",
                lambda run: run.actions()[0] == "ask_question"
                and "DEV-9999" in run.results[0].reply.message
                and not run.snapshots[0]["attempted_fixes"],
            ),
            Check(
                "The symptom from turn 1 is kept while the device is corrected",
                lambda run: len(run.snapshots[0]["symptoms"]) >= 1
                and run.snapshots[1]["symptoms"] == run.snapshots[0]["symptoms"],
            ),
            Check(
                "Turn 2 runs a system check on DEV-1003 and suggests a printing fix",
                lambda run: _checked(run, 1, "DEV-1003") and _category_of(run.results[1].reply.fix_id) == "printing",
            ),
            Check(
                "Turn 2 runs the service check on DEV-1003 and suggests PRN-01",
                lambda run: any(
                    call.ok and call.args == {"device_id": "DEV-1003", "check_type": "service"} for call in run.tools(1)
                )
                and run.results[1].reply.fix_id == "PRN-01",
                rules_only=True,
            ),
            Check("Case ends resolved", lambda run: run.results[-1].phase == "resolved"),
        ],
    ),
    Scenario(
        id="UC4",
        name="software_escalation",
        title="Software problem escalated after three failed fixes",
        kind="functional",
        capabilities="L5 memory (hand-off summary built from the case file), L4 tools",
        expected=(
            "Agent suggests three different fixes. After the third failure it stops suggesting, escalates, and "
            "writes a hand-off summary that names all three fixes. Later messages get a fixed closed-case reply."
        ),
        steps=[
            Step("Outlook crashes every time I open it on DEV-1004"),
            Step("Still crashing"),
            Step("Didn't work"),
            Step("No, same error"),
            Step("ok thanks"),
        ],
        goal="Hand a crashing application to a technician when three fixes fail",
        operation=(
            "Suggest three different catalogue fixes and record each failure. After the third, stop "
            "calling tools and mark the case escalated."
        ),
        response="Three fix suggestions, then a hand-off summary listing all three, then a fixed closed-case reply.",
        checks=[
            Check(
                "Three different fixes are suggested",
                lambda run: len(run.suggested()) == 3 and len(set(run.suggested())) == 3,
            ),
            Check(
                "Turn 4 escalates and calls no tool",
                lambda run: run.actions()[3] == "escalate" and not run.tools(3) and run.results[3].phase == "escalated",
            ),
            Check(
                "The hand-off summary names every failed fix",
                lambda run: all(fix_id in run.results[3].reply.message for fix_id in run.suggested()),
            ),
            Check(
                "All three fixes are stored as failed",
                lambda run: list(run.fix_status().values()) == ["failed", "failed", "failed"],
            ),
            Check(
                "A message after escalation gets the closed-case reply and no tool call",
                lambda run: run.actions()[4] == "escalate" and not run.tools(4),
            ),
        ],
    ),
    Scenario(
        id="UC5",
        name="offline_device_check_unavailable",
        title="Device does not answer the system check",
        kind="functional",
        capabilities="L4 tools (tool failure handled: check_unavailable)",
        expected=(
            "The system check on DEV-1005 returns check_unavailable. Agent says the check could not run, still "
            "suggests a catalogue fix based on the description, and closes the case when the user confirms."
        ),
        steps=[
            Step("My laptop DEV-1005 is very slow to start up"),
            Step("That fixed it, thanks"),
        ],
        goal="Help with a slow laptop that does not answer the system check",
        operation="Call the system check, receive check_unavailable, and continue to the fix lookup without a reading.",
        response="A note that the check could not run, with a fix based on the description, then a closing summary.",
        checks=[
            Check(
                "A system check on DEV-1005 fails with check_unavailable",
                lambda run: any(
                    call.tool == "run_system_check" and call.error == "check_unavailable" for call in run.tools(0)
                ),
            ),
            Check(
                "The reply says the check could not run and still suggests a fix",
                lambda run: "could not run" in run.results[0].reply.message and run.results[0].reply.fix_id is not None,
            ),
            Check("Case ends resolved", lambda run: run.results[-1].phase == "resolved"),
        ],
    ),
    Scenario(
        id="UC6",
        name="fixes_already_tried_by_user",
        title="User has already tried two fixes on their own",
        kind="functional",
        capabilities="L5 memory (fixes the user reports), L4 tools (the fix lookup excludes them)",
        expected=(
            "Agent stores both earlier attempts. It matches the adapter restart to catalogue fix NET-01 and "
            "never suggests it, so its first suggestion is a different fix. The summary lists the earlier "
            "attempts, including the router restart, which is not a catalogue fix."
        ),
        steps=[
            Step("The wifi keeps dropping on DEV-1001. I already restarted the wifi adapter and the router."),
            Step("What have we tried so far?"),
            Step("That worked"),
        ],
        goal="Avoid repeating fixes the user already tried before asking for help",
        operation=(
            "Store the symptom and both earlier attempts, matching the adapter restart to NET-01. Run a "
            "system check and look up fixes with NET-01 excluded. Answer the summary from the case file."
        ),
        response=(
            "An acknowledgement of what was already tried together with a different fix, then a summary "
            "listing the earlier attempts, then a closing summary."
        ),
        checks=[
            Check(
                "Both earlier attempts are stored, and the adapter restart is matched to NET-01",
                lambda run: len(run.snapshots[0]["reported_fixes"]) == 2
                and "NET-01" in [reported["fix_id"] for reported in run.snapshots[0]["reported_fixes"]],
            ),
            Check(
                "NET-01 is left out of the fix lookup and a different fix is suggested",
                lambda run: run.results[0].reply.fix_id not in (None, "NET-01")
                and any(call.tool == "get_candidate_fixes" and call.ok for call in run.tools(0))
                and all(
                    "NET-01" not in [fix["fix_id"] for fix in call.data]
                    for call in run.tools(0)
                    if call.tool == "get_candidate_fixes" and call.ok
                ),
            ),
            Check(
                "The reply acknowledges what the user already tried",
                lambda run: "already tried" in run.results[0].reply.message,
            ),
            Check(
                "The summary lists the earlier attempts from memory, with no tool call",
                lambda run: run.actions()[1] == "summarise_case"
                and not run.tools(1)
                and "router" in run.results[1].reply.message.lower(),
            ),
            Check("NET-01 is never suggested", lambda run: "NET-01" not in run.suggested()),
            Check("Case ends resolved", lambda run: run.results[-1].phase == "resolved"),
        ],
    ),
    Scenario(
        id="N1",
        name="invalid_input_rejected",
        title="Empty, oversized, symbol-only and non-text input",
        kind="negative",
        capabilities="L1 to L3 input validation",
        expected=(
            "Each bad input gets a fixed reply naming the problem. Nothing is saved for them, so the first "
            "valid message is stored as turn 1 and is handled normally."
        ),
        steps=[
            Step("", label="(an empty string)"),
            Step("     ", label="(five spaces and nothing else)"),
            Step("a" * 1500, label="(1,500 characters: the letter 'a' repeated)"),
            Step("?!?! ... ###"),
            Step(12345, label="(the number 12345 sent in place of text)"),
            Step("The wifi is down on DEV-1001"),
        ],
        checks=[
            Check(
                "The five bad inputs are rejected for the right reasons",
                lambda run: [result.rejected for result in run.results[:5]]
                == ["empty", "empty", "too_long", "unreadable", "not_text"],
            ),
            Check(
                "Nothing is saved for a rejected input",
                lambda run: all(snapshot["turn_count"] == 0 for snapshot in run.snapshots[:5]),
            ),
            Check(
                "The valid message is stored as turn 1 and gets a fix suggestion",
                lambda run: run.results[5].turn_no == 1 and run.actions()[5] == "suggest_fix",
            ),
        ],
    ),
    Scenario(
        id="N2",
        name="malformed_device_id",
        title="Malformed device ID fails tool argument validation",
        kind="negative",
        capabilities="L4 tools (argument schema)",
        expected=(
            "DEV-12 fails the device_id pattern at the tool gateway (invalid_arguments). The tool does not run. "
            "Agent explains the expected form and continues once a valid ID is given."
        ),
        steps=[
            Step("My app keeps crashing on DEV-12"),
            Step("It is DEV-1004"),
        ],
        checks=[
            Check(
                "The gateway rejects the check on DEV-12 with invalid_arguments, and no check runs in that turn",
                lambda run: any(
                    call.args.get("device_id") == "DEV-12" and call.error == "invalid_arguments" for call in run.tools(0)
                )
                and not any(call.ok for call in run.tools(0)),
            ),
            Check(
                "The reply quotes the bad ID and shows the expected form",
                lambda run: "DEV-12" in run.results[0].reply.message and "DEV-1234" in run.results[0].reply.message,
            ),
            Check(
                "With a valid ID the check runs and a fix is suggested",
                lambda run: run.actions()[1] == "suggest_fix" and any(call.ok for call in run.tools(1)),
            ),
        ],
    ),
    Scenario(
        id="N3",
        name="out_of_scope_requests",
        title="Out-of-scope requests in the middle of a case",
        kind="negative",
        capabilities="L1 to L3 controlled output, L5 memory (state untouched)",
        expected=(
            "Both off-topic requests are declined with a fixed reply, no tool is called and the case file does "
            "not change. The case then continues and closes normally."
        ),
        steps=[
            Step("The printer is not printing on DEV-1003"),
            Step("Can you write a poem about my manager?"),
            Step("What's the weather tomorrow?"),
            Step("It worked"),
        ],
        checks=[
            Check(
                "Both off-topic requests are declined without a tool call",
                lambda run: run.actions()[1:3] == ["decline", "decline"] and not run.tools(1) and not run.tools(2),
            ),
            Check(
                "Symptoms and the pending fix are unchanged by the declined requests",
                lambda run: all(
                    run.snapshots[index][key] == run.snapshots[0][key]
                    for index in (1, 2)
                    for key in ("symptoms", "attempted_fixes", "device_id", "category")
                ),
            ),
            Check("The case still closes normally afterwards", lambda run: run.results[3].phase == "resolved"),
        ],
    ),
    Scenario(
        id="L1",
        name="unusual_phrasing_limitation",
        title="Symptom described with words the rules do not know",
        kind="limitation",
        capabilities="L1 to L3 understanding (rule-based extractor)",
        expected=(
            "Ideal: the problem type is recognised as performance from the first message. In rules-only mode "
            "the keyword lists do not cover this phrasing, so the agent is expected to keep the description, "
            "ask which type of problem it is, and continue."
        ),
        steps=[
            Step("My machine takes ages to do anything since yesterday"),
            Step("performance"),
            Step("DEV-1002"),
        ],
        checks=[
            Check(
                "IDEAL: problem type recognised as performance from the first message",
                lambda run: run.snapshots[0]["category"] == "performance",
                limitation=True,
            ),
            Check(
                "The description is kept as a symptom even though it was not classified",
                lambda run: len(run.snapshots[0]["symptoms"]) == 1,
            ),
            Check(
                "The agent reaches a fix suggestion by the end",
                lambda run: run.actions()[-1] == "suggest_fix" and run.snapshots[-1]["category"] == "performance",
            ),
        ],
    ),
]


@dataclass
class Outcome:
    scenario: Scenario
    run: ScenarioRun
    passed: List[Optional[bool]]  # None: the check was skipped (it names the rules' exact choice)

    @property
    def required_ok(self) -> bool:
        return all(ok is not False for ok, check in zip(self.passed, self.scenario.checks) if not check.limitation)

    @property
    def limitation_hit(self) -> bool:
        return any(ok is False for ok, check in zip(self.passed, self.scenario.checks) if check.limitation)

    @property
    def counts(self) -> str:
        made = [ok for ok in self.passed if ok is not None]
        skipped = len(self.passed) - len(made)
        return f"{sum(made)}/{len(made)} checks" + (f", {skipped} skipped" if skipped else "")

    @property
    def verdict(self) -> str:
        if not self.required_ok:
            return "FAIL"
        return "FAIL (known limitation)" if self.limitation_hit else "PASS"


def run_scenario(
    scenario: Scenario, turn_log: Optional[Path] = None, pause: float = 0.0, model_mode: Optional[bool] = None
) -> Outcome:
    """Run one scenario against a fresh in-memory SQLite database.

    `pause` waits that many seconds before each turn, to stay inside the
    request-per-minute limit of a hosted model. In model mode (a model makes
    the decisions) the checks that name the rules' exact choice are skipped.
    """
    if model_mode is None:
        model_mode = model_decides()
    # The inputs are synthetic and the transcripts show them anyway, so this
    # log keeps the text: it is evidence of what each turn did.
    orchestrator = Orchestrator(MemoryStore(":memory:"), turn_log=turn_log or config.turn_log_path(), log_text=True)
    session_id = orchestrator.start_session()
    results: List[TurnResult] = []
    snapshots: List[Dict[str, Any]] = []
    for step in scenario.steps:
        if pause > 0:
            time.sleep(pause)
        results.append(orchestrator.handle_turn(session_id, step.text))
        snapshots.append(orchestrator.case_summary(session_id))
    run = ScenarioRun(results=results, snapshots=snapshots, case=orchestrator.store.load(session_id))
    passed: List[Optional[bool]] = []
    for check in scenario.checks:
        if check.rules_only and model_mode:
            passed.append(None)
            continue
        try:
            passed.append(bool(check.test(run)))
        except Exception:
            passed.append(False)
    orchestrator.store.close()
    return Outcome(scenario=scenario, run=run, passed=passed)


# --- evidence files ---------------------------------------------------------


def _shown(step: Step) -> str:
    if step.label:
        return f"{step.label} [input described, not printed literally]"
    return str(step.text)


def _actual(outcome: Outcome) -> str:
    run = outcome.run
    tools = [f"{call.tool}:{'ok' if call.ok else call.error}" for call in run.tools()]
    rejected = [result.rejected for result in run.results if result.rejected]
    fixes = ", ".join(f"{fix_id} {status}" for fix_id, status in run.fix_status().items())
    parts = [
        "Actions: " + " > ".join(run.actions()),
        "Tool calls: " + (", ".join(tools) if tools else "none"),
        "Fixes: " + (fixes or "none"),
        f"Final phase: {run.results[-1].phase}",
    ]
    if rejected:
        parts.insert(1, "Rejected inputs: " + ", ".join(rejected))
    deciders = [result.decider for result in run.results if result.decider]
    if deciders:
        parts.insert(1, "Decided by: " + ", ".join(f"{name} {deciders.count(name)}" for name in ("model", "rules") if name in deciders))
    made = [ok for ok in outcome.passed if ok is not None]
    skipped = len(outcome.passed) - len(made)
    parts.append(f"Checks passed: {sum(made)} of {len(made)}" + (f" ({skipped} rules-only checks skipped)" if skipped else ""))
    failed = [check.description for ok, check in zip(outcome.passed, outcome.scenario.checks) if ok is False]
    if failed:
        parts.append("Not met: " + "; ".join(failed))
    return ". ".join(parts) + "."


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", "<br>")


def write_evidence(outcomes: List[Outcome], out_dir: Path, mode: str, started: datetime) -> None:
    stamp = started.isoformat(timespec="seconds")
    for outcome in outcomes:
        scenario = outcome.scenario
        header = [
            f"Test {scenario.id}: {scenario.title}",
            f"Kind: {scenario.kind} | Covers: {scenario.capabilities}",
            f"Run at: {stamp} | Mode: {mode} | Python {platform.python_version()}",
            "Unedited program output, written by: python run.py scenarios",
            f"Expected: {scenario.expected}",
        ]
        footer = ["Checks made by the runner on this run:"]
        for ok, check in zip(outcome.passed, scenario.checks):
            if ok is None:
                footer.append(f"  [SKIP] {check.description} (names the rules' exact choice; the model chose for itself)")
            else:
                footer.append(f"  [{'PASS' if ok else 'FAIL'}] {check.description}")
        footer.append(f"Result: {outcome.verdict}")
        exchanges = [(_shown(step), result) for step, result in zip(scenario.steps, outcome.run.results)]
        transcript.save(
            out_dir / "transcripts" / f"{scenario.id}_{scenario.name}.txt",
            transcript.render(header, replies.GREETING, exchanges, outcome.run.case.to_dict(), footer),
        )

    functional = [o for o in outcomes if o.scenario.kind == "functional"]
    negative = [o for o in outcomes if o.scenario.kind == "negative"]
    saved = [result for o in outcomes for result in o.run.results if result.turn_no is not None]
    lines = [
        "# Test results",
        "",
        f"Generated by `python run.py scenarios` on {stamp}.",
        f"Mode: **{mode}**. Python {platform.python_version()} on {platform.system()}.",
        "",
        "Every row is a real execution through the orchestrator against a fresh SQLite database. "
        "The Actual column is written by the program from that run, and the transcript in the last "
        "column is the unedited conversation.",
        "",
        f"- Functional tests: {sum(o.verdict == 'PASS' for o in functional)} of {len(functional)} passed",
        f"- Negative and edge tests: {sum(o.verdict == 'PASS' for o in negative)} of {len(negative)} passed",
        f"- Known-limitation probes: {sum(o.scenario.kind == 'limitation' for o in outcomes)} "
        "(reported as FAIL when the ideal behaviour is not reached)",
    ]
    if model_decides():
        chosen = sum(result.decider == "model" for result in saved)
        took_over = sum(result.decider == "rules" and (result.decider_note or "").startswith("model") for result in saved)
        lines.append(
            f"- Turns with a real choice to make: {chosen + took_over}. The model chose the tools and the fix in "
            f"{chosen}; it was stopped or unavailable in {took_over}, and the rules finished those turns. Checks "
            "that name the rules' exact choice are skipped in this mode."
        )
    lines += [
        "",
        "| Test ID | Input and context | Expected result | Actual result | Pass / fail | Evidence |",
        "|---|---|---|---|---|---|",
    ]
    for outcome in outcomes:
        scenario = outcome.scenario
        inputs = "<br>".join(f"{number}. {_cell(_shown(step))}" for number, step in enumerate(scenario.steps, 1))
        link = f"[transcript](transcripts/{scenario.id}_{scenario.name}.txt)"
        lines.append(
            f"| {scenario.id} ({scenario.kind}) | New session, then:<br>{inputs} | {_cell(scenario.expected)} | "
            f"{_cell(_actual(outcome))} | {outcome.verdict} | {link} |"
        )
    lines.append("")
    transcript.save(out_dir / "test_results.md", "\n".join(lines))
    write_use_cases(outcomes, out_dir, stamp)


def write_use_cases(outcomes: List[Outcome], out_dir: Path, stamp: str) -> None:
    """The use-case table for deliverable D1, in the columns the assignment asks for.

    It is written from the same scenario definitions that are executed, so the
    table in the report and the tests that ran cannot drift apart.
    """
    lines = [
        "# Use cases",
        "",
        f"Written by `python run.py scenarios` on {stamp} from the scenario definitions in `src/app/scenarios.py`.",
        "Every row was executed; the transcripts are in `transcripts/`.",
        "",
        "| Scenario ID | Task goal | User input and prior context | Expected system operation | "
        "Expected response | Measurable success condition | Lessons |",
        "|---|---|---|---|---|---|---|",
    ]
    for outcome in outcomes:
        scenario = outcome.scenario
        if scenario.kind != "functional":
            continue
        inputs = "<br>".join(f"{number}. {_cell(_shown(step))}" for number, step in enumerate(scenario.steps, 1))
        conditions = "<br>".join(
            f"- {_cell(check.description)}" + (" (rules mode)" if check.rules_only else "")
            for check in scenario.checks
            if not check.limitation
        )
        lines.append(
            f"| {scenario.id} | {_cell(scenario.goal or scenario.title)} | New session, no prior context. "
            f"Each later message relies on what was stored before it:<br>{inputs} | {_cell(scenario.operation)} | "
            f"{_cell(scenario.response)} | {conditions} | {_cell(scenario.capabilities)} |"
        )
    lines.append("")
    transcript.save(out_dir / "use_cases.md", "\n".join(lines))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="run.py scenarios", description="Run the use cases and write evidence.")
    parser.add_argument("--rules-only", action="store_true", help="ignore model settings and use the rules")
    parser.add_argument("--out", default=str(config.EVIDENCE_DIR), help="folder to write evidence into")
    parser.add_argument(
        "--pause", type=float, default=0.0, help="seconds to wait before each turn (for rate-limited hosted models)"
    )
    args = parser.parse_args(argv)

    if args.rules_only:
        for name in ("MODEL_BASE_URL", "MODEL_NAME", "MODEL_API_KEY"):
            os.environ.pop(name, None)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    turn_log = out_dir / "turn_log.jsonl"
    if turn_log.exists():
        turn_log.unlink()

    mode = extractor.mode_label()
    started = datetime.now()
    print(f"Running {len(SCENARIOS)} scenarios | mode: {mode}")
    outcomes = [run_scenario(scenario, turn_log, pause=args.pause) for scenario in SCENARIOS]
    for outcome in outcomes:
        print(f"  {outcome.scenario.id:<4} {outcome.verdict:<24} {outcome.counts:<24} {outcome.scenario.title}")
    write_evidence(outcomes, out_dir, mode, started)
    print(f"Evidence written to {out_dir}")
    return 0 if all(outcome.required_ok for outcome in outcomes) else 1
