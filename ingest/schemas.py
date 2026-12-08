"""Arrow schemas for raw data, plus converters from OpenSky JSON to Arrow tables.

Raw files keep OpenSky's units (metres, m/s, Unix seconds); conversion happens in dbt staging.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

import pyarrow as pa

# State-vector fields in the exact index order documented for /states/all.
STATE_FIELDS: list[pa.Field] = [
    pa.field("icao24", pa.string()),
    pa.field("callsign", pa.string()),
    pa.field("origin_country", pa.string()),
    pa.field("time_position", pa.int64()),
    pa.field("last_contact", pa.int64()),
    pa.field("longitude", pa.float64()),
    pa.field("latitude", pa.float64()),
    pa.field("baro_altitude", pa.float64()),  # metres
    pa.field("on_ground", pa.bool_()),
    pa.field("velocity", pa.float64()),  # m/s over ground
    pa.field("true_track", pa.float64()),  # degrees clockwise from north
    pa.field("vertical_rate", pa.float64()),  # m/s, positive = climbing
    pa.field("sensors", pa.list_(pa.int64())),
    pa.field("geo_altitude", pa.float64()),  # metres
    pa.field("squawk", pa.string()),
    pa.field("spi", pa.bool_()),
    pa.field("position_source", pa.int32()),  # 0 ADS-B, 1 ASTERIX, 2 MLAT, 3 FLARM
    pa.field("category", pa.int32()),  # only with extended=1
]

STATES_SCHEMA = pa.schema(
    [
        *STATE_FIELDS,
        pa.field("snapshot_time", pa.int64()),  # the response's `time`, Unix seconds
        pa.field("fetched_at", pa.timestamp("us", tz="UTC")),
    ]
)

# Flight objects from /flights/arrival and /flights/departure (camelCase as in the API).
FLIGHT_FIELDS: list[pa.Field] = [
    pa.field("icao24", pa.string()),
    pa.field("firstSeen", pa.int64()),
    pa.field("estDepartureAirport", pa.string()),
    pa.field("lastSeen", pa.int64()),
    pa.field("estArrivalAirport", pa.string()),
    pa.field("callsign", pa.string()),
    pa.field("estDepartureAirportHorizDistance", pa.int64()),
    pa.field("estDepartureAirportVertDistance", pa.int64()),
    pa.field("estArrivalAirportHorizDistance", pa.int64()),
    pa.field("estArrivalAirportVertDistance", pa.int64()),
    pa.field("departureAirportCandidatesCount", pa.int64()),
    pa.field("arrivalAirportCandidatesCount", pa.int64()),
]

FLIGHTS_SCHEMA = pa.schema(
    [
        *FLIGHT_FIELDS,
        pa.field("query_airport", pa.string()),
        pa.field("direction", pa.string()),  # "arrival" | "departure"
        pa.field("fetched_at", pa.timestamp("us", tz="UTC")),
    ]
)


def states_to_table(
    states: Sequence[Sequence[Any]], snapshot_time: int, fetched_at: datetime
) -> pa.Table:
    """Convert raw /states/all rows into an Arrow table with STATES_SCHEMA.

    Rows shorter than the documented 18 fields (e.g. without `category`) are padded with nulls;
    extra trailing fields are ignored.
    """
    n_fields = len(STATE_FIELDS)
    columns: list[list[Any]] = [[] for _ in range(n_fields)]
    for row in states:
        padded = list(row[:n_fields]) + [None] * (n_fields - len(row))
        for i, value in enumerate(padded):
            columns[i].append(value)

    arrays = [pa.array(col, type=f.type) for col, f in zip(columns, STATE_FIELDS, strict=True)]
    n_rows = len(states)
    arrays.append(pa.array([snapshot_time] * n_rows, type=pa.int64()))
    arrays.append(pa.array([fetched_at] * n_rows, type=pa.timestamp("us", tz="UTC")))
    return pa.Table.from_arrays(arrays, schema=STATES_SCHEMA)


def flights_to_table(
    flights: Sequence[dict[str, Any]], airport: str, direction: str, fetched_at: datetime
) -> pa.Table:
    """Convert /flights/{arrival,departure} objects into an Arrow table with FLIGHTS_SCHEMA."""
    data: dict[str, list[Any]] = {
        f.name: [flight.get(f.name) for flight in flights] for f in FLIGHT_FIELDS
    }
    n_rows = len(flights)
    data["query_airport"] = [airport] * n_rows
    data["direction"] = [direction] * n_rows
    data["fetched_at"] = [fetched_at] * n_rows
    return pa.Table.from_pydict(data, schema=FLIGHTS_SCHEMA)
