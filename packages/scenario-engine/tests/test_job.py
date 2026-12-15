"""The steps of one scenario run (pddt_scenarios.job, decision 0081 point 3), on PyIceberg's SQL catalog over SQLite in a temporary folder,
with an in-memory run store and a synthetic base case source. Nothing here reaches a network or a database server."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

from pddt_scenarios import job, lake  # noqa: E402
from pddt_scenarios.base_case import HOURS, BaseCase, Delta  # noqa: E402
from pddt_scenarios.engine import run  # noqa: E402
from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec, canonical_json, spec_hash  # noqa: E402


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


class Synthetic:
    """A base case per station from a seed: stations named <area>-<n>, so the area is the name's first part."""

    def __init__(self, broken: str | None = None) -> None:
        self.broken = broken

    def area_of(self, station_id: str) -> str:
        return station_id.split("-")[0]

    def base_case(self, ref: BaseCaseRef, station_id: str) -> BaseCase:
        if station_id == self.broken:
            raise RuntimeError(f"no base case for {station_id}")
        rng = np.random.default_rng(sum(map(ord, station_id)))
        demand = rng.uniform(50, 150, HOURS)
        pv = np.clip(rng.normal(30, 20, HOURS), 0, None)
        return BaseCase(station_id, demand - pv, demand, pv, 400)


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


def test_a_queued_run_goes_through_plan_every_area_and_succeed(catalog: SqlCatalog):
    store, source, spec = MemoryRuns(), Synthetic(), _spec()
    run_id = store.add(spec)
    areas = job.plan(run_id, store=store, catalog=catalog, source=source)
    assert areas == ["kanto", "kyushu"] and store.rows[run_id]["status"] == "running"
    written = {
        a: job.run_area(run_id, a, store=store, catalog=catalog, source=source) for a in areas
    }
    assert written == {"kanto": 2, "kyushu": 1}
    assert job.run_area(run_id, "chubu", store=store, catalog=catalog, source=source) == 0
    job.succeed(run_id, store=store)
    assert store.rows[run_id]["status"] == "succeeded" and store.rows[run_id]["error"] is None

    # the version is the spec's, and each station's delta is the engine's on that station's modifications, KPIs included
    version = spec_hash(spec)
    assert [
        r["spec_hash"] for r in catalog.load_table(lake.VERSION_TABLE).scan().to_arrow().to_pylist()
    ] == [version]
    read = lake.read_result(catalog, version, run_id)
    assert [d.station_id for d in read] == ["kanto-1", "kanto-2", "kyushu-1"]
    for d in read:
        expected = run(
            source.base_case(spec.base_case, d.station_id), job.station_spec(spec, d.station_id)
        )
        assert _same(d, expected), d.station_id
    assert [m.type for m in job.station_spec(spec, "kanto-1").modifications] == [
        "add_pv",
        "add_load",
    ]


def test_a_run_that_is_not_queued_is_refused_at_claim_and_left_as_it_is(catalog: SqlCatalog):
    store = MemoryRuns()
    for status in ("running", "succeeded", "failed"):
        run_id = store.add(_spec(), status=status)
        with pytest.raises(job.RunRefused):
            job.plan(run_id, store=store, catalog=catalog, source=Synthetic())
        assert store.rows[run_id]["status"] == status and store.rows[run_id]["error"] is None


def test_a_second_claim_of_the_same_run_is_refused(catalog: SqlCatalog):
    store = MemoryRuns()
    run_id = store.add(_spec())
    job.plan(run_id, store=store, catalog=catalog, source=Synthetic())
    with pytest.raises(job.RunRefused):
        job.plan(run_id, store=store, catalog=catalog, source=Synthetic())
    assert store.rows[run_id]["status"] == "running"


def test_an_area_that_raises_marks_the_run_failed_with_its_error(catalog: SqlCatalog):
    store, source = MemoryRuns(), Synthetic(broken="kyushu-1")
    run_id = store.add(_spec())
    job.plan(run_id, store=store, catalog=catalog, source=source)
    with pytest.raises(RuntimeError, match="no base case for kyushu-1"):
        job.run_area(run_id, "kyushu", store=store, catalog=catalog, source=source)
    row = store.rows[run_id]
    assert row["status"] == "failed"
    assert row["error"] == "area kyushu: RuntimeError: no base case for kyushu-1"
    # nothing more happens to a failed run: another area is refused, succeed is refused, and fail leaves the first error
    with pytest.raises(job.RunRefused):
        job.run_area(run_id, "kanto", store=store, catalog=catalog, source=source)
    with pytest.raises(job.RunRefused):
        job.succeed(run_id, store=store)
    assert job.fail(run_id, store=store, error="later") is False
    assert row["error"] == "area kyushu: RuntimeError: no base case for kyushu-1"
    assert lake.read_result(catalog, spec_hash(_spec()), run_id) == []


def test_fail_marks_a_running_run_and_leaves_a_queued_one(catalog: SqlCatalog):
    store = MemoryRuns()
    queued, running = store.add(_spec()), store.add(_spec())
    job.plan(running, store=store, catalog=catalog, source=Synthetic())
    assert (
        job.fail(queued, store=store, error="x") is False
        and store.rows[queued]["status"] == "queued"
    )
    assert job.fail(running, store=store, error="x" * 5000) is True
    assert (
        store.rows[running]["status"] == "failed"
        and len(store.rows[running]["error"]) == job.ERROR_MAX
    )


def test_a_plan_that_raises_after_the_claim_marks_the_run_failed(catalog: SqlCatalog):
    class NoArea(Synthetic):
        def area_of(self, station_id: str) -> str:
            raise KeyError(station_id)

    store = MemoryRuns()
    run_id = store.add(_spec())
    with pytest.raises(KeyError):
        job.plan(run_id, store=store, catalog=catalog, source=NoArea())
    assert store.rows[run_id]["status"] == "failed" and store.rows[run_id]["error"].startswith(
        "plan: KeyError"
    )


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


def test_no_base_case_source_is_installed_yet():
    with pytest.raises(
        RuntimeError,
        match="0 base case sources are installed in the entry-point group pddt.base_cases",
    ):
        job.installed_source()
