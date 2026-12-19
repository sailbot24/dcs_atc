from __future__ import annotations

from radio.contracts import Clearance, RadioMessage


def speak_clearance(
    facility_callsign: str,
    clearance: Clearance,
    *,
    style: str = "civilian",
) -> str:
    """Render clearance text. style: civilian | military (NATO)."""
    mil = (style or "civilian").lower() in {"military", "mil", "nato"}
    cs = clearance.callsign
    fac = facility_callsign
    kind = clearance.kind

    if kind == "startup":
        if mil:
            return f"{cs}, {fac}, you are cleared to start."
        return f"{cs}, {fac}, startup approved."

    if kind == "pushback":
        if mil:
            return f"{cs}, {fac}, pushback approved, face {clearance.text_items.get('face', 'south')}."
        return f"{cs}, {fac}, pushback approved."

    if kind == "taxi":
        route = ", ".join(clearance.route) if clearance.route else "taxiways"
        if clearance.hold_short and clearance.runway:
            if mil:
                return (
                    f"{cs}, {fac}, taxi to runway {clearance.runway} via {route}, "
                    f"hold short runway {clearance.runway}."
                )
            return f"{cs}, {fac}, taxi via {route}, hold short runway {clearance.runway}."
        if clearance.runway:
            return f"{cs}, {fac}, taxi via {route}, runway {clearance.runway}."
        return f"{cs}, {fac}, taxi via {route}."

    if kind == "taxi_amend":
        route = ", ".join(clearance.route) if clearance.route else "taxiways"
        rw = clearance.runway or "runway"
        if mil:
            return (
                f"{cs}, {fac}, amend taxi, runway {rw} via {route}, "
                f"hold short runway {rw}."
            )
        return (
            f"{cs}, {fac}, amend taxi via {route}, hold short runway {rw}."
        )

    if kind == "taxi_parking":
        route = ", ".join(clearance.route) if clearance.route else "apron"
        park = clearance.text_items.get("parking", "parking")
        if mil:
            return f"{cs}, {fac}, taxi to {park} via {route}, report parking."
        return f"{cs}, {fac}, taxi to {park} via {route}."

    if kind == "lineup":
        if mil:
            return f"{cs}, {fac}, runway {clearance.runway}, line up and wait."
        return f"{cs}, {fac}, runway {clearance.runway}, line up and wait."

    if kind == "takeoff":
        wind = clearance.text_items.get("wind", "")
        wind_txt = f" Wind {wind}." if wind else ""
        if mil:
            return f"{cs}, {fac}, runway {clearance.runway}, cleared for takeoff.{wind_txt}"
        return f"{cs}, {fac}, runway {clearance.runway}, cleared for takeoff.{wind_txt}"

    if kind == "landing":
        if mil:
            return f"{cs}, {fac}, runway {clearance.runway}, cleared to land."
        return f"{cs}, {fac}, runway {clearance.runway}, cleared to land."

    if kind == "handoff":
        dest = clearance.text_items.get("next", "next frequency")
        freq = clearance.frequency_mhz
        freq_txt = f" {freq:.3f}" if freq else ""
        if mil:
            return f"{cs}, {fac}, switch {dest}{freq_txt}."
        return f"{cs}, {fac}, contact {dest}{freq_txt}."

    if kind == "ifr":
        route = " ".join(clearance.route) if clearance.route else "as filed"
        dest = clearance.text_items.get("dest", "destination")
        sid = clearance.text_items.get("sid")
        parts = [f"{cs}, {fac}, cleared to {dest}"]
        if sid:
            parts.append(f"via {sid} then {route}")
        else:
            parts.append(f"via {route}")
        if clearance.altitude_ft:
            if mil:
                parts.append(f"climb and maintain flight level {clearance.altitude_ft // 100:03d}")
            else:
                parts.append(f"climb and maintain {clearance.altitude_ft}")
        if clearance.squawk:
            parts.append(f"squawk {clearance.squawk}")
        if clearance.frequency_mhz:
            parts.append(f"departure {clearance.frequency_mhz:.3f}")
        return ", ".join(parts) + "."

    if kind == "departure":
        alt = clearance.altitude_ft
        alt_txt = f", climb and maintain {alt}" if alt else ""
        if mil:
            return f"{cs}, {fac}, radar contact{alt_txt}, continue as cleared."
        return f"{cs}, {fac}, radar contact{alt_txt}, proceed as cleared."

    if kind == "approach":
        rw = clearance.runway or "runway"
        typ = clearance.text_items.get("approach", "visual")
        if mil:
            return (
                f"{cs}, {fac}, expect {typ} approach runway {rw}, "
                f"descend at pilot discretion, report field in sight."
            )
        return (
            f"{cs}, {fac}, expect {typ} approach runway {rw}, "
            f"descend at pilot discretion, contact tower when established."
        )

    return f"{cs}, {fac}, roger."


def message_from_clearance(
    facility_callsign: str,
    clearance: Clearance,
    expect_readback: bool = True,
    style: str = "civilian",
) -> RadioMessage:
    return RadioMessage(
        facility=facility_callsign,
        callsign=clearance.callsign,
        text=speak_clearance(facility_callsign, clearance, style=style),
        clearance=clearance,
        expect_readback=expect_readback,
    )
