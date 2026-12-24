from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from atc.engine import ATCEngine
from awacs.engine import AWACSEngine
from bridge.ingest import TelemetryFrame
from data.loader import load_theater
from dtc.aircraft import get_aircraft
from dtc.export import A10
from ifr.planner import IFREngine, IFRPlanner
from jtac.engine import JTACEngine
from kneeboard.publisher import KneeboardPublisher
from radio.discipline import RadioDiscipline
from radio import strip as flight_strip
from radio.router import RadioRouter, Station
from speech.asr import DEFAULT_ASR_ENGINE, build_asr, normalize_asr_engine
from speech.pipeline import SpeechPipeline
from speech.tts import LocalTTS
from world.state import Ownship, WorldState, _haversine_nm

log = logging.getLogger("dcs_atc.platform")


def sortie_restarted(
    prev_mission: str | None,
    prev_model_time: float,
    frame: TelemetryFrame,
) -> bool:
    """True when DCS loaded a different mission or retried the current one.

    A long-running session keeps ATC phase and the flight strip until something
    clears them. Retry rewinds ``LoGetModelTime`` and keeps the mission name;
    loading another sortie changes the name. Either one must drop the previous
    flight or the next Ground call is still the old phase ("say intentions")
    or is blocked as the wrong airport.
    """
    name = str(frame.mission_name).strip() if frame.mission_name else ""
    prev = (prev_mission or "").strip()
    if name and prev and name != prev:
        return True
    try:
        model_time = float(frame.model_time)
    except (TypeError, ValueError):
        return False
    return prev_model_time > 15.0 and model_time + 5.0 < prev_model_time


# Fastest DCS jets are well under this. Used only to size a teleport gate.
_MAX_PLAUSIBLE_KT = 900.0
_MIN_TELEPORT_NM = 2.0
_TOUCHDOWN_JUMP_NM = 0.35
_TOUCHDOWN_ALT_DROP_FT = 800.0


def _valid_fix(lat: float, lon: float) -> bool:
    return abs(lat) > 0.01 or abs(lon) > 0.01


def ownship_respawned(
    prev: Ownship | None,
    current: Ownship | None,
    prev_model_time: float,
    model_time: float,
) -> bool:
    """True when Export teleports the jet, as DCS does on respawn or a slot change.

    Mission retry rewinds the clock and is handled separately. Respawn keeps the
    mission name and advancing time, but places the jet back on a ramp. Leaving
    the old taxi/takeoff phase and flight strip makes the next Ground call
    "say intentions" or "unable, wrong airport".
    """
    if prev is None or current is None:
        return False
    if not _valid_fix(prev.lat, prev.lon) or not _valid_fix(current.lat, current.lon):
        return False
    try:
        dt = max(0.0, float(model_time) - float(prev_model_time))
    except (TypeError, ValueError):
        dt = 0.0
    jump_nm = _haversine_nm(prev.lat, prev.lon, current.lat, current.lon)
    # 0.2 s frames move << 0.1 nm. A long telemetry gap still cannot cover
    # a Caucasus field-to-field hop at this speed gate.
    allowed_nm = max(_MIN_TELEPORT_NM, dt * (_MAX_PLAUSIBLE_KT / 3600.0) * 2.0)
    if jump_nm > allowed_nm:
        return True
    # Crash then respawn near the same field: airborne → ramp in one frame.
    if (not prev.on_ground) and current.on_ground:
        if jump_nm > _TOUCHDOWN_JUMP_NM:
            return True
        if (prev.alt_ft - current.alt_ft) > _TOUCHDOWN_ALT_DROP_FT:
            return True
    return False


