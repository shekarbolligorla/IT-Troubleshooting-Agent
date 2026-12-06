"""Validated, deterministic diagnostic functions for safe classroom demos."""

from typing import Dict, List


ALLOWED_SERVICES = {"wifi", "printer", "slow", "application", "login", "vpn", "dns", "unknown"}


def validate_diagnostic_input(
    service: str,
    symptoms: List[str],
    attempted_fixes: List[str],
) -> Dict[str, object]:
    """Reject unsafe or malformed diagnostic arguments before dispatch.

    Validation is performed in this order:
    1. Confirm the service is one of the categories the dispatcher supports.
    2. Bound the number of symptoms and previously attempted fixes.
    3. Reject blank or non-string list items.
    4. Return a structured copy of the arguments for the tool result/audit log.

    The checks prevent arbitrary service names and unbounded context from
    reaching the mock functions.
    """
    if service not in ALLOWED_SERVICES:
        raise ValueError("Unsupported diagnostic service")
    if not 1 <= len(symptoms) <= 10:
        raise ValueError("Symptoms must contain between 1 and 10 entries")
    if len(attempted_fixes) > 20:
        raise ValueError("Too many attempted fixes")
    if any(not isinstance(item, str) or not item.strip() for item in symptoms):
        raise ValueError("Each symptom must be a non-empty string")
    if any(not isinstance(item, str) or not item.strip() for item in attempted_fixes):
        raise ValueError("Each attempted fix must be a non-empty string")
    return {
        "service": service,
        "symptoms": symptoms,
        "attempted_fixes": attempted_fixes,
    }


def check_wifi() -> Dict[str, str]:
    """Return fixed classroom Wi-Fi values without inspecting an adapter.

    ``status`` and ``signal_strength`` are illustrative, not measurements
    from the machine running this app.
    """
    return {"status": "working", "signal_strength": "80%"}


def check_printer() -> Dict[str, str]:
    """Return an illustrative offline/paper-available printer result.

    No printer queue, driver, or physical printer is contacted.
    """
    return {"status": "offline", "paper": "available"}


def check_disk() -> Dict[str, str]:
    """Return a fixed example free-space value without reading any disk."""
    return {"free_space": "3GB"}


def check_application() -> Dict[str, str]:
    """Return an example application-health status without inspecting processes."""
    return {"status": "high_memory_usage"}


def check_login() -> Dict[str, str]:
    """Return a safe example login failure and official reset guidance.

    The function accepts no username, password, or recovery code.
    """
    return {
        "status": "authentication_failed",
        "next_step": "Use the official password-reset process; never share a password here.",
    }


def check_vpn() -> Dict[str, str]:
    """Return a fixed example VPN status without contacting a gateway."""
    return {"status": "gateway_unreachable"}


def check_dns() -> Dict[str, str]:
    """Return a fixed example DNS status without making a DNS query."""
    return {"status": "resolution_delayed"}


def mock_system_check(
    session_id: str,
    service: str,
    symptoms: List[str],
    attempted_fixes: List[str],
) -> Dict[str, object]:
    """Validate, dispatch, and package one synthetic diagnostic result.

    The dispatcher first validates all context, then selects the function
    associated with the issue category. It includes the original arguments
    for transparency and marks ``side_effects`` false in every result. For
    Wi-Fi, a remembered router restart changes the status so the agent does
    not recommend repeating the same attempted fix.
    """
    arguments = validate_diagnostic_input(service, symptoms, attempted_fixes)

    # Keep dispatch explicit: only entries in this map can reach a mock check.
    check_functions = {
        "wifi": check_wifi,
        "printer": check_printer,
        "slow": check_disk,
        "application": check_application,
        "login": check_login,
        "vpn": check_vpn,
        "dns": check_dns,
    }

    if service == "unknown":
        status = "insufficient_diagnostic_data"
        evidence = {"detail": "Select Wi-Fi, printer, slow computer, application crash, login, VPN, or DNS."}
    else:
        evidence = check_functions[service]()
        status = str(evidence.get("status", "check_complete"))

    # Use retained memory to avoid suggesting a router restart a second time.
    if service == "wifi" and any(
        "restarted router" in item.lower() for item in attempted_fixes
    ):
        status = "router_restart_already_attempted"
        evidence = {
            "detail": (
                "The router restart is already in the session history; do not repeat it. "
                "The mock adapter reading is available as supporting synthetic evidence."
            ),
            "mock_reading": check_wifi(),
        }

    return {
        "session_id": session_id,
        "status": status,
        "evidence": evidence,
        "arguments": arguments,
        "source": "mock_system_check",
        "side_effects": False,
    }
