"""Streamlit chat interface for the FastAPI P7 troubleshooting service.

Start FastAPI first, then run:
    python -m streamlit run streamlit_app.py
"""

import os

import requests
import streamlit as st


API_BASE_URL = os.getenv("TROUBLESHOOTING_API_URL", "http://127.0.0.1:8017").rstrip("/")
HTTP_TIMEOUT_SECONDS = 3
ACTION_BY_SERVICE = {
    "wifi": "wifi-restart-adapter",
    "printer": "printer-clear-queue",
    "slow": "disk-cleanup-review",
    "application": "application-restart-review",
    "login": "official-password-reset",
    "vpn": "vpn-reconnect",
    "dns": "dns-flush-cache",
}

st.set_page_config(
    page_title="IT Troubleshooting Agent | P7",
    layout="centered",
)


def api_request(method, path, **kwargs):
    """Make an API request and surface transport/HTTP errors in the UI."""
    try:
        response = requests.request(
            method,
            f"{API_BASE_URL}{path}",
            timeout=HTTP_TIMEOUT_SECONDS,
            **kwargs,
        )
    except requests.RequestException as error:
        st.error(
            f"Cannot reach the troubleshooting API at {API_BASE_URL}. "
            "Start FastAPI in another terminal and retry. "
            f"Details: {error}"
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
    """Create a fresh API session and initialize the Streamlit session key."""
    result = api_request("POST", "/sessions")
    if result:
        st.session_state.session_id = result["session_id"]


if "session_id" not in st.session_state:
    start_session()

st.title("IT Troubleshooting Dialogue Agent")
st.caption("P07 · Multi-turn symptom collection · Validated mock diagnostics · SQLite memory")
st.info(
    "Describe the affected service and symptoms. The diagnostics are synthetic "
    "classroom checks; they do not inspect or change your device."
)

with st.sidebar:
    st.subheader("Session")
    st.caption(f"API: {API_BASE_URL}")
    st.caption(f"Session ID: {st.session_state.get('session_id', 'not connected')}")
    if st.button("Start a new troubleshooting case", use_container_width=True):
        start_session()
        st.rerun()

    st.divider()
    st.subheader("Approved next step")
    st.warning("Never enter a password, recovery code, or other secret in this chat.")
    approved = st.checkbox("I approve logging the suggested action")
    current_state = None
    if st.session_state.get("session_id"):
        current_state = api_request(
            "GET",
            f"/sessions/{st.session_state.session_id}",
        )
    current_service = current_state.get("service") if current_state else None
    action_id = ACTION_BY_SERVICE.get(current_service)
    if action_id:
        st.caption(f"Candidate action: `{action_id}`")
        if st.button(
            "Log approved action",
            disabled=not approved,
            use_container_width=True,
        ):
            result = api_request(
                "POST",
                f"/sessions/{st.session_state.session_id}/remediations",
                json={"action_id": action_id, "approved": True},
            )
            if result:
                st.success(
                    f"{result['status']}; executed={result['executed']}. "
                    "No device changes were made."
                )
    else:
        st.caption("A supported issue category is needed before a step is suggested.")

if not st.session_state.get("session_id"):
    st.stop()

state = api_request("GET", f"/sessions/{st.session_state.session_id}")
if state is None:
    st.stop()

for message in state.get("messages", []):
    with st.chat_message(message["role"]):
        st.write(message["text"])

if user_text := st.chat_input(
    "Describe the issue, e.g. 'My laptop is very slow' or 'Printer is not printing'"
):
    result = api_request(
        "POST",
        f"/sessions/{st.session_state.session_id}/messages",
        json={"text": user_text},
    )
    if result:
        st.rerun()
