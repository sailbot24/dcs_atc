"""Facility ladder handoffs — spoken next-contact only; never blocks TX."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from radio.contracts import Clearance, RadioMessage
from radio.router import Station

ControlLane = Literal["civil", "tactical"]

# Civil: CLR → GND → TWR → DEP → CENTER → APP → TWR → GND
# Military takeoff branch: TWR → AWACS → (JTAC | RTB→APP/TWR)

# Freq match for "next facility is listening" after Contact/Switch.
_PENDING_FREQ_TOL = 0.025


@dataclass(frozen=True)
class HandoffTarget:
    facility: str
    callsign: str
    frequency_mhz: float
    airport_icao: str | None = None


@dataclass(frozen=True)
class PendingHandoff:
    facility: str
    callsign: str
    frequency_mhz: float
    from_facility: str | None = None
    airport_icao: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> PendingHandoff | None:
        if not raw:
            return None
        try:
            return cls(
                facility=str(raw["facility"]).upper(),
                callsign=str(raw["callsign"]),
                frequency_mhz=float(raw["frequency_mhz"]),
                from_facility=(str(raw["from_facility"]) if raw.get("from_facility") else None),
                airport_icao=(str(raw["airport_icao"]) if raw.get("airport_icao") else None),
            )
        except (KeyError, TypeError, ValueError):
            return None


def find_station(
    stations: list[Station],
    facility: str,
    *,
    airport_icao: str | None = None,
) -> Station | None:
    """Airport-scoped first; theater-wide (no icao) for CENTER/AWACS/JTAC."""
    fac = facility.upper()
    icao = (airport_icao or "").upper() or None
    if icao:
        for s in stations:
            if s.facility.upper() == fac and (s.airport_icao or "").upper() == icao:
                return s
    for s in stations:
        if s.facility.upper() == fac and not s.airport_icao:
            return s
    if not icao:
        for s in stations:
            if s.facility.upper() == fac:
                return s
    return None


def lane_from_airport_kind(kind: str | None) -> ControlLane:
    return "tactical" if (kind or "").lower() == "military" else "civil"


def get_control_lane(world: object | None) -> ControlLane | None:
    if world is None:
        return None
    lane = getattr(world, "control_lane", None)
    if lane in ("civil", "tactical"):
        return lane  # type: ignore[return-value]
    return None


def set_control_lane(world: object | None, lane: ControlLane) -> None:
    if world is None:
        return
    setattr(world, "control_lane", lane)


_CIVIL_PENDING = frozenset({"CLEARANCE", "GROUND", "TOWER", "DEPARTURE", "CENTER", "APPROACH"})
_TACTICAL_PENDING = frozenset({"AWACS", "JTAC", "JTAC_TASKING", "JTAC_TERMINAL"})


def note_facility_contact(world: object | None, facility: str) -> ControlLane | None:
    """Soft lane flip on successful cross-ladder contact; never blocks.

    Crossing ladders drops a stale pending from the *other* lane so strip
    expected_* and skip-the-line gates match who actually owns the leg.
    """
    fac = facility.upper()
    if fac in _TACTICAL_PENDING:
        set_control_lane(world, "tactical")
        pending = get_pending(world)
        if pending and pending.facility.upper() in _CIVIL_PENDING:
            clear_pending(world)
        return "tactical"
    if fac in {"CLEARANCE", "DEPARTURE", "CENTER", "APPROACH"}:
        set_control_lane(world, "civil")
        pending = get_pending(world)
        if pending and pending.facility.upper() in _TACTICAL_PENDING:
            clear_pending(world)
        return "civil"
    return get_control_lane(world)


def entry_phase(facility: str) -> str | None:
    """Adopted phase when joining mid-flow / air start on a facility."""
    return {
        "CLEARANCE": "cleared",
        "GROUND": "taxi",
        "TOWER": "holding",
        "DEPARTURE": "departed",
        "CENTER": "center",
        "APPROACH": "approach",
        "AWACS": "airborne",
        "JTAC": "checked_in",
        "JTAC_TASKING": "checked_in",
        "JTAC_TERMINAL": "at_terminal",
    }.get(facility.upper())


def _target_from_station(s: Station) -> HandoffTarget:
    return HandoffTarget(
        facility=s.facility.upper(),
        callsign=s.callsign,
        frequency_mhz=float(s.frequency_mhz),
        airport_icao=s.airport_icao,
    )


def resolve(
    stations: list[Station],
    facility: str,
    *,
    airport_icao: str | None = None,
) -> HandoffTarget | None:
    s = find_station(stations, facility, airport_icao=airport_icao)
    return _target_from_station(s) if s else None


def next_after(
    current: str,
    stations: list[Station],
    *,
    airport_kind: str | None = None,
    origin_icao: str | None = None,
    dest_icao: str | None = None,
    context: str | None = None,
    lane: ControlLane | None = None,
) -> HandoffTarget | None:
    """
    Suggested next facility for spoken handoff.

    context: takeoff | landing | vacated | cas | rtb | None
    """
    cur = current.upper()
    kind = (airport_kind or "").lower()
    effective_lane = lane or lane_from_airport_kind(kind)
    origin = (origin_icao or "").upper() or None
    dest = (dest_icao or "").upper() or origin
    ctx = (context or "").lower()

    if cur == "CLEARANCE":
        return resolve(stations, "GROUND", airport_icao=origin)

    if cur == "GROUND":
        return resolve(stations, "TOWER", airport_icao=origin or dest)

    if cur == "TOWER":
        if ctx in {"landing", "vacated", "inbound"}:
            return resolve(stations, "GROUND", airport_icao=dest or origin)
        # Takeoff / outbound
        if effective_lane == "tactical" or kind == "military":
            return resolve(stations, "AWACS") or resolve(
                stations, "DEPARTURE", airport_icao=origin
            )
        # Civil: Departure preferred; Approach is the outbound substitute when
        # theater has no DEP (Slice I deferred phraseology — keep ladder honest).
        return (
            resolve(stations, "DEPARTURE", airport_icao=origin)
            or resolve(stations, "APPROACH", airport_icao=origin)
            or resolve(stations, "AWACS")
        )

    if cur == "DEPARTURE":
        return resolve(stations, "CENTER") or resolve(stations, "APPROACH", airport_icao=dest)

    if cur == "CENTER":
        return resolve(stations, "APPROACH", airport_icao=dest) or resolve(
            stations, "TOWER", airport_icao=dest
        )

    if cur == "APPROACH":
        return resolve(stations, "TOWER", airport_icao=dest)

    if cur == "AWACS":
        if ctx == "cas":
            return resolve(stations, "JTAC_TERMINAL") or resolve(stations, "JTAC_TASKING")
        if ctx == "rtb":
            return resolve(stations, "APPROACH", airport_icao=dest) or resolve(
                stations, "TOWER", airport_icao=dest
            )
        return None

    if cur in {"JTAC", "JTAC_TASKING", "JTAC_TERMINAL"}:
        if ctx == "rtb":
            return resolve(stations, "APPROACH", airport_icao=dest) or resolve(
                stations, "TOWER", airport_icao=dest
            )
        return None

    return None


def _mil_style(style: str | None) -> bool:
    return (style or "civilian").lower() in {"military", "mil", "nato", "mil_nato", "mil_us"}


def contact_suffix(
    target: HandoffTarget | None,
    *,
    when_ready: bool = False,
    style: str | None = None,
) -> str:
    """Controller handoff lingo: civil Contact / military Switch."""
    if target is None:
        return ""
    ready = " when ready" if when_ready else ""
    verb = "Switch" if _mil_style(style) else "Contact"
    return f" {verb} {target.callsign} {target.frequency_mhz:.3f}{ready}."


def expect_suffix(target: HandoffTarget | None) -> str:
    if target is None:
        return ""
    return f" Expect {target.callsign} {target.frequency_mhz:.3f}."


def arm_pending(
    world: object | None,
    target: HandoffTarget | None,
    *,
    from_facility: str | None = None,
) -> None:
    """Arm next facility as listening for the pilot's check-in / radar contact."""
    if world is None or target is None:
        return
    pending = PendingHandoff(
        facility=target.facility.upper(),
        callsign=target.callsign,
        frequency_mhz=float(target.frequency_mhz),
        from_facility=from_facility,
        airport_icao=target.airport_icao,
    )
    setattr(world, "pending_handoff", pending.as_dict())
    # Keep flight strip expected_* in sync when present.
    try:
        from radio import strip as flight_strip

        flight_strip.sync_expected_from_pending(world)
    except Exception:
        pass


