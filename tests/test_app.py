"""Unit tests for the dashboard's data loading, KPIs, map payload and charts (no Streamlit)."""

import json
import re
from datetime import date, datetime
from pathlib import Path

import httpx
import pandas as pd
import pytest

pytest.importorskip("streamlit")  # the `app` dependency group

from app import charts, data, kpis, trips_component

REPO = Path(__file__).resolve().parent.parent
TZ = data.LOCAL_TZ


def _write_flights(path: Path, n: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"flight_id": [f"f{i}" for i in range(n)]}).to_parquet(path)


def _flights(rows):
    cols = ["flight_id", "icao24", "flight_date_local", "touched_hungary", "movement_type"]
    return pd.DataFrame(rows, columns=cols)


# --- data source resolution -------------------------------------------------------------------


def test_env_override_wins(tmp_path):
    src = data.resolve_marts_dir(
        env={data.MARTS_DIR_ENV: str(tmp_path)}, live_dir=tmp_path / "x", sample_dir=tmp_path / "y"
    )
    assert src.mode == "custom"
    assert src.path == tmp_path


def test_live_marts_used_when_they_have_rows(tmp_path):
    live, sample = tmp_path / "live", tmp_path / "sample"
    _write_flights(live / "fct_flights.parquet", 3)
    _write_flights(sample / "fct_flights.parquet", 3)
    src = data.resolve_marts_dir(env={}, live_dir=live, sample_dir=sample)
    assert src == data.MartSource(live, "live")


def test_falls_back_to_sample_when_live_is_empty(tmp_path):
    live, sample = tmp_path / "live", tmp_path / "sample"
    _write_flights(live / "fct_flights.parquet", 0)
    _write_flights(sample / "fct_flights.parquet", 2)
    src = data.resolve_marts_dir(env={}, live_dir=live, sample_dir=sample)
    assert src.mode == "sample"
    assert src.path == sample


def test_no_data_anywhere(tmp_path):
    src = data.resolve_marts_dir(env={}, live_dir=tmp_path / "a", sample_dir=tmp_path / "b")
    assert src.mode == "none"


def test_remote_marts_beat_sample_but_not_a_local_build(tmp_path):
    live, remote, sample = tmp_path / "live", tmp_path / "remote", tmp_path / "sample"
    _write_flights(remote / "fct_flights.parquet", 4)
    _write_flights(sample / "fct_flights.parquet", 2)
    src = data.resolve_marts_dir(env={}, live_dir=live, sample_dir=sample, remote_dir=remote)
    assert src == data.MartSource(remote, "remote")

    _write_flights(live / "fct_flights.parquet", 1)
    src = data.resolve_marts_dir(env={}, live_dir=live, sample_dir=sample, remote_dir=remote)
    assert src.mode == "live"


def test_marts_url_default_override_and_off():
    assert data.marts_url({}) == data.DEFAULT_MARTS_URL
    assert data.marts_url({data.MARTS_URL_ENV: "https://x.test/m/"}) == "https://x.test/m"
    assert data.marts_url({data.MARTS_URL_ENV: "off"}) is None


# --- remote marts mirror ----------------------------------------------------------------------

BASE = "https://marts.test/m"


def _parquet_bytes(tmp_path: Path, n: int) -> bytes:
    path = tmp_path / f"src-{n}.parquet"
    _write_flights(path, n)
    return path.read_bytes()


def _mock_published(respx_mock, manifest, files: dict[str, bytes]):
    respx_mock.get(f"{BASE}/manifest.json").respond(json=manifest)
    return {
        name: respx_mock.get(f"{BASE}/{name}").respond(content=body) for name, body in files.items()
    }


def test_sync_downloads_then_skips_unchanged_build(tmp_path, respx_mock):
    cache = tmp_path / "cache"
    body = _parquet_bytes(tmp_path, 3)
    manifest = {"built_at": "2026-12-10T21:05:00Z", "files": ["fct_flights.parquet"]}
    routes = _mock_published(respx_mock, manifest, {"fct_flights.parquet": body})

    with httpx.Client() as client:
        assert data.sync_remote_marts(BASE, cache, client) == cache
        assert (cache / "fct_flights.parquet").read_bytes() == body
        assert data.sync_remote_marts(BASE, cache, client) == cache

    assert routes["fct_flights.parquet"].call_count == 1
    assert not list(cache.glob("*.part"))


