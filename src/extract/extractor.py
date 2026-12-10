"""Step 3 of a turn: understand the user's message.

The model is tried first when one is configured. Rules are used when no model
is configured, or when the model call fails for any reason. Both paths return
the same checked Facts object, so the rest of the turn does not care which ran.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

import config
from core.types import CaseFile, Intent
from extract import model_client, rules
from extract.schemas import Facts


SHORT_MESSAGE_WORDS = 3


@dataclass
class Extraction:
    facts: Facts
    source: str  # "model" or "rules"
    note: Optional[str] = None  # why the model was not used, when it was configured
    usage: Dict[str, int] = field(default_factory=dict)  # model calls and tokens spent reading the message


def mode_label() -> str:
    """How messages are read and who chooses the troubleshooting steps."""
    settings = config.model_settings()
    if settings is None:
        return "rules only"
    if settings.decides:
        return f"model ({settings.name}) reads messages and chooses tools, rules as fallback"
    return f"model ({settings.name}) reads messages, rules choose tools"


def _verify_model_facts(facts: Facts, text: str, case: CaseFile) -> Facts:
    """Code checks what the model read before it can change state.

    A device ID is only accepted if the same token is literally in the user's
    text, so the model cannot invent one. A fix outcome only makes sense while
    a fix is waiting for its result.

    A message that is declined or only asks for a summary carries no facts,
    exactly as on the rules path, so it can never change or close the case.
    """
    # A message of three words or fewer ("ok thanks") is not a request for
    # something off-topic, whatever the model says, unless it matches one of
    # the explicit off-topic patterns.
    if (
        facts.intent == Intent.OUT_OF_SCOPE
        and len(text.split()) <= SHORT_MESSAGE_WORDS
        and not rules.matches_out_of_scope(text)
    ):
        facts.intent = Intent.TROUBLESHOOT

    if facts.intent != Intent.TROUBLESHOOT:
        return Facts(intent=facts.intent)

    facts.device_id = rules.find_device_id(text)

    # Fixes the user already tried: accepted only if the text really says so,
    # and taken from the rules when the model leaves them out.
    if not rules.has_attempt_cue(text):
        facts.tried_before = []
    elif not facts.tried_before:
        facts.tried_before = rules.tried_statements(text)

    if case.pending_fix is None:
        facts.fix_outcome = None
    elif facts.tried_before and facts.fix_outcome is not None:
        # A verdict in the same message may be about the earlier attempt, not
        # about the pending fix. The rules know how to tell them apart.
        facts.fix_outcome = rules.outcome_for_pending_fix(text, case, rules.tried_statements(text))
    elif facts.symptoms and rules.is_outcome_only(text):
        # "It still drops" reports on the fix. Models tend to hand it back as
        # a symptom as well, which would fill the case file with repeats.
        facts.symptoms = []
    return facts


def extract(text: str, case: CaseFile) -> Extraction:
    settings = config.model_settings()
    note = None
    usage: Dict[str, int] = {}
    if settings is not None:
        try:
            facts = model_client.extract_with_model(text, case, settings, usage)
            return Extraction(_verify_model_facts(facts, text, case), "model", usage=usage)
        except model_client.ModelError as exc:
            note = f"model not used: {exc}"
        except Exception as exc:  # the model is optional: nothing it does may break a turn
            note = f"model not used: unexpected {type(exc).__name__}"
    return Extraction(rules.extract_with_rules(text, case), "rules", note, usage=usage)
