"""The steps of one scenario run (pddt_scenarios.job, decision 0081 point 3), on PyIceberg's SQL catalog and an MLflow tracking store and
registry, each over SQLite in a temporary folder, with an in-memory run store and a synthetic base case source. Nothing here reaches a
network or a database server."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")
pytest.importorskip("mlflow")

import mlflow  # noqa: E402
from mlflow import MlflowClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

from pddt_scenarios import job, lake, tracking  # noqa: E402
from pddt_scenarios.base_case import HOURS, AreaPrice, BaseCase, Delta, apply_delta  # noqa: E402
from pddt_scenarios.engine import ONE_AT_A_TIME, SWEEP_PERCENT, one_at_a_time, run, sweep  # noqa: E402
from pddt_scenarios.sizing import EFFICIENCY, storage_hint  # noqa: E402
from pddt_scenarios.spec import SIZE_KW_MAX, ScenarioSpec, canonical_json, spec_hash  # noqa: E402
from pddt_scenarios.tracking import ResolvedBaseCase  # noqa: E402


class MemoryRuns:
    """The run rows, in memory: what scenario.scenario_run holds, with the store's status rules."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def add(
        self, spec: ScenarioSpec, organisation: str = "utility-a", status: str = "queued"
    ) -> str:
        run_id = str(uuid.uuid4())
        self.rows[run_id] = {
            "spec_json": json.loads(canonical_json(spec)),
            "organisation": organisation,
            "status": status,
            "error": None,
            "base_build": None,
        }
        return run_id

    def claim(self, run_id: str) -> tuple[ScenarioSpec, str]:
        row = self.rows[run_id]
        if row["status"] != job.QUEUED:
            raise job.RunRefused(f"run {run_id} is {row['status']}")
        row["status"] = job.RUNNING
        return ScenarioSpec.model_validate(row["spec_json"]), row["organisation"]

    def load(self, run_id: str) -> tuple[ScenarioSpec, str, str]:
        row = self.rows[run_id]
        return ScenarioSpec.model_validate(row["spec_json"]), row["organisation"], row["status"]

    def finish(self, run_id: str, status: str, error: str | None = None) -> bool:
        row = self.rows[run_id]
        if row["status"] != job.RUNNING:
            return False
        row["status"], row["error"] = status, error
        return True

    def record_base(self, run_id: str, build: str) -> None:
        row = self.rows[run_id]
        if row["status"] == job.RUNNING:
            row["base_build"] = build


class Synthetic:
    """A base case per station from a seed: stations named <area>-<n>, so the area is the name's first part."""

    def __init__(self, broken: str | None = None) -> None:
        self.broken = broken
        self.versions: list[str] = []  # the model version each base case was asked of
        self.priced: list[str] = []  # the stations whose area price was asked

    def area_of(self, station_id: str) -> str:
        return station_id.split("-")[0]

    def build(self, resolved: ResolvedBaseCase) -> str:
        return f"build-of-{resolved.model_name}.{resolved.version}"

    def base_case(self, resolved: ResolvedBaseCase, station_id: str) -> BaseCase:
        self.versions.append(resolved.version)
        if station_id == self.broken:
            raise RuntimeError(f"no base case for {station_id}")
        rng = np.random.default_rng(sum(map(ord, station_id)))
        demand = rng.uniform(50, 150, HOURS)
        pv = np.clip(rng.normal(30, 20, HOURS), 0, None)
        return BaseCase(station_id, demand - pv, demand, pv, 400)

    def area_price(self, resolved: ResolvedBaseCase, station_id: str) -> AreaPrice | None:
        """The area's price, one day's shape all year; none for okinawa, which JEPX does not price. Each read is counted."""
        area = self.area_of(station_id)
        self.priced.append(station_id)
        if area == "okinawa":
            return None
        return AreaPrice(area, resolved.weather_year, AREA_PRICE)


AREA_DAY = [10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3
AREA_PRICE = (AREA_DAY * (HOURS // 24))[:HOURS]


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MlflowClient]:
    """A SQLite MLflow with the registered model `m`: version 1 at `@champion`, and version 2."""
    # MLflow's default artifact root is relative to the working directory
    monkeypatch.chdir(tmp_path)
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    c = MlflowClient(uri, registry_uri=uri)
    experiment = c.create_experiment("estimate")
    c.create_registered_model("m")
    for _ in range(2):
        source = c.create_run(experiment)
        c.set_terminated(source.info.run_id)
        c.create_model_version("m", f"runs:/{source.info.run_id}/model", run_id=source.info.run_id)
    c.set_registered_model_alias("m", "champion", "1")
    yield c
    while mlflow.active_run() is not None:
        mlflow.end_run()


@pytest.fixture
def catalog(tmp_path: Path) -> SqlCatalog:
    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    return SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri()
    )


def _spec() -> ScenarioSpec:
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": 2024},
            "modifications": [
                {"type": "add_pv", "station_id": "kanto-1", "size_kw": 120},
                {"type": "add_load", "station_id": "kyushu-1", "size_kw": 40, "profile": "flat"},
                {"type": "add_load", "station_id": "kanto-1", "size_kw": 25, "profile": "demand"},
                {"type": "add_storage", "station_id": "kanto-2", "power_kw": 50, "duration_h": 2},
            ],
        }
    )


