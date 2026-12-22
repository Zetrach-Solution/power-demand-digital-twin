"""pddt_scenarios.pub_source: the base case of a resolved model version from its published build, on a stand-in connection with synthetic
float16 bytes. No database and no network."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from pddt_scenarios import job
from pddt_scenarios.base_case import HOURS
from pddt_scenarios.pub_source import PUBLISHED_WEATHER_YEAR, PubBaseCaseSource
from pddt_scenarios.tracking import ResolvedBaseCase

BUILD_RUN = "build-1"


def resolved(version: str = "3", weather_year: int = 2024) -> ResolvedBaseCase:
    return ResolvedBaseCase("estimate", "champion", version, None, None, weather_year)


def series(seed: int) -> dict[str, Any]:
    """One station's row: float16 MW bytes, as the build loads them."""
    rng = np.random.default_rng(seed)
    gross = rng.uniform(1, 5, HOURS)
    pv = np.clip(rng.normal(1, 1, HOURS), 0, None)
    return {
        name: (v.astype("<f2").tobytes())
        for name, v in (("net", gross - pv), ("gross", gross), ("pv", pv))
    }


class FakePub:
    """The three tables a base case reads, answered by statement, with every (statement, values) recorded."""

    def __init__(
        self,
        builds: dict[str, str] | None = None,
        stations: dict[str, dict[str, Any]] | None = None,
        who: str = job.RUNNER_ROLE,
    ) -> None:
        self.builds = {"estimate.3": BUILD_RUN} if builds is None else builds
        self.stations = stations or {}
        self.who, self.seen, self.closed = who, [], False

    def execute(self, sql: str, params: Any = None) -> Any:
        if sql.startswith("SELECT current_user"):
            return _Rows([{"who": self.who}])
        self.seen.append((sql, params))
        if sql == PubBaseCaseSource.BUILD:
            run_id = self.builds.get(params[0])
            return _Rows([{"run_id": run_id}] if run_id else [])
        assert sql == PubBaseCaseSource.SERIES
        run_id, key = params
        row = self.stations.get(key) if run_id == BUILD_RUN else None
        return _Rows([row] if row else [])

    def close(self) -> None:
        self.closed = True


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


def source(conn: FakePub) -> PubBaseCaseSource:
    return PubBaseCaseSource("dsn", connect=lambda dsn: conn)


def test_a_base_case_is_the_builds_float16_megawatts_in_kilowatts():
    row = {**series(1), "operating_capacity_mw": 12.5}
    conn = FakePub(stations={"TEPCO/A1": row})
    case = source(conn).base_case(resolved(), "TEPCO/A1")
    for attr, name in (("net_flow_kw", "net"), ("demand_kw", "gross"), ("pv_kw", "pv")):
        expected = np.frombuffer(row[name], dtype="<f2").astype(np.float64) * 1000
        assert np.array_equal(getattr(case, attr), expected), attr
    assert case.capacity_kva == 12500.0 and case.station_id == "TEPCO/A1"


def test_the_build_is_looked_up_once_per_resolved_version_and_every_value_is_bound():
    conn = FakePub(
        builds={"estimate.3": BUILD_RUN, "estimate.4": BUILD_RUN},
        stations={k: {**series(i), "operating_capacity_mw": 10.0} for i, k in enumerate(("KYUSHU/1", "KYUSHU/2"))},
    )
    src = source(conn)
    for version in ("3", "3", "4"):
        for key in ("KYUSHU/1", "KYUSHU/2"):
            src.base_case(resolved(version), key)
    builds = [p for s, p in conn.seen if s == PubBaseCaseSource.BUILD]
    assert builds == [("estimate.3",), ("estimate.4",)]
    for sql, params in conn.seen:
        assert "%s" in sql and not any(str(v) in sql for v in params), sql


def test_a_version_with_no_published_build_raises_naming_the_model_uri():
    with pytest.raises(LookupError, match="no published build of models:/estimate/9"):
        source(FakePub()).base_case(resolved("9"), "TEPCO/A1")


def test_a_station_with_no_series_raises_lookup_error():
    with pytest.raises(LookupError, match="TEPCO/A1: no published series"):
        source(FakePub()).base_case(resolved(), "TEPCO/A1")


def test_a_station_with_no_capacity_raises_value_error_naming_it():
    conn = FakePub(stations={"TEPCO/A1": {**series(2), "operating_capacity_mw": None}})
    with pytest.raises(ValueError, match="TEPCO/A1: no operating capacity"):
        source(conn).base_case(resolved(), "TEPCO/A1")


def test_a_bare_station_id_raises_asking_for_the_register_key():
    src = source(FakePub())
    assert src.area_of("TEPCO/A1") == "TEPCO"
    for bare in ("A1", "/A1", "TEPCO/"):
        with pytest.raises(ValueError, match="register key UTILITY/station_id"):
            src.area_of(bare)
    with pytest.raises(ValueError, match="register key"):
        src.base_case(resolved(), "A1")


def test_a_weather_year_other_than_the_published_one_raises():
    assert PUBLISHED_WEATHER_YEAR == 2024
    conn = FakePub()
    with pytest.raises(ValueError, match="weather year 2023"):
        source(conn).base_case(resolved(weather_year=2023), "TEPCO/A1")
    assert conn.seen == []


def test_it_refuses_a_connection_as_any_other_role():
    conn = FakePub(who="pub_api_ro")
    with pytest.raises(RuntimeError, match="connects as pub_api_ro, not pub_scenario_runner"):
        source(conn).base_case(resolved(), "TEPCO/A1")
    assert conn.closed and conn.seen == []


def test_from_env_reads_the_runners_dsn_file(tmp_path: Path):
    with pytest.raises(RuntimeError, match="PGDT_PUB_DSN_RUNNER_FILE is not set"):
        PubBaseCaseSource.from_env({})
    path = tmp_path / "runner.dsn"
    path.write_text("host=127.0.0.1 dbname=pgdt_pub user=pub_scenario_runner\n", encoding="utf-8")
    assert PubBaseCaseSource.from_env({job.DSN_FILE_VAR: str(path)}).dsn.endswith("user=pub_scenario_runner")
