"""Fetch a full UTC day of arrivals and departures for LHBP and LHDC.

OpenSky batch-processes flights overnight, so the default day is *yesterday* (UTC).
Each (airport, direction) is written to
``data/raw/airport_flights/date=YYYY-MM-DD/<AIRPORT>_<direction>.parquet``; an empty file is
written when there were no flights, so reruns can skip work that is already done.

Usage:
    uv run python -m ingest.fetch_airport_flights [--date YYYY-MM-DD] [--force]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from ingest.config import AIRPORT_FLIGHTS_DIR, AIRPORTS, load_credentials
from ingest.logging_setup import setup_logging
from ingest.opensky_client import (
    FlightKind,
    OpenSkyAuthError,
    OpenSkyClient,
    OpenSkyError,
    OpenSkyRateLimited,
)
from ingest.schemas import flights_to_table
from ingest.storage import write_parquet

log = logging.getLogger("ingest.fetch_airport_flights")

DIRECTIONS: tuple[FlightKind, ...] = ("arrival", "departure")


def day_window(day: date) -> tuple[int, int]:
    """Return (begin, end) Unix seconds covering one UTC calendar day (a single partition)."""
    begin = datetime.combine(day, time.min, tzinfo=UTC)
    end = begin + timedelta(days=1) - timedelta(seconds=1)
    return int(begin.timestamp()), int(end.timestamp())


def fetch_day(
    client: OpenSkyClient,
    day: date,
    out_dir: Path,
    airports: tuple[str, ...] = AIRPORTS,
    *,
    force: bool = False,
) -> dict[str, int]:
    """Fetch and store all (airport, direction) combinations for one day.

    Returns:
        Mapping of ``"<AIRPORT>_<direction>"`` to number of flights written. Combinations that
        failed or were skipped are absent.
    """
    begin, end = day_window(day)
    partition = out_dir / f"date={day.isoformat()}"
    written: dict[str, int] = {}
    for airport in airports:
        for direction in DIRECTIONS:
            key = f"{airport}_{direction}"
            path = partition / f"{key}.parquet"
            if path.exists() and not force:
                log.info("already fetched, skipping", extra={"file": str(path)})
                continue
            try:
                flights = client.get_flights(direction, airport, begin, end)
            except OpenSkyRateLimited:
                log.warning("credits exhausted, stopping", extra={"remaining_key": key})
                return written
            except OpenSkyAuthError:
                raise
            except OpenSkyError as exc:
                log.warning("fetch failed, continuing", extra={"key": key, "error": str(exc)})
                continue
            table = flights_to_table(flights, airport, direction, datetime.now(tz=UTC))
            write_parquet(table, path)
            written[key] = table.num_rows
            log.info(
                "airport flights stored",
                extra={"key": key, "day": day.isoformat(), "flights": table.num_rows},
            )
    return written


def main(argv: list[str] | None = None) -> int:
    """Run the job. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=datetime.now(tz=UTC).date() - timedelta(days=1),
        help="UTC day to fetch (default: yesterday).",
    )
    parser.add_argument("--out-dir", type=Path, default=AIRPORT_FLIGHTS_DIR)
    parser.add_argument("--force", action="store_true", help="Refetch files that already exist.")
    args = parser.parse_args(argv)
    setup_logging()

    credentials = load_credentials()
    if credentials is None:
        log.warning("no OpenSky credentials found, using anonymous access")

    try:
        with OpenSkyClient(credentials) as client:
            fetch_day(client, args.date, args.out_dir, force=args.force)
    except OpenSkyAuthError as exc:
        log.error("OpenSky authentication failed, skipping this run", extra={"error": str(exc)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
