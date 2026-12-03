from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Any


class DisciplineMode(str, Enum):
    LENIENT = "lenient"
    STANDARD = "standard"
    STRICT = "strict"


@dataclass
class RadioDiscipline:
    """
    Tunable radio forgiveness. Engines consult this instead of hardcoding soft/hard gates.
    Default is lenient for UX; standard/strict lock the API for future tightening.
    """

    mode: DisciplineMode = DisciplineMode.LENIENT

    @classmethod
    def from_env(cls, default: str | None = None) -> RadioDiscipline:
        raw = (os.environ.get("DCS_ATC_RADIO_DISCIPLINE") or default or "lenient").strip().lower()
        try:
            mode = DisciplineMode(raw)
        except ValueError:
            mode = DisciplineMode.LENIENT
        return cls(mode=mode)

    @classmethod
    def from_value(cls, value: str | DisciplineMode | RadioDiscipline | None) -> RadioDiscipline:
        if isinstance(value, RadioDiscipline):
            return cls(mode=value.mode)
        if isinstance(value, DisciplineMode):
            return cls(mode=value)
        if value is None:
            return cls.from_env()
        try:
            return cls(mode=DisciplineMode(str(value).strip().lower()))
        except ValueError:
            return cls(mode=DisciplineMode.LENIENT)

    @property
    def name(self) -> str:
        return self.mode.value

    def infer_callsign_ok(self) -> bool:
        return self.mode == DisciplineMode.LENIENT

    def require_spoken_callsign(self) -> bool:
        return self.mode == DisciplineMode.STRICT

    def prefer_spoken_callsign(self) -> bool:
        return self.mode in {DisciplineMode.STANDARD, DisciplineMode.STRICT}

    def require_readback(self) -> bool:
        return self.mode in {DisciplineMode.STANDARD, DisciplineMode.STRICT}

    def require_readback_tokens(self) -> bool:
        return self.mode == DisciplineMode.STRICT

    def allow_phase_jump(self) -> bool:
        return self.mode == DisciplineMode.LENIENT

    def warn_on_phase_jump(self) -> bool:
        return self.mode == DisciplineMode.STANDARD

    def enforce_phase(self) -> bool:
        return self.mode == DisciplineMode.STRICT

    def checkin_slots_optional(self) -> bool:
        return self.mode == DisciplineMode.LENIENT

    def require_checkin_slots(self) -> bool:
        return self.mode == DisciplineMode.STRICT

    def prefer_checkin_slots(self) -> bool:
        return self.mode in {DisciplineMode.STANDARD, DisciplineMode.STRICT}

    def helpful_freq_redirect(self) -> bool:
        return self.mode in {DisciplineMode.LENIENT, DisciplineMode.STANDARD}

    def best_effort_ambiguous(self) -> bool:
        return self.mode == DisciplineMode.LENIENT

    def require_hold_short_position(self) -> bool:
        """Standard/strict: Ground→Tower only when jet is near hold-short (words alone insufficient)."""
        return self.mode in {DisciplineMode.STANDARD, DisciplineMode.STRICT}

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "infer_callsign": self.infer_callsign_ok(),
            "require_readback": self.require_readback(),
            "allow_phase_jump": self.allow_phase_jump(),
            "checkin_slots_optional": self.checkin_slots_optional(),
            "require_hold_short_position": self.require_hold_short_position(),
        }
