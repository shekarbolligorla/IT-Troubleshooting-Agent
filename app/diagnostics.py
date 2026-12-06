"""Validated, deterministic diagnostic functions for safe classroom demos."""

from typing import Dict, List


ALLOWED_SERVICES = {"wifi", "printer", "slow", "application", "login", "vpn", "dns", "unknown"}


def validate_diagnostic_input(
    service: str,
    symptoms: List[str],
    attempted_fixes: List[str],
) -> Dict[str, object]:
    """Validate the tool arguments before running an allowlisted mock check."""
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
    """Return a synthetic Wi-Fi diagnostic result; no adapter is inspected."""
    return {"status": "working", "signal_strength": "80%"}


def check_printer() -> Dict[str, str]:
    """Return a synthetic printer diagnostic result."""
    return {"status": "offline", "paper": "available"}


def check_disk() -> Dict[str, str]:
    """Return synthetic disk capacity; no filesystem is inspected."""
    return {"free_space": "3GB"}


def check_application() -> Dict[str, str]:
    """Return synthetic application-health result; no process is inspected."""
    return {"status": "high_memory_usage"}


def check_login() -> Dict[str, str]:
    """Return a synthetic login diagnostic without requesting credentials."""
    return {
        "status": "authentication_failed",
        "next_step": "Use the official password-reset process; never share a password here.",
    }


def check_vpn() -> Dict[str, str]:
    """Return synthetic VPN gateway status."""
    return {"status": "gateway_unreachable"}


def check_dns() -> Dict[str, str]:
    """Return synthetic DNS status."""
    return {"status": "resolution_delayed"}


def mock_system_check(
    session_id: str,
    service: str,
    symptoms: List[str],
    attempted_fixes: List[str],
) -> Dict[str, object]:
    """Dispatch to one validated mock diagnostic and include retained context."""
    arguments = validate_diagnostic_input(service, symptoms, attempted_fixes)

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
