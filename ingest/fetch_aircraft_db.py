"""Build a slim aircraft reference table (icao24 -> type, manufacturer, operator).

The full OpenSky aircraft database is ~110 MB, so it is downloaded into the gitignored ``.cache/``
and only the aircraft actually observed in our state snapshots are kept in
``data/reference/aircraft.parquet`` (merged with what is already there, so the file grows slowly).

Only the ``aircraft-database-complete-YYYY-MM.csv`` dumps are complete (per OpenSky's README);
the newest one is discovered from the public S3 bucket listing.

Usage:
    uv run python -m ingest.fetch_aircraft_db [--states-dir DIR ...] [--out PATH] [--url URL]
"""

from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from ingest.config import CACHE_DIR, REFERENCE_DIR, STATES_DIR
from ingest.logging_setup import setup_logging
from ingest.storage import write_parquet

log = logging.getLogger("ingest.fetch_aircraft_db")

BUCKET_URL = "https://s3.opensky-network.org/data-samples"
LISTING_URL = f"{BUCKET_URL}?prefix=metadata/"
FALLBACK_URL = f"{BUCKET_URL}/metadata/aircraft-database-complete-2025-08.csv"
_COMPLETE_DUMP = re.compile(r"metadata/aircraft-database-complete-(\d{4}-\d{2})\.csv")

# CSV column -> output column
COLUMNS: dict[str, str] = {
    "icao24": "icao24",
    "registration": "registration",
    "typecode": "typecode",
    "manufacturerIcao": "manufacturer_icao",
    "manufacturerName": "manufacturer_name",
    "model": "model",
    "operator": "operator",
    "operatorIcao": "operator_icao",
    "owner": "owner",
    "categoryDescription": "category_description",
    "icaoAircraftClass": "icao_aircraft_class",
    "built": "built",
}
AIRCRAFT_SCHEMA = pa.schema([pa.field(name, pa.string()) for name in COLUMNS.values()])


def latest_dump_url(http: httpx.Client) -> str:
    """Return the URL of the newest complete monthly dump, or a known-good fallback."""
    try:
        response = http.get(LISTING_URL)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("bucket listing failed, using fallback", extra={"error": str(exc)})
        return FALLBACK_URL
    months = sorted(set(_COMPLETE_DUMP.findall(response.text)))
    if not months:
        return FALLBACK_URL
    return f"{BUCKET_URL}/metadata/aircraft-database-complete-{months[-1]}.csv"


def download(http: httpx.Client, url: str, cache_dir: Path) -> Path:
    """Stream a file into the cache directory unless it is already there."""
    target = cache_dir / url.rsplit("/", 1)[-1]
    if target.exists() and target.stat().st_size > 0:
        log.info("using cached aircraft database", extra={"file": str(target)})
        return target
    cache_dir.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".part")
    log.info("downloading aircraft database", extra={"url": url})
    with http.stream("GET", url) as response:
        response.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)
    tmp.replace(target)
    return target


def observed_icao24(states_dirs: Iterable[Path]) -> set[str]:
    """Collect every distinct icao24 present in the state snapshots under the given dirs."""
    seen: set[str] = set()
    for directory in states_dirs:
        files = sorted(directory.rglob("*.parquet")) if directory.exists() else []
        if not files:
            continue
        table = ds.dataset(files, format="parquet").to_table(columns=["icao24"])
        seen.update(v.lower() for v in table.column("icao24").to_pylist() if v)
    return seen


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip().strip("'").strip()
    return value or None


def iter_aircraft(csv_path: Path, wanted: set[str] | None) -> Iterator[dict[str, str | None]]:
    """Yield slim aircraft rows from the OpenSky CSV (single-quote quoted), optionally filtered."""
    with csv_path.open(encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, quotechar="'", skipinitialspace=False)
        for row in reader:
            icao24 = _clean(row.get("icao24"))
            if not icao24:
                continue
            icao24 = icao24.lower()
            if wanted is not None and icao24 not in wanted:
                continue
            out = {dst: _clean(row.get(src)) for src, dst in COLUMNS.items()}
            out["icao24"] = icao24
            yield out


def build_reference(csv_path: Path, wanted: set[str], existing: Path | None = None) -> pa.Table:
    """Return the reference table for the wanted icao24s, keeping rows from an existing file."""
    rows = {r["icao24"]: r for r in iter_aircraft(csv_path, wanted)}
    if existing is not None and existing.exists():
        for old in pq.read_table(existing).to_pylist():
            rows.setdefault(old["icao24"], old)
    ordered = [rows[k] for k in sorted(rows)]
    return pa.Table.from_pylist(ordered, schema=AIRCRAFT_SCHEMA)


def main(argv: list[str] | None = None) -> int:
    """Run the job. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--states-dir", type=Path, action="append", help="Snapshot dir(s) to collect icao24 from."
    )
    parser.add_argument("--out", type=Path, default=REFERENCE_DIR / "aircraft.parquet")
    parser.add_argument("--url", help="Override the CSV URL.")
    parser.add_argument("--cache-dir", type=Path, default=CACHE_DIR / "aircraft-db")
    args = parser.parse_args(argv)
    setup_logging()

    wanted = observed_icao24(args.states_dir or [STATES_DIR])
    if not wanted:
        log.warning("no snapshots found, nothing to look up")
        return 0

    try:
        with httpx.Client(timeout=120, follow_redirects=True) as http:
            url = args.url or latest_dump_url(http)
            csv_path = download(http, url, args.cache_dir)
    except httpx.HTTPError as exc:
        log.warning(
            "aircraft database download failed, keeping old file", extra={"error": str(exc)}
        )
        return 0

    table = build_reference(csv_path, wanted, existing=args.out)
    write_parquet(table, args.out)
    with_type = sum(1 for t in table.column("typecode").to_pylist() if t)
    log.info(
        "aircraft reference written",
        extra={
            "observed": len(wanted),
            "rows": table.num_rows,
            "with_typecode": with_type,
            "source": url,
            "out": str(args.out),
        },
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
