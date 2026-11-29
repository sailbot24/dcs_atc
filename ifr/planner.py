from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from radio.contracts import Clearance, Intent, IntentName, RadioMessage
from radio.phraseology import message_from_clearance
from radio.router import Station
from world.state import WorldState


@dataclass
class RoutePlan:
    origin: str
    dest: str
    waypoints: list[str]
    altitude_ft: int
    mea_ft: int
    sid: str | None = None
    star: str | None = None


@dataclass
class IFRPilotState:
    plan: RoutePlan | None = None
    squawk: str | None = None
    phase: str = "filed"  # filed | cleared | departed | approach | tower
    style: str = "civilian"


class IFRPlanner:
    """Simple airway/direct planner over authored Caucasus navdata."""

    def __init__(self, nav: dict | None = None) -> None:
        self.nav = nav or {}
        self.airports = {a["icao"]: a for a in self.nav.get("airports", [])}
        self.routes = self.nav.get("preferred_routes", {})
        self.next_squawk = 4201

    def plan(self, origin: str, dest: str, requested_alt: int | None = None) -> RoutePlan:
        origin = origin.upper()
        dest = dest.upper()
        key = f"{origin}-{dest}"
        pref = self.routes.get(key) or self.routes.get(key.lower())
        if pref:
            wps = list(pref.get("waypoints", ["DCT"]))
            alt = int(pref.get("altitude_ft", requested_alt or 12000))
            mea = int(pref.get("mea_ft", 8000))
            return RoutePlan(
                origin=origin,
                dest=dest,
                waypoints=wps,
                altitude_ft=max(alt, mea),
                mea_ft=mea,
                sid=pref.get("sid"),
                star=pref.get("star"),
            )
        mea = 8000
        alt = max(requested_alt or 10000, mea)
        return RoutePlan(
            origin=origin,
            dest=dest,
            waypoints=["DCT"],
            altitude_ft=alt,
            mea_ft=mea,
        )

    def allocate_squawk(self) -> str:
        sq = f"{self.next_squawk:04d}"
        self.next_squawk += 1
        if self.next_squawk > 4277:
            self.next_squawk = 4201
        return sq

    def validate_readback_route(self, transcript: str, plan: RoutePlan) -> bool:
        raw = transcript.lower()
        return all(wp.lower() in raw for wp in plan.waypoints if wp != "DCT")


