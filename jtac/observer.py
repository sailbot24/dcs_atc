from __future__ import annotations

from dataclasses import dataclass

from world.state import Track, WorldState, is_neutral_coalition


@dataclass
class ObserverSite:
    """A friendly ground unit that can observe a nearby hostile."""

    observer: Track
    target: Track
    range_nm: float
    bearing_deg: float  # observer → target
    hostile_count: int = 1

    def as_dict(self) -> dict:
        return {
            "observer_id": self.observer.id,
            "observer_name": self.observer.name,
            "observer_lat": self.observer.lat,
            "observer_lon": self.observer.lon,
            "target_id": self.target.id,
            "target_name": self.target.name,
            "target_lat": self.target.lat,
            "target_lon": self.target.lon,
            "range_nm": round(self.range_nm, 2),
            "bearing_deg": int(round(self.bearing_deg)) % 360,
            "hostile_count": self.hostile_count,
        }


def _is_ground(t: Track) -> bool:
    # Kind is assigned from wsType when Export sends it. Do not re-guess from
    # altitude here — that pulled low helicopters back into the CAS target list.
    return t.kind == "ground"


def _ground_tracks(world: WorldState, *, friendly_coalition: int, hostile: bool) -> list[Track]:
    out: list[Track] = []
    for t in world.tracks.values():
        # CoalitionID 0 is neutral (statics, civilians). Not an observer or a target.
        if t.coalition_id is None or is_neutral_coalition(t.coalition_id):
            continue
        if not _is_ground(t):
            continue
        if t.human:
            continue
        is_friend = int(t.coalition_id) == int(friendly_coalition)
        if hostile and is_friend:
            continue
        if (not hostile) and (not is_friend):
            continue
        out.append(t)
    return out


def find_observer_sites(
    world: WorldState,
    *,
    friendly_coalition: int = 2,
    radius_nm: float = 3.0,
) -> list[ObserverSite]:
    """
    Every friendly ground unit with ≥1 hostile inside radius_nm becomes an observer site.
    Target for that site = nearest hostile to the observer.
    """
    friends = _ground_tracks(world, friendly_coalition=friendly_coalition, hostile=False)
    hostiles = _ground_tracks(world, friendly_coalition=friendly_coalition, hostile=True)
    if not friends or not hostiles:
        return []

    sites: list[ObserverSite] = []
    for obs in friends:
        nearby: list[tuple[Track, float, float]] = []
        for tgt in hostiles:
            brg = world.braa(obs.lat, obs.lon, tgt.lat, tgt.lon)
            rng = float(brg["range_nm"])
            if rng <= radius_nm:
                nearby.append((tgt, rng, float(brg["bearing"])))
        if not nearby:
            continue
        tgt, rng, bearing = min(nearby, key=lambda x: x[1])
        sites.append(
            ObserverSite(
                observer=obs,
                target=tgt,
                range_nm=rng,
                bearing_deg=bearing,
                hostile_count=len(nearby),
            )
        )

    # Prefer closest contact; break ties with more hostiles in the bubble
    sites.sort(key=lambda s: (s.range_nm, -s.hostile_count))
    return sites


def pick_observer_site(
    world: WorldState,
    *,
    friendly_coalition: int = 2,
    radius_nm: float = 3.0,
) -> ObserverSite | None:
    sites = find_observer_sites(
        world,
        friendly_coalition=friendly_coalition,
        radius_nm=radius_nm,
    )
    return sites[0] if sites else None