def test_sync_redownloads_when_build_changes(tmp_path, respx_mock):
    cache = tmp_path / "cache"
    old, new = _parquet_bytes(tmp_path, 1), _parquet_bytes(tmp_path, 5)
    files = ["fct_flights.parquet"]
    _mock_published(respx_mock, {"built_at": "a", "files": files}, {files[0]: old})
    with httpx.Client() as client:
        data.sync_remote_marts(BASE, cache, client)
    respx_mock.reset()
    _mock_published(respx_mock, {"built_at": "b", "files": files}, {files[0]: new})
    with httpx.Client() as client:
        data.sync_remote_marts(BASE, cache, client)
    assert (cache / "fct_flights.parquet").read_bytes() == new


def test_sync_keeps_cache_when_offline(tmp_path, respx_mock):
    cache = tmp_path / "cache"
    _write_flights(cache / "fct_flights.parquet", 2)
    respx_mock.get(f"{BASE}/manifest.json").mock(side_effect=httpx.ConnectError("down"))
    with httpx.Client() as client:
        assert data.sync_remote_marts(BASE, cache, client) == cache


def test_sync_without_cache_or_network_returns_none(tmp_path, respx_mock):
    respx_mock.get(f"{BASE}/manifest.json").respond(404)
    with httpx.Client() as client:
        assert data.sync_remote_marts(BASE, tmp_path / "cache", client) is None


def test_sync_rejects_unsafe_file_names(tmp_path, respx_mock):
    cache = tmp_path / "cache"
    respx_mock.get(f"{BASE}/manifest.json").respond(
        json={"built_at": "x", "files": ["../../evil.parquet"]}
    )
    with httpx.Client() as client:
        assert data.sync_remote_marts(BASE, cache, client) is None
    assert not (tmp_path / "evil.parquet").exists()


def test_load_mart_missing_file_is_empty(tmp_path):
    assert data.load_mart(tmp_path, "fct_flights").empty


def test_load_mart_converts_timezone_and_dates(tmp_path):
    ts = pd.Timestamp("2026-12-08T22:30:00Z")
    pd.DataFrame(
        {"flight_date_local": [pd.Timestamp("2026-12-08")], "first_seen_ts": [ts]}
    ).to_parquet(tmp_path / "mart_rare_aircraft.parquet")
    df = data.load_mart(tmp_path, "mart_rare_aircraft")
    assert df["flight_date_local"].iloc[0] == date(2026, 12, 8)
    assert str(df["first_seen_ts"].dt.tz) == "Europe/Budapest"
    assert df["first_seen_ts"].iloc[0].hour == 23  # UTC+1 in winter


# --- date helpers -----------------------------------------------------------------------------


def test_default_range_is_last_seven_days_clipped():
    dates = [date(2026, 12, d) for d in (1, 5, 9, 10)]
    assert data.default_range(dates) == (date(2026, 12, 4), date(2026, 12, 10))
    assert data.default_range([date(2026, 12, 10)]) == (date(2026, 12, 10), date(2026, 12, 10))
    assert data.default_range([]) is None


def test_filter_dates_inclusive():
    df = pd.DataFrame({"d": [date(2026, 12, d) for d in (1, 2, 3, 4)]})
    out = data.filter_dates(df, "d", date(2026, 12, 2), date(2026, 12, 3))
    assert out["d"].tolist() == [date(2026, 12, 2), date(2026, 12, 3)]


def test_available_dates_union_across_marts():
    frames = {
        "fct_flights": pd.DataFrame({"flight_date_local": [date(2026, 12, 8)]}),
        "mart_airport_daily": pd.DataFrame({"date_utc": [date(2026, 12, 7)]}),
        "mart_flight_paths": pd.DataFrame({"x": [1]}),  # no date column: ignored
    }
    assert data.available_dates(frames) == [date(2026, 12, 7), date(2026, 12, 8)]


def _unix(s: str) -> int:
    return int(datetime.fromisoformat(s).replace(tzinfo=TZ).timestamp())


def test_paths_for_day_uses_local_midnight():
    paths = pd.DataFrame(
        {
            "flight_id": ["late", "next", "early"],
            # 23:50 -> 00:10 local spans midnight and belongs to both days
            "timestamps": [
                [_unix("2026-12-08T23:50"), _unix("2026-12-09T00:10")],
                [_unix("2026-12-09T08:00"), _unix("2026-12-09T08:10")],
                [_unix("2026-12-08T00:00"), _unix("2026-12-08T00:10")],
            ],
        }
    )
    assert data.paths_for_day(paths, date(2026, 12, 8))["flight_id"].tolist() == ["late", "early"]
    assert data.paths_for_day(paths, date(2026, 12, 9))["flight_id"].tolist() == ["late", "next"]
    assert data.path_days(paths) == [date(2026, 12, 8), date(2026, 12, 9)]


