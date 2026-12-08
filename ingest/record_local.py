"""Record high-frequency snapshots locally (e.g. every 15 s for 30 min) for smooth animation.

Each poll costs 1 credit for the Hungary box, so ``--interval 15 --minutes 30`` uses ~120 credits.
Snapshots use the same layout as ``data/`` (``<out-dir>/raw/states/``), so a recording dir can be
used directly as the dbt ``data_dir``.

Usage:
    uv run python -m ingest.record_local --interval 15 --minutes 30 [--out-dir data/local/rec]
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from ingest.config import DATA_DIR, load_credentials
from ingest.fetch_states import fetch_snapshot
from ingest.logging_setup import setup_logging
from ingest.opensky_client import OpenSkyClient, OpenSkyError, OpenSkyRateLimited

log = logging.getLogger("ingest.record_local")

MIN_INTERVAL_S = 10  # OpenSky's state-vector resolution for live data


def record(client: OpenSkyClient, out_dir: Path, interval_s: float, duration_s: float) -> int:
    """Poll /states/all until the duration elapses or credits run out.

    Returns:
        Number of snapshots written.
    """
    deadline = time.monotonic() + duration_s
    written = 0
    while time.monotonic() < deadline:
        started = time.monotonic()
        try:
            if fetch_snapshot(client, out_dir / "raw" / "states") is not None:
                written += 1
        except OpenSkyRateLimited as exc:
            log.warning("credits exhausted, stopping", extra={"retry_after_s": exc.retry_after})
            break
        except OpenSkyError as exc:
            log.warning("poll failed, continuing", extra={"error": str(exc)})
        time.sleep(max(0.0, interval_s - (time.monotonic() - started)))
    return written


def main(argv: list[str] | None = None) -> int:
    """Run the recorder. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interval", type=float, default=15.0, help="Seconds between polls.")
    parser.add_argument("--minutes", type=float, default=30.0, help="How long to record.")
    default_out = DATA_DIR / "local" / f"rec_{datetime.now(tz=UTC):%Y%m%dT%H%M}"
    parser.add_argument("--out-dir", type=Path, default=default_out)
    args = parser.parse_args(argv)
    setup_logging()

    interval = max(MIN_INTERVAL_S, args.interval)
    polls = int(args.minutes * 60 / interval)
    log.info(
        "starting recording",
        extra={"interval_s": interval, "minutes": args.minutes, "estimated_credits": polls},
    )
    with OpenSkyClient(load_credentials()) as client:
        try:
            n = record(client, args.out_dir, interval, args.minutes * 60)
        except KeyboardInterrupt:
            log.info("interrupted by user")
            return 0
    log.info("recording finished", extra={"snapshots": n, "out_dir": str(args.out_dir)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
