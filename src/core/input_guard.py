"""Step 1 of a turn: check the raw user input before anything else runs."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

import config

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Invisible characters that some terminals and editors add (byte-order mark, zero-width marks).
_INVISIBLE_CHARS = re.compile("[﻿​‌‍⁠]")
# Typographic dashes, as pasted from documents ("DEV–1001"), become a plain hyphen.
_DASHES = re.compile("[‐‑‒–—―−]")

REJECTIONS = {
    "not_text": "I can only read text messages. Please type your message.",
    "empty": "I didn't receive any text. Please describe the problem or answer the last question.",
    "too_long": (
        f"That message is too long for me to process (the limit is {config.MAX_INPUT_CHARS} characters). "
        "Please send a shorter description."
    ),
    "unreadable": "I couldn't find any words in that message. Please describe the problem in a sentence.",
}


@dataclass
class GuardResult:
    ok: bool
    text: str = ""
    reason: Optional[str] = None
    message: Optional[str] = None


def _reject(reason: str) -> GuardResult:
    return GuardResult(ok=False, reason=reason, message=REJECTIONS[reason])


def check(raw: Any) -> GuardResult:
    """Return cleaned text, or a rejection with a fixed reply.

    Cleaning: straighten curly quotes and typographic dashes, drop control
    and invisible characters and collapse runs of whitespace, so later
    pattern matching sees predictable text.
    """
    if not isinstance(raw, str):
        return _reject("not_text")
    text = raw.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = _INVISIBLE_CHARS.sub("", text)
    text = _DASHES.sub("-", text)
    text = _CONTROL_CHARS.sub(" ", text)
    text = " ".join(text.split())
    if not text:
        return _reject("empty")
    if len(text) > config.MAX_INPUT_CHARS:
        return _reject("too_long")
    if not any(ch.isalnum() for ch in text):
        return _reject("unreadable")
    return GuardResult(ok=True, text=text)
