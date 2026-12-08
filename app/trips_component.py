"""Animated flight map: a deck.gl TripsLayer driven by a small JS loop.

``st.pydeck_chart`` cannot animate ``currentTime``, so the layer is rendered as standalone HTML
(deck.gl + MapLibre from a CDN, CARTO dark-matter basemap, no token) inside
``streamlit.components.v1.html``. Play/pause, the time slider and the speed control run in the
browser, so scrubbing does not re-run the Streamlit script.

Timestamps are sent relative to the first point: deck.gl stores them as 32-bit floats, which
cannot hold Unix seconds (~1.8e9) to better than ~2 minutes.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from app.charts import NEUTRAL, PHASE_COLORS, SERIES

ColorBy = Literal["phase", "airline"]

DECK_JS = "https://cdn.jsdelivr.net/npm/deck.gl@9.0.38/dist.min.js"
MAPLIBRE_JS = "https://cdn.jsdelivr.net/npm/maplibre-gl@4.7.1/dist/maplibre-gl.js"
MAPLIBRE_CSS = "https://cdn.jsdelivr.net/npm/maplibre-gl@4.7.1/dist/maplibre-gl.css"
BASEMAP_STYLE = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json"

HUNGARY_VIEW = {"longitude": 19.4, "latitude": 47.15, "zoom": 6.3, "pitch": 35, "bearing": 0}


def hex_to_rgb(color: str) -> list[int]:
    """``#rrggbb`` -> ``[r, g, b]``."""
    color = color.lstrip("#")
    return [int(color[i : i + 2], 16) for i in (0, 2, 4)]


def airline_colors(airline_ranking: list[str]) -> dict[str, str]:
    """Fixed colours for the three most common airlines; everyone else is neutral.

    The ranking should come from the whole dataset (not the current filter), so an airline
    keeps its colour when the date changes.
    """
    return {name: SERIES[i] for i, name in enumerate(airline_ranking[: len(SERIES)])}


def _clean(value: Any) -> Any:
    """JSON-safe scalar: NaN/None -> None, numpy scalars -> Python."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if hasattr(value, "item"):
        return _clean(value.item())
    return value


def build_trips(
    paths: pd.DataFrame,
    color_by: ColorBy,
    airline_palette: dict[str, str],
) -> tuple[list[dict[str, Any]], int]:
    """Turn ``mart_flight_paths`` rows into the compact JSON the map script consumes.

    Args:
        paths: Rows of ``mart_flight_paths`` (one per same-phase run of a flight).
        color_by: Colour trails by flight phase or by airline.
        airline_palette: Airline name -> hex colour (others get the neutral colour).

    Returns:
        The trip records and the Unix second that relative timestamps count from.
    """
    if paths.empty:
        return [], 0
    t0 = min(int(ts[0]) for ts in paths["timestamps"])
    trips: list[dict[str, Any]] = []
    for row in paths.itertuples(index=False):
        if color_by == "phase":
            color = PHASE_COLORS.get(row.phase, NEUTRAL)
        else:
            color = airline_palette.get(row.airline_name, NEUTRAL)
        trips.append(
            {
                "p": [
                    [round(float(x), 5), round(float(y), 5), round(float(z), 1)]
                    for x, y, z in row.path
                ],
                "t": [int(t) - t0 for t in row.timestamps],
                "c": hex_to_rgb(color),
                "cs": _clean(row.callsign) or row.icao24,
                "al": _clean(row.airline_name),
                "ty": _clean(row.type_name) or _clean(row.typecode),
                "ph": row.phase,
                "alt": _clean(row.max_altitude_ft),
                "spd": _clean(row.avg_ground_speed_kt),
                "mv": _clean(row.movement_type),
            }
        )
    return trips, t0


def legend_items(color_by: ColorBy, airline_palette: dict[str, str]) -> list[tuple[str, str]]:
    """(label, hex) pairs for the map legend."""
    if color_by == "phase":
        return [(p.capitalize(), PHASE_COLORS[p]) for p in ("climb", "cruise", "descent", "ground")]
    return [*airline_palette.items(), ("Other airlines", NEUTRAL)]


def _json_for_script(obj: Any) -> str:
    """JSON that is safe to inline inside a <script> element."""
    return json.dumps(obj, separators=(",", ":")).replace("</", "<\\/")


def render_html(
    trips: list[dict[str, Any]],
    t0: int,
    legend: list[tuple[str, str]],
    trail_minutes: int = 20,
    height: int = 600,
) -> str:
    """HTML for ``components.html``: a loader that opens the map page from a ``blob:`` URL.

    ``components.html`` renders into an ``about:srcdoc`` iframe, whose ``location.origin`` is
    ``"null"``. MapLibre's worker messaging drops every message whose origin differs from
    ``location.origin``, so tiles never finish loading there. A ``blob:`` document created by
    that iframe gets the app's real origin, which matches the worker's.

    Args: see :func:`render_page`.

    Returns:
        A small HTML document embedding the full map page.
    """
    page = render_page(trips, t0, legend, trail_minutes, height)
    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>html,body{margin:0;"
        f"background:#0b0b0b}}iframe{{border:0;width:100%;height:{height}px;display:block}}"
        "</style></head><body><iframe id='map-frame' title='Animated flight map'></iframe>"
        f"<script>const page={_json_for_script(page)};"
        "document.getElementById('map-frame').src="
        "URL.createObjectURL(new Blob([page],{type:'text/html'}));</script></body></html>"
    )


def render_page(
    trips: list[dict[str, Any]],
    t0: int,
    legend: list[tuple[str, str]],
    trail_minutes: int = 20,
    height: int = 600,
) -> str:
    """Standalone HTML page for the animated map.

    Args:
        trips: Records from :func:`build_trips`.
        t0: Unix second that the trips' relative timestamps count from.
        legend: (label, hex colour) pairs shown in the map corner.
        trail_minutes: How long a trail stays visible behind each aircraft.
        height: Pixel height of the map.

    Returns:
        A full HTML document.
    """
    t_end = max((trip["t"][-1] for trip in trips), default=0)
    config = {
        "t0": t0,
        "tEnd": t_end,
        "trail": trail_minutes * 60,
        "view": HUNGARY_VIEW,
        "style": BASEMAP_STYLE,
        "legend": legend,
    }
    return _TEMPLATE.substitute(
        height=height,
        deck_js=DECK_JS,
        maplibre_js=MAPLIBRE_JS,
        maplibre_css=MAPLIBRE_CSS,
        config=_json_for_script(config),
        trips=_json_for_script(trips),
    )


class _Template:
    """Tiny ``$name`` substitution that leaves JS template literals and braces alone."""

    def __init__(self, text: str) -> None:
        self.text = text

    def substitute(self, **values: object) -> str:
        out = self.text
        for key, value in values.items():
            out = out.replace(f"$${key}", str(value))
        return out


_TEMPLATE = _Template((Path(__file__).parent / "trips_map.html").read_text(encoding="utf-8"))
