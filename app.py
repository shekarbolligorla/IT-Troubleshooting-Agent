"""Optional Streamlit page for the IT Troubleshooting Dialogue Agent.

It is a second client for the same FastAPI service that the built-in chat
page uses. Start the API first, then this page:

    python run.py serve
    python -m streamlit run app.py

Needs the packages in requirements-streamlit.txt.
"""

import os

import requests
import streamlit as st

API_BASE_URL = os.getenv("TROUBLESHOOTING_API_URL", "http://127.0.0.1:8000").rstrip("/")
# A turn can include one model call (up to 10 seconds) and a tool call (up to 5).
HTTP_TIMEOUT_SECONDS = 20

st.set_page_config(page_title="IT Troubleshooting Dialogue Agent", layout="centered")


def api_request(method, path, **kwargs):
    """Send one HTTP request to the API and show an actionable error if it fails.

    Returns the decoded JSON body, or None when the API could not be reached
    or answered with an error, so the caller can stop drawing data it lacks.
    """
    try:
        response = requests.request(method, f"{API_BASE_URL}{path}", timeout=HTTP_TIMEOUT_SECONDS, **kwargs)
    except requests.RequestException as error:
        st.error(
            f"Cannot reach the troubleshooting API at {API_BASE_URL}. "
            f"Start it in another terminal with 'python run.py serve' and retry. Details: {error}"
        )
        return None

    if not response.ok:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        st.error(f"API returned HTTP {response.status_code}: {detail}")
        return None
    return response.json()


def start_session():
    """Ask the API for a new session and reset this page's copy of the chat.

    Streamlit reruns the script after every interaction, so the session ID and
    the messages shown so far are kept in st.session_state.
    """
    result = api_request("POST", "/sessions")
    if result:
        st.session_state.session_id = result["session_id"]
        st.session_state.mode = result["mode"]
        st.session_state.messages = [{"role": "assistant", "text": result["greeting"], "note": ""}]


def turn_note(result):
    """One small line under a reply: how the message was read and which tools ran."""
    parts = []
    if result.get("rejected"):
        parts.append(f"input rejected: {result['rejected']} (nothing saved)")
    if result.get("extractor"):
        parts.append(f"understood by: {result['extractor']}")
    if result.get("decider"):
        note = f" ({result['decider_note']})" if result.get("decider_note") else ""
        parts.append(f"decided by: {result['decider']}{note}")
    calls = result.get("tool_calls", [])
    shown = set()
    for step in result.get("model_steps", []):
        if step.get("thought"):
            parts.append(f"model thought: {step['thought']}")
        index = step.get("result_index")
        if index is not None and index < len(calls):
            shown.add(index)
            outcome = "ok" if calls[index]["ok"] else f"FAILED {calls[index]['error']}"
            parts.append(f"tool {calls[index]['tool']} -> {outcome}")
        elif step.get("outcome") == "chosen":
            parts.append(f"model chose {step['tool']} {step['args']}")
        else:
            parts.append(f"model call refused: {step.get('tool') or '(no tool call)'} -> {step.get('outcome')}")
    for index, call in enumerate(calls):
        if index not in shown:
            outcome = "ok" if call["ok"] else f"FAILED {call['error']}"
            parts.append(f"tool {call['tool']} -> {outcome}")
    parts.append(f"action: {result['action']}, phase: {result['phase']}")
    return " | ".join(parts)


def show_case_file(case):
    """Draw what the agent remembers about this case. Everything here is read from SQLite."""
    st.write(f"**Phase:** {case['phase']}")
    device = case["device_id"] or "not given yet"
    st.write(f"**Device:** {device}" + (f" ({case['os']})" if case["device_id"] and case["os"] else ""))
    st.write(f"**Problem type:** {case['category'] or 'not identified yet'}")
    st.write("**Symptoms:**")
    st.write("\n".join(f"- {symptom}" for symptom in case["symptoms"]) or "none recorded yet")
    checks = [
        f"- {check['check_type']}: " + (str(check["data"]["status"]).upper() if check["ok"] else check["error"])
        for check in case["checks"]
    ]
    st.write("**System checks:**")
    st.write("\n".join(checks) or "none yet")
    st.write("**Fixes suggested:**")
    st.write("\n".join(f"- {fix['fix_id']}: {fix['status']}" for fix in case["attempted_fixes"]) or "none yet")
    st.write("**Already tried by the user:**")
    st.write("\n".join(f"- {reported['label']}" for reported in case["reported_fixes"]) or "nothing reported")


# Step 1: create an API session the first time this browser opens the page.
if "session_id" not in st.session_state:
    start_session()

st.title("IT Troubleshooting Dialogue Agent")
st.caption("Multi-turn symptom collection, memory of fixes tried, validated mock system checks")
st.info(
    "Describe the problem and give the device ID, for example DEV-1001. The system checks are "
    "synthetic classroom checks; they do not inspect or change your device."
)

# Step 2: session controls and the stored case file.
with st.sidebar:
    st.subheader("Session")
    st.caption(f"API: {API_BASE_URL}")
    st.caption(f"Session ID: {st.session_state.get('session_id', 'not connected')}")
    st.caption(f"Understanding mode: {st.session_state.get('mode', 'unknown')}")
    if st.button("Start a new troubleshooting case"):
        start_session()
        st.rerun()

    st.divider()
    st.subheader("Case file (memory)")
    if st.session_state.get("session_id"):
        current_case = api_request("GET", f"/sessions/{st.session_state.session_id}")
        if current_case:
            show_case_file(current_case)
    st.divider()
    st.warning("Never enter a password, recovery code, or other secret in this chat.")

# Step 3: stop early if no session could be created.
if not st.session_state.get("session_id"):
    st.stop()

# Step 4: redraw the conversation after each Streamlit rerun.
for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.text(message["text"])
        if message.get("note"):
            st.caption(message["note"])

# Step 5: send a new user turn, then rerun so the reply and the case file refresh.
if user_text := st.chat_input("Describe the issue, e.g. 'The wifi keeps dropping on DEV-1001'"):
    result = api_request(
        "POST",
        "/chat",
        json={"session_id": st.session_state.session_id, "message": user_text},
    )
    if result:
        st.session_state.messages.append({"role": "user", "text": user_text, "note": ""})
        st.session_state.messages.append({"role": "assistant", "text": result["reply"], "note": turn_note(result)})
        st.rerun()