# --- KPIs -------------------------------------------------------------------------------------

D, PREV = date(2026, 12, 8), date(2026, 12, 7)


def test_flight_kpis_count_only_flights_over_hungary():
    flights = _flights(
        [
            ("a", "x1", D, True, "overflight"),
            ("b", "x1", D, True, "arrival"),
            ("c", "x2", D, False, "overflight"),  # box only, never inside the border
            ("d", "x3", PREV, True, "overflight"),
        ]
    )
    k = kpis.flights_kpi(flights, D)
    assert (k.value, k.delta) == ("2", "+1 vs day before")
    assert kpis.overflight_kpi(flights, D).value == "50%"
    assert kpis.unique_aircraft_kpi(flights, D).value == "1"


def test_flight_kpi_without_previous_day_has_no_delta():
    flights = _flights([("a", "x1", D, True, "overflight")])
    assert kpis.flights_kpi(flights, D).delta is None


def test_busiest_hour_and_top_airline():
    hourly = pd.DataFrame(
        {"date_local": [D, D, D], "hour_local": [7, 23, 8], "flights": [40, 10, 40]}
    )
    assert kpis.busiest_hour_kpi(hourly, D).value == "07:00–08:00"
    assert (
        kpis.busiest_hour_kpi(hourly.assign(hour_local=[23, 1, 2], flights=[50, 10, 40]), D).value
        == "23:00–00:00"
    )
    airlines = pd.DataFrame(
        {
            "date_local": [D, D, D],
            "airline_name": [kpis.OTHER_AIRLINE, "Wizz Air", "Ryanair"],
            "flights": [99, 30, 12],
            "share_of_day": [0.6, 0.2, 0.08],
        }
    )
    assert kpis.top_airline_kpi(airlines, D).value == "Wizz Air"


def test_rarest_prefers_curated_list_then_fewest_flights():
    rare = pd.DataFrame(
        {
            "flight_date_local": [D, D, date(2026, 11, 20)],
            "first_seen_ts": pd.to_datetime(["2026-12-08T10:00Z"] * 3),
            "type_name": ["Pilatus PC-12", "Airbus A380-800", "Antonov An-124"],
            "typecode": ["PC12", "A388", "A124"],
            "callsign": ["HAXYZ", "UAE8T", "ADB123"],
            "registration": [None, "A6-EVD", None],
            "icao24": ["1", "2", "3"],
            "on_rare_list": [False, True, True],
            "type_flights_30d": [1, 6, 1],
            "rare_reason": ["seen once", "largest airliner", "outside the week"],
        }
    )
    k = kpis.rarest_kpi(rare, D)
    assert k.value == "Airbus A380-800"
    assert k.help.startswith("UAE8T")
    assert kpis.rarest_kpi(rare.iloc[:0], D).value == "–"


def test_kpis_on_empty_marts_do_not_crash():
    empty = pd.DataFrame()
    tiles = kpis.overview_kpis(
        _flights([]),
        pd.DataFrame(columns=["date_local", "hour_local", "flights"]),
        empty,
        empty,
        D,
    )
    assert [t.value for t in tiles] == ["0", "–", "–", "–", "0", "–"]


# --- map payload ------------------------------------------------------------------------------


def _paths():
    return pd.DataFrame(
        {
            "flight_id": ["f1", "f1"],
            "run_no": [1.0, 2.0],
            "phase": ["climb", "cruise"],
            "path": [
                [[19.0, 47.0, 100.0], [19.1, 47.1, 900.0]],
                [[19.1, 47.1, 900.0], [19.5, 47.2, 1e4]],
            ],
            "timestamps": [[1_796_768_092, 1_796_768_122], [1_796_768_122, 1_796_768_700]],
            "icao24": ["abc123", "abc123"],
            "callsign": [None, None],
            "airline_name": ["Wizz Air", "Wizz Air"],
            "typecode": ["A21N", "A21N"],
            "type_name": [float("nan"), float("nan")],
            "aircraft_category": ["narrowbody"] * 2,
            "movement_type": ["departure"] * 2,
            "max_altitude_ft": [33000.0] * 2,
            "avg_ground_speed_kt": [float("nan")] * 2,
        }
    )


