from datetime import UTC, date, datetime

import httpx
import pyarrow.parquet as pq
import respx

from ingest import fetch_airport_flights, fetch_states
from ingest.config import API_BASE_URL, TOKEN_URL
from ingest.opensky_client import OpenSkyClient, StatesResponse
from ingest.schemas import STATES_SCHEMA, states_to_table

STATES_URL = f"{API_BASE_URL}/states/all"
TOKEN_OK = httpx.Response(200, json={"access_token": "tok", "expires_in": 1800})


def test_states_to_table_pads_short_rows_and_coerces_ints(load_fixture):
    body = load_fixture("states_normal.json")
    table = states_to_table(body["states"], body["time"], datetime(2026, 12, 8, tzinfo=UTC))

    assert table.schema == STATES_SCHEMA
    assert table.num_rows == 4
    assert table["category"].to_pylist() == [0, 0, None, 6]  # 3rd row had 17 fields
    assert table["baro_altitude"].to_pylist()[3] == 10972.0  # int in JSON -> float
    assert set(table["snapshot_time"].to_pylist()) == {1796765857}


def test_write_snapshot_uses_utc_date_partition(tmp_path, load_fixture):
    body = load_fixture("states_normal.json")
    response = StatesResponse(time=body["time"], states=body["states"])

    path = fetch_states.write_snapshot(response, tmp_path)

    assert path == tmp_path / "date=2026-12-08" / "1796765857.parquet"
    assert pq.read_table(path).num_rows == 4
    assert not list(tmp_path.rglob("*.tmp"))


def test_write_snapshot_skips_empty_response(tmp_path):
    assert fetch_states.write_snapshot(StatesResponse(time=1, states=[]), tmp_path) is None
    assert not any(tmp_path.iterdir())


@respx.mock
def test_main_exits_zero_on_outage(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSKY_CLIENT_ID", "id")
    monkeypatch.setenv("OPENSKY_CLIENT_SECRET", "secret")
    monkeypatch.setattr("ingest.opensky_client.time.sleep", lambda s: None)
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(return_value=httpx.Response(503))

    assert fetch_states.main(["--out-dir", str(tmp_path)]) == 0
    assert not any(tmp_path.iterdir())


@respx.mock
def test_main_emits_github_annotation_on_auth_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("OPENSKY_CLIENT_ID", "id")
    monkeypatch.setenv("OPENSKY_CLIENT_SECRET", "wrong")
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(401, json={"error": "invalid_client"}))

    assert fetch_states.main(["--out-dir", str(tmp_path)]) == 0
    assert "::error title=OpenSky auth failed::" in capsys.readouterr().out


@respx.mock
def test_main_exits_zero_when_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSKY_CLIENT_ID", "id")
    monkeypatch.setenv("OPENSKY_CLIENT_SECRET", "secret")
    respx.post(TOKEN_URL).mock(return_value=TOKEN_OK)
    respx.get(STATES_URL).mock(
        return_value=httpx.Response(429, headers={"X-Rate-Limit-Retry-After-Seconds": "50000"})
    )

    assert fetch_states.main(["--out-dir", str(tmp_path)]) == 0


def test_main_require_auth_fails_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSKY_CLIENT_ID", "")
    monkeypatch.setenv("OPENSKY_CLIENT_SECRET", "")
    monkeypatch.setattr("ingest.config.load_dotenv", lambda *a, **k: False)

    assert fetch_states.main(["--out-dir", str(tmp_path), "--require-auth"]) == 1


def test_day_window_is_one_utc_day():
    begin, end = fetch_airport_flights.day_window(date(2026, 12, 7))
    assert datetime.fromtimestamp(begin, tz=UTC) == datetime(2026, 12, 7, tzinfo=UTC)
    assert end - begin == 86399


@respx.mock
def test_fetch_day_writes_every_combination_and_skips_existing(tmp_path, load_fixture):
    respx.get(f"{API_BASE_URL}/flights/arrival").mock(
        return_value=httpx.Response(200, json=load_fixture("flights_arrival.json"))
    )
    departures = respx.get(f"{API_BASE_URL}/flights/departure").mock(
        return_value=httpx.Response(404)
    )

    with OpenSkyClient(None) as client:
        first = fetch_airport_flights.fetch_day(client, date(2026, 12, 7), tmp_path)
        second = fetch_airport_flights.fetch_day(client, date(2026, 12, 7), tmp_path)

    assert first == {"LHBP_arrival": 1, "LHBP_departure": 0, "LHDC_arrival": 1, "LHDC_departure": 0}
    assert second == {}
    assert departures.call_count == 2
    table = pq.read_table(tmp_path / "date=2026-12-07" / "LHBP_arrival.parquet")
    assert table["direction"].to_pylist() == ["arrival"]
    assert table["query_airport"].to_pylist() == ["LHBP"]
