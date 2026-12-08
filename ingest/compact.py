"""Merge one day's small snapshot files into a single ``compacted.parquet``.

The 10-minute job writes ~144 small files per day. Compaction keeps the repo browsable and dbt
fast. It is idempotent: re-running it (or running it after late files arrive) folds any new
files into the existing ``compacted.parquet``. Duplicate (icao24, snapshot_time) rows keep the
most recently fetched copy. Small files are deleted only after the merged file is written.

Usage:
    uv run python -m ingest.compact [--date YYYY-MM-DD] [--states-dir PATH]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from ingest.config import STATES_DIR
from ingest.logging_setup import setup_logging
from ingest.schemas import STATES_SCHEMA
from ingest.storage import write_parquet

log = logging.getLogger("ingest.compact")

COMPACTED_NAME = "compacted.parquet"
KEY_COLUMNS = ["icao24", "snapshot_time"]


def deduplicate(table: pa.Table) -> pa.Table:
    """Keep one row per (icao24, snapshot_time): the one with the latest fetched_at."""
    if table.num_rows == 0:
        return table
    ordered = table.sort_by([("fetched_at", "ascending")])
    ordered = ordered.append_column("__row", pa.array(range(ordered.num_rows), type=pa.int64()))
    latest = ordered.group_by(KEY_COLUMNS, use_threads=False).aggregate([("__row", "max")])
    deduped = ordered.take(latest["__row_max"]).drop_columns(["__row"])
    return deduped.sort_by([("snapshot_time", "ascending"), ("icao24", "ascending")])


def compact_partition(partition: Path) -> int | None:
    """Compact one ``date=YYYY-MM-DD`` folder.

    Returns:
        Rows in the compacted file, or None if there was nothing new to compact.
    """
    small_files = sorted(p for p in partition.glob("*.parquet") if p.name != COMPACTED_NAME)
    if not small_files:
        log.info("nothing to compact", extra={"partition": str(partition)})
        return None

    target = partition / COMPACTED_NAME
    inputs = ([target] if target.exists() else []) + small_files
    tables = [pq.read_table(p).cast(STATES_SCHEMA) for p in inputs]
    merged = deduplicate(pa.concat_tables(tables))
    write_parquet(merged, target)

    for path in small_files:
        path.unlink()
    log.info(
        "partition compacted",
        extra={
            "partition": partition.name,
            "files_merged": len(small_files),
            "rows": merged.num_rows,
            "rows_in": sum(t.num_rows for t in tables),
        },
    )
    return merged.num_rows


def main(argv: list[str] | None = None) -> int:
    """Run the job. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=datetime.now(tz=UTC).date() - timedelta(days=1),
        help="UTC day to compact (default: yesterday). Never compact today: files still arrive.",
    )
    parser.add_argument("--states-dir", type=Path, default=STATES_DIR)
    args = parser.parse_args(argv)
    setup_logging()

    partition = args.states_dir / f"date={args.date.isoformat()}"
    if not partition.exists():
        log.warning("partition does not exist", extra={"partition": str(partition)})
        return 0
    compact_partition(partition)
    return 0


if __name__ == "__main__":
    sys.exit(main())
