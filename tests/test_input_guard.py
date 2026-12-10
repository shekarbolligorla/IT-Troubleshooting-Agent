"""Step 1: input validation."""
import pytest

import config
from core import input_guard


@pytest.mark.parametrize(
    "raw, reason",
    [
        ("", "empty"),
        ("   \n\t ", "empty"),
        ("x" * (config.MAX_INPUT_CHARS + 1), "too_long"),
        ("?!... ###", "unreadable"),
        (12345, "not_text"),
        (None, "not_text"),
        (["wifi is down"], "not_text"),
    ],
)
def test_bad_input_is_rejected_with_a_fixed_reply(raw, reason):
    result = input_guard.check(raw)
    assert not result.ok
    assert result.reason == reason
    assert result.message == input_guard.REJECTIONS[reason]


def test_input_at_the_length_limit_is_accepted():
    result = input_guard.check("x" * config.MAX_INPUT_CHARS)
    assert result.ok


def test_text_is_cleaned_before_use():
    result = input_guard.check("  It’s   slow\n\tnow \x00 ")
    assert result.ok
    assert result.text == "It's slow now"


def test_invisible_characters_are_removed():
    # A byte-order mark reached the agent when input was piped into the terminal chat.
    result = input_guard.check("﻿my laptop​ is slow")
    assert result.ok
    assert result.text == "my laptop is slow"
    assert input_guard.check("﻿​").reason == "empty"
