"""Plotly figures and colour palette for the dashboard.

Every builder returns ``None`` when there is nothing to plot, so the caller can show an
empty-state message instead of a blank axis.

Colours are the dark-mode steps of a validated categorical palette (checked for colour-vision
deficiency on all pairs against a dark surface). Only three hues carry identity at once; the
rest (ground phase, "other" airlines) are neutral grey.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

# --- palette (dark surface) -------------------------------------------------------------------
SERIES = ("#338ced", "#e76624", "#00a888")  # blue, orange, aqua
NEUTRAL = "#8a8a8a"
SURFACE = "#191919"
PAGE = "#0b0b0b"
INK = "#efefef"
INK_2 = "#9c9c9c"
GRID = "#303030"
AXIS = "#474747"

PHASE_COLORS: dict[str, str] = {
    "cruise": SERIES[0],
    "climb": SERIES[1],
    "descent": SERIES[2],
    "ground": NEUTRAL,
}
PHASE_ORDER = ("climb", "cruise", "descent")

CATEGORY_LABELS: dict[str, str] = {
    "widebody": "Widebody",
    "narrowbody": "Narrowbody",
    "regional": "Regional",
    "ga": "General aviation",
    "helicopter": "Helicopter",
    "other": "Other",
    "unknown": "Unknown",
}

# Sequential blue ramp, low -> high, for magnitude on a dark surface (low recedes into the map).
SEQUENTIAL = ("#0f4a96", "#1b64be", "#257de0", "#519ced", "#84b9f3", "#cce3fd")

TEMPLATE_NAME = "skywatch_dark"


def _register_template() -> None:
    """Register a recessive dark Plotly template: hairline grid, secondary-ink axes."""
    base = pio.templates["plotly_dark"]
    template = go.layout.Template(base)
    template.layout.update(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": 'system-ui, -apple-system, "Segoe UI", sans-serif', "color": INK_2},
        colorway=[*SERIES, NEUTRAL],
        margin={"l": 8, "r": 8, "t": 36, "b": 8},
        hoverlabel={"bgcolor": SURFACE, "bordercolor": AXIS, "font": {"color": INK}},
        # Legend on its own row between the title and the plot (see _base), left-aligned so it
        # stays clear of the Plotly toolbar in the top-right corner.
        legend={
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.0,
            "xanchor": "left",
            "x": 0,
            "title": None,
            "traceorder": "normal",
        },
        bargap=0.25,
    )
    axis = {"gridcolor": GRID, "linecolor": AXIS, "zerolinecolor": AXIS, "title": {"standoff": 8}}
    template.layout.xaxis.update(axis)
    template.layout.yaxis.update(axis)
    pio.templates[TEMPLATE_NAME] = template


_register_template()


def _base(fig: go.Figure, title: str, height: int = 320) -> go.Figure:
    """Apply the shared template, title and height; make room for a legend row if needed."""
    has_legend = len(fig.data) > 1
    fig.update_layout(
        template=TEMPLATE_NAME,
        title={
            "text": title,
            "font": {"size": 14, "color": INK},
            "x": 0,
            "xanchor": "left",
            "y": 1,
            "yanchor": "top",
            "yref": "container",
            "pad": {"t": 10},
        },
        height=height,
        margin={"t": 72 if has_legend else 40},
    )
    return fig


def _bar_marker(color: str) -> dict:
    """Bar marker with a surface-coloured 2px gap between adjacent bars."""
    return {"color": color, "line": {"color": SURFACE, "width": 2}, "cornerradius": 4}


def hourly_traffic(hourly: pd.DataFrame) -> go.Figure | None:
    """Flights over Hungary per local hour across the selected range."""
    if hourly.empty:
        return None
    df = hourly.copy()
    df["ts"] = pd.to_datetime(df["date_local"]) + pd.to_timedelta(df["hour_local"], unit="h")
    df = df.sort_values("ts")
    fig = go.Figure(
        go.Bar(
            x=df["ts"],
            y=df["flights"],
            marker=_bar_marker(SERIES[0]),
            customdata=df[["aircraft", "avg_altitude_ft"]],
            hovertemplate=(
                "%{x|%a %d %b, %H:00}<br><b>%{y:,} flights</b><br>"
                "%{customdata[0]:,} aircraft · avg %{customdata[1]:,.0f} ft<extra></extra>"
            ),
        )
    )
    # Hour-wide bars and an hour-aligned axis, so a short recording doesn't zoom to milliseconds.
    fig.update_traces(width=3_600_000 * 0.85)
    span = (df["ts"].max() - df["ts"].min()) / pd.Timedelta(hours=1)
    fig.update_xaxes(
        title=None,
        type="date",
        range=[df["ts"].min() - pd.Timedelta(hours=1), df["ts"].max() + pd.Timedelta(hours=1)],
        dtick=3_600_000 * max(1, int(span // 8) + 1),
        tickformat="%H:%M\n%d %b",
    )
    fig.update_yaxes(title="Flights", rangemode="tozero")
    return _base(fig, "Flights over Hungary per hour (Budapest time)")


def airline_share(airlines: pd.DataFrame, top_n: int = 12) -> go.Figure | None:
    """Ranked horizontal bars: flights per airline over the selected range."""
    if airlines.empty:
        return None
    totals = (
        airlines.groupby("airline_name", as_index=False)["flights"]
        .sum()
        .sort_values("flights", ascending=False)
    )
    total = totals["flights"].sum()
    top = totals.head(top_n).iloc[::-1]
    fig = go.Figure(
        go.Bar(
            x=top["flights"],
            y=top["airline_name"],
            orientation="h",
            marker=_bar_marker(SERIES[0]),
            text=[f"{v / total:.0%}" for v in top["flights"]],
            textposition="outside",
            textfont={"color": INK_2},
            cliponaxis=False,
            hovertemplate="<b>%{y}</b><br>%{x:,} flights<extra></extra>",
        )
    )
    fig.update_xaxes(title="Flights", rangemode="tozero")
    fig.update_yaxes(title=None)
    return _base(fig, f"Top {min(top_n, len(totals))} airlines by flights", height=380)


def airport_trend(daily: pd.DataFrame, airport: str) -> go.Figure | None:
    """Daily arrivals and departures for one airport (two series, one axis)."""
    df = (
        daily.loc[daily["airport"] == airport].sort_values("date_utc") if not daily.empty else daily
    )
    if df.empty:
        return None
    fig = go.Figure()
    for i, (col, name) in enumerate((("arrivals", "Arrivals"), ("departures", "Departures"))):
        fig.add_trace(
            go.Scatter(
                x=df["date_utc"],
                y=df[col],
                name=name,
                mode="lines+markers",
                line={"color": SERIES[i], "width": 2},
                marker={"size": 8, "line": {"color": SURFACE, "width": 2}},
                hovertemplate=f"{name}: %{{y:,}}<extra></extra>",
            )
        )
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(title=None, tickformat="%d %b", dtick=86_400_000)
    fig.update_yaxes(title="Flights per day (UTC)", rangemode="tozero")
    return _base(fig, f"{airport}: daily arrivals and departures")


def top_routes(
    routes: pd.DataFrame, airport: str, direction: str, top_n: int = 15
) -> go.Figure | None:
    """Most frequent origins (arrivals) or destinations (departures) for one airport."""
    if routes.empty:
        return None
    df = routes.loc[
        (routes["airport"] == airport)
        & (routes["direction"] == direction)
        & (routes["other_airport"] != "unknown")  # OpenSky could not estimate the other end
    ]
    if df.empty:
        return None
    df = df.assign(
        label=df["other_city"].fillna(df["other_airport"]) + " (" + df["other_airport"] + ")"
    )
    totals = df.groupby("label", as_index=False)["flights"].sum().nlargest(top_n, "flights")
    totals = totals.iloc[::-1]
    word = "origins" if direction == "arrival" else "destinations"
    fig = go.Figure(
        go.Bar(
            x=totals["flights"],
            y=totals["label"],
            orientation="h",
            marker=_bar_marker(SERIES[0] if direction == "arrival" else SERIES[1]),
            hovertemplate="<b>%{y}</b><br>%{x:,} flights<extra></extra>",
        )
    )
    fig.update_xaxes(title="Flights", rangemode="tozero")
    fig.update_yaxes(title=None)
    return _base(fig, f"{airport}: top {word}", height=max(320, 26 * len(totals) + 80))


def category_breakdown(flights: pd.DataFrame) -> go.Figure | None:
    """Flights per aircraft category (single series, ranked)."""
    if flights.empty:
        return None
    labels = (
        flights["aircraft_category"]
        .fillna("unknown")
        .map(lambda c: CATEGORY_LABELS.get(c, c.capitalize()))
    )
    counts = labels.value_counts().iloc[::-1]
    fig = go.Figure(
        go.Bar(
            x=counts.values,
            y=counts.index,
            orientation="h",
            marker=_bar_marker(SERIES[0]),
            hovertemplate="<b>%{y}</b><br>%{x:,} flights<extra></extra>",
        )
    )
    fig.update_xaxes(title="Flights", rangemode="tozero")
    fig.update_yaxes(title=None)
    return _base(fig, "Flights by aircraft category")


def top_types(flights: pd.DataFrame, top_n: int = 12) -> go.Figure | None:
    """Most common aircraft types (flights with a known type only)."""
    if flights.empty:
        return None
    known = flights.dropna(subset=["typecode"])
    if known.empty:
        return None
    names = known["type_name"].fillna(known["typecode"])
    counts = names.value_counts().head(top_n).iloc[::-1]
    fig = go.Figure(
        go.Bar(
            x=counts.values,
            y=counts.index,
            orientation="h",
            marker=_bar_marker(SERIES[0]),
            hovertemplate="<b>%{y}</b><br>%{x:,} flights<extra></extra>",
        )
    )
    fig.update_xaxes(title="Flights", rangemode="tozero")
    fig.update_yaxes(title=None)
    return _base(fig, f"Top {len(counts)} aircraft types", height=380)


def altitude_distribution(alt: pd.DataFrame) -> go.Figure | None:
    """Airborne pings per 1,000 ft band, stacked by flight phase."""
    if alt.empty:
        return None
    df = alt.groupby(["altitude_band_ft", "phase"], as_index=False)["pings"].sum()
    fig = go.Figure()
    for phase in PHASE_ORDER:
        sub = df.loc[df["phase"] == phase]
        if sub.empty:
            continue
        fig.add_trace(
            go.Bar(
                x=sub["pings"],
                y=sub["altitude_band_ft"],
                name=phase.capitalize(),
                orientation="h",
                marker={"color": PHASE_COLORS[phase], "line": {"color": SURFACE, "width": 1}},
                hovertemplate=(
                    f"{phase.capitalize()}<br>%{{y:,}}–%{{customdata:,}} ft: "
                    "<b>%{x:,} pings</b><extra></extra>"
                ),
                customdata=sub["altitude_band_ft"] + 999,
            )
        )
    fig.update_layout(barmode="stack", bargap=0.1)
    fig.update_xaxes(title="Pings (position reports)", rangemode="tozero")
    fig.update_yaxes(title="Altitude (ft)", tickformat=",")
    return _base(fig, "Altitude by flight phase", height=440)
