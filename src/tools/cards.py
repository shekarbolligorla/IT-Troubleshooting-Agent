"""Tool cards: the contract a model reads for each tool (Session 4).

A tool is a function the application chooses to expose, plus a contract: a
name, a description that says when to use it, and an input schema. The model
only ever sees the card, never the code.

The schemas are built from the same Pydantic models the gateway uses to check
the arguments, so the contract the model reads and the check the app runs
cannot drift apart. They are reduced to the plain JSON Schema keywords that
OpenAI-compatible providers (Gemini, Groq, Ollama) all accept; the gateway
still enforces everything that is dropped, such as the device ID's pattern.
"""
from __future__ import annotations

from typing import Any, Dict, List, Type

from pydantic import BaseModel, ConfigDict, Field

from tools.gateway import GetCandidateFixesArgs, RunSystemCheckArgs


class SuggestFixArgs(BaseModel):
    """suggest_fix is not run by the gateway: it ends the model's turn and the app checks it."""

    model_config = ConfigDict(extra="forbid")

    fix_id: str = Field(
        pattern=r"^[A-Z]+-\d{2}$",
        description="A fix_id from the latest get_candidate_fixes result, for example NET-02.",
    )


DESCRIPTIONS: Dict[str, str] = {
    "run_system_check": (
        "Run a mock diagnostic check on the user's device and return its readings. Pick the check that "
        "fits the symptoms best. Each check needs to run only once per device."
    ),
    "get_candidate_fixes": (
        "List the catalogue fixes for the problem type that have not been tried in this case, ranked using "
        "the check results: fixes linked to a failed check come first."
    ),
    "suggest_fix": (
        "Suggest one fix to the user. This ends your turn. Call it only after get_candidate_fixes, with a "
        "fix_id from its result."
    ),
}

ARG_MODELS: Dict[str, Type[BaseModel]] = {
    "run_system_check": RunSystemCheckArgs,
    "get_candidate_fixes": GetCandidateFixesArgs,
    "suggest_fix": SuggestFixArgs,
}

_PORTABLE_KEYWORDS = ("type", "description", "enum", "properties", "required", "items")

# Every card also asks for a reason. It is the model's visible reasoning for the
# call (the "Thought" in a ReAct trace). The app records it and removes it before
# the gateway checks the real arguments, so it can never change what a tool does.
REASON = "reason"
REASON_SCHEMA = {"type": "string", "description": "One short sentence: why this call is the right next step."}


def _resolve(node: Any, defs: Dict[str, Any]) -> Any:
    """Replace each $ref with the definition it points to."""
    if isinstance(node, list):
        return [_resolve(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    node = dict(node)
    if "allOf" in node and len(node["allOf"]) == 1:  # Pydantic may wrap a $ref this way to add a description
        node = {**node.pop("allOf")[0], **node}
    if "$ref" in node:
        node = {**defs[node.pop("$ref").split("/")[-1]], **node}
    return {key: _resolve(value, defs) for key, value in node.items()}


def _portable(node: Any) -> Any:
    """Keep only the JSON Schema keywords every provider accepts."""
    if isinstance(node, list):
        return [_portable(item) for item in node]
    if not isinstance(node, dict):
        return node
    kept: Dict[str, Any] = {}
    for key, value in node.items():
        if key == "properties":
            kept[key] = {name: _portable(schema) for name, schema in value.items()}
        elif key in _PORTABLE_KEYWORDS:
            kept[key] = _portable(value)
    return kept


def card(name: str) -> Dict[str, Any]:
    """Build the provider-ready function card for one named tool."""
    schema = ARG_MODELS[name].model_json_schema()
    parameters = _portable(_resolve(schema, schema.get("$defs", {})))
    parameters["properties"][REASON] = dict(REASON_SCHEMA)
    parameters["required"] = list(parameters.get("required", [])) + [REASON]
    return {"type": "function", "function": {"name": name, "description": DESCRIPTIONS[name], "parameters": parameters}}


def all_cards() -> List[Dict[str, Any]]:
    """Build function cards for every tool in the declared argument-model order."""
    return [card(name) for name in ARG_MODELS]
