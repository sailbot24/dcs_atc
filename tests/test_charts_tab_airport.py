"""Charts tab must not treat the dropdown's first option (Batumi) as a pilot pick."""

from __future__ import annotations

from pathlib import Path

_HTML = Path(__file__).resolve().parents[1] / "app" / "static" / "control.html"


def _chart_fn() -> str:
    html = _HTML.read_text()
    start = html.index("function chartIcaoForTab()")
    end = html.index("\n}", start) + 2
    return html[start:end]


def chart_icao_for_tab(*, manual: bool, selected: str | None, nearest: str | None) -> str:
    """Same decision as ``chartIcaoForTab`` in control.html."""
    if manual and selected:
        return selected
    if manual:
        return ""
    return nearest or selected or ""


def test_js_helper_matches_nearest_over_dropdown_default() -> None:
    html = _HTML.read_text()
    tab = html[html.index("function setTab"): html.index("function chartIcaoForTab")]
    assert "chartIcaoForTab()" in tab
    # The <select> defaults to UGSB after the index loads. Do not read that as a pick.
    assert "chartAirport').value" not in tab
    assert "|| 'UGSB'" not in tab
    fn = _chart_fn()
    assert "chartAirport" not in fn
    assert "if (airportSelectManual && selectedMapAirport?.icao) return selectedMapAirport.icao;" in fn
    assert "if (airportSelectManual) return '';" in fn
    assert "mapData?.nearest_airport?.icao" in fn
    assert "mapData?.position?.nearest_icao" in fn
    assert "selectedMapAirport?.icao" in fn
    # Empty first option so a rebuilt <select> is not Batumi before we apply prefer.
    assert '<option value="">Pick a field</option>' in html


def test_nearest_field_wins_until_the_pilot_picks() -> None:
    # Dropdown would already be UGSB. Jet is at Tbilisi. No manual pick.
    assert chart_icao_for_tab(manual=False, selected="UGSB", nearest="UGTB") == "UGTB"
    assert chart_icao_for_tab(manual=False, selected=None, nearest="UGTB") == "UGTB"
    # Map click / chart pick sticks, even if the jet is nearer another field.
    assert chart_icao_for_tab(manual=True, selected="UG27", nearest="UGTB") == "UG27"
    # No fix and no pick: do not invent Batumi.
    assert chart_icao_for_tab(manual=False, selected=None, nearest=None) == ""
    assert chart_icao_for_tab(manual=True, selected=None, nearest="UGTB") == ""
    # Auto-selected rail with no fresher nearest still shows that field.
    assert chart_icao_for_tab(manual=False, selected="UGKO", nearest=None) == "UGKO"
