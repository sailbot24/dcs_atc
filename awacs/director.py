from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from jtac.observer import ObserverSite, pick_observer_site
from mission.capability import PilotCapability, merge_capability
from world.state import Track, WorldState, is_neutral_coalition

log = logging.getLogger("dcs_atc.director")


TaskKind = Literal["cap", "cas", "rtb", "hold"]


@dataclass
class MissionTask:
    kind: TaskKind
    callsign: str
    detail: dict[str, Any] = field(default_factory=dict)
    observer_site: ObserverSite | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "callsign": self.callsign,
            "detail": dict(self.detail),
            "observer": None if self.observer_site is None else self.observer_site.as_dict(),
        }


class MissionDirector:
    """Scores air vs ground opportunities against pilot capability."""

    def __init__(
        self,
        *,
        friendly_coalition: int = 2,
        jtac_callsign: str = "Pointer",
        jtac_freq_mhz: float = 138.05,
        observer_radius_nm: float = 3.0,
        bingo_fuel_kg: float = 800.0,
    ) -> None:
        self.friendly_coalition = friendly_coalition
        self.jtac_callsign = jtac_callsign
        self.jtac_freq_mhz = jtac_freq_mhz
        self.observer_radius_nm = observer_radius_nm
        self.bingo_fuel_kg = bingo_fuel_kg
        self.active_task: MissionTask | None = None
        self.last_capability: PilotCapability | None = None

    def reset(self) -> None:
        self.active_task = None
        self.last_capability = None

    def build_capability(
        self,
        world: WorldState,
        *,
        aircraft_id: str | None,
        spoken_slots: dict[str, Any] | None = None,
    ) -> PilotCapability:
        own = world.ownship
        jet_fuel = own.fuel_kg if own else None
        jet_tag = own.weapons_tag if own else None
        jet_detail = list(own.weapons_detail) if own else None
        # Prefer session aircraft id, then ownship type
        ac = aircraft_id or (own.type_name if own else None)
        cap = merge_capability(
            aircraft_id=ac,
            jet_fuel_kg=jet_fuel,
            jet_weapons_tag=jet_tag,
            jet_weapons_detail=jet_detail,
            spoken_slots=spoken_slots,
        )
        self.last_capability = cap
        return cap

    def assign_on_checkin(
        self,
        world: WorldState,
        *,
        callsign: str,
        aircraft_id: str | None = None,
        spoken_slots: dict[str, Any] | None = None,
    ) -> MissionTask:
        cap = self.build_capability(world, aircraft_id=aircraft_id, spoken_slots=spoken_slots)

        if cap.fuel_kg is not None and cap.fuel_kg < self.bingo_fuel_kg:
            task = MissionTask(kind="rtb", callsign=callsign, detail={"reason": "low_fuel", "fuel_kg": cap.fuel_kg})
            self.active_task = task
            log.info("director task=rtb fuel_kg=%.0f bingo=%.0f", cap.fuel_kg, self.bingo_fuel_kg)
            return task

        air = self._best_air_threat(world)
        site = pick_observer_site(
            world,
            friendly_coalition=self.friendly_coalition,
            radius_nm=self.observer_radius_nm,
        )

        air_score = 0.0
        cas_score = 0.0
        if air is not None and world.ownship:
            b = world.braa(world.ownship.lat, world.ownship.lon, air.lat, air.lon)
            rng = float(b["range_nm"])
            air_score = max(0.0, 100.0 - rng)  # closer = higher
            if cap.weapons_tag in {"aa", "mixed"} or cap.role == "fighter":
                air_score += 25.0
            if cap.weapons_tag == "ag" and cap.role == "cas":
                air_score *= 0.45

        if site is not None:
            cas_score = max(0.0, 80.0 - float(site.range_nm) * 5.0)
            if world.ownship:
                to_obs = world.braa(world.ownship.lat, world.ownship.lon, site.observer.lat, site.observer.lon)
                cas_score += max(0.0, 40.0 - float(to_obs["range_nm"]))
            if cap.weapons_tag in {"ag", "mixed", "gun_only"} or cap.role == "cas":
                cas_score += 30.0
            if cap.weapons_tag == "aa" and cap.role == "fighter":
                cas_score *= 0.35
            if cap.playtime_min is not None and cap.playtime_min < 15:
                cas_score *= 0.7  # prefer closer / air or RTB already handled

        log.info(
            "director scores callsign=%s role=%s fuel_kg=%s weapons=%s air=%.1f cas=%.1f",
            callsign,
            cap.role,
            cap.fuel_kg,
            cap.weapons_tag,
            air_score,
            cas_score,
        )

        if air is None and site is None:
            task = MissionTask(kind="hold", callsign=callsign, detail={"reason": "picture_clean"})
            self.active_task = task
            log.info("director task=hold (picture clean)")
            return task

        if cas_score > air_score and site is not None:
            task = MissionTask(
                kind="cas",
                callsign=callsign,
                observer_site=site,
                detail={
                    "jtac": self.jtac_callsign,
                    "jtac_freq": self.jtac_freq_mhz,
                    "target_name": site.target.name,
                    "target_lat": site.target.lat,
                    "target_lon": site.target.lon,
                    "observer_name": site.observer.name,
                },
            )
            self.active_task = task
            log.info(
                "director task=cas target=%s observer=%s jtac=%s freq=%.3f",
                site.target.name,
                site.observer.name,
                self.jtac_callsign,
                self.jtac_freq_mhz,
            )
            return task

        # CAP BRAA is from the fighter. With no Export fix, dropping the
        # hostile here used to make check-in say the picture was clean.
        # Do not invent a bearing from somewhere else.
        if air is None or world.ownship is None:
            reason = "no_ownship" if air is not None else "picture_clean"
            task = MissionTask(kind="hold", callsign=callsign, detail={"reason": reason})
            self.active_task = task
            log.info("director task=hold (%s)", reason)
            return task

        b = world.braa(world.ownship.lat, world.ownship.lon, air.lat, air.lon)
        task = MissionTask(
            kind="cap",
            callsign=callsign,
            detail={
                "bearing": int(round(b["bearing"])) % 360,
                "range_nm": int(round(b["range_nm"])),
                "angels": int(round(air.alt_ft / 1000.0)),
                "aspect": "hot" if abs(((air.heading_deg - b["bearing"] + 180) % 360) - 180) > 90 else "flank",
                "track_id": air.id,
                "track_name": air.name,
            },
        )
        self.active_task = task
        log.info(
            "director task=cap track=%s braa=%03d/%s angels=%s",
            air.name,
            task.detail["bearing"],
            task.detail["range_nm"],
            task.detail["angels"],
        )
        return task

    def _best_air_threat(self, world: WorldState) -> Track | None:
        hostiles: list[Track] = []
        for tr in world.tracks.values():
            if tr.kind != "air" or tr.human:
                continue
            if tr.coalition_id is None or is_neutral_coalition(tr.coalition_id):
                continue
            if int(tr.coalition_id) == int(self.friendly_coalition):
                continue
            if world.ownship and tr.coalition_id == world.ownship.coalition_id:
                continue
            hostiles.append(tr)
        if not hostiles:
            return None
        # Range needs a fighter fix. Still return a hostile so check-in does not
        # call the picture clean when Export has not placed the jet yet.
        if world.ownship is None:
            return hostiles[0]
        o = world.ownship

        def score(tr: Track) -> float:
            return float(world.braa(o.lat, o.lon, tr.lat, tr.lon)["range_nm"])

        return min(hostiles, key=score)
