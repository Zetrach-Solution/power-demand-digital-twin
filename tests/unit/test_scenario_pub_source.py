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
        prices: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.builds = {"estimate.3": BUILD_RUN} if builds is None else builds
        self.stations = stations or {}
        self.prices = prices or {}  # pub.area_price's rows of BUILD_RUN by utility, in delivery order
        self.who, self.seen, self.closed = who, [], False

    def execute(self, sql: str, params: Any = None) -> Any:
        if sql.startswith("SELECT current_user"):
            return _Rows([{"who": self.who}])
        self.seen.append((sql, params))
        if sql == PubBaseCaseSource.BUILD:
            run_id = self.builds.get(params[0])
            return _Rows([{"run_id": run_id}] if run_id else [])
        if sql == PubBaseCaseSource.AREA_PRICE:
            run_id, utility = params
            return _Rows(self.prices.get(utility, []) if run_id == BUILD_RUN else [])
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


def slots(area: str, n: int = 2 * HOURS) -> list[dict[str, Any]]:
    """pub.area_price's rows of one utility in delivery order: slot i of the year at price i yen per kWh."""
    return [{"price_area": area, "price_yen_per_kwh": float(i)} for i in range(n)]


def test_the_area_price_pairs_each_hours_two_slots_in_order_and_is_read_once_per_build_and_utility():
    conn = FakePub(prices={"TEPCO": slots("tokyo"), "KANSAI": slots("kansai")})
    src = source(conn)
    price = src.area_price(resolved(), "TEPCO/A1")
    assert price is not None and price.price_area == "tokyo" and price.fiscal_year == 2024
    # hour 0 is the slots of 00:00-00:30 and 00:30-01:00, priced 0 and 1 here
    assert np.array_equal(price.yen_per_kwh, np.arange(HOURS) * 2 + 0.5)
    for key in ("TEPCO/A2", "TEPCO/A1", "KANSAI/1"):
        src.area_price(resolved(), key)
    reads = [p for s, p in conn.seen if s == PubBaseCaseSource.AREA_PRICE]
    assert reads == [(BUILD_RUN, "TEPCO"), (BUILD_RUN, "KANSAI")]
    for sql, params in conn.seen:
        assert "%s" in sql and not any(str(v) in sql for v in params), sql


def test_no_area_price_row_gives_none_and_a_short_year_or_two_areas_raise_naming_the_build():
    two = slots("kyushu")[:-1] + slots("chugoku")[:1]
    src = source(FakePub(prices={"TEPCO": slots("tokyo", 2 * HOURS - 48), "KYUSHU": two}))
    assert src.area_price(resolved(), "OKINAWA/1") is None
    with pytest.raises(ValueError, match=f"build {BUILD_RUN}, utility TEPCO: {2 * HOURS - 48} slots"):
        src.area_price(resolved(), "TEPCO/A1")
    with pytest.raises(ValueError, match=f"build {BUILD_RUN}, utility KYUSHU: 2 price areas"):
        src.area_price(resolved(), "KYUSHU/1")


# ---- the headroom's inputs of a published build (tier 1 of scenario_run, decision 0081 point 7) -----------------------------------------------
NAMES = ("long_feeder_radius_km", "headroom_claim_id")


class FakeHeadroomPub(FakePub):
    """The four reads of headroom_inputs, answered by statement, for the build BUILD_RUN alone."""

    def __init__(self, info: dict[str, Any] | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        self.info = {"estimate_version": "estimate.3", "as_of": "2026-10-23"} if info is None else info

    def execute(self, sql: str, params: Any = None) -> Any:
        if sql.startswith("SELECT current_user"):
            return _Rows([{"who": self.who}])
        self.seen.append((sql, params))
        if params[0] != BUILD_RUN:
            return _Rows([])
        roster = {"key": "TEPCO/A1", "area": "TEPCO", "operating_capacity_mw": "12.3", "operating_capacity_source": "opcap_mva", "member": True,
                  "reverse_eligible": True, "load_eligible": True, "layer": "z1", "series_basis": "own", "ineligible_reason": None, "radius_km": 4.5}
        return _Rows({PubBaseCaseSource.BUILD_INFO: lambda: [self.info] if self.info else [],
                      PubBaseCaseSource.DEFINITIONS: lambda: [{"name": n, "value": "4"} for n in params[1]],
                      PubBaseCaseSource.ROSTER: lambda: [roster, {**roster, "key": "TEPCO/A2", "operating_capacity_mw": None}],
                      PubBaseCaseSource.NETS: lambda: [{"station_key": "TEPCO/A1", "net": memoryview(series(3)["net"])}]}[sql]())


def test_the_headroom_inputs_are_the_builds_roster_definitions_and_net_series_every_value_bound():
    conn = FakeHeadroomPub()
    got = source(conn).headroom_inputs(BUILD_RUN, NAMES)
    assert got["model_version"] == "estimate.3" and got["as_of"] == "2026-10-23"
    assert got["definitions"] == {n: "4" for n in NAMES}
    # the real capacity arrives as its text and becomes the double the loader reads, never float32's widening
    assert [r["operating_capacity_mw"] for r in got["roster"]] == [12.3, None] and got["roster"][0]["member"] is True
    assert got["nets"] == {"TEPCO/A1": series(3)["net"]}
    for sql, params in conn.seen:
        assert "%s" in sql and not any(str(v) in sql for v in params), sql
    assert (PubBaseCaseSource.DEFINITIONS, (BUILD_RUN, list(NAMES))) in conn.seen


def test_the_headroom_reads_reach_only_what_migrate_pub_202612211300_grants_the_runner():
    import re

    text = " ".join((PubBaseCaseSource.BUILD_INFO, PubBaseCaseSource.DEFINITIONS, PubBaseCaseSource.ROSTER, PubBaseCaseSource.NETS))
    assert set(re.findall(r"\b(pub|pub_internal|metadata)\.([a-z_]+)", text)) == {
        ("metadata", "build_info"), ("metadata", "build_definition"), ("pub", "station"), ("pub", "station_series"), ("pub_internal", "station_internal")}
    granted = {"run_id", "station_key", "load_eligible", "layer", "series_basis", "ineligible_reason", "radius_km"}
    assert set(re.findall(r"\bi\.([a-z_]+)", PubBaseCaseSource.ROSTER)) <= granted


def test_a_build_not_recorded_or_without_a_model_version_raises_lookup_error():
    with pytest.raises(LookupError, match="build other is not in metadata.build_info"):
        source(FakeHeadroomPub()).headroom_inputs("other", NAMES)
    with pytest.raises(LookupError, match="records no estimate_version"):
        source(FakeHeadroomPub(info={"estimate_version": None, "as_of": "2026-10-23"})).headroom_inputs(BUILD_RUN, NAMES)


def test_from_env_reads_the_runners_dsn_file(tmp_path: Path):
    with pytest.raises(RuntimeError, match="PGDT_PUB_DSN_RUNNER_FILE is not set"):
        PubBaseCaseSource.from_env({})
    path = tmp_path / "runner.dsn"
    path.write_text("host=127.0.0.1 dbname=pgdt_pub user=pub_scenario_runner\n", encoding="utf-8")
    assert PubBaseCaseSource.from_env({job.DSN_FILE_VAR: str(path)}).dsn.endswith("user=pub_scenario_runner")
