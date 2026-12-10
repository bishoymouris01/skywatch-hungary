"""SkyWatch Hungary: Streamlit dashboard over the dbt marts.

Run from the repo root:  uv run streamlit run app/streamlit_app.py
Point it at another marts folder (e.g. a local recording) with SKYWATCH_MARTS_DIR. Without a local
build in data/marts it reads the hourly marts the pipeline publishes to the repo's `marts` branch
(SKYWATCH_MARTS_URL=off disables that), and falls back to the committed sample.
"""

from __future__ import annotations

import logging
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # Streamlit puts app/ on sys.path, not the repo root.
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import pydeck as pdk  # noqa: E402
import streamlit as st  # noqa: E402
import streamlit.components.v1 as components  # noqa: E402

from app import charts, data, kpis, trips_component  # noqa: E402
from ingest.logging_setup import setup_logging  # noqa: E402

log = logging.getLogger("app")

# Mirrors transform/dbt_project.yml vars (tests/test_app.py checks they stay in sync).
CLIMB_FPM = 500
DESCENT_FPM = -500
SESSION_GAP_MINUTES = 20
MIN_GROUND_MINUTES = 10
AIRPORT_RADIUS_KM = 30
AIRPORT_MAX_ALTITUDE_FT = 8000

st.set_page_config(page_title="SkyWatch Hungary", page_icon="✈️", layout="wide")


@st.cache_resource
def _init_logging() -> bool:
    """Configure JSON logging once per server process."""
    setup_logging()
    return True


@st.cache_data(ttl=900, show_spinner="Checking for new data…")
def remote_marts_dir() -> str | None:
    """Mirror the hourly published marts locally, at most every 15 minutes."""
    url = data.marts_url()
    if url is None:
        return None
    synced = data.sync_remote_marts(url)
    return str(synced) if synced else None


def resolve_source() -> data.MartSource:
    """Local builds first; only without one are the published marts fetched over the network."""
    source = data.resolve_marts_dir()
    if source.mode in {"sample", "none"} and (remote := remote_marts_dir()):
        source = data.resolve_marts_dir(remote_dir=Path(remote))
    return source


@st.cache_data(ttl=600, show_spinner="Loading marts…")
def load_marts(marts_dir: str, version: float) -> dict[str, pd.DataFrame]:
    """Read every mart; ``version`` (latest file mtime) busts the cache on a refresh."""
    log.info("loading marts", extra={"dir": marts_dir, "version": version})
    return {name: data.load_mart(Path(marts_dir), name) for name in data.MARTS}


def show_fig(fig: go.Figure | None, empty: str) -> None:
    """Render a Plotly figure, or an empty-state message when there is nothing to plot."""
    if fig is None:
        st.info(empty, icon=":material/info:")
    else:
        st.plotly_chart(fig, theme=None, config={"displaylogo": False})


def table_view(df: pd.DataFrame, label: str = "Show data") -> None:
    """Collapsible table of the rows behind a chart."""
    if not df.empty:
        with st.expander(label):
            st.dataframe(df, hide_index=True)


def hex_heat_colors(values: pd.Series) -> list[list[int]]:
    """Log-scaled sequential blue for H3 cell counts (low recedes into the dark basemap)."""
    ramp = np.array([trips_component.hex_to_rgb(c) for c in charts.SEQUENTIAL], dtype=float)
    if values.empty:
        return []
    logv = np.log1p(values.to_numpy(dtype=float))
    span = logv.max() - logv.min()
    pos = (logv - logv.min()) / span if span > 0 else np.ones_like(logv)
    idx = pos * (len(ramp) - 1)
    lo = np.floor(idx).astype(int)
    hi = np.minimum(lo + 1, len(ramp) - 1)
    frac = (idx - lo)[:, None]
    rgb = ramp[lo] * (1 - frac) + ramp[hi] * frac
    return [[*map(int, c), 200] for c in rgb.round()]


# --- tabs -------------------------------------------------------------------------------------


