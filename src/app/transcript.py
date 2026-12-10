"""Plain-text transcripts of real runs, used as execution evidence."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.orchestrator import TurnResult
from tools.gateway import ToolResult

RULE = "-" * 72


def tool_line(call: ToolResult) -> str:
    args = ", ".join(f"{key}={value}" for key, value in call.args.items())
    if not call.ok:
        outcome = f"FAILED {call.error} ({call.detail})"
    elif call.tool == "run_system_check":
        outcome = f"ok, status={call.data.get('status')}"
    elif call.tool == "get_candidate_fixes":
        outcome = f"ok, {len(call.data)} candidate(s): " + ", ".join(fix["fix_id"] for fix in call.data)
    else:
        outcome = "ok"
    return f"    tool call: {call.tool}({args}) -> {outcome} [{call.duration_ms} ms]"


def _args_text(args: Dict[str, Any]) -> str:
    return ", ".join(f"{key}={value}" for key, value in args.items())


def trace_lines(result: TurnResult) -> List[str]:
    """How the turn was handled, between the user's message and the reply.

    When the model decided, its steps are shown in order, as in a ReAct trace:
    its thought, the tool it called and the result (or why the call was refused).
    Tool calls made by the rules follow.
    """
    lines: List[str] = []
    if result.rejected:
        lines.append(f"    input rejected by the input guard: {result.rejected} (nothing saved)")
    if result.extractor:
        note = f" ({result.extractor_note})" if result.extractor_note else ""
        lines.append(f"    understood by: {result.extractor}{note}")
    if result.decider:
        note = f" ({result.decider_note})" if result.decider_note else ""
        lines.append(f"    decided by: {result.decider}{note}")
    shown = set()
    for step in result.decision_steps:
        if step.thought:
            lines.append(f"    model thought: {step.thought}")
        if step.result_index is not None and step.result_index < len(result.tool_calls):
            lines.append(tool_line(result.tool_calls[step.result_index]))
            shown.add(step.result_index)
        elif step.outcome == "chosen":
            lines.append(f"    model chose: {step.tool}({_args_text(step.args)})")
        elif step.tool is None:
            lines.append(f"    model reply refused: {step.detail}")
        else:
            lines.append(f"    model call refused: {step.tool}({_args_text(step.args)}) -> {step.outcome} ({step.detail})")
    lines.extend(tool_line(call) for index, call in enumerate(result.tool_calls) if index not in shown)
    if result.violation:
        lines.append(f"    reply check failed: {result.violation}")
    return lines


def exchange_lines(number: int, shown_input: str, result: TurnResult) -> List[str]:
    lines = [f"[{number}] user> {shown_input}"]
    lines.extend(trace_lines(result))
    label = f"{result.reply.action.value}, phase {result.phase}"
    reply_lines = result.reply.message.splitlines() or [""]
    lines.append(f"    agent ({label})> {reply_lines[0]}")
    lines.extend(f"        {line}" for line in reply_lines[1:])
    return lines


def render(
    header: Sequence[str],
    greeting: str,
    exchanges: Sequence[Tuple[str, TurnResult]],
    case: Optional[Dict[str, Any]] = None,
    footer: Sequence[str] = (),
) -> str:
    lines: List[str] = list(header) + [RULE, f"    agent (greeting)> {greeting}"]
    for number, (shown_input, result) in enumerate(exchanges, 1):
        lines.extend(exchange_lines(number, shown_input, result))
    lines.append(RULE)
    if case is not None:
        lines.append("Case file at the end of the run (read back from SQLite):")
        lines.append(json.dumps(case, indent=2))
        lines.append(RULE)
    lines.extend(footer)
    return "\n".join(lines) + "\n"


def save(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
