"""Run the dbt unit tests for sessionization and phase labelling from pytest.

The SQL logic is tested where it lives (transform/models/intermediate/_unit_tests.yml); this
wrapper makes `pytest` fail when that logic breaks. Upstream models are built with `--empty`
(zero rows) into a scratch database so dbt can read their column types. Skipped if dbt is not
installed.
"""

from pathlib import Path

import pytest

dbt_main = pytest.importorskip("dbt.cli.main")

TRANSFORM_DIR = Path(__file__).resolve().parent.parent / "transform"


def test_sessionization_and_phase_unit_tests_pass(monkeypatch):
    monkeypatch.chdir(TRANSFORM_DIR)
    monkeypatch.setenv("DBT_PROFILES_DIR", str(TRANSFORM_DIR))
    (TRANSFORM_DIR / "target" / "unit_marts").mkdir(parents=True, exist_ok=True)

    result = dbt_main.dbtRunner().invoke(
        [
            "build",
            "--target",
            "unit",
            "--select",
            "+int_flight_phases",
            "--empty",
            "--exclude-resource-type",
            "test",
            "--quiet",
        ]
    )

    assert result.success, result.exception
    unit_results = [r for r in result.result.results if r.node.resource_type == "unit_test"]
    assert {r.node.name for r in unit_results} == {
        "sessionization_splits_on_gap_and_takeoff",
        "phases_follow_vertical_rate_thresholds_and_border",
    }
    assert all(r.status == "pass" for r in unit_results)