def map_tab(paths: pd.DataFrame, airline_ranking: list[str], start: date, end: date) -> None:
    """Animated flight trails for one day."""
    days = [d for d in data.path_days(paths) if start <= d <= end]
    if not days:
        st.info(
            "No flight paths in the selected range. The map keeps the last "
            "7 days of trails, so pick a recent date range.",
            icon=":material/info:",
        )
        return
    c1, c2, c3 = st.columns([1.2, 1.2, 1])
    day = c1.selectbox("Day", days[::-1], format_func=lambda d: d.strftime("%a %d %b %Y"))
    color_by = c2.radio(
        "Colour trails by", ["phase", "airline"], horizontal=True, format_func=str.capitalize
    )
    trail = c3.slider("Trail length (min)", 5, 60, 20, step=5)

    day_paths = data.paths_for_day(paths, day)
    palette = trips_component.airline_colors(airline_ranking)
    trips, t0 = trips_component.build_trips(day_paths, color_by, palette)
    html = trips_component.render_html(
        trips, t0, trips_component.legend_items(color_by, palette), trail_minutes=trail
    )
    components.html(html, height=610)
    st.caption(
        f"{day_paths['flight_id'].nunique():,} flights. Trails join successive position "
        "reports with straight lines, and aircraft markers are interpolated between them. "
        "Drag to pan, right-drag to tilt, and hover a trail for details."
    )
    table_view(
        day_paths.drop_duplicates("flight_id")[
            [
                "callsign",
                "airline_name",
                "type_name",
                "movement_type",
                "max_altitude_ft",
                "avg_ground_speed_kt",
                "first_seen_ts",
            ]
        ].sort_values("first_seen_ts"),
        "Flights on this day",
    )


def heatmap_tab(corridors: pd.DataFrame) -> None:
    """H3 density of airborne positions over the selected range."""
    if corridors.empty:
        st.info("No positions in the selected range.", icon=":material/info:")
        return
    c1, c2 = st.columns(2)
    hungary_only = c1.toggle(
        "Hungary only", value=False, help="The query box also covers parts of the neighbours."
    )
    extrude = c2.toggle("3D columns", value=False)
    df = corridors.loc[corridors["in_hungary"]] if hungary_only else corridors
    cells = (
        df.assign(alt_x_pings=df["avg_altitude_ft"] * df["pings"])
        .groupby("h3_cell", as_index=False)
        .agg(pings=("pings", "sum"), flights=("flights", "sum"), alt_x_pings=("alt_x_pings", "sum"))
    )
    cells["avg_altitude_ft"] = (cells["alt_x_pings"] / cells["pings"]).round(-2)
    cells["color"] = hex_heat_colors(cells["pings"])
    layer = pdk.Layer(
        "H3HexagonLayer",
        cells[["h3_cell", "pings", "flights", "avg_altitude_ft", "color"]],
        get_hexagon="h3_cell",
        get_fill_color="color",
        extruded=extrude,
        get_elevation="pings",
        elevation_scale=40 if extrude else 0,
        pickable=True,
        stroked=False,
        opacity=0.85,
    )
    view = pdk.ViewState(latitude=47.15, longitude=19.4, zoom=6.2, pitch=40 if extrude else 0)
    st.pydeck_chart(
        pdk.Deck(
            layers=[layer],
            initial_view_state=view,
            map_provider="carto",
            map_style=pdk.map_styles.CARTO_DARK,
            tooltip={
                "html": "<b>{pings}</b> position reports<br>{flights} flight-days"
                "<br>avg {avg_altitude_ft} ft",
                "style": {"backgroundColor": charts.SURFACE, "color": charts.INK},
            },
        ),
        height=560,
    )
    st.caption(
        "Airborne position reports per H3 cell (resolution 6, about 36 km² each). The colour "
        "scale is logarithmic, from dark blue (few) to pale blue (many)."
    )
    table_view(cells.drop(columns=["color", "alt_x_pings"]).sort_values("pings", ascending=False))


