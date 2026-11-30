from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from atc.taxi_graph import TaxiNetwork
from radio.contracts import Clearance, Intent, IntentName, RadioMessage
from radio.discipline import RadioDiscipline
from radio.facts import RadioFacts
from radio import handoff as handoff_seq
from radio.phraseology import message_from_clearance
from radio.router import Station
from world.state import WorldState


def reciprocal_runway(runway: str) -> str | None:
    """Opposite end id (13→31, 05R→23L)."""
    m = re.fullmatch(r"(\d{1,2})([LCR]?)", str(runway or "").strip().upper())
    if not m:
        return None
    num = int(m.group(1))
    side = m.group(2)
    recip = (num + 18) % 36
    if recip == 0:
        recip = 36
    flip = {"L": "R", "R": "L", "C": "C"}
    return f"{recip:02d}{flip.get(side, side)}"


@dataclass
class _StripOccupancy:
    callsign: str
    use: str  # lineup | takeoff | landing | cross


def _zulu_hhmm(model_time: float | None = None) -> str:
    if model_time is not None and model_time > 0:
        # Mission seconds since midnight (best-effort)
        secs = int(model_time) % 86400
        hh, mm = divmod(secs // 60, 60)
        return f"{hh:02d}{mm:02d}"
    return time.strftime("%H%M", time.gmtime())


def weather_from_world(world: WorldState | None, *, default_wind: str, default_qnh: str) -> dict[str, str]:
    """Derive ATIS wind / QNH strings from Export weather with static fallbacks."""
    wind_txt = default_wind
    qnh_txt = default_qnh
    temp_txt = ""
    wx = (world.weather if world is not None else None) or {}

    wind = wx.get("wind")
    # Export LoGetVectorWindVelocity: often {x,y,z} m/s in local axes; y vertical.
    if isinstance(wind, dict):
        try:
            x = float(wind.get("x") or wind.get("X") or 0.0)
            z = float(wind.get("z") or wind.get("Z") or wind.get("y") or wind.get("Y") or 0.0)
            # Prefer horizontal xz when both present
            if "z" in wind or "Z" in wind:
                z = float(wind.get("z") or wind.get("Z") or 0.0)
                y = float(wind.get("y") or wind.get("Y") or 0.0)
                speed_ms = math.sqrt(x * x + z * z)
            else:
                y = float(wind.get("y") or wind.get("Y") or 0.0)
                speed_ms = math.sqrt(x * x + y * y)
                z = y
            speed_kt = int(round(speed_ms * 1.94384))
            # Meteorological from-direction
            heading = (math.degrees(math.atan2(x, z)) + 360.0) % 360.0
            hdg = int(round(heading / 10.0) * 10) % 360
            if hdg == 0:
                hdg = 360
            wind_txt = f"{hdg:03d} at {max(0, speed_kt)}"
        except (TypeError, ValueError):
            pass
    elif isinstance(wind, (list, tuple)) and len(wind) >= 2:
        try:
            x, z = float(wind[0]), float(wind[-1])
            speed_kt = int(round(math.sqrt(x * x + z * z) * 1.94384))
            heading = (math.degrees(math.atan2(x, z)) + 360.0) % 360.0
            hdg = int(round(heading / 10.0) * 10) % 360 or 360
            wind_txt = f"{hdg:03d} at {max(0, speed_kt)}"
        except (TypeError, ValueError):
            pass

    pressure = wx.get("pressure")
    if pressure is not None:
        try:
            p = float(pressure)
            # DCS basic atmosphere often mmHg; convert-ish to inHg×100 style ATIS
            if p > 200:  # likely mmHg (~760)
                inhg = p * 0.0393701
                qnh_txt = f"{int(round(inhg * 100)):04d}"
            elif 20 < p < 40:  # already inHg
                qnh_txt = f"{int(round(p * 100)):04d}"
            else:
                qnh_txt = f"{int(round(p)):04d}"
        except (TypeError, ValueError):
            pass

    temp = wx.get("temperature_c")
    if temp is not None:
        try:
            temp_txt = f"{int(round(float(temp)))}"
        except (TypeError, ValueError):
            temp_txt = ""

    return {"wind": wind_txt, "qnh": qnh_txt, "temp_c": temp_txt}


@dataclass
class PilotATCState:
    # apron → started → push → taxi → holding → lined_up → airborne → airborne_handoff → inbound → landed → taxi_in → parking
    phase: str = "apron"
    last_clearance: Clearance | None = None
    atis_letter: str = "G"
    runway: str = "13"
    taxi_route: list[str] = field(default_factory=lambda: ["Alpha", "Bravo"])
    parking_route: list[str] = field(default_factory=lambda: ["Alpha"])
    ifr: bool = False


class ATCEngine:
    """Ground / Tower / ATIS for one airport (civilian ICAO or NATO military)."""

    def __init__(
        self,
        airport_icao: str = "UGSB",
        airport_name: str = "Batumi",
        *,
        kind: str = "civilian",
        active_runway: str = "13",
        taxi_out: list[str] | None = None,
        taxi_in: list[str] | None = None,
        taxi_routes: dict[str, list[str]] | None = None,
        taxi_network: dict[str, Any] | None = None,
        runway_ids: list[str] | None = None,
        runway_headings: dict[str, float] | None = None,
        wind: str = "130 at 6",
        qnh: str = "2992",
        tower_name: str | None = None,
        tower_freq: float | None = None,
        dep_name: str | None = None,
        dep_freq: float | None = None,
        awacs_name: str | None = "Overlord",
        awacs_freq: float | None = 251.0,
        stations: list[Station] | None = None,
        discipline: RadioDiscipline | None = None,
    ) -> None:
        self.airport_icao = airport_icao
        self.airport_name = airport_name
        self.kind = kind  # civilian | military
        self.states: dict[str, PilotATCState] = {}
        self.active_runway = active_runway
        self.wind = wind
        self.qnh = qnh
        self.taxi_routes = dict(taxi_routes or {})
        self.runway_headings = dict(runway_headings or {})
        ids = [str(r).strip() for r in (runway_ids or []) if str(r).strip()]
        if active_runway and active_runway not in ids:
            ids = [active_runway, *ids]
        self.runway_ids = ids
        self._strip_occ: dict[str, _StripOccupancy] = {}
        self.taxi_net: TaxiNetwork | None = None
        if taxi_network:
            try:
                self.taxi_net = TaxiNetwork.from_airport_dict(taxi_network)
            except (TypeError, ValueError, KeyError):
                self.taxi_net = None
        self.taxi_out = list(
            taxi_out
            or self.taxi_routes.get(f"to_runway_{active_runway}")
            or ["Alpha", "Bravo"]
        )
        self.taxi_in = list(taxi_in or self.taxi_routes.get("to_parking") or ["Alpha"])
        self.tower_name = tower_name or f"{airport_name} Tower"
        self.tower_freq = tower_freq
        self.dep_name = dep_name
        self.dep_freq = dep_freq
        self.awacs_name = awacs_name
        self.awacs_freq = awacs_freq
        self.stations = list(stations or [])
        self.discipline = discipline or RadioDiscipline.from_env()

    def _next_handoff(
        self,
        current: str,
        *,
        context: str | None = None,
        dest_icao: str | None = None,
        lane: handoff_seq.ControlLane | None = None,
    ) -> handoff_seq.HandoffTarget | None:
        target = handoff_seq.next_after(
            current,
            self.stations,
            airport_kind=self.kind,
            origin_icao=self.airport_icao,
            dest_icao=dest_icao or self.airport_icao,
            context=context,
            lane=lane,
        )
        if target is not None:
            return target
        # Fall back to ctor-injected names when stations list is empty (unit tests).
        if current.upper() == "GROUND" and self.tower_name:
            return handoff_seq.HandoffTarget(
                facility="TOWER",
                callsign=self.tower_name,
                frequency_mhz=float(self.tower_freq or 0.0),
                airport_icao=self.airport_icao,
            )
        if current.upper() == "TOWER" and (context or "").lower() in {"landing", "vacated", "inbound"}:
            gnd = handoff_seq.resolve(self.stations, "GROUND", airport_icao=self.airport_icao)
            if gnd:
                return gnd
            return None
        if current.upper() == "TOWER":
            if self.kind == "military" and self.awacs_name and self.awacs_freq:
                return handoff_seq.HandoffTarget(
                    facility="AWACS",
                    callsign=self.awacs_name,
                    frequency_mhz=float(self.awacs_freq),
                )
            if self.dep_name and self.dep_freq:
                return handoff_seq.HandoffTarget(
                    facility="DEPARTURE",
                    callsign=self.dep_name,
                    frequency_mhz=float(self.dep_freq),
                    airport_icao=self.airport_icao,
                )
            if self.awacs_name and self.awacs_freq:
                return handoff_seq.HandoffTarget(
                    facility="AWACS",
                    callsign=self.awacs_name,
                    frequency_mhz=float(self.awacs_freq),
                )
        return None

    @property
    def style(self) -> str:
        return "military" if self.kind == "military" else "civilian"

    def _state(self, callsign: str) -> PilotATCState:
        if callsign not in self.states:
            self.states[callsign] = PilotATCState(
                runway=self.active_runway,
                taxi_route=list(self._route_for_runway(self.active_runway)),
                parking_route=list(self.taxi_in),
            )
        return self.states[callsign]

    def set_active_runway(self, runway: str) -> None:
        """Bind ATIS / departure runway; existing pilots keep phase, refresh route on next taxi."""
        rw = str(runway or "").strip()
        if not rw:
            return
        self.active_runway = rw
        graph_route = self._graph_route(rw)
        if graph_route:
            self.taxi_out = list(graph_route)
        elif f"to_runway_{rw}" in self.taxi_routes:
            self.taxi_out = list(self.taxi_routes[f"to_runway_{rw}"])

    def _graph_route(self, runway: str, *, start: str | None = None) -> list[str] | None:
        if self.taxi_net is None:
            return None
        routed = self.taxi_net.route_to_hold_short(runway, start=start)
        if routed is None:
            return None
        names = routed.as_route_list()
        return names if names else None

    def _route_for_runway(self, runway: str) -> list[str]:
        graph = self._graph_route(runway)
        if graph:
            return graph
        key = f"to_runway_{runway}"
        if key in self.taxi_routes:
            return list(self.taxi_routes[key])
        for k, v in self.taxi_routes.items():
            if k.startswith("to_runway_"):
                return list(v)
        return list(self.taxi_out)

    def non_active_runways(self) -> list[str]:
        active = str(self.active_runway or "")
        return [r for r in self.runway_ids if r != active]

    def _strip_key(self, runway: str) -> str:
        rw = str(runway or "").strip()
        mate = reciprocal_runway(rw)
        if mate and (mate in self.runway_ids or mate == self.active_runway):
            return "/".join(sorted([rw, mate]))
        return rw or "runway"

    def _occupy_strip(self, runway: str, callsign: str, use: str) -> None:
        self._strip_occ[self._strip_key(runway)] = _StripOccupancy(callsign=callsign, use=use)

    def _release_strip(self, runway: str, callsign: str | None = None) -> None:
        key = self._strip_key(runway)
        occ = self._strip_occ.get(key)
        if occ is None:
            return
        if callsign is None or occ.callsign == callsign:
            self._strip_occ.pop(key, None)

    def _strip_blocker(self, runway: str, callsign: str) -> _StripOccupancy | None:
        occ = self._strip_occ.get(self._strip_key(runway))
        if occ is None or occ.callsign == callsign:
            return None
        return occ

    def _bind_active_runway(self, st: PilotATCState) -> str:
        st.runway = self.active_runway
        return st.runway

    def _tower_phase_ok(self, st: PilotATCState) -> bool:
        if not self.discipline.require_tower_phase():
            return True
        return st.phase in {"holding", "lined_up", "taxi"}

    def _push_face(self, runway: str) -> str:
        hdg = float(self.runway_headings.get(runway) or 180.0)
        # Face roughly toward runway heading for departure
        cardinals = (
            (45, "north"),
            (135, "east"),
            (225, "south"),
            (315, "west"),
            (360, "north"),
        )
        for limit, name in cardinals:
            if hdg <= limit:
                return name
        return "south"

    def _with_ground_facts(
        self,
        msg: RadioMessage,
        *,
        template_key: str,
        slots: dict[str, Any],
        must_include: list[str] | None = None,
    ) -> RadioMessage:
        facts = RadioFacts(
            facility=msg.facility,
            callsign=msg.callsign,
            intent=template_key,
            style="mil_nato" if self.style == "military" else "civ",
            template_key=template_key,
            fallback_text=msg.text,
            slots={"template_facility": "GROUND", **slots},
            must_include=must_include or [],
        )
        msg.facts = facts.model_dump()
        return msg

    def _with_tower_facts(
        self,
        msg: RadioMessage,
        *,
        template_key: str,
        slots: dict[str, Any],
        must_include: list[str] | None = None,
    ) -> RadioMessage:
        facts = RadioFacts(
            facility=msg.facility,
            callsign=msg.callsign,
            intent=template_key,
            style="mil_nato" if self.style == "military" else "civ",
            template_key=template_key,
            fallback_text=msg.text,
            slots={"template_facility": "TOWER", **slots},
            must_include=must_include or [],
        )
        msg.facts = facts.model_dump()
        return msg

    def reset(self) -> None:
        """Clear all pilot ATC phases / clearances for a respawn or retry."""
        self.states.clear()
        self._strip_occ.clear()

    def _msg(self, station: Station, clr: Clearance, expect_readback: bool = True) -> RadioMessage:
        return message_from_clearance(
            station.callsign, clr, expect_readback=expect_readback, style=self.style
        )

    def handle(self, intent: Intent, world: WorldState, station: Station) -> RadioMessage | None:
        cs = intent.callsign or (world.ownship.callsign if world.ownship else "Aircraft")
        st = self._state(cs)
        facility = station.facility.upper()
        unit_key = world.ownship.unit_key if world.ownship else cs

        if facility == "ATIS":
            return self._atis(cs, st, station, world)

        if intent.name == IntentName.SAY_AGAIN and st.last_clearance:
            return self._msg(station, st.last_clearance)

        # Pilot accepts Contact/Switch while still on this freq → short roger; next listens when they tune.
        if intent.name == IntentName.ACCEPT_HANDOFF and not handoff_seq.is_listening(world, station):
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=handoff_seq.accept_ack_text(cs, station.callsign, world),
            )

        if facility == "GROUND":
            return self._ground(intent, cs, st, station, world, unit_key)
        if facility == "TOWER":
            # Arrival on armed Tower after Approach handoff
            if handoff_seq.is_listening(world, station):
                handoff_seq.mark_arrived(world, station)
            return self._tower(intent, cs, st, station, world, unit_key)
        if facility in {"CLEARANCE", "DEPARTURE", "APPROACH"}:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, contact clearance delivery.",
            )
        return None

    def build_atis(
        self,
        world: WorldState | None = None,
        *,
        station_callsign: str | None = None,
        callsign: str = "Aircraft",
    ) -> RadioMessage:
        """Build current ATIS broadcast (also used for auto-listen without TX)."""
        st = self._state(callsign)
        return self._atis(callsign, st, station_callsign or f"{self.airport_name} Information", world)

    def _atis(
        self,
        cs: str,
        st: PilotATCState,
        station: Station | str,
        world: WorldState | None = None,
    ) -> RadioMessage:
        fac = station.callsign if isinstance(station, Station) else str(station)
        wx = weather_from_world(world, default_wind=self.wind, default_qnh=self.qnh)
        wind = wx["wind"]
        qnh = wx["qnh"]
        temp = wx["temp_c"]
        letter = st.atis_letter
        runway = self.active_runway
        zulu = _zulu_hhmm(world.model_time if world is not None else None)
        mil = self.style == "military"
        temp_part = f" Temperature {temp}." if temp else ""

        if mil:
            text = (
                f"{self.airport_name} information {letter}. "
                f"Time {zulu} Zulu. Active runway {runway}. "
                f"Wind {wind}. Altimeter {qnh}.{temp_part} "
                f"Advise you have {letter}."
            )
        else:
            text = (
                f"{self.airport_name} information {letter}. "
                f"Time {zulu} Zulu. Landing and departing runway {runway}. "
                f"Wind {wind}. QNH {qnh}.{temp_part} "
                f"Advise on initial contact you have information {letter}."
            )

        facts = RadioFacts(
            facility=fac,
            callsign=cs,
            intent="atis",
            style="mil_nato" if mil else "civ",
            template_key="atis",
            fallback_text=text,
            slots={
                "template_facility": "ATIS",
                "airport": self.airport_name,
                "letter": letter,
                "runway": runway,
                "wind": wind,
                "qnh": qnh,
                "temp_c": temp or "n/a",
                "zulu": zulu,
                "atis_body": text,
            },
            must_include=[letter, runway, qnh],
        )
        return RadioMessage(
            facility=fac,
            callsign=cs,
            text=text,
            expect_readback=False,
            facts=facts.model_dump(),
        )

    def _ground(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        if intent.name == IntentName.REQUEST_STARTUP:
            clr = Clearance(kind="startup", facility="GROUND", callsign=cs)
            st.phase = "started"
            st.last_clearance = clr
            world.add_clearance(unit_key, "GROUND", "startup", clr.model_dump())
            msg = self._msg(station, clr, expect_readback=False)
            return self._with_ground_facts(
                msg,
                template_key="startup",
                slots={"callsign": cs, "facility": station.callsign},
            )

        if intent.name == IntentName.REQUEST_PUSHBACK:
            face = self._push_face(st.runway)
            clr = Clearance(
                kind="pushback",
                facility="GROUND",
                callsign=cs,
                text_items={"face": face},
            )
            st.phase = "push"
            st.last_clearance = clr
            world.add_clearance(unit_key, "GROUND", "pushback", clr.model_dump())
            return self._msg(station, clr, expect_readback=False)

        if intent.name == IntentName.REQUEST_TAXI_PARKING or (
            intent.name == IntentName.REQUEST_TAXI and st.phase in {"landed", "taxi_in"}
        ):
            park_route = list(self.taxi_routes.get("to_parking") or st.parking_route)
            st.parking_route = park_route
            clr = Clearance(
                kind="taxi_parking",
                facility="GROUND",
                callsign=cs,
                route=park_route,
                text_items={"parking": "parking"},
            )
            st.phase = "taxi_in"
            st.last_clearance = clr
            world.add_clearance(unit_key, "GROUND", "taxi_parking", clr.model_dump())
            return self._msg(station, clr)

        if intent.name in {IntentName.REQUEST_TAXI, IntentName.READY} and st.phase in {
            "apron",
            "started",
            "push",
            "taxi",
        }:
            # ATIS departure runway is authoritative for outbound taxi.
            st.runway = self.active_runway
            route = self._route_for_runway(st.runway)
            st.taxi_route = list(route)
            nxt = self._next_handoff("GROUND")
            twr = nxt.callsign if nxt else self.tower_name
            freq = nxt.frequency_mhz if nxt else self.tower_freq
            clr = Clearance(
                kind="taxi",
                facility="GROUND",
                callsign=cs,
                runway=st.runway,
                route=list(route),
                hold_short=True,
                frequency_mhz=freq,
                text_items={
                    "next": twr,
                    "tower": twr,
                    "tower_freq": f"{freq:.3f}" if freq else "",
                },
            )
            st.phase = "holding"
            st.last_clearance = clr
            world.add_clearance(unit_key, "GROUND", "taxi", clr.model_dump())
            msg = self._msg(station, clr)
            handoff_seq.append_contact(
                msg,
                nxt,
                when_ready=True,
                style=self.style,
                world=world,
                from_facility="GROUND",
            )
            if nxt is None:
                msg.text += f" Contact {twr} when ready."
            route_txt = ", ".join(route)
            return self._with_ground_facts(
                msg,
                template_key="taxi",
                slots={
                    "callsign": cs,
                    "facility": station.callsign,
                    "route": route_txt,
                    "runway": st.runway,
                    "tower": twr,
                    "tower_freq": f"{freq:.3f}" if freq else "",
                },
                must_include=[st.runway, *route],
            )

        if intent.name == IntentName.RUNWAY_VACATED:
            st.phase = "landed"
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, roger, taxi to parking via {', '.join(st.parking_route)}.",
            )

        if intent.name == IntentName.READBACK:
            return self._check_readback(intent, cs, st, station)

        if intent.name == IntentName.READY and st.phase == "taxi_in":
            st.phase = "parking"
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, roger, parking approved.",
            )

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, say intentions.",
        )

    def _tower_hold_short_busy(
        self,
        cs: str,
        station: Station,
        runway: str,
        blocker: _StripOccupancy,
    ) -> RadioMessage:
        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=(
                f"{cs}, {station.callsign}, hold short runway {runway}, "
                f"traffic {blocker.callsign}."
            ),
        )

    def _authorize_lineup(
        self,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        rw = self._bind_active_runway(st)
        if self.discipline.require_tower_phase() and st.phase not in {"holding", "lined_up", "taxi"}:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, hold short runway {rw}.",
            )
        blocker = self._strip_blocker(rw, cs)
        if blocker is not None:
            return self._tower_hold_short_busy(cs, station, rw, blocker)
        clr = Clearance(kind="lineup", facility="TOWER", callsign=cs, runway=rw)
        st.phase = "lined_up"
        st.last_clearance = clr
        self._occupy_strip(rw, cs, "lineup")
        world.add_clearance(unit_key, "TOWER", "lineup", clr.model_dump())
        msg = self._msg(station, clr)
        return self._with_tower_facts(
            msg,
            template_key="lineup",
            slots={"callsign": cs, "facility": station.callsign, "runway": rw},
            must_include=[rw],
        )

    def _authorize_takeoff(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        rw = self._bind_active_runway(st)
        # Military: prefer line-up first if still holding and they said ready without takeoff
        if (
            self.style == "military"
            and st.phase == "holding"
            and intent.name == IntentName.READY
            and "takeoff" not in (intent.transcript or "").lower()
            and "departure" not in (intent.transcript or "").lower()
        ):
            return self._authorize_lineup(cs, st, station, world, unit_key)

        if not self._tower_phase_ok(st) and intent.name != IntentName.REQUEST_TAKEOFF:
            if self.discipline.require_tower_phase():
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=f"{cs}, {station.callsign}, hold short runway {rw}.",
                )
        if self.discipline.require_tower_phase() and st.phase not in {
            "holding",
            "lined_up",
            "taxi",
        }:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, hold short runway {rw}.",
            )

        blocker = self._strip_blocker(rw, cs)
        if blocker is not None and blocker.use in {"landing", "takeoff", "lineup", "cross"}:
            return self._tower_hold_short_busy(cs, station, rw, blocker)

        wind_txt = f" Wind {self.wind}." if self.wind else ""
        lane = handoff_seq.lane_from_airport_kind(self.kind)
        handoff_seq.set_control_lane(world, lane)
        nxt = self._next_handoff("TOWER", context="takeoff", lane=lane)
        next_name = nxt.callsign if nxt else None
        next_freq = nxt.frequency_mhz if nxt else None

        clr = Clearance(
            kind="takeoff",
            facility="TOWER",
            callsign=cs,
            runway=rw,
            frequency_mhz=float(next_freq) if next_freq else None,
            text_items={"wind": self.wind, "next": next_name or ""},
        )
        st.phase = "airborne_handoff" if next_name else "airborne"
        st.last_clearance = clr
        self._occupy_strip(rw, cs, "takeoff")
        # Departure rolls — release strip for following traffic after clearance.
        self._release_strip(rw, cs)
        world.add_clearance(unit_key, "TOWER", "takeoff", clr.model_dump())

        if next_name and next_freq and nxt is not None:
            verb = "Switch" if self.style == "military" else "Contact"
            fallback = (
                f"{cs}, {station.callsign}, runway {rw}, cleared for takeoff."
                f"{wind_txt} {verb} {next_name} {float(next_freq):.3f}."
            )
            template_key = "takeoff_handoff_awacs"
            handoff_seq.arm_pending(world, nxt, from_facility="TOWER")
            facts = RadioFacts(
                facility=station.callsign,
                callsign=cs,
                intent=template_key,
                style="mil_nato" if self.style == "military" else "civ",
                template_key=template_key,
                fallback_text=fallback,
                slots={
                    "template_facility": "TOWER",
                    "runway": rw,
                    "wind_txt": wind_txt,
                    "next": next_name,
                    "freq": float(next_freq),
                },
                must_include=[rw, f"{float(next_freq):.3f}", next_name],
            )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=fallback,
                clearance=clr,
                expect_readback=not self.discipline.allow_phase_jump(),
                facts=facts.model_dump(),
            )

        msg = self._msg(station, clr)
        return self._with_tower_facts(
            msg,
            template_key="takeoff",
            slots={
                "callsign": cs,
                "facility": station.callsign,
                "runway": rw,
                "wind_txt": wind_txt,
            },
            must_include=[rw],
        )

    def _authorize_landing(
        self,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        rw = self._bind_active_runway(st)
        blocker = self._strip_blocker(rw, cs)
        if blocker is not None:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=(
                    f"{cs}, {station.callsign}, continue approach, "
                    f"runway {rw} occupied, traffic {blocker.callsign}."
                ),
            )
        st.phase = "inbound"
        clr = Clearance(kind="landing", facility="TOWER", callsign=cs, runway=rw)
        st.last_clearance = clr
        self._occupy_strip(rw, cs, "landing")
        world.add_clearance(unit_key, "TOWER", "landing", clr.model_dump())
        msg = self._msg(station, clr)
        msg.text = (msg.text or "").rstrip()
        if not msg.text.endswith("."):
            msg.text += "."
        msg.text += " Vacate when able."
        nxt = self._next_handoff("TOWER", context="landing")
        handoff_seq.append_contact(
            msg, nxt, style=self.style, world=world, from_facility="TOWER"
        )
        if nxt is None:
            msg.text += " Contact ground."
        return self._with_tower_facts(
            msg,
            template_key="landing",
            slots={"callsign": cs, "facility": station.callsign, "runway": rw},
            must_include=[rw],
        )

    def _authorize_cross(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        requested = str(intent.slots.get("runway") or "").strip().upper()
        if not requested:
            # Default: first non-active designation, else refuse.
            non_active = self.non_active_runways()
            requested = non_active[0] if non_active else ""
        if not requested:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, say runway to cross.",
            )
        if requested == self.active_runway:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=(
                    f"{cs}, {station.callsign}, unable, runway {requested} is active, "
                    f"hold short runway {requested}."
                ),
            )
        blocker = self._strip_blocker(requested, cs)
        if blocker is not None:
            return self._tower_hold_short_busy(cs, station, requested, blocker)
        clr = Clearance(kind="cross", facility="TOWER", callsign=cs, runway=requested)
        st.last_clearance = clr
        self._occupy_strip(requested, cs, "cross")
        # Crossing is brief — release so following traffic can be sequenced in fixtures.
        self._release_strip(requested, cs)
        world.add_clearance(unit_key, "TOWER", "cross", clr.model_dump())
        msg = self._msg(station, clr)
        return self._with_tower_facts(
            msg,
            template_key="cross",
            slots={"callsign": cs, "facility": station.callsign, "runway": requested},
            must_include=[requested],
        )

    def _tower(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        if intent.name == IntentName.REQUEST_CROSS:
            return self._authorize_cross(intent, cs, st, station, world, unit_key)

        # Holding short / ready → line up (mil) or takeoff (civ can go direct)
        if intent.name == IntentName.LINE_UP or (
            intent.name in {IntentName.READY}
            and st.phase == "holding"
            and "hold" in (intent.transcript or "").lower()
        ):
            return self._authorize_lineup(cs, st, station, world, unit_key)

        if intent.name in {IntentName.REQUEST_TAKEOFF, IntentName.READY} and st.phase in {
            "holding",
            "lined_up",
            "taxi",
            "apron",
            "started",
            "push",
        }:
            return self._authorize_takeoff(intent, cs, st, station, world, unit_key)

        if intent.name == IntentName.REQUEST_LANDING or intent.name == IntentName.FIELD_IN_SIGHT:
            return self._authorize_landing(cs, st, station, world, unit_key)

        if intent.name == IntentName.RUNWAY_VACATED:
            st.phase = "landed"
            self._release_strip(st.runway or self.active_runway, cs)
            nxt = self._next_handoff("TOWER", context="vacated")
            text = f"{cs}, {station.callsign}, roger."
            msg = RadioMessage(facility=station.callsign, callsign=cs, text=text)
            handoff_seq.append_contact(
                msg, nxt, style=self.style, world=world, from_facility="TOWER"
            )
            if nxt is None:
                msg.text += " Contact ground."
            return msg

        if intent.name == IntentName.READBACK:
            return self._check_readback(intent, cs, st, station)

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, {self.airport_name} tower, go ahead.",
        )

    def _check_readback(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
    ) -> RadioMessage:
        if not st.last_clearance:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, roger.",
            )
        needed = st.last_clearance.critical_items()
        raw = (intent.transcript or "").lower().replace(" ", "")
        missing = [item for item in needed if item.replace(" ", "") not in raw]
        if missing:
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, readback incorrect, say again.",
                expect_readback=True,
                clearance=st.last_clearance,
            )
        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, readback correct.",
        )
