"""The facts schema. Rules and the optional model must both produce this shape."""
from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.types import Category, FixOutcome, Intent


class Facts(BaseModel):
    """What one user message tells us. Checked before it can change state."""

    model_config = ConfigDict(extra="ignore")

    device_id: Optional[str] = None
    os: Optional[str] = None
    category: Optional[Category] = None
    symptoms: List[str] = Field(default_factory=list)
    tried_before: List[str] = Field(default_factory=list)  # fixes the user says they already tried themselves
    fix_outcome: Optional[FixOutcome] = None
    intent: Intent = Intent.TROUBLESHOOT

    @field_validator("category", "fix_outcome", mode="before")
    @classmethod
    def _lowercase_enums(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().lower()
            return value or None
        return value

    @field_validator("intent", mode="before")
    @classmethod
    def _clean_intent(cls, value: Any) -> Any:
        # One validator handles null, blank and mixed-case values. (Two
        # separate "before" validators run in reverse order of definition,
        # which let a blank string through as None.)
        if value is None:
            return Intent.TROUBLESHOOT.value
        if isinstance(value, str):
            return value.strip().lower() or Intent.TROUBLESHOOT.value
        return value

    @field_validator("device_id", mode="before")
    @classmethod
    def _clean_device(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip().upper()[:20]
            return value or None
        return value

    @field_validator("os", mode="before")
    @classmethod
    def _clean_os(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = " ".join(value.split())[:40]
            return value or None
        return value

    @field_validator("symptoms", "tried_before", mode="before")
    @classmethod
    def _clean_text_lists(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list):
            cleaned = []
            for item in value:
                if isinstance(item, str):
                    text = " ".join(item.split())[:200]
                    if text:
                        cleaned.append(text)
            return cleaned[:5]
        return value
