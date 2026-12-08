"""Locate and load the dbt marts (Parquet) for the dashboard.

Everything here is plain Python/pandas so it can be unit-tested without a Streamlit runtime;
``streamlit_app.py`` wraps the loaders in ``st.cache_data``.

Mart directory resolution, first match wins:
1. ``SKYWATCH_MARTS_DIR`` env var (e.g. a local recording: ``data/local/dev/marts``).
2. ``data/marts`` if ``fct_flights.parquet`` there has rows (the live pipeline output).
3. ``data/sample/marts`` (a fixed sample; the app shows a "Sample mode" banner).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import duckdb
import pandas as pd

log = logging.getLogger("app.data")

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_MARTS_DIR = REPO_ROOT / "data" / "marts"
SAMPLE_MARTS_DIR = REPO_ROOT / "data" / "sample" / "marts"
MARTS_DIR_ENV = "SKYWATCH_MARTS_DIR"

LOCAL_TZ = ZoneInfo("Europe/Budapest")

MARTS: tuple[str, ...] = (
    "fct_flights",
    "mart_hourly_traffic",
    "mart_airline_share",
    "mart_corridors",
    "mart_altitude_distribution",
    "mart_airport_daily",
    "mart_airport_routes",
    "mart_rare_aircraft",
    "mart_flight_paths",
)

# The date column each mart is filtered on. Airport marts use UTC days (OpenSky batch data).
DATE_COLUMNS: dict[str, str] = {
    "fct_flights": "flight_date_local",
    "mart_hourly_traffic": "date_local",
    "mart_airline_share": "date_local",
    "mart_corridors": "date_local",
    "mart_altitude_distribution": "date_local",
    "mart_airport_daily": "date_utc",
    "mart_airport_routes": "date_utc",
    "mart_rare_aircraft": "flight_date_local",
}

SourceMode = Literal["custom", "live", "sample", "none"]


@dataclass(frozen=True)
class MartSource:
    """Where the marts are read from, and why."""

    path: Path
    mode: SourceMode

    @property
    def label(self) -> str:
        """Short human-readable description for the sidebar."""
        return {
            "custom": f"Custom ({self.path.name} via {MARTS_DIR_ENV})",
            "live": "Live pipeline (data/marts)",
            "sample": "Sample data (data/sample/marts)",
            "none": "No data found",
        }[self.mode]


def _parquet_rows(path: Path) -> int:
    """Row count of a Parquet file from its footer, or 0 if it is missing or unreadable."""
    if not path.is_file():
        return 0
    try:
        with duckdb.connect() as con:
            row = con.execute(
                "select coalesce(sum(num_rows), 0) from parquet_file_metadata(?)", [str(path)]
            ).fetchone()
    except duckdb.Error:
        log.warning("unreadable parquet", extra={"path": str(path)})
        return 0
    return int(row[0]) if row else 0


def resolve_marts_dir(
    env: Mapping[str, str] | None = None,
    live_dir: Path = LIVE_MARTS_DIR,
    sample_dir: Path = SAMPLE_MARTS_DIR,
) -> MartSource:
    """Pick the marts directory: env override, then live marts with data, then the sample.

    Args:
        env: Environment mapping (defaults to ``os.environ``).
        live_dir: Directory of the live marts.
        sample_dir: Directory of the sample marts.

    Returns:
        The chosen directory and the mode it was chosen in.
    """
    env = os.environ if env is None else env
    override = env.get(MARTS_DIR_ENV, "").strip()
    if override:
        path = Path(override)
        if not path.is_absolute():
            path = REPO_ROOT / path
        return MartSource(path=path, mode="custom")
    if _parquet_rows(live_dir / "fct_flights.parquet") > 0:
        return MartSource(path=live_dir, mode="live")
    if _parquet_rows(sample_dir / "fct_flights.parquet") > 0:
        return MartSource(path=sample_dir, mode="sample")
    return MartSource(path=live_dir, mode="none")


def mart_version(marts_dir: Path) -> float:
    """Latest modification time among the mart files; used as a cache key."""
    mtimes = [p.stat().st_mtime for p in marts_dir.glob("*.parquet")]
    return max(mtimes, default=0.0)


def load_mart(marts_dir: Path, name: str) -> pd.DataFrame:
    """Read one mart into pandas; an empty frame if the file does not exist.

    Timestamp-with-time-zone columns are converted to Europe/Budapest.

    Args:
        marts_dir: Directory holding ``<name>.parquet``.
        name: Mart name, e.g. ``fct_flights``.

    Returns:
        The mart as a DataFrame.
    """
    path = marts_dir / f"{name}.parquet"
    if not path.is_file():
        log.warning("mart missing", extra={"mart": name, "path": str(path)})
        return pd.DataFrame()
    with duckdb.connect() as con:
        con.execute("set TimeZone = 'UTC'")
        df = con.execute("select * from read_parquet(?)", [str(path)]).df()
    for col in df.columns:
        if isinstance(df[col].dtype, pd.DatetimeTZDtype):
            df[col] = df[col].dt.tz_convert(LOCAL_TZ)
    date_col = DATE_COLUMNS.get(name)
    if date_col and date_col in df.columns:
        df[date_col] = pd.to_datetime(df[date_col]).dt.date
    log.info("mart loaded", extra={"mart": name, "rows": len(df), "dir": str(marts_dir)})
    return df


def available_dates(frames: Mapping[str, pd.DataFrame]) -> list[date]:
    """Sorted distinct dates found in the date columns of the given marts."""
    found: set[date] = set()
    for name, df in frames.items():
        col = DATE_COLUMNS.get(name)
        if col and not df.empty and col in df.columns:
            found.update(d for d in df[col].dropna().unique())
    return sorted(found)


def default_range(dates: list[date], days: int = 7) -> tuple[date, date] | None:
    """The last ``days`` days that have data (clipped to the first date), or None."""
    if not dates:
        return None
    end = dates[-1]
    return max(dates[0], end - timedelta(days=days - 1)), end


def filter_dates(df: pd.DataFrame, column: str, start: date, end: date) -> pd.DataFrame:
    """Rows whose ``column`` date lies in ``[start, end]`` (inclusive)."""
    if df.empty or column not in df.columns:
        return df
    mask = (df[column] >= start) & (df[column] <= end)
    return df.loc[mask]


def day_window_unix(day: date, tz: ZoneInfo = LOCAL_TZ) -> tuple[int, int]:
    """Unix seconds of local midnight at the start of ``day`` and of the next day."""
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return int(start.timestamp()), int(end.timestamp())


def paths_for_day(paths: pd.DataFrame, day: date) -> pd.DataFrame:
    """Flight-path runs that overlap the local calendar ``day``."""
    if paths.empty:
        return paths
    lo, hi = day_window_unix(day)
    first = paths["timestamps"].map(lambda ts: int(ts[0]))
    last = paths["timestamps"].map(lambda ts: int(ts[-1]))
    return paths.loc[(last >= lo) & (first < hi)]


def path_days(paths: pd.DataFrame) -> list[date]:
    """Local dates on which any flight-path run starts, sorted."""
    if paths.empty:
        return []
    starts = pd.to_datetime(paths["timestamps"].map(lambda ts: int(ts[0])), unit="s", utc=True)
    return sorted(set(starts.dt.tz_convert(LOCAL_TZ).dt.date))
