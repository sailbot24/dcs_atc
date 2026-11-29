from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RadioFacts(BaseModel):
    """Structured controller utterance facts — VoiceRenderer turns these into speech."""

    facility: str
    callsign: str
    intent: str = ""
    style: str = "mil_us"  # mil_us | mil_nato | civ
    fallback_text: str = ""
    slots: dict[str, Any] = Field(default_factory=dict)
    must_include: list[str] = Field(default_factory=list)
    allowed_brevity: list[str] = Field(default_factory=list)
    forbidden: list[str] = Field(default_factory=list)
    template_key: str | None = None
