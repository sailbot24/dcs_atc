from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from radio.contracts import Intent, RadioMessage
from world.state import WorldState


@dataclass
class Station:
    callsign: str
    facility: str
    frequency_mhz: float
    agency: str  # atc | ifr | awacs | jtac
    airport_icao: str | None = None


Handler = Callable[[Intent, WorldState, Station], RadioMessage | None]


class RadioRouter:
    """Maps tuned frequency → station → domain handler."""

    def __init__(self) -> None:
        self.stations: list[Station] = []
        self._handlers: dict[str, Handler] = {}
        self.pilot_callsign: str = "Viper 11"

    def register_handler(self, agency: str, handler: Handler) -> None:
        self._handlers[agency] = handler

    def load_stations(self, stations: list[Station]) -> None:
        self.stations = list(stations)

    def station_for_freq(self, freq_mhz: float | None, tolerance: float = 0.025) -> Station | None:
        if freq_mhz is None:
            return None
        best: Station | None = None
        best_err = 1e9
        for s in self.stations:
            err = abs(s.frequency_mhz - freq_mhz)
            if err < best_err and err <= tolerance:
                best = s
                best_err = err
        return best

    def route(
        self,
        intent: Intent,
        world: WorldState,
        freq_mhz: float | None = None,
    ) -> RadioMessage:
        if intent.callsign:
            self.pilot_callsign = intent.callsign
        elif world.ownship:
            self.pilot_callsign = world.ownship.callsign

        freq = freq_mhz
        if freq is None and world.ownship:
            freq = world.ownship.freq_mhz
        station = self.station_for_freq(freq)
        # Only fall back when no freq was provided (text CLI without tune).
        # A tuned-but-unmatched COM must not silently become Batumi Ground.
        if station is None and freq is None and self.stations:
            station = next((s for s in self.stations if s.facility == "GROUND"), self.stations[0])

        if station is None:
            mhz = f"{float(freq):.3f}" if freq is not None else "this frequency"
            return RadioMessage(
                facility="RADIO",
                callsign=self.pilot_callsign,
                text=f"{self.pilot_callsign}, no station on {mhz}.",
            )

        handler = self._handlers.get(station.agency)
        if not handler:
            return RadioMessage(
                facility=station.callsign,
                callsign=self.pilot_callsign,
                text=f"{self.pilot_callsign}, {station.callsign}, unable, agency offline.",
            )

        intent.callsign = self.pilot_callsign
        msg = handler(intent, world, station)
        if msg is None:
            return RadioMessage(
                facility=station.callsign,
                callsign=self.pilot_callsign,
                text=f"{self.pilot_callsign}, {station.callsign}, say again.",
            )
        return msg