def _same(a: Delta, b: Delta) -> bool:
    return (
        a.station_id == b.station_id
        and dict(a.kpis) == dict(b.kpis)
        and all(np.array_equal(getattr(a, s), getattr(b, s)) for s in lake._SERIES)
    )


def test_a_queued_run_goes_through_plan_every_area_and_succeed(
    catalog: SqlCatalog, client: MlflowClient
):
    store, source, spec = MemoryRuns(), Synthetic(), _spec()
    run_id = store.add(spec)
    areas = job.plan(
        run_id, store=store, catalog=catalog, source=source, client=client, dag_run_id="manual__1"
    )
    assert areas == ["kanto", "kyushu"] and store.rows[run_id]["status"] == "running"
    assert (
        store.rows[run_id]["base_build"] == "build-of-m.1"
    )  # the champion's build, recorded at plan
    written = {
        a: job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
        for a in areas
    }
    assert written == {"kanto": 2, "kyushu": 1}
    assert (
        job.run_area(run_id, "chubu", store=store, catalog=catalog, source=source, client=client)
        == 0
    )
    job.succeed(run_id, store=store, catalog=catalog, client=client)
    assert store.rows[run_id]["status"] == "succeeded" and store.rows[run_id]["error"] is None

    # one MLflow run (tracking.scenario_run): the base case resolved once at plan, each area's snapshot, the summary of every station
    logged = tracking.find_run(run_id, client)
    resolved = ResolvedBaseCase.from_run(logged)
    assert logged.info.status == "FINISHED" and logged.info.run_name == run_id
    assert logged.data.tags["dag_run_id"] == "manual__1" and resolved.version == "1"
    assert logged.data.params["scenario_version"] == spec_hash(spec)
    assert [d.dataset.name for d in logged.inputs.dataset_inputs] == [job.HOURLY] * 2
    assert logged.data.metrics["stations"] == 3

    # the version is the spec's, and each station's delta is the engine's on that station's modifications, KPIs included
    version = spec_hash(spec)
    assert [
        r["spec_hash"] for r in catalog.load_table(lake.VERSION_TABLE).scan().to_arrow().to_pylist()
    ] == [version]
    read = lake.read_result(catalog, version, run_id)
    assert [d.station_id for d in read] == ["kanto-1", "kanto-2", "kyushu-1"]
    for d in read:
        base, here = source.base_case(resolved, d.station_id), job.station_spec(spec, d.station_id)
        expected = run(base, here)
        curve = {k: v for k, v in d.kpis.items() if k.startswith("sweep.")}
        assert curve == sweep(base, here) and len(curve) == len(SWEEP_PERCENT) * 4, d.station_id
        hint = {k: v for k, v in d.kpis.items() if k.startswith("storage_hint.")}
        assert hint == storage_hint(apply_delta(base, expected), EFFICIENCY), d.station_id
        # the efficiency sensitivity only at the station with storage, entered at 1.0: the four other points
        efficiency = {k: v for k, v in d.kpis.items() if k.startswith("efficiency.")}
        oat = one_at_a_time(base, here)
        assert efficiency == {k: v for k, v in oat.items() if k.startswith("efficiency.")}
        assert len(efficiency) == (16 if d.station_id == "kanto-2" else 0), d.station_id
        # every one-at-a-time row is the engine's
        prefixes = {i.prefix for i in ONE_AT_A_TIME}
        assert {k: v for k, v in d.kpis.items() if k.split(".")[0] in prefixes} == oat
        rows = curve | hint | oat
        trimmed = replace(d, kpis={k: v for k, v in d.kpis.items() if k not in rows})
        assert _same(trimmed, expected), d.station_id  # the run's own rows as before
    assert [m.type for m in job.station_spec(spec, "kanto-1").modifications] == [
        "add_pv",
        "add_load",
    ]


