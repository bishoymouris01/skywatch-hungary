"""Headline numbers for the Overview tab, computed from the marts (pure pandas)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

OTHER_AIRLINE = "Private / other"


@dataclass(frozen=True)
class Kpi:
    """One stat tile: a value, an optional delta and a caption."""

    label: str
    value: str
    delta: str | None = None
    help: str | None = None


def _hungary_flights(flights: pd.DataFrame, day: date) -> pd.DataFrame:
    """Flights on ``day`` (local) with at least one ping inside Hungary's border."""
    if flights.empty:
        return flights
    return flights.loc[(flights["flight_date_local"] == day) & flights["touched_hungary"]]


def flights_kpi(flights: pd.DataFrame, day: date) -> Kpi:
    """Flights over Hungary on ``day``, with the change against the previous day if known."""
    today = len(_hungary_flights(flights, day))
    delta = None
    if not flights.empty and (flights["flight_date_local"] == day - timedelta(days=1)).any():
        delta = (
            f"{today - len(_hungary_flights(flights, day - timedelta(days=1))):+,} vs day before"
        )
    return Kpi(
        "Flights over Hungary", f"{today:,}", delta, "Flights with a ping inside the border."
    )


def overflight_kpi(flights: pd.DataFrame, day: date) -> Kpi:
    """Share of the day's flights that neither landed nor took off in Hungary."""
    day_flights = _hungary_flights(flights, day)
    if day_flights.empty:
        return Kpi("Overflights", "–")
    share = (day_flights["movement_type"] == "overflight").mean()
    return Kpi("Overflights", f"{share:.0%}", help="Crossed without landing or taking off.")


def busiest_hour_kpi(hourly: pd.DataFrame, day: date) -> Kpi:
    """Local hour with the most flights over Hungary on ``day``."""
    rows = hourly.loc[hourly["date_local"] == day] if not hourly.empty else hourly
    if rows.empty:
        return Kpi("Busiest hour", "–")
    top = rows.sort_values(["flights", "hour_local"], ascending=[False, True]).iloc[0]
    hour = int(top["hour_local"])
    return Kpi(
        "Busiest hour",
        f"{hour:02d}:00–{(hour + 1) % 24:02d}:00",
        help=f"{int(top['flights']):,} flights in that hour (Budapest time).",
    )


def top_airline_kpi(airlines: pd.DataFrame, day: date) -> Kpi:
    """Airline with the most flights over Hungary on ``day`` (private/other excluded)."""
    if airlines.empty:
        return Kpi("Top airline", "–")
    rows = airlines.loc[
        (airlines["date_local"] == day) & (airlines["airline_name"] != OTHER_AIRLINE)
    ]
    if rows.empty:
        return Kpi("Top airline", "–")
    top = rows.sort_values(["flights", "airline_name"], ascending=[False, True]).iloc[0]
    return Kpi(
        "Top airline",
        str(top["airline_name"]),
        help=f"{int(top['flights']):,} flights, {top['share_of_day']:.0%} of the day.",
    )


def unique_aircraft_kpi(flights: pd.DataFrame, day: date) -> Kpi:
    """Distinct airframes (ICAO24 addresses) seen over Hungary on ``day``."""
    n = _hungary_flights(flights, day)["icao24"].nunique() if not flights.empty else 0
    return Kpi("Unique aircraft", f"{n:,}")


def rarest_aircraft(rare: pd.DataFrame, day: date, days: int = 7) -> pd.Series | None:
    """The rarest aircraft seen in the ``days`` days up to ``day``.

    Types on the curated rare list come first, then the types seen on fewest flights.
    """
    if rare.empty:
        return None
    window = rare.loc[
        (rare["flight_date_local"] > day - timedelta(days=days))
        & (rare["flight_date_local"] <= day)
    ]
    if window.empty:
        return None
    ranked = window.sort_values(
        ["on_rare_list", "type_flights_30d", "first_seen_ts"], ascending=[False, True, False]
    )
    return ranked.iloc[0]


def rarest_kpi(rare: pd.DataFrame, day: date) -> Kpi:
    """Stat tile for the rarest aircraft of the week."""
    row = rarest_aircraft(rare, day)
    if row is None:
        return Kpi("Rarest this week", "–")
    name = row["type_name"] if isinstance(row["type_name"], str) else row["typecode"]
    ident = next(
        (str(row[c]) for c in ("callsign", "registration") if isinstance(row[c], str) and row[c]),
        str(row["icao24"]),
    )
    return Kpi("Rarest this week", str(name), help=f"{ident}: {row['rare_reason']}")


def overview_kpis(
    flights: pd.DataFrame,
    hourly: pd.DataFrame,
    airlines: pd.DataFrame,
    rare: pd.DataFrame,
    day: date,
) -> list[Kpi]:
    """All six Overview tiles for ``day``, in display order."""
    return [
        flights_kpi(flights, day),
        overflight_kpi(flights, day),
        busiest_hour_kpi(hourly, day),
        top_airline_kpi(airlines, day),
        unique_aircraft_kpi(flights, day),
        rarest_kpi(rare, day),
    ]
