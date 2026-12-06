"""Rule-based issue classification, fact extraction, and response helpers."""

import json
import re
from pathlib import Path
from typing import Dict, List, Optional


ISSUE_MAPPING_PATH = Path(__file__).resolve().parents[1] / "data" / "issue_mapping.json"
with ISSUE_MAPPING_PATH.open(encoding="utf-8") as mapping_file:
    ISSUE_MAPPING = json.load(mapping_file)

# Keep these lookup tables in one source so the UI/API and response logic agree.
APPROVED_REMEDIATIONS: Dict[str, str] = ISSUE_MAPPING["approved_remediations"]
SERVICE_ACTIONS: Dict[str, str] = ISSUE_MAPPING["service_actions"]


def normalize_text(text: str) -> str:
    """Normalize common typographic apostrophes before applying text rules."""
    punctuation = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
    return text.translate(punctuation).lower()


def new_state(session_id: str) -> Dict[str, object]:
    """Build the complete initial memory object for a dialogue.

    Every key is initialized here before the state is saved. The same shape is
    reused on later turns so conversation code can safely update the lists and
    status without adding missing-field checks throughout the application.
    """
    return {
        "session_id": session_id,
        "turn_count": 0,
        "service": "unknown",
        "device": None,
        "symptoms": [],
        "attempted_fixes": [],
        "messages": [],
        "diagnostic_results": [],
        "status": "collecting",
    }


def add_unique(items: List[str], value: str) -> None:
    """Trim a fact and append it only once, preserving its original order."""
    normalized = value.strip()
    if normalized and normalized not in items:
        items.append(normalized)


def classify_service(text: str) -> str:
    """Return the first issue category whose JSON keywords match the text.

    The order of the service entries in ``issue_mapping.json`` defines
    precedence when a sentence happens to contain keywords from multiple
    categories. Unmatched text stays ``unknown`` rather than being guessed.
    """
    lowered = normalize_text(text)
    for service_rule in ISSUE_MAPPING["services"]:
        if any(keyword in lowered for keyword in service_rule["keywords"]):
            return service_rule["name"]
    return "unknown"


def extract_facts(text: str, state: Dict[str, object]) -> None:
    """Extract configured symptoms, a likely device, and recognized prior fixes.

    Step 1 updates the service if this turn contains a recognized category.
    Step 2 captures a likely device phrase while excluding service names.
    Step 3 applies category-specific facts and the ordered JSON symptom rules.
    Step 4 matches known attempted-fix patterns and de-duplicates the result.
    All extraction is deterministic; text that does not match a rule is not
    added to memory as a guessed fact.
    """
    lowered = normalize_text(text)
    service = classify_service(lowered)
    if service != "unknown":
        state["service"] = service

    device_match = re.search(
        r"\b(?:on|from|using)\s+(my\s+)?([a-z][a-z0-9 -]{2,25}?)(?:\b|[,.])",
        lowered,
    )
    if device_match:
        candidate = device_match.group(2).strip()
        if candidate not in ("wifi", "internet", "router", "vpn", "printer"):
            state["device"] = candidate

    symptoms = state["symptoms"]
    if state["service"] == "slow":
        if "slow" in lowered or "sluggish" in lowered:
            add_unique(symptoms, "Slow computer performance")
        if any(word in lowered for word in ("disk", "storage", "space")):
            add_unique(symptoms, "Possible low disk space")
    elif state["service"] == "login" and any(
        phrase in lowered for phrase in ("cannot", "can't", "unable", "failed", "failure")
    ):
        add_unique(symptoms, "Unable to log in")

    for symptom_rule in ISSUE_MAPPING["symptoms"]:
        if (
            symptom_rule["phrase"] in lowered
            and symptom_rule.get("service", state["service"]) == state["service"]
        ):
            add_unique(symptoms, symptom_rule["label"])

    attempted_fixes = state["attempted_fixes"]
    if re.search(
        r"\b(tried|attempted|already|restarted|ran|updated|reinstalled|reconnected|reset)\b",
        lowered,
    ):
        fix_rules = (
            (r"(restarted|restart).{0,20}(router|route|modem)", "Restarted router/modem"),
            (r"(restarted|restart).{0,20}(wifi|wi-fi|adapter)", "Restarted Wi-Fi adapter"),
            (r"ran.{0,20}dns", "Ran DNS repair"),
            (r"(updated|update).{0,20}(driver)", "Updated driver"),
            (r"(reinstalled|reinstall).{0,20}(printer)", "Reinstalled printer"),
            (r"(reconnected|reconnect).{0,20}(vpn)", "Reconnected VPN"),
            (r"(reset|restarted|restart).{0,20}(password|account)", "Attempted account/password reset"),
        )
        for pattern, label in fix_rules:
            if re.search(pattern, lowered):
                add_unique(attempted_fixes, label)


def approved_action_for_service(service: str) -> Optional[str]:
    """Look up the safe catalog action ID for a service, if one is configured."""
    return SERVICE_ACTIONS.get(service)
