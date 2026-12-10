"""Step 6b: check the built reply before it is sent (controlled output, L3).

The reply builder and the policy are already written to follow these rules.
The validator is an independent second check, so a bug in either of them
cannot reach the user as a repeated fix or a disallowed action.
"""
from __future__ import annotations

from typing import Optional

import config
from core import policy
from core.types import ActionKind, CaseFile, Phase, Reply
from tools import fix_catalog


def validate(draft: Reply, case: CaseFile, phase: Phase) -> Optional[str]:
    """Return None when the reply is acceptable, otherwise the rule it broke."""
    if draft.action not in policy.allowed_actions(phase):
        return f"action '{draft.action.value}' is not allowed in phase '{phase.value}'"

    if draft.action == ActionKind.SUGGEST_FIX:
        if not draft.fix_id:
            return "suggest_fix needs a fix_id"
        fix = fix_catalog.get_fix(draft.fix_id)
        if fix is None:
            return f"fix '{draft.fix_id}' is not in the catalogue"
        if draft.fix_id in case.tried_fix_ids():
            return f"fix '{draft.fix_id}' was already tried in this case"
        if case.category is None or fix["category"] != case.category.value:
            return f"fix '{draft.fix_id}' does not belong to this problem type"
    elif draft.fix_id is not None:
        return "only suggest_fix may carry a fix_id"

    if not draft.message.strip():
        return "the message is empty"
    if len(draft.message) > config.MAX_REPLY_CHARS:
        return f"the message is longer than {config.MAX_REPLY_CHARS} characters"
    return None