def clear_pending(world: object | None) -> None:
    if world is None:
        return
    setattr(world, "pending_handoff", None)
    try:
        from radio import strip as flight_strip

        flight_strip.sync_expected_from_pending(world)
    except Exception:
        pass


def get_pending(world: object | None) -> PendingHandoff | None:
    if world is None:
        return None
    return PendingHandoff.from_dict(getattr(world, "pending_handoff", None))


def is_listening(world: object | None, station: Station | None, *, freq_mhz: float | None = None) -> bool:
    """True when pending handoff matches this station (next system is listening)."""
    pending = get_pending(world)
    if pending is None or station is None:
        return False
    if pending.facility.upper() == station.facility.upper():
        if abs(pending.frequency_mhz - float(station.frequency_mhz)) <= _PENDING_FREQ_TOL:
            return True
    if freq_mhz is not None and abs(pending.frequency_mhz - float(freq_mhz)) <= _PENDING_FREQ_TOL:
        return True
    # Callsign match (e.g. "Overlord" vs facility AWACS)
    if pending.callsign.lower() == (station.callsign or "").lower():
        return True
    return False


def mark_arrived(world: object | None, station: Station | None) -> bool:
    """Clear pending when pilot TX reaches the armed next facility."""
    if not is_listening(world, station):
        return False
    clear_pending(world)
    note_facility_contact(world, station.facility if station else "")
    return True


def accept_ack_text(cs: str, station_callsign: str, world: object | None = None) -> str:
    """Short ack when pilot says switching / contacting on the current frequency."""
    pending = get_pending(world)
    if pending:
        return f"{cs}, {station_callsign}, roger, contact {pending.callsign}."
    return f"{cs}, {station_callsign}, roger."


def append_contact(
    msg: RadioMessage,
    target: HandoffTarget | None,
    *,
    when_ready: bool = False,
    style: str | None = None,
    world: object | None = None,
    from_facility: str | None = None,
) -> RadioMessage:
    suffix = contact_suffix(target, when_ready=when_ready, style=style)
    if suffix:
        msg.text = (msg.text or "").rstrip()
        if not msg.text.endswith("."):
            msg.text += "."
        msg.text += suffix
    if world is not None and target is not None:
        arm_pending(world, target, from_facility=from_facility)
    return msg


def handoff_clearance(
    *,
    facility: str,
    callsign: str,
    target: HandoffTarget,
) -> Clearance:
    return Clearance(
        kind="handoff",
        facility=facility,
        callsign=callsign,
        frequency_mhz=target.frequency_mhz,
        text_items={"next": target.callsign},
    )
