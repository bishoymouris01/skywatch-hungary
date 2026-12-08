from pathlib import Path

import httpx
import pyarrow.parquet as pq
import respx

from ingest import fetch_aircraft_db as adb

CSV = (
    "'icao24','registration','typecode','manufacturerIcao','manufacturerName','model',"
    "'operator','operatorIcao','owner','categoryDescription','icaoAircraftClass','built'\n"
    "'471f9a','HA-LVA','A21N','AIRBUS','Airbus','A321-271NX','Wizz Air','WZZ','',"
    "'Large (75000 to 300000 lbs)','L2J',2021-01-01\n"
    "'4B1805',HB-JNA,B77W,BOEING,'Boeing, Company',777-3DEER,'','SWR','','',L2J,\n"
    "'abcdef','N1','C172','','','','','','','','L1P',\n"
)


def write_csv(tmp_path: Path) -> Path:
    path = tmp_path / "db.csv"
    path.write_text(CSV, encoding="utf-8")
    return path


def test_iter_aircraft_parses_single_quoted_csv_and_filters(tmp_path):
    rows = list(adb.iter_aircraft(write_csv(tmp_path), {"471f9a", "4b1805"}))

    assert [r["icao24"] for r in rows] == ["471f9a", "4b1805"]
    assert rows[0]["operator_icao"] == "WZZ"
    assert rows[0]["owner"] is None  # '' -> null
    assert rows[1]["manufacturer_name"] == "Boeing, Company"  # comma inside quotes
    assert rows[1]["typecode"] == "B77W"


def test_build_reference_keeps_previous_rows(tmp_path):
    csv_path = write_csv(tmp_path)
    out = tmp_path / "aircraft.parquet"
    pq.write_table(adb.build_reference(csv_path, {"abcdef"}), out)

    table = adb.build_reference(csv_path, {"471f9a"}, existing=out)

    assert table.column("icao24").to_pylist() == ["471f9a", "abcdef"]


@respx.mock
def test_latest_dump_url_picks_newest_month():
    listing = (
        "<Key>metadata/aircraft-database-complete-2024-10.csv</Key>"
        "<Key>metadata/aircraft-database-complete-2025-08.csv</Key>"
        "<Key>metadata/aircraftDatabase-2025-09.csv</Key>"
    )
    respx.get(adb.LISTING_URL).mock(return_value=httpx.Response(200, text=listing))
    with httpx.Client() as http:
        assert adb.latest_dump_url(http).endswith("aircraft-database-complete-2025-08.csv")


@respx.mock
def test_latest_dump_url_falls_back_on_error():
    respx.get(adb.LISTING_URL).mock(return_value=httpx.Response(500))
    with httpx.Client() as http:
        assert adb.latest_dump_url(http) == adb.FALLBACK_URL
