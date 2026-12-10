"""A different device ID given part-way through a case.

One session covers one device, so the first device stays in the case file.
The agent must say so, rather than ignore the user's correction silently.
"""


def test_a_second_device_is_kept_out_and_the_reply_says_so(chat):
    chat("The wifi keeps dropping on DEV-1001")
    before = chat.case().to_dict()

    result = chat("Sorry, wrong one, it is actually DEV-1002")

    assert result.reply.action.value == "ask_question" and result.phase == "verify"
    assert "This case is about DEV-1001" in result.reply.message
    assert "not switched to DEV-1002" in result.reply.message
    assert "start a new session" in result.reply.message
    assert not result.tool_calls  # nothing is run against the other device
    after = chat.case().to_dict()
    assert after["device_id"] == "DEV-1001"
    assert after["attempted_fixes"] == before["attempted_fixes"]  # NET-01 is still waiting for its result


def test_repeating_the_same_device_adds_no_note(chat):
    chat("The wifi keeps dropping on DEV-1001")
    result = chat("Yes it's DEV-1001, and that did not help")
    assert "This case is about" not in result.reply.message
    assert result.reply.action.value == "suggest_fix"


def test_the_note_comes_with_a_suggestion_too(chat):
    chat("The wifi keeps dropping on DEV-1001")
    result = chat("That did not help. Also try DEV-1004")
    assert result.reply.action.value == "suggest_fix"
    assert result.reply.message.startswith("This case is about DEV-1001")
    assert all(call.args.get("device_id") in (None, "DEV-1001") for call in result.tool_calls)


def test_no_contradictory_note_when_the_kept_device_is_then_rejected(chat):
    # DEV-9999 is stored first, before there is a problem to check. When the
    # check later rejects it, the device is forgotten and the agent asks for
    # the ID again; it must not also claim it is keeping DEV-9999.
    chat("DEV-9999")
    result = chat("The printer won't print, it's DEV-1003")
    assert result.tool_calls[0].error == "unknown_device"
    assert "This case is about" not in result.reply.message
    assert "can't find DEV-9999" in result.reply.message
    assert chat.case().device_id is None

    result = chat("DEV-1003")
    assert result.reply.action.value == "suggest_fix" and chat.case().device_id == "DEV-1003"