class IFREngine:
    def __init__(
        self,
        planner: IFRPlanner,
        default_origin: str = "UGSB",
        *,
        stations: list[Station] | None = None,
        airport_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self.planner = planner
        self.default_origin = default_origin
        self.stations = list(stations or [])
        self.airport_meta = airport_meta or {}
        self._pilots: dict[str, IFRPilotState] = {}

    def reset(self) -> None:
        self._pilots.clear()

    def _pilot(self, cs: str) -> IFRPilotState:
        if cs not in self._pilots:
            self._pilots[cs] = IFRPilotState()
        return self._pilots[cs]

    def _style_for(self, icao: str | None) -> str:
        meta = self.airport_meta.get((icao or "").upper(), {})
        kind = str(meta.get("kind") or "civilian")
        return "military" if kind == "military" else "civilian"

    def _freq(self, icao: str | None, facility: str) -> tuple[str | None, float | None]:
        icao = (icao or "").upper()
        for s in self.stations:
            if (s.airport_icao or "").upper() == icao and s.facility.upper() == facility.upper():
                return s.callsign, s.frequency_mhz
        return None, None

    def _runway(self, icao: str | None) -> str:
        meta = self.airport_meta.get((icao or "").upper(), {})
        return str(meta.get("active_runway") or "13")

    def handle(self, intent: Intent, world: WorldState, station: Station) -> RadioMessage | None:
        cs = intent.callsign or "Aircraft"
        facility = station.facility.upper()
        unit_key = world.ownship.unit_key if world.ownship else cs
        pilot = self._pilot(cs)
        origin = station.airport_icao or self.default_origin
        style = self._style_for(origin)

        if intent.name == IntentName.REQUEST_IFR_CLEARANCE or (
            facility == "CLEARANCE" and intent.name in {IntentName.UNKNOWN, IntentName.READY, IntentName.REQUEST_IFR_CLEARANCE}
        ):
            dest_name = str(intent.slots.get("dest") or "Kutaisi")
            dest_icao = self._resolve_dest(dest_name)
            plan = self.planner.plan(origin, dest_icao)
            sq = self.planner.allocate_squawk()
            dep_name, dep_freq = self._freq(origin, "DEPARTURE")
            if dep_freq is None:
                dep_name, dep_freq = self._freq(origin, "APPROACH")
            clr = Clearance(
                kind="ifr",
                facility="CLEARANCE",
                callsign=cs,
                route=plan.waypoints,
                altitude_ft=plan.altitude_ft,
                squawk=sq,
                frequency_mhz=dep_freq,
                text_items={
                    "dest": dest_icao,
                    "origin": origin,
                    "sid": plan.sid or "",
                    "dep_name": dep_name or "departure",
                },
            )
            pilot.plan = plan
            pilot.squawk = sq
            pilot.phase = "cleared"
            pilot.style = style
            world.add_clearance(unit_key, "CLEARANCE", "ifr", clr.model_dump())
            msg = message_from_clearance(station.callsign, clr, style=style)
            twr_name, twr_freq = self._freq(origin, "TOWER")
            if twr_name and twr_freq:
                msg.text += f" Contact {twr_name} {twr_freq:.3f} when ready."
            return msg

        if facility == "DEPARTURE" or intent.name == IntentName.RADAR_CONTACT:
            plan = pilot.plan
            alt = plan.altitude_ft if plan else None
            clr = Clearance(
                kind="departure",
                facility="DEPARTURE",
                callsign=cs,
                altitude_ft=alt,
                squawk=pilot.squawk,
            )
            pilot.phase = "departed"
            world.add_clearance(unit_key, "DEPARTURE", "departure", clr.model_dump())
            msg = message_from_clearance(station.callsign, clr, expect_readback=False, style=pilot.style or style)
            dest = plan.dest if plan else None
            app_name, app_freq = self._freq(dest, "APPROACH")
            if app_name and app_freq:
                msg.text += f" Expect {app_name} {app_freq:.3f}."
            return msg

        if facility == "APPROACH" or intent.name == IntentName.FIELD_IN_SIGHT:
            plan = pilot.plan
            dest = plan.dest if plan else (station.airport_icao or self.default_origin)
            rw = self._runway(dest)
            style_dest = self._style_for(dest)
            clr = Clearance(
                kind="approach",
                facility="APPROACH",
                callsign=cs,
                runway=rw,
                text_items={"approach": "visual", "dest": dest},
            )
            pilot.phase = "approach"
            world.add_clearance(unit_key, "APPROACH", "approach", clr.model_dump())
            msg = message_from_clearance(station.callsign, clr, expect_readback=False, style=style_dest)
            twr_name, twr_freq = self._freq(dest, "TOWER")
            if twr_name and twr_freq:
                msg.text += f" Contact {twr_name} {twr_freq:.3f}."
            return msg

        if intent.name == IntentName.READBACK:
            plan = pilot.plan
            if plan and not self.planner.validate_readback_route(intent.transcript, plan):
                return RadioMessage(
                    facility=station.callsign,
                    callsign=cs,
                    text=(
                        f"{cs}, {station.callsign}, readback incorrect, "
                        f"clearance was via {' '.join(plan.waypoints)}."
                    ),
                    expect_readback=True,
                )
            return RadioMessage(
                facility=station.callsign,
                callsign=cs,
                text=f"{cs}, {station.callsign}, readback correct.",
            )

        return RadioMessage(
            facility=station.callsign,
            callsign=cs,
            text=f"{cs}, {station.callsign}, go ahead.",
        )

    def _resolve_dest(self, name: str) -> str:
        n = name.strip().lower()
        mapping = {
            "batumi": "UGSB",
            "kutaisi": "UGKO",
            "senaki": "UGKS",
            "kobuleti": "UGSK",
            "sochi": "URSS",
            "anapa": "URKA",
        }
        if n.upper().startswith("UG") or n.upper().startswith("UR"):
            return n.upper()
        return mapping.get(n, "UGKO")