def test_build_trips_relative_times_and_phase_colors():
    trips, t0 = trips_component.build_trips(_paths(), "phase", {})
    assert t0 == 1_796_768_092
    assert trips[0]["t"] == [0, 30]
    assert trips[1]["t"] == [30, 608]
    assert trips[0]["c"] == trips_component.hex_to_rgb(charts.PHASE_COLORS["climb"])
    assert trips[0]["cs"] == "abc123"  # falls back to icao24 without a callsign
    assert trips[0]["ty"] == "A21N"  # NaN type name falls back to the type code
    assert trips[0]["spd"] is None  # NaN is not valid JSON
    json.dumps(trips, allow_nan=False)


def test_airline_colors_are_fixed_by_dataset_ranking():
    palette = trips_component.airline_colors(["Wizz Air", "Ryanair", "Lufthansa", "Austrian"])
    assert list(palette) == ["Wizz Air", "Ryanair", "Lufthansa"]
    trips, _ = trips_component.build_trips(
        _paths().assign(airline_name="Austrian"), "airline", palette
    )
    assert trips[0]["c"] == trips_component.hex_to_rgb(charts.NEUTRAL)


def test_render_page_embeds_data_safely():
    paths = _paths().assign(callsign="</script><b>x")
    trips, t0 = trips_component.build_trips(paths, "phase", {})
    page = trips_component.render_page(trips, t0, [("Climb", "#e76624")], trail_minutes=15)
    assert "</script><b>" not in page
    assert "$$" not in page  # every placeholder substituted
    config = json.loads(re.search(r"const CFG = (\{.*?\});", page).group(1))
    assert config["tEnd"] == 608
    assert config["trail"] == 900


def test_render_page_with_no_trips():
    page = trips_component.render_page([], 0, [])
    assert "const TRIPS = [];" in page


def test_render_html_loads_page_from_blob_url():
    """The srcdoc wrapper must carry the exact page and not break out of its <script>."""
    trips, t0 = trips_component.build_trips(_paths().assign(callsign="</script>x"), "phase", {})
    page = trips_component.render_page(trips, t0, [], height=500)
    html = trips_component.render_html(trips, t0, [], height=500)
    assert "URL.createObjectURL" in html
    script = html.split("<script>", 1)[1].rsplit("</script>", 1)[0]
    assert "</script" not in script.lower()
    embedded = json.loads(re.search(r"const page=(\".*\");document", script).group(1))
    assert embedded == page


# --- charts -----------------------------------------------------------------------------------


def test_chart_builders_return_none_on_empty():
    empty = pd.DataFrame()
    assert charts.hourly_traffic(empty) is None
    assert charts.airline_share(empty) is None
    assert charts.airport_trend(empty, "LHBP") is None
    assert charts.top_routes(empty, "LHBP", "arrival") is None
    assert charts.category_breakdown(empty) is None
    assert charts.top_types(empty) is None
    assert charts.altitude_distribution(empty) is None


def test_chart_builders_on_real_marts():
    marts_dir = REPO / "data" / "local" / "dev" / "marts"
    if not (marts_dir / "fct_flights.parquet").exists():
        pytest.skip("no local recording")
    m = {name: data.load_mart(marts_dir, name) for name in data.MARTS}
    assert charts.hourly_traffic(m["mart_hourly_traffic"]) is not None
    assert charts.airline_share(m["mart_airline_share"]) is not None
    assert charts.altitude_distribution(m["mart_altitude_distribution"]) is not None
    assert charts.top_routes(m["mart_airport_routes"], "LHBP", "departure") is not None
    assert charts.top_types(m["fct_flights"]) is not None


# --- About-tab constants mirror dbt vars ------------------------------------------------------


def test_about_thresholds_match_dbt_vars():
    yaml = pytest.importorskip("yaml")
    dbt_vars = yaml.safe_load((REPO / "transform" / "dbt_project.yml").read_text())["vars"]
    source = (REPO / "app" / "streamlit_app.py").read_text(encoding="utf-8")
    expected = {
        "CLIMB_FPM": dbt_vars["climb_fpm"],
        "DESCENT_FPM": dbt_vars["descent_fpm"],
        "SESSION_GAP_MINUTES": dbt_vars["session_gap_minutes"],
        "MIN_GROUND_MINUTES": dbt_vars["min_ground_minutes"],
        "AIRPORT_RADIUS_KM": dbt_vars["airport_radius_km"],
        "AIRPORT_MAX_ALTITUDE_FT": dbt_vars["airport_max_altitude_ft"],
    }
    for name, value in expected.items():
        assert re.search(rf"^{name} = {value}$", source, re.M), name
