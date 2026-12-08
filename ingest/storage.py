"""Parquet writing helpers with Hive-style date partitions."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def date_partition(root: Path, unix_time: int) -> Path:
    """Return ``root/date=YYYY-MM-DD`` for the UTC date of a Unix timestamp."""
    day = datetime.fromtimestamp(unix_time, tz=UTC).date().isoformat()
    return root / f"date={day}"


def write_parquet(table: pa.Table, path: Path) -> Path:
    """Write a table atomically (temp file + rename) with zstd compression.

    A crash mid-write therefore never leaves a truncated Parquet file for dbt to choke on.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, path)
    return path
