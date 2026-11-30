from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class IntentName(str, Enum):
    REQUEST_STARTUP = "RequestStartup"
    REQUEST_PUSHBACK = "RequestPushback"
    REQUEST_TAXI = "RequestTaxi"
    REQUEST_TAXI_PARKING = "RequestTaxiParking"
    READY = "Ready"
    LINE_UP = "LineUp"
    REQUEST_TAKEOFF = "RequestTakeoff"
    REQUEST_LANDING = "RequestLanding"
    REQUEST_CROSS = "RequestCross"
    RUNWAY_VACATED = "RunwayVacated"
    READBACK = "Readback"
    ACCEPT_HANDOFF = "AcceptHandoff"
    REQUEST_IFR_CLEARANCE = "RequestIFRClearance"
    RADAR_CONTACT = "RadarContact"
    FIELD_IN_SIGHT = "FieldInSight"
    PICTURE = "Picture"
    BOGEY_DOPE = "BogeyDope"
    CHECK_IN = "CheckIn"
    CHECK_IN_CAS = "CheckInCAS"
    REQUEST_NINE_LINE = "RequestNineLine"
    UNABLE = "Unable"
    SAY_AGAIN = "SayAgain"
    UNKNOWN = "Unknown"


class Intent(BaseModel):
    name: IntentName = IntentName.UNKNOWN
    callsign: str | None = None
    slots: dict[str, Any] = Field(default_factory=dict)
    transcript: str = ""
    confidence: float = 0.0


class Clearance(BaseModel):
    kind: str
    facility: str
    callsign: str
    runway: str | None = None
    route: list[str] = Field(default_factory=list)
    altitude_ft: int | None = None
    squawk: str | None = None
    hold_short: bool = False
    frequency_mhz: float | None = None
    text_items: dict[str, Any] = Field(default_factory=dict)

    def critical_items(self) -> list[str]:
        items: list[str] = []
        if self.runway:
            items.append(self.runway.lower().replace(" ", ""))
        if self.squawk:
            items.append(self.squawk)
        if self.altitude_ft:
            items.append(str(self.altitude_ft))
        for r in self.route:
            items.append(r.lower())
        return items


class Tasking(BaseModel):
    kind: str
    agency: str
    callsign: str
    target_id: str | None = None
    ip_name: str | None = None
    nine_line: dict[str, Any] = Field(default_factory=dict)
    text_items: dict[str, Any] = Field(default_factory=dict)


class RadioMessage(BaseModel):
    facility: str
    callsign: str
    text: str
    clearance: Clearance | None = None
    tasking: Tasking | None = None
    expect_readback: bool = False
    priority: int = 0
    facts: dict[str, Any] | None = None  # RadioFacts.model_dump() when present