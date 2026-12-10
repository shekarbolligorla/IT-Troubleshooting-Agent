"""Fix catalogue lookup (L4 tool). Reads data/fixes.json.

Every fix the agent can suggest lives in the catalogue and has an ID, which
is what makes "never suggest the same fix twice" checkable.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple

import config


@lru_cache(maxsize=1)
def _fixes() -> List[Dict[str, Any]]:
    """Load and cache the supported troubleshooting fixes from JSON."""
    return json.loads((config.DATA_DIR / "fixes.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _other_attempts() -> List[Dict[str, Any]]:
    """Load and cache common user-reported fixes that are outside the catalogue."""
    return json.loads((config.DATA_DIR / "other_attempts.json").read_text(encoding="utf-8"))


def describe_attempts(statement: str, category: Optional[str] = None) -> List[Tuple[Optional[str], str]]:
    """Name the fixes a user says they already tried, as (fix_id, label) pairs.

    A statement is matched against the phrases stored with each catalogue fix
    (fixes for the case's own problem type first), then against a short list
    of common actions that are not in the catalogue, such as restarting the
    router. Those have no fix_id. A statement that matches nothing is kept
    word for word, so what the user tried is never thrown away.
    """
    found: List[Tuple[Optional[str], str]] = []
    fixes = _fixes()
    if category:
        fixes = [fix for fix in fixes if fix["category"] == category] or fixes
    for fix in fixes:
        if any(re.search(pattern, statement, re.IGNORECASE) for pattern in fix.get("tried_patterns", [])):
            found.append((fix["fix_id"], f"{fix['fix_id']} {fix['title']}"))
    for attempt in _other_attempts():
        if any(re.search(pattern, statement, re.IGNORECASE) for pattern in attempt["patterns"]):
            found.append((None, attempt["label"]))
    if not found:
        text = " ".join(statement.split())
        found.append((None, text if len(text) <= 120 else text[:117].rstrip() + "..."))
    return found


def get_fix(fix_id: str) -> Optional[Dict[str, Any]]:
    """Return the catalogue entry with this ID, or None if it is unknown."""
    for fix in _fixes():
        if fix["fix_id"] == fix_id:
            return fix
    return None


def get_candidate_fixes(
    category: str,
    exclude: Iterable[str] = (),
    findings: Optional[Dict[str, str]] = None,
    history: Optional[Dict[str, Tuple[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """Return untried fixes for a category, most relevant first.

    `findings` maps a check type to its status. A fix tied to a check that
    failed comes first, then one tied to a warning, then general steps, and
    last a fix tied to a check that found nothing wrong.

    `history` (long-term memory) maps a fix ID to (outcome, date) from an
    earlier session on the same device. A fix that worked there comes before
    everything else; one that did not help comes after everything else, but
    is still offered, because the cause may be different this time.
    """
    findings = findings or {}
    history = history or {}
    excluded = set(exclude)
    ranked = []
    for index, fix in enumerate(_fixes()):
        if fix["category"] != category or fix["fix_id"] in excluded:
            continue
        check = fix.get("check")
        status = findings.get(check) if check else None
        past = history.get(fix["fix_id"])
        if past and past[0] == "worked":
            rank, basis = -1, f"it fixed this problem on this device in an earlier case on {past[1]}"
        elif past and past[0] == "failed":
            rank, basis = 4, f"it did not help on this device in an earlier case on {past[1]}, so it comes last"
        elif status == "fail":
            rank, basis = 0, f"the {check} check failed"
        elif status == "warn":
            rank, basis = 1, f"the {check} check raised a warning"
        elif status == "ok":
            rank, basis = 3, f"general step, the {check} check found no fault"
        else:
            rank, basis = 2, f"general step for {category} problems"
        ranked.append(
            (
                rank,
                index,
                {
                    "fix_id": fix["fix_id"],
                    "title": fix["title"],
                    "steps": list(fix["steps"]),
                    "check": check,
                    "basis": basis,
                },
            )
        )
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in ranked]
