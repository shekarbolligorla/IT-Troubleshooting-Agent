"""Mock system check (L4 tool). Reads synthetic readings from data/devices.json.

No real device is contacted. The same input always returns the same reading,
so transcripts and tests are repeatable.
"""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Dict

import config


class ToolError(Exception):
    """A tool failed in an expected way. `code` is shown to the orchestrator."""

    def __init__(self, code: str, detail: str):
        """Store the structured error code and explanatory detail."""
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@lru_cache(maxsize=1)
def _devices() -> Dict[str, Any]:
    """Load synthetic device readings once and omit metadata entries."""
    data = json.loads((config.DATA_DIR / "devices.json").read_text(encoding="utf-8"))
    return {key: value for key, value in data.items() if not key.startswith("_")}


def known_device_ids() -> list:
    """Return the sorted IDs for devices available to the mock checker."""
    return sorted(_devices())


def run_system_check(device_id: str, check_type: str) -> Dict[str, Any]:
    """Return a synthetic check reading or raise a structured tool error."""
    device = _devices().get(device_id)
    if device is None:
        raise ToolError("unknown_device", f"{device_id} is not in the asset list")
    if device.get("offline"):
        # Stands in for a device that never answers. The gateway also enforces
        # a real timeout on every tool call.
        raise ToolError("check_unavailable", f"{device_id} did not respond to the {check_type} check")
    reading = device["checks"][check_type]
    return {"device_id": device_id, "os": device["os"], "check": check_type, **reading}