def overview_tab(marts: dict[str, pd.DataFrame], f: dict[str, pd.DataFrame], day: date) -> None:
    """KPI tiles for the last day in range, then hourly traffic and airline share.

    The tiles read the unfiltered marts so the day-before delta and the 7-day "rarest" window
    work even when the selected range is a single day.
    """
    st.caption(f"Headline numbers for **{day:%A %d %B %Y}**, the last day in the selected range.")
    tiles = kpis.overview_kpis(
        marts["fct_flights"],
        marts["mart_hourly_traffic"],
        marts["mart_airline_share"],
        marts["mart_rare_aircraft"],
        day,
    )
    for row in (tiles[:3], tiles[3:]):
        for col, k in zip(st.columns(3), row, strict=True):
            col.metric(k.label, k.value, k.delta, help=k.help, border=True, delta_color="off")
    left, right = st.columns(2)
    with left:
        show_fig(charts.hourly_traffic(f["mart_hourly_traffic"]), "No hourly traffic in range.")
        table_view(f["mart_hourly_traffic"])
    with right:
        show_fig(charts.airline_share(f["mart_airline_share"]), "No airline data in range.")
        table_view(f["mart_airline_share"])
    rare = f["mart_rare_aircraft"]
    if not rare.empty:
        st.subheader("Rare aircraft", divider="gray")
        st.caption("Curated rarities first, then types seen on two or fewer flights in 30 days.")
        shown = rare.sort_values(["on_rare_list", "first_seen_ts"], ascending=[False, False])
        # Budapest wall-clock time without the "+01:00" suffix.
        shown = shown.assign(first_seen_ts=shown["first_seen_ts"].dt.tz_localize(None))
        st.dataframe(
            shown,
            hide_index=True,
            column_order=[
                "first_seen_ts",
                "type_name",
                "registration",
                "callsign",
                "airline_name",
                "movement_type",
                "rare_reason",
            ],
            column_config={
                "first_seen_ts": st.column_config.DatetimeColumn("Seen", format="D MMM HH:mm"),
                "type_name": "Aircraft type",
                "registration": "Registration",
                "callsign": "Callsign",
                "airline_name": "Airline",
                "movement_type": "Movement",
                "rare_reason": "Why it's rare",
            },
        )


def airports_tab(daily: pd.DataFrame, routes: pd.DataFrame) -> None:
    """Daily trend and top routes for LHBP and LHDC."""
    if daily.empty and routes.empty:
        st.info(
            "No airport data in the selected range. Arrivals and departures come from OpenSky's "
            "batch data, which the daily job fetches the morning after (UTC days).",
            icon=":material/info:",
        )
        return
    c1, c2 = st.columns(2)
    airport = c1.radio(
        "Airport",
        ["LHBP", "LHDC"],
        horizontal=True,
        format_func=lambda a: {"LHBP": "Budapest (LHBP)", "LHDC": "Debrecen (LHDC)"}[a],
    )
    direction = c2.radio(
        "Routes",
        ["arrival", "departure"],
        horizontal=True,
        format_func=lambda d: "Arrivals from" if d == "arrival" else "Departures to",
    )
    left, right = st.columns(2)
    with left:
        show_fig(charts.airport_trend(daily, airport), f"No daily data for {airport} in range.")
        table_view(daily.loc[daily["airport"] == airport] if not daily.empty else daily)
    with right:
        show_fig(
            charts.top_routes(routes, airport, direction), f"No routes for {airport} in range."
        )
    st.caption("Airport days are UTC days. OpenSky publishes this data with about a day's delay.")


def fleet_tab(flights: pd.DataFrame, alt: pd.DataFrame) -> None:
    """Aircraft categories, common types and altitude by phase."""
    over_hu = flights.loc[flights["touched_hungary"]] if not flights.empty else flights
    left, right = st.columns(2)
    with left:
        show_fig(charts.category_breakdown(over_hu), "No flights in range.")
    with right:
        show_fig(charts.top_types(over_hu), "No flights with a known aircraft type in range.")
    show_fig(charts.altitude_distribution(alt), "No airborne positions in range.")
    table_view(alt)
    st.caption(
        "Categories come from OpenSky's aircraft database. Aircraft missing from it count as "
        "*unknown*."
    )


