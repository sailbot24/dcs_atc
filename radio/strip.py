"""Flight strip — sortie ownership (who may continue talking to whom)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Literal

from radio.contracts import RadioMessage
from radio.discipline import RadioDiscipline
from radio import handoff as handoff_seq
from radio.router import Station

Leg = Literal["outbound", "enroute", "inbound", "tactical"]

AIRPORT_SCOPED = frozenset({"ATIS", "CLEARANCE", "GROUND", "TOWER", "DEPARTURE", "APPROACH"})
THEATER_WIDE = frozenset({"CENTER", "AWACS", "JTAC", "JTAC_TASKING", "JTAC_TERMINAL"})


class StripDecision(str, Enum):
    ALLOW = "allow"
    BLOCK_WRONG_AIRPORT = "block_wrong_airport"
    BLOCK_SKIP = "block_skip"


@dataclass
class FlightStrip:
    origin_icao: str | None = None
    dest_icao: str | None = None
    leg: Leg = "outbound"
    expected_facility: str | None = None
    expected_callsign: str | None = None
    expected_freq_mhz: float | None = None
    last_facility: str | None = None
    last_icao: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> FlightStrip | None:
        if not raw:
            return None
        try:
            leg = str(raw.get("leg") or "outbound")
            if leg not in {"outbound", "enroute", "inbound", "tactical"}:
                leg = "outbound"
            return cls(
                origin_icao=_icao(raw.get("origin_icao")),
                dest_icao=_icao(raw.get("dest_icao")),
                leg=leg,  # type: ignore[arg-type]
                expected_facility=(str(raw["expected_facility"]).upper() if raw.get("expected_facility") else None),
                expected_callsign=(str(raw["expected_callsign"]) if raw.get("expected_callsign") else None),
                expected_freq_mhz=(float(raw["expected_freq_mhz"]) if raw.get("expected_freq_mhz") is not None else None),
                last_facility=(str(raw["last_facility"]).upper() if raw.get("last_facility") else None),
                last_icao=_icao(raw.get("last_icao")),
            )
        except (TypeError, ValueError):
            return None


def _icao(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value).upper()


def get_strip(world: object | None) -> FlightStrip | None:
    if world is None:
        return None
    return FlightStrip.from_dict(getattr(world, "flight_strip", None))


def set_strip(world: object | None, strip: FlightStrip | None) -> None:
    if world is None:
        return
    setattr(world, "flight_strip", strip.as_dict() if strip else None)


def clear_strip(world: object | None) -> None:
    set_strip(world, None)


def release_sortie(world: object | None) -> None:
    """Clear strip + pending handoff + lane so the instance can serve the next flight."""
    if world is None:
        return
    # clear_pending may recreate an empty strip via sync — wipe strip after.
    handoff_seq.clear_pending(world)
    clear_strip(world)
    if hasattr(world, "control_lane"):
        setattr(world, "control_lane", None)


def region_from_icao(icao: str | None) -> str:
    """Coarse Caucasus procedure region from ICAO prefix (for later phrase packs)."""
    code = (icao or "").upper()
    if code.startswith("UG"):
        return "georgia"
    if code.startswith("UR") or code.startswith("XR"):
        return "russia"
    if code.startswith("LT") or code.startswith("LC"):
        return "turkey"
    return "generic"


def _allowed_icao(strip: FlightStrip, facility: str) -> set[str]:
    """ICAOs this airport-scoped facility may serve for the current leg."""
    fac = facility.upper()
    origin = strip.origin_icao
    dest = strip.dest_icao or origin
    allowed: set[str] = set()
    if fac in {"CLEARANCE", "DEPARTURE"}:
        if origin:
            allowed.add(origin)
        return allowed
    if fac == "APPROACH":
        # Outbound Approach (departure substitute) serves origin; inbound serves dest.
        if strip.leg == "outbound":
            if origin:
                allowed.add(origin)
            return allowed
        if dest:
            allowed.add(dest)
        return allowed
    if fac in {"GROUND", "TOWER", "ATIS"}:
        # Approach is what flips the strip to inbound. Fields with no Approach
        # are handed dest Tower from Center (or AWACS RTB). That Tower must
        # answer while the strip is still enroute/tactical, or recovery loops
        # on "unable, contact <same Tower>".
        if strip.leg in {"inbound", "enroute", "tactical"}:
            if dest:
                allowed.add(dest)
            if origin:
                allowed.add(origin)
        elif origin:
            allowed.add(origin)
        return allowed
    if origin:
        allowed.add(origin)
    if dest:
        allowed.add(dest)
    return allowed


def sync_expected_from_pending(world: object | None) -> None:
    """Keep strip.expected_* aligned with pending_handoff after Contact/Switch."""
    strip = get_strip(world) or FlightStrip()
    pending = handoff_seq.get_pending(world)
    if pending is None:
        strip.expected_facility = None
        strip.expected_callsign = None
        strip.expected_freq_mhz = None
    else:
        strip.expected_facility = pending.facility.upper()
        strip.expected_callsign = pending.callsign
        strip.expected_freq_mhz = float(pending.frequency_mhz)
    set_strip(world, strip)


def bind_contact(
    world: object | None,
    station: Station,
    *,
    dest_icao: str | None = None,
) -> FlightStrip:
    """Bind or update strip after a successful facility contact."""
    strip = get_strip(world) or FlightStrip()
    fac = station.facility.upper()
    icao = _icao(station.airport_icao)

    if fac in THEATER_WIDE or fac in {"AWACS", "JTAC", "JTAC_TASKING", "JTAC_TERMINAL"}:
        if fac == "CENTER":
            strip.leg = "enroute"
            handoff_seq.set_control_lane(world, "civil")
        else:
            strip.leg = "tactical"
            handoff_seq.set_control_lane(world, "tactical")
    elif fac == "APPROACH" and icao:
        # Keep outbound when Approach stands in for Departure after takeoff.
        outbound_sub = strip.leg == "outbound" and strip.origin_icao is not None
        if outbound_sub:
            if dest_icao:
                strip.dest_icao = _icao(dest_icao) or strip.dest_icao
            elif strip.dest_icao is None:
                strip.dest_icao = icao
        else:
            strip.leg = "inbound"
            if strip.dest_icao is None:
                strip.dest_icao = icao
            if strip.origin_icao is None:
                strip.origin_icao = icao
            if dest_icao:
                strip.dest_icao = _icao(dest_icao) or strip.dest_icao
    elif fac in {"CLEARANCE", "GROUND", "TOWER", "DEPARTURE"} and icao:
        if strip.origin_icao is None:
            strip.origin_icao = icao
            strip.dest_icao = strip.dest_icao or icao
            strip.leg = "outbound"
        # Never silently rebind origin to a different field
        if dest_icao:
            strip.dest_icao = _icao(dest_icao) or strip.dest_icao

    if dest_icao and strip.dest_icao is None:
        strip.dest_icao = _icao(dest_icao)

    strip.last_facility = fac
    strip.last_icao = icao or strip.last_icao
    set_strip(world, strip)
    sync_expected_from_pending(world)
    return get_strip(world) or strip


def validate_station(
    world: object | None,
    station: Station,
    discipline: RadioDiscipline,
) -> StripDecision:
    """
    Wrong airport: always block.
    Skip-the-line: lenient allow; standard/strict block (redirect reply).
    Empty strip / theater-wide / matching pending: allow.
    """
    fac = station.facility.upper()
    if fac in THEATER_WIDE or not station.airport_icao:
        return StripDecision.ALLOW

    if fac not in AIRPORT_SCOPED:
        return StripDecision.ALLOW

    strip = get_strip(world)
    icao = _icao(station.airport_icao)
    if strip is None or strip.origin_icao is None:
        return StripDecision.ALLOW

    allowed = _allowed_icao(strip, fac)
    if icao and icao not in allowed:
        return StripDecision.BLOCK_WRONG_AIRPORT

    # Skip-the-line: pending expects a different facility (and we're not that station).
    pending = handoff_seq.get_pending(world)
    if pending and not handoff_seq.is_listening(world, station):
        expected = pending.facility.upper()
        # Expected theater-wide while calling unrelated airport facility = skip
        # Expected airport facility while calling a different facility type = skip
        if expected != fac:
            # Soft exceptions: ATIS anytime; same ladder surface chatter
            if fac == "ATIS":
                return StripDecision.ALLOW
            # Calling the armed next is handled by is_listening
            if discipline.enforce_phase() or discipline.warn_on_phase_jump():
                return StripDecision.BLOCK_SKIP
            # Lenient: allow but caller must not rebind origin (bind_contact guards that)
            return StripDecision.ALLOW

    return StripDecision.ALLOW


def redirect_message(
    cs: str,
    station: Station,
    world: object | None,
    *,
    stations: list[Station] | None = None,
    reason: StripDecision = StripDecision.BLOCK_WRONG_AIRPORT,
) -> RadioMessage:
    """Unable + Contact expected (pending or strip origin tower/ground)."""
    pending = handoff_seq.get_pending(world)
    strip = get_strip(world)
    target: handoff_seq.HandoffTarget | None = None
    if pending:
        target = handoff_seq.HandoffTarget(
            facility=pending.facility,
            callsign=pending.callsign,
            frequency_mhz=pending.frequency_mhz,
            airport_icao=pending.airport_icao,
        )
    elif strip and stations is not None:
        # Prefer expected tower at origin for wrong-field surface calls
        icao = strip.origin_icao if strip.leg != "inbound" else (strip.dest_icao or strip.origin_icao)
        fac = strip.expected_facility or "TOWER"
        target = handoff_seq.resolve(stations, fac, airport_icao=icao)
        if target is None and icao:
            target = handoff_seq.resolve(stations, "TOWER", airport_icao=icao) or handoff_seq.resolve(
                stations, "GROUND", airport_icao=icao
            )

    if target:
        text = (
            f"{cs}, {station.callsign}, unable, contact {target.callsign} "
            f"{target.frequency_mhz:.3f}."
        )
    else:
        why = "wrong airport" if reason == StripDecision.BLOCK_WRONG_AIRPORT else "contact previous facility"
        text = f"{cs}, {station.callsign}, unable, {why}."
    return RadioMessage(facility=station.callsign, callsign=cs, text=text)
