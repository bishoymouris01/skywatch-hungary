"""Fetch one /states/all snapshot for the Hungary bounding box and store it as Parquet.

Output: ``data/raw/states/date=YYYY-MM-DD/<unix_time>.parquet``

Designed for a 10-minute schedule (an external cron calling workflow_dispatch): any OpenSky
failure (outage, 429, token error) is logged and the process exits 0 so the next scheduled run
simply tries again.

Usage:
    uv run python -m ingest.fetch_states [--out-dir PATH] [--require-auth]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from ingest.config import HUNGARY_BBOX, STATES_DIR, load_credentials
from ingest.logging_setup import github_annotation, setup_logging
from ingest.opensky_client import (
    OpenSkyAuthError,
    OpenSkyClient,
    OpenSkyError,
    StatesResponse,
)
from ingest.schemas import states_to_table
from ingest.storage import date_partition, write_parquet

log = logging.getLogger("ingest.fetch_states")


def write_snapshot(
    response: StatesResponse, out_dir: Path, fetched_at: datetime | None = None
) -> Path | None:
    """Write a states response to its date partition.

    Returns:
        The written file, or None if the response held no aircraft.
    """
    if not response.states:
        return None
    fetched_at = fetched_at or datetime.now(tz=UTC)
    table = states_to_table(response.states, response.time, fetched_at)
    path = date_partition(out_dir, response.time) / f"{response.time}.parquet"
    return write_parquet(table, path)


def fetch_snapshot(client: OpenSkyClient, out_dir: Path) -> Path | None:
    """Fetch one snapshot with an existing client and write it. Raises OpenSkyError on failure."""
    response = client.get_states(HUNGARY_BBOX, extended=True)
    path = write_snapshot(response, out_dir)
    log.info(
        "snapshot fetched",
        extra={
            "aircraft": len(response.states),
            "snapshot_time": response.time,
            "path": str(path) if path else None,
            "credits_remaining": response.credits_remaining,
        },
    )
    return path


def main(argv: list[str] | None = None) -> int:
    """Run the job. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, default=STATES_DIR)
    parser.add_argument(
        "--require-auth",
        action="store_true",
        help="Fail (exit 1) if OPENSKY_CLIENT_ID/SECRET are missing instead of going anonymous.",
    )
    args = parser.parse_args(argv)
    setup_logging()

    credentials = load_credentials()
    if credentials is None:
        if args.require_auth:
            log.error("OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET not set")
            return 1
        log.warning("no OpenSky credentials found, using anonymous access (400 credits/day)")

    try:
        with OpenSkyClient(credentials) as client:
            fetch_snapshot(client, args.out_dir)
    except OpenSkyAuthError as exc:
        log.error("OpenSky authentication failed, skipping this run", extra={"error": str(exc)})
        github_annotation("error", "OpenSky auth failed", str(exc))
    except OpenSkyError as exc:
        log.warning("OpenSky unavailable, skipping this run", extra={"error": str(exc)})
        github_annotation("warning", "OpenSky unavailable", str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
