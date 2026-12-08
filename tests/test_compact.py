from datetime import UTC, datetime

import pyarrow.parquet as pq

from ingest import compact
from ingest.schemas import states_to_table
from ingest.storage import write_parquet


def snapshot(rows, snapshot_time, fetched_minute=0):
    states = [
        [icao, "CS1", "Hungary", snapshot_time, snapshot_time, 19.0, 47.0, 1000.0] for icao in rows
    ]
    fetched = datetime(2026, 12, 8, 10, fetched_minute, tzinfo=UTC)
    return states_to_table(states, snapshot_time, fetched)


def test_compact_merges_small_files_and_deletes_them(tmp_path):
    part = tmp_path / "date=2026-12-08"
    write_parquet(snapshot(["a", "b"], 100), part / "100.parquet")
    write_parquet(snapshot(["a", "c"], 700), part / "700.parquet")

    assert compact.compact_partition(part) == 4
    assert [p.name for p in part.iterdir()] == ["compacted.parquet"]
    table = pq.read_table(part / "compacted.parquet")
    assert table["snapshot_time"].to_pylist() == [100, 100, 700, 700]


def test_compact_is_idempotent_and_absorbs_late_files(tmp_path):
    part = tmp_path / "date=2026-12-08"
    write_parquet(snapshot(["a"], 100), part / "100.parquet")
    compact.compact_partition(part)

    assert compact.compact_partition(part) is None  # nothing new

    write_parquet(snapshot(["b"], 1300), part / "1300.parquet")
    assert compact.compact_partition(part) == 2


def test_duplicate_snapshot_keeps_latest_fetch(tmp_path):
    part = tmp_path / "date=2026-12-08"
    write_parquet(snapshot(["a"], 100, fetched_minute=1), part / "100.parquet")
    write_parquet(snapshot(["a"], 100, fetched_minute=5), part / "100b.parquet")

    assert compact.compact_partition(part) == 1
    fetched = pq.read_table(part / "compacted.parquet")["fetched_at"].to_pylist()
    assert fetched[0].minute == 5
