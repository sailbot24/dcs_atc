from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from atc.taxi_graph import TaxiNetwork
from radio.contracts import Clearance, Intent, IntentName, RadioMessage
from radio.discipline import RadioDiscipline
from radio.facts import RadioFacts
from radio import handoff as handoff_seq
from radio import strip as flight_strip
from radio.phraseology import message_from_clearance
from radio.router import Station
from world.state import WorldState, _haversine_nm


def _zulu_hhmm(
    model_time: float | None = None,
    *,
    mission_start_s: float | None = None,
) -> str:
    """HHMM Zulu from DCS clocks.

    LoGetModelTime is seconds since mission start. LoGetMissionStartTime is
    seconds from midnight. The sum is the mission clock. Frames that only
    carry an absolute model_time (fixtures) still work when start is 0.
    """
    if model_time is not None and model_time >= 0:
        start = float(mission_start_s or 0.0)
        if model_time > 0 or start > 0:
            secs = int(model_time + start) % 86400
            hh, mm = divmod(secs // 60, 60)
            return f"{hh:02d}{mm:02d}"
    return time.strftime("%H%M", time.gmtime())


def _wind_component(data: dict, *keys: str) -> float | None:
    for key in keys:
        if key in data and data[key] is not None:
            return float(data[key])
    return None


def _atis_wind(north_mps: float, east_mps: float) -> str:
    """Spoken ATIS wind from a DCS world-axis velocity.

    ``LoGetVectorWindVelocity`` is m/s with x north and z east, pointing
    where the air is moving. ATIS direction is where that wind comes from.
    """
    speed_kt = int(round(math.hypot(north_mps, east_mps) * 1.94384))
    if speed_kt <= 0:
        return "calm"
    to_deg = (math.degrees(math.atan2(east_mps, north_mps)) + 360.0) % 360.0
    from_deg = (to_deg + 180.0) % 360.0
    hdg = int(round(from_deg / 10.0) * 10) % 360
    if hdg == 0:
        hdg = 360
    return f"{hdg:03d} at {speed_kt}"


def parse_wind_spoken(wind_txt: str) -> tuple[float | None, float]:
    """Parse ATIS-style ``310 at 12`` / ``calm`` → (from_deg, speed_kt)."""
    text = (wind_txt or "").strip().lower()
    if not text or text == "calm":
        return None, 0.0
    parts = text.replace(",", " ").split()
    # "310 at 12" or "310/12"
    if "at" in parts:
        try:
            i = parts.index("at")
            from_deg = float(parts[i - 1])
            speed = float(parts[i + 1])
            return from_deg % 360.0, max(0.0, speed)
        except (ValueError, IndexError):
            return None, 0.0
    if "/" in text:
        try:
            left, right = text.split("/", 1)
            return float(left) % 360.0, max(0.0, float(right.split()[0]))
        except (ValueError, IndexError):
            return None, 0.0
    return None, 0.0


def weather_from_world(world: WorldState | None, *, default_wind: str, default_qnh: str) -> dict[str, str]:
    """Derive ATIS wind / QNH strings from Export weather with static fallbacks."""
    wind_txt = default_wind
    qnh_txt = default_qnh
    temp_txt = ""
    wx = (world.weather if world is not None else None) or {}

    wind = wx.get("wind")
    # Export LoGetVectorWindVelocity: {x,y,z} m/s, world axes, y vertical.
    if isinstance(wind, dict):
        try:
            north = _wind_component(wind, "x", "X")
            if "z" in wind or "Z" in wind:
                east = _wind_component(wind, "z", "Z")
            else:
                # 2-component {x, y} with y standing in for the east axis.
                east = _wind_component(wind, "y", "Y")
            if north is not None or east is not None:
                wind_txt = _atis_wind(north or 0.0, east or 0.0)
        except (TypeError, ValueError):
            pass
    elif isinstance(wind, (list, tuple)) and len(wind) >= 2:
        try:
            # [north, east] or [north, up, east]
            wind_txt = _atis_wind(float(wind[0]), float(wind[-1]))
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
        runway_headings: dict[str, float] | None = None,
        runway_lengths_ft: dict[str, float] | None = None,
        wind: str = "130 at 6",
        qnh: str = "2992",
        tower_name: str | None = None,
        tower_freq: float | None = None,
        dep_name: str | None = None,
        dep_freq: float | None = None,
        awacs_name: str | None = "Overlord",
        awacs_freq: float | None = 251.0,
        stations: list[Station] | None = None,
        airport_lat: float | None = None,
        airport_lon: float | None = None,
        hold_short_nm: float = 0.35,
        discipline: RadioDiscipline | None = None,
    ) -> None:
        self.airport_icao = airport_icao
        self.airport_name = airport_name
        self.kind = kind  # civilian | military
        self.region = flight_strip.region_from_icao(airport_icao)
        self.states: dict[str, PilotATCState] = {}
        self.active_runway = active_runway
        self.atis_letter = "G"
        self.wind = wind
        self.qnh = qnh
        self.taxi_routes = dict(taxi_routes or {})
        self.runway_headings = dict(runway_headings or {})
        self.runway_lengths_ft = dict(runway_lengths_ft or {})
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
        self.airport_lat = airport_lat
        self.airport_lon = airport_lon
        self.hold_short_nm = float(hold_short_nm)
        self.discipline = discipline or RadioDiscipline.from_env()
        self._bind_taxi_geo()
        # Outbound phases that get an amended taxi when ATIS runway flips.
        self._amend_taxi_phases = frozenset({"taxi", "holding"})

    def _bind_taxi_geo(self) -> None:
        """Attach airport lat/lon + runway axis so hold-short uses hs_* node distance."""
        if self.taxi_net is None or self.airport_lat is None or self.airport_lon is None:
            return
        # rwy_a→rwy_b must match the heading of the runway whose hold-short sits near rwy_a.
        rw = self.active_runway
        rwy_a = self.taxi_net.nodes.get("rwy_a")
        if rwy_a and self.taxi_net.hold_shorts:
            best_rw: str | None = None
            best_d = float("inf")
            for cand, node in self.taxi_net.hold_shorts.items():
                xy = self.taxi_net.nodes.get(node)
                if xy is None:
                    continue
                d = (xy[0] - rwy_a[0]) ** 2 + (xy[1] - rwy_a[1]) ** 2
                if d < best_d:
                    best_d = d
                    best_rw = cand
            if best_rw:
                rw = best_rw
        hdg = self.runway_headings.get(rw)
        if hdg is None and self.runway_headings:
            hdg = next(iter(self.runway_headings.values()))
        length_ft = self.runway_lengths_ft.get(rw)
        if length_ft is None and self.runway_lengths_ft:
            length_ft = next(iter(self.runway_lengths_ft.values()))
        if hdg is None or length_ft is None or float(length_ft) <= 0:
            return
        self.taxi_net.bind_geo(
            airport_lat=float(self.airport_lat),
            airport_lon=float(self.airport_lon),
            runway_heading_deg=float(hdg),
            runway_length_nm=float(length_ft) / 6076.12,
        )

    def at_hold_short(self, world: WorldState, *, runway: str | None = None) -> bool | None:
        """
        Jet telemetry: on ground near hold-short → True.
        Prefers distance to taxi-graph ``hs_*`` node when geo-bound; else airport center.
        Returns None if no usable ownship position (caller may fall back to words).
        """
        own = world.ownship if world else None
        if own is None or self.airport_lat is None or self.airport_lon is None:
            return None
        if not own.on_ground:
            return False
        if abs(own.lat) < 0.01 and abs(own.lon) < 0.01:
            return None
        rw = runway or self.active_runway
        if self.taxi_net is not None and self.taxi_net.geo_bound:
            dist = self.taxi_net.distance_nm_to_hold_short(own.lat, own.lon, runway=rw)
            if dist is not None:
                return dist <= self.hold_short_nm
        dist = _haversine_nm(own.lat, own.lon, float(self.airport_lat), float(self.airport_lon))
        return dist <= self.hold_short_nm

    def _tower_handoff_from_ground(
        self,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
    ) -> RadioMessage:
        """Authorize Ground→Tower Contact/Switch when words and/or position say hold short."""
        nxt = self._next_handoff("GROUND")
        verb = "Switch" if self.style == "military" else "Contact"
        if nxt:
            text = (
                f"{cs}, {station.callsign}, roger, {verb.lower()} {nxt.callsign} "
                f"{nxt.frequency_mhz:.3f}."
            )
            handoff_seq.arm_pending(world, nxt, from_facility="GROUND")
        else:
            twr = self.tower_name
            freq = self.tower_freq
            if freq:
                text = f"{cs}, {station.callsign}, roger, {verb.lower()} {twr} {float(freq):.3f}."
            else:
                text = f"{cs}, {station.callsign}, roger, {verb.lower()} {twr}."
        st.phase = "holding"
        return RadioMessage(facility=station.callsign, callsign=cs, text=text)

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
                atis_letter=self.atis_letter,
            )
        return self.states[callsign]

    def bump_atis_letter(self) -> str:
        """Advance airport information letter (A→Z→A) and sync pilot states."""
        cur = (self.atis_letter or "G").strip().upper() or "G"
        if cur < "A" or cur > "Z":
            cur = "G"
        nxt = chr(ord("A") + (ord(cur) - ord("A") + 1) % 26)
        self.atis_letter = nxt
        for st in self.states.values():
            st.atis_letter = nxt
        return nxt

    def _headwind_kt(self, runway: str, from_deg: float, speed_kt: float) -> float | None:
        hdg = self.runway_headings.get(runway)
        if hdg is None:
            return None
        delta = math.radians((float(from_deg) - float(hdg) + 180.0) % 360.0 - 180.0)
        return speed_kt * math.cos(delta)

    def preferred_runway_for_wind(
        self,
        from_deg: float | None,
        speed_kt: float = 0.0,
        *,
        min_speed_kt: float = 3.0,
        min_advantage_kt: float = 2.0,
    ) -> str:
        """Pick the runway with the best headwind; keep current if calm or close.

        ``min_advantage_kt`` hysteresis stops Export wind noise from flipping
        ATIS near a pure crosswind on successive telemetry frames.
        """
        if from_deg is None or speed_kt < min_speed_kt or not self.runway_headings:
            return self.active_runway
        best_rw = self.active_runway
        best_hw = float("-inf")
        for rw in self.runway_headings:
            hw = self._headwind_kt(str(rw), from_deg, speed_kt)
            if hw is None:
                continue
            if hw > best_hw + 1e-6:
                best_hw = hw
                best_rw = str(rw)
        if best_rw == self.active_runway:
            return self.active_runway
        cur_hw = self._headwind_kt(self.active_runway, from_deg, speed_kt)
        if cur_hw is None:
            return best_rw
        # Flip only when the challenger clearly beats the current ATIS runway.
        if best_hw >= cur_hw + float(min_advantage_kt):
            return best_rw
        return self.active_runway

    def set_active_runway(self, runway: str, *, bump_atis: bool = False) -> bool:
        """Bind ATIS / departure runway. Returns True when the runway changed."""
        rw = str(runway or "").strip()
        if not rw:
            return False
        changed = rw != self.active_runway
        self.active_runway = rw
        graph_route = self._graph_route(rw)
        if graph_route:
            self.taxi_out = list(graph_route)
        elif f"to_runway_{rw}" in self.taxi_routes:
            self.taxi_out = list(self.taxi_routes[f"to_runway_{rw}"])
        if changed and bump_atis:
            self.bump_atis_letter()
        return changed

    def maybe_amend_taxi(
        self,
        callsign: str,
        station: Station | str,
        world: WorldState | None = None,
        *,
        unit_key: str | None = None,
    ) -> RadioMessage | None:
        """Re-plan and phrase amended taxi when mid-outbound and runway flipped."""
        st = self._state(callsign)
        if st.phase not in self._amend_taxi_phases:
            return None
        rw = self.active_runway
        # Gate on runway only — position-based routes differ from apron defaults
        # and must not re-trigger amend on the next Ground call.
        if st.runway == rw:
            return None
        start = self._taxi_start_node(world)
        route = self._graph_route(rw, start=start) or self._route_for_runway(rw)
        st.runway = rw
        st.taxi_route = list(route)
        fac = station.callsign if isinstance(station, Station) else str(station)
        clr = Clearance(
            kind="taxi_amend",
            facility="GROUND",
            callsign=callsign,
            runway=rw,
            route=list(route),
            hold_short=True,
            text_items={"reason": "runway change"},
        )
        st.last_clearance = clr
        if world is not None:
            key = unit_key or (world.ownship.unit_key if world.ownship else callsign)
            world.add_clearance(key, "GROUND", "taxi_amend", clr.model_dump())
        msg = message_from_clearance(fac, clr, expect_readback=True, style=self.style)
        route_txt = ", ".join(route)
        return self._with_ground_facts(
            msg,
            template_key="taxi_amend",
            slots={
                "callsign": callsign,
                "facility": fac,
                "route": route_txt,
                "runway": rw,
            },
            must_include=[rw, *route],
        )

    def _taxi_start_node(self, world: WorldState | None) -> str | None:
        """Nearest taxi-graph node from ownship when geo is bound; else apron."""
        if self.taxi_net is None:
            return None
        default = "apron" if "apron" in self.taxi_net.nodes else None
        own = world.ownship if world else None
        if own is None:
            return default
        node = self.taxi_net.nearest_node_latlon(float(own.lat), float(own.lon))
        return node or default

    def sync_runway_from_weather(
        self,
        world: WorldState | None,
        *,
        callsign: str | None = None,
        station: Station | str | None = None,
        unit_key: str | None = None,
    ) -> RadioMessage | None:
        """Flip ATIS runway from live wind; amend mid-taxi via templates when needed."""
        wx = weather_from_world(world, default_wind=self.wind, default_qnh=self.qnh)
        self.wind = wx["wind"]
        if wx.get("qnh"):
            self.qnh = wx["qnh"]
        from_deg, speed = parse_wind_spoken(wx["wind"])
        preferred = self.preferred_runway_for_wind(from_deg, speed)
        self.set_active_runway(preferred, bump_atis=True)
        if callsign and station:
            return self.maybe_amend_taxi(callsign, station, world, unit_key=unit_key)
        return None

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

    def chart_taxi_path(
        self,
        *,
        world: WorldState | None = None,
        callsign: str | None = None,
        runway: str | None = None,
    ) -> dict[str, Any]:
        """Engine-authorized outbound taxi path for chart highlight (no UI logic).

        Prefers graph pathfinding to the active (or assigned) runway hold-short.
        When ownship geo is available, start from the nearest diagram node.
        Falls back to canned ``to_runway_*`` taxiway names when the graph fails.
        """
        cs = (callsign or "").strip()
        st = self.states.get(cs) if cs else None
        rw = str(runway or (st.runway if st else None) or self.active_runway or "").strip()
        start_node: str | None = None
        if self.taxi_net is not None and world is not None and world.ownship is not None:
            own = world.ownship
            # Match at_hold_short: ignore null-island / unset Export coords.
            if (
                self.taxi_net.geo_bound
                and not (abs(own.lat) < 0.01 and abs(own.lon) < 0.01)
            ):
                start_node = self.taxi_net.nearest_node_latlon(float(own.lat), float(own.lon))

        routed = None
        if self.taxi_net is not None and rw:
            routed = self.taxi_net.route_to_hold_short(
                rw, start=start_node or "apron"
            )

        if routed is not None:
            names = list(routed.taxiway_names) or list(self._route_for_runway(rw))
            return {
                "runway": routed.runway,
                "node_path": list(routed.node_path),
                "taxiway_names": names,
                "hold_short_node": routed.hold_short_node,
                "start_node": routed.start_node,
                "source": "graph",
            }

        canned = list(self._route_for_runway(rw)) if rw else list(self.taxi_out)
        return {
            "runway": rw,
            "node_path": [],
            "taxiway_names": canned,
            "hold_short_node": None,
            "start_node": None,
            "source": "canned",
        }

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

    def reset(self) -> None:
        """Clear all pilot ATC phases / clearances for a respawn or retry."""
        self.states.clear()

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
        # Wind may flip the ATIS runway before we speak Information.
        self.sync_runway_from_weather(world)
        wx = weather_from_world(world, default_wind=self.wind, default_qnh=self.qnh)
        wind = wx["wind"]
        qnh = wx["qnh"]
        temp = wx["temp_c"]
        letter = self.atis_letter
        st.atis_letter = letter
        runway = self.active_runway
        zulu = _zulu_hhmm(
            world.model_time if world is not None else None,
            mission_start_s=(world.mission_start_s if world is not None else None),
        )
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
        # Wind / ATIS runway flip: amend in-progress outbound taxi first.
        amend = self.sync_runway_from_weather(
            world, callsign=cs, station=station, unit_key=unit_key
        )
        if amend is not None and intent.name != IntentName.REQUEST_TAXI_PARKING:
            return amend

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

        if (
            not self._is_arrival(intent)
            and intent.name in {IntentName.REQUEST_TAXI, IntentName.READY}
            and st.phase in {
                "apron",
                "started",
                "push",
                "taxi",
            }
        ):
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

        # Hold short / ready on Ground → authorize Contact|Switch Tower (position-gated).
        if (
            not self._is_arrival(intent)
            and st.phase == "holding"
            and intent.name in {
                IntentName.READY,
                IntentName.REQUEST_TAKEOFF,
                IntentName.LINE_UP,
            }
        ):
            near = self.at_hold_short(world, runway=st.runway)
            if near is False and self.discipline.require_hold_short_position():
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, continue taxi, "
                        f"hold short runway {st.runway}."
                    ),
                )
            return self._tower_handoff_from_ground(cs, st, station, world)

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
            flight_strip.release_sortie(world)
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

    def _tower(
        self,
        intent: Intent,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
        unit_key: str,
    ) -> RadioMessage:
        # Holding short / ready → line up (mil) or takeoff (civ can go direct)
        if intent.name == IntentName.LINE_UP or (
            intent.name in {IntentName.READY} and st.phase == "holding" and "hold" in (intent.transcript or "").lower()
        ):
            stale = self._redirect_if_runway_changed(cs, st, station, world)
            if stale is not None:
                return stale
            clr = Clearance(kind="lineup", facility="TOWER", callsign=cs, runway=st.runway)
            st.phase = "lined_up"
            st.last_clearance = clr
            world.add_clearance(unit_key, "TOWER", "lineup", clr.model_dump())
            return self._msg(station, clr)

        if (
            not self._is_arrival(intent)
            and intent.name in {IntentName.REQUEST_TAKEOFF, IntentName.READY}
            and st.phase in {
                "holding",
                "lined_up",
                "taxi",
                "apron",
                "started",
                "push",
            }
        ):
            stale = self._redirect_if_runway_changed(cs, st, station, world)
            if stale is not None:
                return stale
            # Military: prefer line-up first if still holding and they said ready without takeoff
            if (
                self.style == "military"
                and st.phase == "holding"
                and intent.name == IntentName.READY
                and "takeoff" not in (intent.transcript or "").lower()
                and "departure" not in (intent.transcript or "").lower()
            ):
                clr = Clearance(kind="lineup", facility="TOWER", callsign=cs, runway=st.runway)
                st.phase = "lined_up"
                st.last_clearance = clr
                world.add_clearance(unit_key, "TOWER", "lineup", clr.model_dump())
                return self._msg(station, clr)

            wind_txt = f" Wind {self.wind}." if self.wind else ""
            # Airport kind: military → AWACS; civilian → Departure (then Center on IFR ladder).
            lane = handoff_seq.lane_from_airport_kind(self.kind)
            handoff_seq.set_control_lane(world, lane)
            nxt = self._next_handoff("TOWER", context="takeoff", lane=lane)
            next_name = nxt.callsign if nxt else None
            next_freq = nxt.frequency_mhz if nxt else None

            clr = Clearance(
                kind="takeoff",
                facility="TOWER",
                callsign=cs,
                runway=st.runway,
                frequency_mhz=float(next_freq) if next_freq else None,
                text_items={"wind": self.wind, "next": next_name or ""},
            )
            st.phase = "airborne_handoff" if next_name else "airborne"
            st.last_clearance = clr
            world.add_clearance(unit_key, "TOWER", "takeoff", clr.model_dump())

            if next_name and next_freq and nxt is not None:
                verb = "Switch" if self.style == "military" else "Contact"
                fallback = (
                    f"{cs}, {station.callsign}, runway {st.runway}, cleared for takeoff."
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
                        "runway": st.runway,
                        "wind_txt": wind_txt,
                        "next": next_name,
                        "freq": float(next_freq),
                    },
                    must_include=[st.runway, f"{float(next_freq):.3f}", next_name],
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
            return msg

        if self._is_arrival(intent):
            st.phase = "inbound"
            # Recovery must use the live ATIS runway, not the departure assignment.
            st.runway = self.active_runway
            clr = Clearance(kind="landing", facility="TOWER", callsign=cs, runway=st.runway)
            st.last_clearance = clr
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
            return msg

        if intent.name == IntentName.RUNWAY_VACATED:
            st.phase = "landed"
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

    def _redirect_if_runway_changed(
        self,
        cs: str,
        st: PilotATCState,
        station: Station,
        world: WorldState,
    ) -> RadioMessage | None:
        """Hold takeoff when ATIS flipped after taxi; send the jet back to Ground."""
        if st.phase in {"apron", "started", "push"}:
            st.runway = self.active_runway
            return None
        if not st.runway or st.runway == self.active_runway:
            return None
        if st.phase not in {"taxi", "holding", "lined_up"}:
            return None
        gnd = handoff_seq.resolve(
            self.stations, "GROUND", airport_icao=self.airport_icao
        )
        verb = "Switch" if self.style == "military" else "Contact"
        if gnd:
            text = (
                f"{cs}, {station.callsign}, runway change, runway {self.active_runway}, "
                f"{verb.lower()} {gnd.callsign} {gnd.frequency_mhz:.3f} for amended taxi."
            )
            handoff_seq.arm_pending(world, gnd, from_facility="TOWER")
        else:
            text = (
                f"{cs}, {station.callsign}, runway change, runway {self.active_runway}, "
                f"contact ground for amended taxi."
            )
        return RadioMessage(facility=station.callsign, callsign=cs, text=text)

    @staticmethod
    def _is_arrival(intent: Intent) -> bool:
        """Arrival call. Must not be authorized as taxi-out or takeoff.

        A new tower contact defaults to phase ``apron``. "Inbound" and "visual"
        used to share the departure READY intent, so the first arrival call was
        cleared for takeoff.
        """
        if intent.name in {IntentName.REQUEST_LANDING, IntentName.FIELD_IN_SIGHT}:
            return True
        if intent.slots.get("ip_inbound"):
            return True
        # Only READY is ambiguous with departure. Taxi/takeoff intents stay departures.
        if intent.name != IntentName.READY:
            return False
        lower = (intent.transcript or "").lower()
        if "takeoff" in lower or "take off" in lower or "departure" in lower:
            return False
        return "inbound" in lower or "visual" in lower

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