def _screened(
    spec: ScenarioSpec, catalog: SqlCatalog, client: MlflowClient
) -> dict[str, dict[str, float]]:
    """Each station's KPIs of one run of `spec` taken through plan, every area and succeed."""
    store, source = MemoryRuns(), Synthetic()
    run_id = store.add(spec)
    for a in job.plan(run_id, store=store, catalog=catalog, source=source, client=client):
        job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
    job.succeed(run_id, store=store, catalog=catalog, client=client)
    return {d.station_id: dict(d.kpis) for d in lake.read_result(catalog, spec_hash(spec), run_id)}


@pytest.mark.parametrize("stations", [["kanto-1", "kyushu-2"], ["kanto-1", "kanto-3", "kyushu-2"]])
def test_each_station_of_a_multi_site_screening_gets_the_kpis_of_its_own_one_station_run(
    catalog: SqlCatalog, client: MlflowClient, stations: list[str]
):
    """Multi-site screening (#1940): the What-if form submits one project's parts, in the same order, at every station of one spec. Each station is
    run on its own base case alone (`station_spec`), so its KPIs are the ones a run of the project at that station alone gets, whatever the others."""
    parts = [
        {"type": "add_pv", "size_kw": 120},
        {"type": "add_storage", "power_kw": 50, "duration_h": 2},
    ]

    def at(*where: str) -> ScenarioSpec:
        mods = [{**p, "station_id": s} for s in where for p in parts]
        return ScenarioSpec.model_validate(
            {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": mods}
        )

    together = _screened(at(*stations), catalog, client)
    assert sorted(together) == sorted(stations)
    for s in stations:
        assert together[s] == _screened(at(s), catalog, client)[s], s


AREA_STATIONS = 2500  # an area screening's measure (#2022): about the largest utility area's counted substations
RUN_AREA_LIMIT_S = 60 * 60  # the DAG's run_area execution_timeout


def test_an_area_screening_at_2500_stations_of_one_area_runs_in_one_run_area_within_its_limit(
    catalog: SqlCatalog, client: MlflowClient
):
    """Area screening (#2022): one added load at every counted substation of one area is one run_area on the synthetic source. The wall time is
    printed (pytest -s) as the measure the pull request states against the DAG's 60-minute run_area limit."""
    import time

    mods = [
        {"type": "add_load", "station_id": f"kanto-{i}", "size_kw": 500, "profile": "flat"}
        for i in range(AREA_STATIONS)
    ]
    spec = ScenarioSpec.model_validate(
        {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": mods}
    )
    store, source = MemoryRuns(), Synthetic()
    run_id = store.add(spec)
    assert job.plan(run_id, store=store, catalog=catalog, source=source, client=client) == ["kanto"]
    started = time.perf_counter()
    n = job.run_area(run_id, "kanto", store=store, catalog=catalog, source=source, client=client)
    took = time.perf_counter() - started
    print(f"run_area at {n} stations of one area: {took:.1f} s on the synthetic source")
    assert n == AREA_STATIONS and took < RUN_AREA_LIMIT_S


ARBITRAGE_AREA_LIMIT_S = 30 * 60  # #2073's stop rule at AREA_STATIONS: half the DAG's limit, so a slower host still fits
# A tenth of an area (#2077): each station runs alone (`station_spec`), so the wall time scales by station. lake.write_result writes a run in station
# batches (#2113), so the test above no longer holds the run's hourly rows in memory at once.
ARBITRAGE_STATIONS = AREA_STATIONS // 10


def test_a_battery_siting_screening_shares_one_curve_and_runs_in_one_run_area_at_a_rate_within_its_limit(
    catalog: SqlCatalog, client: MlflowClient
):
    """Battery siting (#2073): one arbitrage store at every station of one area, the run's one price curve sent once at spec level, is one
    run_area on the synthetic source; every station trades the same curve, so a station's KPIs are those of its store carrying the curve.
    The wall time and its rate at AREA_STATIONS are printed (pytest -s), the measure the pull request states against the DAG's 60-minute run_area limit."""
    import time

    day = [10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3
    price = (day * (HOURS // 24))[:HOURS]
    store = {"type": "add_storage", "power_kw": 50, "duration_h": 2, "round_trip_efficiency": 0.9, "dispatch": "arbitrage"}
    mods = [{**store, "station_id": f"kanto-{i}"} for i in range(ARBITRAGE_STATIONS)]
    spec = ScenarioSpec.model_validate(
        {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": mods, "price_yen_per_kwh": price}
    )
    assert canonical_json(spec).count(b"price_yen_per_kwh") == 1
    runs, source = MemoryRuns(), Synthetic()
    run_id = runs.add(spec)
    assert job.plan(run_id, store=runs, catalog=catalog, source=source, client=client) == ["kanto"]
    started = time.perf_counter()
    n = job.run_area(run_id, "kanto", store=runs, catalog=catalog, source=source, client=client)
    took = time.perf_counter() - started
    at_area = took * AREA_STATIONS / n
    print(f"run_area at {n} arbitrage stations of one area on one price curve: {took:.1f} s on the synthetic source, {at_area:.1f} s at {AREA_STATIONS}")
    assert n == ARBITRAGE_STATIONS and at_area < ARBITRAGE_AREA_LIMIT_S
    resolved = ResolvedBaseCase.from_run(tracking.find_run(run_id, client))
    one = ScenarioSpec.model_validate(
        {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": [{**mods[7], "price_yen_per_kwh": price}]}
    )
    kpis = {d.station_id: d.kpis for d in lake.read_result(catalog, spec_hash(spec), run_id)}
    assert kpis["kanto-7"]["0.add_storage.arbitrage_revenue_yen"] == run(source.base_case(resolved, "kanto-7"), one).kpis[
        "0.add_storage.arbitrage_revenue_yen"]
    assert source.priced == []  # the spec's curve priced every store: no area price was read


def test_a_battery_siting_screening_with_no_curve_trades_the_area_price_at_a_rate_within_its_limit(
    catalog: SqlCatalog, client: MlflowClient
):
    """Battery siting on the area price (#2102): no curve on the spec or a store, so each station's store trades its area's JEPX price,
    asked once per station that needs it, and gives the KPIs of the store carrying that curve. The wall time and its rate at AREA_STATIONS
    are printed (pytest -s), the measure the pull request states beside #2077's."""
    import time

    store = {"type": "add_storage", "power_kw": 50, "duration_h": 2, "round_trip_efficiency": 0.9, "dispatch": "arbitrage"}
    mods = [{**store, "station_id": f"kanto-{i}"} for i in range(ARBITRAGE_STATIONS)]
    spec = ScenarioSpec.model_validate({"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": mods})
    assert b"price_yen_per_kwh" not in canonical_json(spec)
    runs, source = MemoryRuns(), Synthetic()
    run_id = runs.add(spec)
    job.plan(run_id, store=runs, catalog=catalog, source=source, client=client)
    started = time.perf_counter()
    n = job.run_area(run_id, "kanto", store=runs, catalog=catalog, source=source, client=client)
    took = time.perf_counter() - started
    at_area = took * AREA_STATIONS / n
    print(f"run_area at {n} arbitrage stations of one area on the area price: {took:.1f} s on the synthetic source, {at_area:.1f} s at {AREA_STATIONS}")
    assert n == ARBITRAGE_STATIONS and at_area < ARBITRAGE_AREA_LIMIT_S
    assert sorted(source.priced) == sorted(m["station_id"] for m in mods)
    resolved = ResolvedBaseCase.from_run(tracking.find_run(run_id, client))
    one = ScenarioSpec.model_validate(
        {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": [{**mods[7], "price_yen_per_kwh": AREA_PRICE}]}
    )
    kpis = {d.station_id: d.kpis for d in lake.read_result(catalog, spec_hash(spec), run_id)}
    carried = run(source.base_case(resolved, "kanto-7"), one).kpis
    assert {k: kpis["kanto-7"][k] for k in carried} == dict(carried)


def test_an_okinawa_store_with_no_curve_is_not_dispatched_and_the_run_succeeds(catalog: SqlCatalog, client: MlflowClient):
    """No market price area (#2102): an arbitrage store at a station JEPX does not price has an empty delta and its one flag, the run
    succeeds, and a station with no arbitrage store asks for no area price."""
    store = {"type": "add_storage", "power_kw": 50, "duration_h": 2, "dispatch": "arbitrage"}
    mods = [
        {**store, "station_id": "okinawa-1"},
        {**store, "station_id": "kanto-1"},
        {"type": "add_load", "station_id": "kanto-2", "size_kw": 40, "profile": "flat"},
    ]
    spec = ScenarioSpec.model_validate({"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": mods})
    runs, source = MemoryRuns(), Synthetic()
    run_id = runs.add(spec)
    for a in job.plan(run_id, store=runs, catalog=catalog, source=source, client=client):
        job.run_area(run_id, a, store=runs, catalog=catalog, source=source, client=client)
    job.succeed(run_id, store=runs, catalog=catalog, client=client)
    assert runs.rows[run_id]["status"] == job.SUCCEEDED
    assert sorted(source.priced) == ["kanto-1", "okinawa-1"]
    deltas = {d.station_id: d for d in lake.read_result(catalog, spec_hash(spec), run_id)}
    assert deltas["okinawa-1"].kpis["0.add_storage.arbitrage_no_market_price"] == 1
    assert deltas["okinawa-1"].is_empty() and "0.add_storage.arbitrage_revenue_yen" not in deltas["okinawa-1"].kpis
    assert "0.add_storage.arbitrage_no_market_price" not in deltas["kanto-1"].kpis
    assert "0.add_storage.arbitrage_revenue_yen" in deltas["kanto-1"].kpis


def test_the_kpi_snapshot_is_the_one_the_last_hourly_snapshot_names_and_none_without_one(
    catalog: SqlCatalog,
    client: MlflowClient,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(job, "_catalog", lambda: catalog)
    store, source = MemoryRuns(), Synthetic()
    run_id, empty = (
        store.add(_spec()),
        store.add(
            ScenarioSpec.model_validate({"base_case": {"model_name": "m", "weather_year": 2024}})
        ),
    )
    for a in job.plan(run_id, store=store, catalog=catalog, source=source, client=client):
        job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
    kpis = catalog.load_table(lake.KPI_TABLE)
    assert len(kpis.snapshots()) == 2  # one append per area: the last holds both areas' KPIs
    assert (
        job.kpi_snapshot(run_id, catalog=catalog, client=client)
        == kpis.current_snapshot().snapshot_id
    )
    assert job.plan(empty, store=store, catalog=catalog, source=source, client=client) == []
    assert (
        job.kpi_snapshot(empty, catalog=catalog, client=client) is None
    )  # no area wrote: nothing to read at
    for rid, line in ((run_id, str(kpis.current_snapshot().snapshot_id)), (empty, "")):
        assert job.kpi_snapshot_main(["--run-id", rid]) == 0
        assert capsys.readouterr().out.splitlines()[-1] == line


def test_maintain_expires_by_each_tables_retention_and_leaves_the_run_rows_and_results(
    catalog: SqlCatalog,
    client: MlflowClient,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    from datetime import UTC, datetime, timedelta

    monkeypatch.setattr(job, "_catalog", lambda: catalog)
    store, source = MemoryRuns(), Synthetic()
    run_id = store.add(_spec())
    for a in job.plan(run_id, store=store, catalog=catalog, source=source, client=client):
        job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
    job.succeed(run_id, store=store, catalog=catalog, client=client)
    rows, read = json.dumps(store.rows), lake.read_result(catalog, spec_hash(_spec()), run_id)
    assert job.maintain_main([]) == 0  # nothing is past the 5 days yet
    assert set(json.loads(capsys.readouterr().out.splitlines()[-1]).values()) == {0}
    counts = job.maintain(catalog=catalog, now=datetime.now(UTC) + timedelta(days=6))
    assert counts[".".join(lake.KPI_TABLE)] == counts[".".join(lake.HOURLY_TABLE)] == 1  # two areas: two appends each, one kept
    assert json.dumps(store.rows) == rows
    assert [d.station_id for d in lake.read_result(catalog, spec_hash(_spec()), run_id)] == [
        d.station_id for d in read
    ]


def test_a_run_that_is_not_queued_is_refused_at_claim_and_left_as_it_is(
    catalog: SqlCatalog, client: MlflowClient
):
    store = MemoryRuns()
    for status in ("running", "succeeded", "failed"):
        run_id = store.add(_spec(), status=status)
        with pytest.raises(job.RunRefused):
            job.plan(run_id, store=store, catalog=catalog, source=Synthetic(), client=client)
        assert store.rows[run_id]["status"] == status and store.rows[run_id]["error"] is None


def test_a_second_claim_of_the_same_run_is_refused(catalog: SqlCatalog, client: MlflowClient):
    store = MemoryRuns()
    run_id = store.add(_spec())
    job.plan(run_id, store=store, catalog=catalog, source=Synthetic(), client=client)
    with pytest.raises(job.RunRefused):
        job.plan(run_id, store=store, catalog=catalog, source=Synthetic(), client=client)
    assert store.rows[run_id]["status"] == "running"


def test_an_area_that_raises_marks_the_run_failed_with_its_error(
    catalog: SqlCatalog, client: MlflowClient
):
    store, source = MemoryRuns(), Synthetic(broken="kyushu-1")
    run_id = store.add(_spec())
    job.plan(run_id, store=store, catalog=catalog, source=source, client=client)
    with pytest.raises(RuntimeError, match="no base case for kyushu-1"):
        job.run_area(run_id, "kyushu", store=store, catalog=catalog, source=source, client=client)
    row = store.rows[run_id]
    assert row["status"] == "failed"
    assert row["error"] == "area kyushu: RuntimeError: no base case for kyushu-1"
    assert tracking.find_run(run_id, client).info.status == "FAILED"
    # nothing more happens to a failed run: another area is refused, succeed is refused, and fail leaves the first error
    with pytest.raises(job.RunRefused):
        job.run_area(run_id, "kanto", store=store, catalog=catalog, source=source, client=client)
    with pytest.raises(job.RunRefused):
        job.succeed(run_id, store=store, catalog=catalog, client=client)
    assert job.fail(run_id, store=store, error="later") is False
    assert row["error"] == "area kyushu: RuntimeError: no base case for kyushu-1"
    assert lake.read_result(catalog, spec_hash(_spec()), run_id) == []


def test_fail_marks_a_running_run_and_leaves_a_queued_one(
    catalog: SqlCatalog, client: MlflowClient
):
    store = MemoryRuns()
    queued, running = store.add(_spec()), store.add(_spec())
    job.plan(running, store=store, catalog=catalog, source=Synthetic(), client=client)
    assert (
        job.fail(queued, store=store, error="x") is False
        and store.rows[queued]["status"] == "queued"
    )
    assert job.fail(running, store=store, error="x" * 5000) is True
    assert (
        store.rows[running]["status"] == "failed"
        and len(store.rows[running]["error"]) == job.ERROR_MAX
    )


def test_a_plan_that_raises_after_the_claim_marks_the_run_failed(
    catalog: SqlCatalog, client: MlflowClient
):
    class NoArea(Synthetic):
        def area_of(self, station_id: str) -> str:
            raise KeyError(station_id)

    store = MemoryRuns()
    run_id = store.add(_spec())
    with pytest.raises(KeyError):
        job.plan(run_id, store=store, catalog=catalog, source=NoArea(), client=client)
    assert store.rows[run_id]["status"] == "failed" and store.rows[run_id]["error"].startswith(
        "plan: KeyError"
    )


@pytest.mark.parametrize(
    "modification, bound",
    [
        ({"type": "add_pv", "station_id": "kanto-1", "size_kw": 1e6}, str(SIZE_KW_MAX)),
        (
            {"type": "add_pv", "station_id": "kanto 1", "size_kw": 1.0},
            "String should match pattern",
        ),
    ],
)
def test_a_stored_spec_over_a_bound_fails_at_plan_with_the_bound_in_the_row(
    catalog: SqlCatalog, client: MlflowClient, modification: dict[str, Any], bound: str
):
    # A row stored before the bounds: its spec_json validated then, and the claim's own validation through ScenarioSpec refuses it now.
    store = MemoryRuns()
    run_id = store.add(_spec())
    store.rows[run_id]["spec_json"]["modifications"] = [modification]
    with pytest.raises(ValidationError):
        job.plan(run_id, store=store, catalog=catalog, source=Synthetic(), client=client)
    row = store.rows[run_id]
    assert row["status"] == "failed"
    assert row["error"].startswith("plan: ValidationError") and bound in row["error"]
    with pytest.raises(LookupError):
        tracking.find_run(run_id, client)


def test_every_area_reads_the_version_plan_resolved_after_the_alias_moved(
    catalog: SqlCatalog, client: MlflowClient
):
    store, source = MemoryRuns(), Synthetic()
    run_id = store.add(_spec())
    areas = job.plan(run_id, store=store, catalog=catalog, source=source, client=client)
    client.set_registered_model_alias("m", "champion", "2")
    for a in areas:
        job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
    assert source.versions == ["1"] * 3


def test_a_base_case_that_does_not_resolve_fails_the_run_at_plan(
    catalog: SqlCatalog, client: MlflowClient
):
    store, spec = MemoryRuns(), _spec()
    spec = spec.model_copy(
        update={"base_case": spec.base_case.model_copy(update={"alias": "nowhere"})}
    )
    run_id = store.add(spec)
    with pytest.raises(ValueError, match="models:/m@nowhere"):
        job.plan(run_id, store=store, catalog=catalog, source=Synthetic(), client=client)
    assert store.rows[run_id]["status"] == "failed" and store.rows[run_id]["error"].startswith(
        "plan: ValueError: models:/m@nowhere"
    )
    with pytest.raises(LookupError):
        tracking.find_run(run_id, client)


def test_a_step_refuses_to_log_without_the_tracking_uri():
    with pytest.raises(RuntimeError, match="MLFLOW_TRACKING_URI is not set"):
        job._client({})


def test_the_empty_spec_plans_no_area():
    spec = ScenarioSpec.model_validate({"base_case": {"model_name": "m", "weather_year": 2024}})
    assert job.stations(spec) == []


# ---- the PostgreSQL store, against a stand-in connection -----------------------------------------------------------------------------


class _Cursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class _Conn:
    def __init__(
        self, who: str = "pub_scenario_runner", answers: list[list[dict[str, Any]]] | None = None
    ) -> None:
        self.who, self.answers, self.seen, self.closed = who, list(answers or []), [], False

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        if sql.startswith("SELECT current_user"):
            return _Cursor([{"who": self.who}])
        self.seen.append((sql, params))
        return _Cursor(self.answers.pop(0))

    def close(self) -> None:
        self.closed = True


def test_the_store_refuses_a_connection_as_any_other_role():
    conn = _Conn(who="pub_scenario_w")
    store = job.PgRunStore("dsn", connect=lambda dsn: conn)
    with pytest.raises(RuntimeError, match="connects as pub_scenario_w, not pub_scenario_runner"):
        store.load(str(uuid.uuid4()))
    assert conn.closed and conn.seen == []


def test_the_store_binds_every_value_and_claims_queued_rows_only():
    spec_json = json.loads(canonical_json(_spec()))
    run_id = str(uuid.uuid4())
    conn = _Conn(
        answers=[
            [{"spec_json": spec_json, "organisation": "utility-a"}],
            [],
            [{"spec_json": spec_json, "organisation": "utility-a", "status": "running"}],
            [{"run_id": run_id}],
        ]
    )
    store = job.PgRunStore("dsn", dag_run_id="manual__1", connect=lambda dsn: conn)
    spec, organisation = store.claim(run_id)
    assert spec == _spec() and organisation == "utility-a"
    with pytest.raises(job.RunRefused, match="is running, not queued"):
        store.claim(run_id)
    assert store.finish(run_id, "succeeded") is True
    claim, again, load, finish = conn.seen
    assert claim == (job.PgRunStore.CLAIM, ("manual__1", run_id)) and again == claim
    assert "AND status = 'queued'" in claim[0] and "AND status = 'running'" in finish[0]
    assert load == (job.PgRunStore.LOAD, (run_id,)) and finish[1] == ("succeeded", None, run_id)
    assert "%s" in claim[0] and run_id not in claim[0]  # bound, never formatted into the statement
    with pytest.raises(ValueError):
        store.finish(run_id, "queued")


def test_the_store_records_the_base_build_of_a_running_row_only_bound():
    run_id = str(uuid.uuid4())
    conn = _Conn(answers=[[{"run_id": run_id}]])
    job.PgRunStore("dsn", connect=lambda dsn: conn).record_base(run_id, "build-7")
    assert conn.seen == [(job.PgRunStore.RECORD_BASE, ("build-7", run_id))]
    sql = job.PgRunStore.RECORD_BASE
    assert sql.startswith("UPDATE scenario.scenario_run SET base_build = %s WHERE")
    assert "AND status = 'running'" in sql and "build-7" not in sql


class _OneRow:
    """One scenario.scenario_run row behind PgRunStore's statements: each UPDATE takes effect only when the row's status is the one its own WHERE
    names, as PostgreSQL applies it; LOAD reads the row."""

    def __init__(self, status: str) -> None:
        self.row = {"spec_json": json.loads(canonical_json(_spec())), "organisation": "utility-a", "status": status,
                    "error": None, "base_build": None, "dag_run_id": None}
        self.seen: list[str] = []

    def execute(self, sql: str, params: Any = None) -> _Cursor:
        if sql.startswith("SELECT current_user"):
            return _Cursor([{"who": "pub_scenario_runner"}])
        self.seen.append(sql)
        if sql == job.PgRunStore.LOAD:
            return _Cursor([dict(self.row)])
        guard = re.findall(r"AND status = '(\w+)'", sql)
        assert sql.startswith("UPDATE scenario.scenario_run SET ") and len(guard) == 1, sql   # every runner UPDATE is guarded on one status
        if self.row["status"] != guard[0]:
            return _Cursor([])
        if sql == job.PgRunStore.CLAIM:
            self.row.update(status=job.RUNNING, dag_run_id=params[0])
        elif sql == job.PgRunStore.FINISH:
            self.row.update(status=params[0], error=params[1])
        elif sql == job.PgRunStore.RECORD_BASE:
            self.row["base_build"] = params[0]
        return _Cursor([{"spec_json": self.row["spec_json"], "organisation": "utility-a", "run_id": params[-1]}])

    def close(self) -> None:
        pass


def test_a_cancelled_row_is_left_as_it_is_by_claim_finish_record_base_and_fail():
    run_id = str(uuid.uuid4())
    conn = _OneRow("cancelled")
    store = job.PgRunStore("dsn", dag_run_id="scenario__x", connect=lambda dsn: conn)
    with pytest.raises(job.RunRefused, match="is cancelled, not queued"):
        store.claim(run_id)
    assert store.finish(run_id, job.SUCCEEDED) is False and store.finish(run_id, job.FAILED, "late") is False
    store.record_base(run_id, "build-7")
    assert job.fail(run_id, store=store, error="a task of the Airflow run failed") is False
    assert conn.row == {**_OneRow("cancelled").row}                                                  # status, error, build and DAG run untouched
    assert {job.PgRunStore.CLAIM, job.PgRunStore.FINISH, job.PgRunStore.RECORD_BASE} <= set(conn.seen)
    running = _OneRow("running")                                                                     # the stand-in applies a matching guard
    assert job.PgRunStore("dsn", connect=lambda dsn: running).finish(run_id, job.FAILED, "x") is True and running.row["status"] == "failed"


def test_plan_on_a_cancelled_row_exits_refused_without_a_traceback(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    run_id = str(uuid.uuid4())
    conn = _OneRow("cancelled")
    monkeypatch.setattr(job.PgRunStore, "from_env", classmethod(lambda cls, env=None: cls("dsn", connect=lambda dsn: conn)))
    monkeypatch.setattr(job, "_catalog", lambda: None)
    monkeypatch.setattr(job, "installed_source", lambda: Synthetic())
    monkeypatch.setattr(job, "_client", lambda env=None: None)
    assert job.plan_main(["--run-id", run_id]) == 1
    err = capsys.readouterr().err
    assert err.strip() == f"refused: run {run_id} is cancelled, not queued: it is not claimed" and "Traceback" not in err
    assert conn.row["status"] == "cancelled"


def test_the_store_reads_its_dsn_from_the_file_the_setting_names(tmp_path: Path):
    with pytest.raises(RuntimeError, match="PGDT_PUB_DSN_RUNNER_FILE is not set"):
        job.PgRunStore.from_env({})
    path = tmp_path / "runner.dsn"
    path.write_text(
        "﻿host=127.0.0.1 dbname=pgdt_pub user=pub_scenario_runner\r\nsecond line\n", encoding="utf-8"
    )
    store = job.PgRunStore.from_env(
        {"PGDT_PUB_DSN_RUNNER_FILE": str(path), "AIRFLOW_CTX_DAG_RUN_ID": "manual__x"}
    )
    assert (
        store.dsn == "host=127.0.0.1 dbname=pgdt_pub user=pub_scenario_runner"
        and store.dag_run_id == "manual__x"
    )


def test_a_step_takes_a_run_id_that_is_a_uuid_only():
    with pytest.raises(SystemExit):
        job._args(["--run-id", "1; rm -rf /"])
    run_id = str(uuid.uuid4())
    assert job._args(["--run-id", run_id, "--area", "kanto"], area=True).area == "kanto"


def test_a_run_goes_end_to_end_on_the_published_build_source(
    catalog: SqlCatalog, client: MlflowClient
):
    from test_scenario_pub_source import (  # same folder: one stand-in for both files
        BUILD_RUN,
        FakePub,
        series,
    )

    from pddt_scenarios.pub_source import PubBaseCaseSource

    keys = ("TEPCO/A1", "TEPCO/A2", "KYUSHU/B1")
    conn = FakePub(
        builds={"m.1": BUILD_RUN},
        stations={k: {**series(i), "operating_capacity_mw": 20.0} for i, k in enumerate(keys)},
    )
    source = PubBaseCaseSource("dsn", connect=lambda dsn: conn)
    spec = ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": 2024},
            "modifications": [
                {"type": "add_pv", "station_id": keys[0], "size_kw": 120},
                {"type": "add_load", "station_id": keys[1], "size_kw": 25, "profile": "demand"},
                {"type": "add_storage", "station_id": keys[2], "power_kw": 50, "duration_h": 2},
            ],
        }
    )
    store = MemoryRuns()
    run_id = store.add(spec)
    areas = job.plan(run_id, store=store, catalog=catalog, source=source, client=client)
    assert areas == ["KYUSHU", "TEPCO"]
    for a in areas:
        job.run_area(run_id, a, store=store, catalog=catalog, source=source, client=client)
    job.succeed(run_id, store=store, catalog=catalog, client=client)
    assert (
        store.rows[run_id]["status"] == "succeeded"
        and store.rows[run_id]["base_build"] == BUILD_RUN
    )
    assert [d.station_id for d in lake.read_result(catalog, spec_hash(spec), run_id)] == sorted(
        keys
    )
    assert [p for s, p in conn.seen if s == PubBaseCaseSource.BUILD] == [("m.1",)]