class Platform:
    """Wires theater data, engines, radio router, world state, speech, live kneeboard."""

    def __init__(
        self,
        theater: str = "caucasus",
        enable_asr: bool = False,
        prefer_pocket_tts: bool = False,
        asr_engine: str = DEFAULT_ASR_ENGINE,
        callsign: str = "Viper 11",
        aircraft_id: str = A10,
        dcs_profile: str = "DCS",
        kneeboard: bool = True,
        discipline: RadioDiscipline | str | None = None,
    ) -> None:
        self.theater_name = theater
        self.theater = load_theater(theater)
        self.world = WorldState()
        self.router = RadioRouter()
        self.router.pilot_callsign = callsign
        self.dcs_profile = dcs_profile
        self.mission_name: str | None = None
        self.discipline = RadioDiscipline.from_value(discipline)

        airports = list(self.theater["airports"]["airports"])
        airport_meta = {a["icao"]: a for a in airports}

        stations: list[Station] = []
        for s in self.theater["frequencies"]["stations"]:
            stations.append(
                Station(
                    callsign=s["callsign"],
                    facility=s["facility"],
                    frequency_mhz=float(s["frequency_mhz"]),
                    agency=s["agency"],
                    airport_icao=s.get("icao"),
                )
            )
        self.router.load_stations(stations)

        agencies = self.theater["agencies"]
        aw = agencies["awacs"]
        awacs_name = aw.get("callsign", "Overlord")
        awacs_freq = None
        for s in stations:
            if s.facility.upper() == "AWACS":
                awacs_freq = s.frequency_mhz
                awacs_name = s.callsign
                break

        taxi_nets = (self.theater.get("taxi_networks") or {}).get("airports") or {}
        self.atc_by_icao: dict[str, ATCEngine] = {}
        for a in airports:
            icao = a["icao"]
            rw = a.get("active_runway", "13")
            net = taxi_nets.get(icao) or {}
            taxi_routes = dict(net.get("routes") or a.get("taxi") or {})
            taxi_out = (
                taxi_routes.get(f"to_runway_{rw}")
                or a.get("taxi", {}).get(f"to_runway_{rw}")
                or next(iter([v for k, v in taxi_routes.items() if k.startswith("to_runway")]), None)
                or ["Alpha"]
            )
            taxi_in = taxi_routes.get("to_parking") or a.get("taxi", {}).get("to_parking") or ["Alpha"]
            headings = {
                str(r["id"]): float(r.get("heading") or 0.0) for r in (a.get("runways") or []) if r.get("id")
            }
            lengths_ft = {
                str(r["id"]): float(r.get("length_ft") or 0.0)
                for r in (a.get("runways") or [])
                if r.get("id")
            }
            dep_name, dep_freq = None, None
            tower_name, tower_freq = None, None
            for s in stations:
                if (s.airport_icao or "") != icao:
                    continue
                fac = s.facility.upper()
                if fac == "DEPARTURE":
                    dep_name, dep_freq = s.callsign, s.frequency_mhz
                if fac == "TOWER":
                    tower_name, tower_freq = s.callsign, s.frequency_mhz
            apt_lat = a.get("lat")
            apt_lon = a.get("lon")
            self.atc_by_icao[icao] = ATCEngine(
                airport_icao=icao,
                airport_name=a["name"],
                kind=str(a.get("kind") or "civilian"),
                active_runway=rw,
                taxi_out=list(taxi_out),
                taxi_in=list(taxi_in),
                taxi_routes=taxi_routes,
                taxi_network=net or None,
                runway_headings=headings,
                runway_lengths_ft=lengths_ft,
                wind=f"{int(a.get('runways', [{}])[0].get('heading', 130))} at 6",
                tower_name=tower_name,
                tower_freq=tower_freq,
                dep_name=dep_name,
                dep_freq=dep_freq,
                awacs_name=awacs_name,
                awacs_freq=awacs_freq,
                stations=stations,
                airport_lat=float(apt_lat) if apt_lat is not None else None,
                airport_lon=float(apt_lon) if apt_lon is not None else None,
                discipline=self.discipline,
            )

        # Back-compat alias (Batumi)
        self.atc = self.atc_by_icao.get("UGSB") or next(iter(self.atc_by_icao.values()))

        self.ifr = IFREngine(
            IFRPlanner(self.theater["navdata"]),
            default_origin="UGSB",
            stations=stations,
            airport_meta=airport_meta,
            discipline=self.discipline,
        )
        jt = agencies["jtac"]
        jtac_freq = None
        for s in stations:
            if s.facility.upper() in {"JTAC", "JTAC_TERMINAL"} or s.callsign.lower() == str(jt.get("terminal_callsign", "")).lower():
                jtac_freq = s.frequency_mhz
                break
        if jtac_freq is None:
            for s in stations:
                if "pointer" in s.callsign.lower() or s.agency == "jtac":
                    jtac_freq = s.frequency_mhz
                    break

        self.awacs = AWACSEngine(
            callsign=aw["callsign"],
            bullseye=(aw["bullseye"]["lat"], aw["bullseye"]["lon"]),
            coalition_id=aw.get("coalition_id", 2),
            jtac_callsign=jt.get("terminal_callsign", "Pointer"),
            jtac_freq_mhz=float(jtac_freq or 138.05),
            aircraft_id=aircraft_id,
            stations=stations,
            recovery_icao="UGSB",
            discipline=self.discipline,
        )

        jet = get_aircraft(aircraft_id) or {
            "id": aircraft_id,
            "name": aircraft_id,
        }
        self.kneeboard = KneeboardPublisher(
            aircraft_id=str(jet["id"]),
            aircraft_name=str(jet.get("name") or jet["id"]),
            profile=dcs_profile,
            enabled=kneeboard,
            also_local=Path("exports") / "kneeboard",
        )

        ip = jt.get("ip") or {}
        self.jtac = JTACEngine(
            tasking_callsign=jt["tasking_callsign"],
            terminal_callsign=jt["terminal_callsign"],
            friendly_coalition=jt.get("friendly_coalition", 2),
            ip_name=jt.get("ip_name", "IP"),
            ip_lat=ip.get("lat") if isinstance(ip, dict) else None,
            ip_lon=ip.get("lon") if isinstance(ip, dict) else None,
            mark=jt.get("mark", "no mark"),
            laser_code=jt.get("laser_code"),
            kneeboard=self.kneeboard if kneeboard else None,
            observer_radius_nm=float(jt.get("observer_radius_nm", 3.0)),
        )
        if kneeboard:
            self.kneeboard.seed_blank(
                callsign=callsign,
                tasking=jt["tasking_callsign"],
                terminal=jt["terminal_callsign"],
            )
            # Do not publish a Batumi taxi chart until a real field is tuned / nearest.

        def atc_handler(intent, world, station):
            cs = intent.callsign or callsign
            decision = flight_strip.validate_station(world, station, self.discipline)
            if decision in {
                flight_strip.StripDecision.BLOCK_WRONG_AIRPORT,
                flight_strip.StripDecision.BLOCK_SKIP,
            }:
                return flight_strip.redirect_message(
                    cs,
                    station,
                    world,
                    stations=stations,
                    reason=decision,
                )
            icao = station.airport_icao or "UGSB"
            engine = self.atc_by_icao.get(icao) or self.atc
            st = engine._state(cs)
            if not st.taxi_route:
                st.taxi_route = list(engine.taxi_out)
            if not st.parking_route:
                st.parking_route = list(engine.taxi_in)
            msg = engine.handle(intent, world, station)
            if msg is not None:
                # Parking calls release_sortie; do not rebind strip after end-of-sortie.
                if engine._state(cs).phase != "parking":
                    flight_strip.bind_contact(world, station)
            return msg

        self.router.register_handler("atc", atc_handler)
        self.router.register_handler("ifr", self.ifr.handle)
        self.router.register_handler("awacs", self.awacs.handle)
        self.router.register_handler("jtac", self.jtac.handle)

        self.enable_asr = enable_asr
        self.prefer_pocket_tts = prefer_pocket_tts
        self.asr_engine = normalize_asr_engine(asr_engine)
        self.speech = SpeechPipeline(
            router=self.router,
            world=self.world,
            asr=build_asr(engine=self.asr_engine, enabled=enable_asr),
            tts=LocalTTS(prefer_pocket=prefer_pocket_tts),
            discipline=self.discipline,
        )

    def configure_speech(
        self,
        *,
        enable_asr: bool | None = None,
        prefer_pocket_tts: bool | None = None,
        asr_engine: str | None = None,
    ) -> None:
        if enable_asr is not None:
            self.enable_asr = enable_asr
        if prefer_pocket_tts is not None:
            self.prefer_pocket_tts = prefer_pocket_tts
        if asr_engine is not None:
            self.asr_engine = normalize_asr_engine(asr_engine)
        self.speech = SpeechPipeline(
            router=self.router,
            world=self.world,
            asr=build_asr(engine=self.asr_engine, enabled=self.enable_asr),
            tts=LocalTTS(prefer_pocket=self.prefer_pocket_tts),
            discipline=self.discipline,
        )

    def set_discipline(self, mode: str | RadioDiscipline) -> None:
        self.discipline = RadioDiscipline.from_value(mode)
        for eng in self.atc_by_icao.values():
            eng.discipline = self.discipline
        self.ifr.discipline = self.discipline
        self.awacs.discipline = self.discipline
        self.awacs.aircraft_id = getattr(self.kneeboard, "aircraft_id", self.awacs.aircraft_id)
        self.configure_speech()
        if self.enable_asr or self.prefer_pocket_tts:
            try:
                self.speech.warm()
            except Exception:
                pass

    def ingest_frame(self, frame: TelemetryFrame) -> bool:
        """Apply telemetry. Clear the sortie when the mission restarts.

        Returns True when procedural state was reset.
        """
        prev_mission = self.world.mission_name
        prev_time = self.world.model_time
        prev_own = self.world.ownship
        prev_fix = None
        if prev_own is not None:
            prev_fix = Ownship(
                unit_key=prev_own.unit_key,
                callsign=prev_own.callsign,
                lat=prev_own.lat,
                lon=prev_own.lon,
                alt_ft=prev_own.alt_ft,
                on_ground=prev_own.on_ground,
            )
        restarted = sortie_restarted(prev_mission, prev_time, frame)
        self.world.apply_frame(frame)
        # Wind-driven ATIS runway flip (silent); mid-taxi amend phrases on Ground TX.
        for eng in self.atc_by_icao.values():
            eng.sync_runway_from_weather(self.world)
        respawned = ownship_respawned(
            prev_fix,
            self.world.ownship,
            prev_time,
            frame.model_time,
        )
        if not restarted and not respawned:
            return False
        log.info(
            "sortie reset reason=%s prev=%s t=%.1f now=%s t=%.1f — clearing sortie",
            "mission_restart" if restarted else "respawn",
            prev_mission,
            prev_time,
            frame.mission_name,
            frame.model_time,
        )
        self.reset_sortie(keep_picture=True)
        return True

    def reset_sortie(self, *, keep_picture: bool = True) -> None:
        """Clear ATC/AWACS/JTAC/IFR procedural state for respawn or a fresh try."""
        for eng in self.atc_by_icao.values():
            eng.reset()
        self.awacs.director.reset()
        self.jtac.reset()
        self.ifr.reset()
        self.world.reset_session(keep_picture=keep_picture)

    def set_aircraft(self, aircraft_id: str, profile: str | None = None) -> None:
        jet = get_aircraft(aircraft_id) or {"id": aircraft_id, "name": aircraft_id}
        new_id = str(jet["id"])
        new_profile = profile or self.dcs_profile
        # COM switches and other configure calls hit this with the same jet.
        # Reseeding then overwrites the live 9-line with "WAITING FOR 9-LINE".
        changed = (
            self.kneeboard.aircraft_id != new_id or self.kneeboard.profile != new_profile
        )
        self.kneeboard.configure(
            aircraft_id=new_id,
            aircraft_name=str(jet.get("name") or jet["id"]),
            profile=new_profile,
        )
        self.dcs_profile = new_profile
        # Check-in scoring uses this id for role. Leaving the session default
        # (A-10C II) tasks an AA fighter as CAS whenever a JTAC pair is up.
        self.awacs.aircraft_id = new_id
        if not changed:
            return
        self.kneeboard.seed_blank(
            callsign=self.router.pilot_callsign,
            tasking=self.jtac.tasking_callsign,
            terminal=self.jtac.terminal_callsign,
        )
        icao = self.kneeboard.last_taxi_icao or "UGSB"
        self.publish_taxi_for_icao(icao, force=True)

    def publish_taxi_for_icao(self, icao: str | None, *, force: bool = False) -> list:
        from data.loader import safe_icao

        key = safe_icao(icao)
        if not key or not self.kneeboard.enabled:
            return []
        if not force and self.kneeboard.last_taxi_icao == key and self.kneeboard.last_taxi_paths:
            return list(self.kneeboard.last_taxi_paths)
        nets = (self.theater.get("taxi_networks") or {}).get("airports") or {}
        net = nets.get(key)
        if not net:
            return []
        return self.kneeboard.publish_taxi_chart(net)

    def set_tuned_freq(self, freq_mhz: float) -> None:
        station = self.router.station_for_freq(freq_mhz)
        if station and station.airport_icao:
            self.publish_taxi_for_icao(station.airport_icao)
        # Never invent a lat/lon (old path planted Batumi). Position comes from Export only.
        if self.world.ownship:
            self.world.ownship.freq_mhz = freq_mhz

    def airport_catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "icao": a["icao"],
                "name": a["name"],
                "kind": a.get("kind", "civilian"),
                "airspace": a.get("airspace")
                or ("military" if a.get("kind") == "military" else "class_d"),
                "lat": a["lat"],
                "lon": a["lon"],
                "active_runway": a.get("active_runway"),
            }
            for a in self.theater["airports"]["airports"]
        ]