def about_tab(source: data.MartSource, last_seen: pd.Timestamp | None) -> None:
    """Coverage caveats, methodology and credits."""
    updated = f"{last_seen:%d %b %Y %H:%M} Budapest time" if last_seen is not None else "never"
    st.markdown(
        f"""
### What this is
SkyWatch Hungary records every aircraft that OpenSky Network sees over Hungary. A GitHub Actions
job polls the `/states/all` REST endpoint every 10 minutes for the box 45.7–48.6°N,
16.1–22.9°E. The snapshots are stored as Parquet, modelled with **dbt + DuckDB** and shown here.

**Data source:** {source.label} · **latest position:** {updated}

### How flights are built
- A **flight** is a run of pings from one aircraft (ICAO24 address). A new flight starts after
  a gap of more than **{SESSION_GAP_MINUTES} min**, or when the aircraft takes off after at
  least **{MIN_GROUND_MINUTES} min** on the ground.
- **Phase** of each ping: *ground* when the transponder says so; *climb* above
  **+{CLIMB_FPM} ft/min**; *descent* below **{DESCENT_FPM} ft/min**; otherwise *cruise*.
- **Arrivals and departures** at LHBP and LHDC are matched against OpenSky's daily airport data.
  Until that data arrives, a flight seen below {AIRPORT_MAX_ALTITUDE_FT:,} ft within
  {AIRPORT_RADIUS_KM} km of the airport counts as one.
- **Over Hungary** means at least one ping inside a simplified national border polygon. The box
  also covers parts of Austria (including Vienna airport), Slovakia, Ukraine, Romania, Serbia,
  Croatia and Slovenia.
- **Airline** comes from the ICAO prefix of the callsign, or from the registered operator.

### Coverage caveats
- OpenSky relies on volunteer ADS-B receivers. Coverage is good above about 10,000 ft but thin
  near the ground, so low-level and military traffic is under-counted.
- At one snapshot every 10 minutes, a fast overflight that crosses a corner of the box can be
  missed, and trails are straight lines between reports.
- Times are Budapest local time unless marked UTC.

### Credits
Flight data from [The OpenSky Network](https://opensky-network.org), used under its
terms for non-commercial research. Basemap © [CARTO](https://carto.com/attributions),
© [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.
Code under the MIT license.
"""
    )


# --- main -------------------------------------------------------------------------------------


def main() -> None:
    """Build the page."""
    _init_logging()
    source = resolve_source()
    marts = load_marts(str(source.path), data.mart_version(source.path))
    flights_all = marts["fct_flights"]

    st.title("SkyWatch Hungary")
    st.caption("Aircraft over Hungary, recorded from OpenSky every 10 minutes.")
    if source.mode == "sample":
        st.warning(
            "**Sample mode:** the live marts are missing or empty, so this shows a fixed "
            "sample day.",
            icon=":material/science:",
        )
    elif source.mode == "custom":
        st.info(f"Reading marts from `{source.path}`.", icon=":material/folder_open:")
    elif source.mode == "none":
        st.error("No marts found. Run dbt first (see README).", icon=":material/error:")
        return

    dates = data.available_dates(marts)
    rng = data.default_range(dates)
    last_seen = flights_all["last_seen_ts"].max() if not flights_all.empty else None

    with st.sidebar:
        st.header("Filters")
        if rng is None:
            st.caption("No dated rows in the marts.")
            start = end = date.today()
        else:
            picked = st.date_input(
                "Date range",
                value=rng,
                min_value=dates[0],
                max_value=dates[-1],
                format="YYYY-MM-DD",
            )
            start, end = picked if len(picked) == 2 else (picked[0], picked[0])
        st.divider()
        st.caption(f"**Source:** {source.label}")
        if last_seen is not None:
            st.caption(f"**Latest position:** {last_seen:%d %b %H:%M} (Budapest)")
        st.caption("Data: [OpenSky Network](https://opensky-network.org)")

    filtered = {
        name: data.filter_dates(df, data.DATE_COLUMNS[name], start, end)
        if name in data.DATE_COLUMNS
        else df
        for name, df in marts.items()
    }
    airline_ranking = (
        flights_all.loc[flights_all["airline_name"] != kpis.OTHER_AIRLINE, "airline_name"]
        .value_counts()
        .index.tolist()
        if not flights_all.empty
        else []
    )

    tabs = st.tabs(["Map", "Heatmap", "Overview", "Airports", "Fleet", "About"])
    with tabs[0]:
        map_tab(marts["mart_flight_paths"], airline_ranking, start, end)
    with tabs[1]:
        heatmap_tab(filtered["mart_corridors"])
    with tabs[2]:
        overview_tab(marts, filtered, end)
    with tabs[3]:
        airports_tab(filtered["mart_airport_daily"], filtered["mart_airport_routes"])
    with tabs[4]:
        fleet_tab(filtered["fct_flights"], filtered["mart_altitude_distribution"])
    with tabs[5]:
        about_tab(source, last_seen)


main()
