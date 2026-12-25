"""Scenario results as Iceberg tables (decision 0081 points 1 and 2), on PyIceberg's SQL catalog over SQLite in a temporary folder.

Nothing here reaches a network or a database server. The tests need the `lake` extra (PyIceberg with PyArrow) and SQLAlchemy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402
from pyiceberg.types import StringType  # noqa: E402

from pddt_scenarios import lake  # noqa: E402
from pddt_scenarios.base_case import HOURS, Delta  # noqa: E402
from pddt_scenarios.spec import ScenarioSpec, canonical_json, spec_hash  # noqa: E402


@pytest.fixture
def catalog(tmp_path: Path) -> SqlCatalog:
    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    cat = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri()
    )
    lake.ensure_tables(cat)
    return cat


def _spec(size_kw: float = 1.5) -> ScenarioSpec:
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": 2024},
            "modifications": [{"type": "add_pv", "station_id": "s1", "size_kw": size_kw}],
        }
    )


def _delta(station: str, seed: int, kpis: dict[str, float] | None = None) -> Delta:
    rng = np.random.default_rng(seed)
    return Delta(
        station,
        *(rng.normal(size=HOURS) for _ in range(3)),
        kpis=kpis or {},
        pv_curtailed_kw=rng.exponential(size=HOURS),
        load_curtailed_kw=rng.exponential(size=HOURS),
        storage_kw=rng.normal(size=HOURS),
        storage_soc_kwh=rng.exponential(size=HOURS),
    )


def _same(a: Delta, b: Delta) -> bool:
    return (
        a.station_id == b.station_id
        and dict(a.kpis) == dict(b.kpis)
        and all(
            np.array_equal(getattr(a, s), getattr(b, s)) for s in (*lake._SERIES, *lake._OPTIONAL)
        )
    )


def test_the_tables_carry_their_field_ids_partitioning_and_note(catalog: SqlCatalog):
    lake.ensure_tables(catalog)  # a second call changes nothing
    assert {t[1] for t in catalog.list_tables(lake.NAMESPACE)} == {
        "scenario_version",
        "scenario_result_hourly",
        "scenario_result_kpi",
        "base_case_headroom",
    }
    for identifier, expected in (
        (lake.VERSION_TABLE, lake.VERSION_SCHEMA),
        (lake.HOURLY_TABLE, lake.HOURLY_SCHEMA),
        (lake.KPI_TABLE, lake.KPI_SCHEMA),
        (lake.HEADROOM_TABLE, lake.HEADROOM_SCHEMA),
    ):
        table = catalog.load_table(identifier)
        assert [(f.field_id, f.name) for f in table.schema().fields] == [
            (f.field_id, f.name) for f in expected.fields
        ]
        assert "decision 0081" in table.properties["comment"]
    hourly = catalog.load_table(lake.HOURLY_TABLE)
    assert [(f.source_id, str(f.transform)) for f in hourly.spec().fields] == [
        (1, "identity"),
        (2, "identity"),
    ]
    assert [f.source_id for f in hourly.sort_order().fields] == [3, 4]
    headroom = catalog.load_table(lake.HEADROOM_TABLE)
    assert [(f.source_id, f.name) for f in headroom.spec().fields] == [(1, "base_run")]
    assert [f.source_id for f in headroom.sort_order().fields] == [3, 4]


def test_registering_a_spec_twice_writes_one_version(catalog: SqlCatalog):
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    assert version == spec_hash(_spec())
    table = catalog.load_table(lake.VERSION_TABLE)
    snapshot = table.current_snapshot()
    assert lake.register(catalog, _spec(), "utility-b", registered_by="other") == version
    table = table.refresh()
    assert table.current_snapshot() == snapshot
    rows = table.scan().to_arrow().to_pylist()
    assert len(rows) == 1
    assert rows[0]["spec_json"] == canonical_json(_spec()).decode()
    assert rows[0]["organisation"] == "utility-a" and rows[0]["parent_hash"] is None


def test_a_version_points_to_a_registered_parent(catalog: SqlCatalog):
    parent = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    child = lake.register(catalog, _spec(2.0), "utility-a", parent=parent, registered_by="tester")
    rows = {
        r["spec_hash"]: r
        for r in catalog.load_table(lake.VERSION_TABLE).scan().to_arrow().to_pylist()
    }
    assert rows[child]["parent_hash"] == parent
    with pytest.raises(ValueError, match="parent"):
        lake.register(catalog, _spec(3.0), "utility-a", parent="0" * 64, registered_by="tester")


def test_a_delta_round_trips(catalog: SqlCatalog):
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    written = [
        _delta("s2", 2, {"reverse_flow_hours": 12.0}),
        _delta("s1", 1, {"curtailed_kwh": 3.5, "x": 1.0}),
    ]
    lake.write_result(catalog, version, "run-1", written)
    read = lake.read_result(catalog, version, "run-1")
    assert [d.station_id for d in read] == ["s1", "s2"]
    by_station = {d.station_id: d for d in written}
    assert all(_same(d, by_station[d.station_id]) for d in read)
    assert lake.read_result(catalog, version, "no-such-run") == []


def test_a_result_needs_a_registered_version_and_a_new_station(catalog: SqlCatalog):
    with pytest.raises(ValueError, match="not a registered"):
        lake.write_result(catalog, "0" * 64, "run-1", [_delta("s1", 1)])
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    with pytest.raises(ValueError, match="more than once"):
        lake.write_result(catalog, version, "run-1", [_delta("s1", 1), _delta("s1", 2)])
    lake.write_result(catalog, version, "run-1", [_delta("s1", 1)])
    with pytest.raises(ValueError, match="already holds"):
        lake.write_result(catalog, version, "run-1", [_delta("s1", 2)])


def test_a_second_write_is_a_new_snapshot_and_the_old_one_still_reads(catalog: SqlCatalog):
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    first = lake.write_result(catalog, version, "run-1", [_delta("s1", 1, {"k": 1.0})])
    second = lake.write_result(catalog, version, "run-1", [_delta("s2", 2, {"k": 2.0})])
    assert second != first
    assert [d.station_id for d in lake.read_result(catalog, version, "run-1")] == ["s1", "s2"]
    old = lake.read_result(catalog, version, "run-1", snapshot_id=first)
    assert len(old) == 1 and _same(old[0], _delta("s1", 1, {"k": 1.0}))
    with pytest.raises(ValueError, match="no snapshot"):
        lake.read_result(catalog, version, "run-1", snapshot_id=12345)


def test_a_nullable_kpi_column_can_be_added(catalog: SqlCatalog):
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    before = lake.write_result(catalog, version, "run-1", [_delta("s1", 1, {"k": 1.0})])
    kpi = catalog.load_table(lake.KPI_TABLE)
    with kpi.update_schema() as update:
        update.add_column("unit", StringType(), doc="The KPI's unit")
    kpi = kpi.refresh()
    assert [(f.field_id, f.name, f.required) for f in kpi.schema().fields][-1] == (6, "unit", False)

    lake.write_result(catalog, version, "run-1", [_delta("s2", 2, {"k": 2.0})])
    rows = kpi.refresh().scan().to_arrow().sort_by("station_id").to_pylist()
    assert [(r["station_id"], r["unit"]) for r in rows] == [("s1", None), ("s2", None)]
    assert [d.station_id for d in lake.read_result(catalog, version, "run-1")] == ["s1", "s2"]
    old = lake.read_result(catalog, version, "run-1", snapshot_id=before)
    assert [(d.station_id, dict(d.kpis)) for d in old] == [("s1", {"k": 1.0})]


def test_a_live_hourly_table_of_the_old_schema_gains_the_curtailment_profiles_and_keeps_its_rows(tmp_path: Path):
    from pyiceberg.schema import Schema

    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    cat = SqlCatalog("old", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri())
    old_fields = [f for f in lake.HOURLY_SCHEMA.fields if f.name not in lake._OPTIONAL]
    old = Schema(*old_fields, identifier_field_ids=[1, 2, 3, 4])
    _, partition_spec, sort_order, _ = lake._TABLES[lake.HOURLY_TABLE]
    lake.ensure_tables(cat)
    cat.drop_table(lake.HOURLY_TABLE)
    cat.create_table(lake.HOURLY_TABLE, schema=old, partition_spec=partition_spec, sort_order=sort_order)
    version = lake.register(cat, _spec(), "utility-a", registered_by="tester")
    before = lake.write_result(cat, version, "run-1", [_delta("s1", 1)])                 # written with the old schema: no profile column
    assert [f.name for f in cat.load_table(lake.HOURLY_TABLE).schema().fields] == [f.name for f in old_fields]

    lake.ensure_tables(cat)
    hourly = cat.load_table(lake.HOURLY_TABLE)
    assert [(f.field_id, f.name, f.required) for f in hourly.schema().fields][7:9] == [
        (8, "pv_curtailed_kw", False), (9, "load_curtailed_kw", False)]
    assert [(f.field_id, f.name, f.field_type) for f in hourly.schema().fields][:7] == [(f.field_id, f.name, f.field_type) for f in old_fields]
    snapshot = hourly.current_snapshot()
    lake.ensure_tables(cat)                                                              # a table with every field is left as it is
    assert cat.load_table(lake.HOURLY_TABLE).schema() == hourly.schema() and hourly.refresh().current_snapshot() == snapshot

    rows = hourly.scan().to_arrow()
    assert rows.num_rows == HOURS and rows.column("pv_curtailed_kw").null_count == HOURS == rows.column("load_curtailed_kw").null_count
    assert np.array_equal(rows.sort_by("hour").column("net_flow_kw").to_numpy(), _delta("s1", 1).net_flow_kw)
    lake.write_result(cat, version, "run-1", [_delta("s2", 2)])
    s1, s2 = lake.read_result(cat, version, "run-1")
    assert _same(s2, _delta("s2", 2)) and not np.any(s1.pv_curtailed_kw) and not np.any(s1.load_curtailed_kw)
    assert np.array_equal(s1.net_flow_kw, _delta("s1", 1).net_flow_kw)
    (old_s1,) = lake.read_result(cat, version, "run-1", snapshot_id=before)
    assert np.array_equal(old_s1.pv_kw, _delta("s1", 1).pv_kw) and not np.any(old_s1.load_curtailed_kw)


def test_a_live_hourly_table_of_the_nine_field_schema_gains_the_storage_profile_and_keeps_its_rows(tmp_path: Path):
    from pyiceberg.schema import Schema

    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    cat = SqlCatalog("old", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri())
    old_fields = [f for f in lake.HOURLY_SCHEMA.fields if f.name not in lake._STORAGE]
    assert len(old_fields) == 9
    _, partition_spec, sort_order, _ = lake._TABLES[lake.HOURLY_TABLE]
    lake.ensure_tables(cat)
    cat.drop_table(lake.HOURLY_TABLE)
    cat.create_table(lake.HOURLY_TABLE, schema=Schema(*old_fields, identifier_field_ids=[1, 2, 3, 4]),
                     partition_spec=partition_spec, sort_order=sort_order)
    version = lake.register(cat, _spec(), "utility-a", registered_by="tester")
    before = lake.write_result(cat, version, "run-1", [_delta("s1", 1)])                 # written with the nine fields: no storage column

    lake.ensure_tables(cat)
    hourly = cat.load_table(lake.HOURLY_TABLE)
    fields = [(f.field_id, f.name, f.field_type, f.required) for f in hourly.schema().fields]
    assert fields[:9] == [(f.field_id, f.name, f.field_type, f.required) for f in old_fields]
    assert [(i, n, r) for i, n, _, r in fields[9:]] == [(10, "storage_kw", False), (11, "storage_soc_kwh", False)]

    rows = hourly.scan().to_arrow()
    assert rows.num_rows == HOURS and rows.column("storage_kw").null_count == HOURS == rows.column("storage_soc_kwh").null_count
    assert np.array_equal(rows.sort_by("hour").column("load_curtailed_kw").to_numpy(), _delta("s1", 1).load_curtailed_kw)
    lake.write_result(cat, version, "run-1", [_delta("s2", 2)])
    s1, s2 = lake.read_result(cat, version, "run-1")
    assert _same(s2, _delta("s2", 2)) and not np.any(s1.storage_kw) and not np.any(s1.storage_soc_kwh)
    assert np.array_equal(s1.pv_curtailed_kw, _delta("s1", 1).pv_curtailed_kw)
    (old_s1,) = lake.read_result(cat, version, "run-1", snapshot_id=before)
    assert np.array_equal(old_s1.net_flow_kw, _delta("s1", 1).net_flow_kw) and not np.any(old_s1.storage_soc_kwh)


def test_a_run_of_several_station_batches_is_one_snapshot_of_every_value(catalog: SqlCatalog, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(lake, "STATION_BATCH", 2)
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    written = [_delta(f"s{i}", i, {"k": float(i)}) for i in range(5)]                    # three batches: 2, 2 and 1 stations
    snapshot = lake.write_result(catalog, version, "run-1", written)
    hourly = catalog.load_table(lake.HOURLY_TABLE)
    assert [s.snapshot_id for s in hourly.snapshots()] == [snapshot]
    assert len(list(hourly.scan().plan_files())) == 3
    read = lake.read_result(catalog, version, "run-1")
    assert [d.station_id for d in read] == [d.station_id for d in written]
    assert all(_same(r, w) for r, w in zip(read, written, strict=True))


def _counts(cat: SqlCatalog) -> dict[str, int]:
    return {".".join(t): len(cat.load_table(t).snapshots()) for t in lake._TABLES}


def _three_runs(cat: SqlCatalog) -> dict[tuple[str, str], list[Delta]]:
    runs = {}
    for i in range(3):
        version = lake.register(cat, _spec(1.0 + i), "utility-a", registered_by="tester")
        lake.write_result(cat, version, f"run-{i}", [_delta("s1", i, {"k": float(i)}), _delta("s2", 10 + i, {"k": 1.0})])
        runs[version, f"run-{i}"] = lake.read_result(cat, version, f"run-{i}")
        flags = [{"kind": k, "basis": "b", "reason": None} for k in ("reverse", "load")]
        lake.write_headroom(cat, f"build-{i}", "m.1", {"s1": {"pub": {}, "load": None, "flags": flags}})
    return runs


def test_every_table_carries_the_retention_properties_including_one_created_before_them(catalog: SqlCatalog):
    for t in lake._TABLES:
        assert {k: catalog.load_table(t).properties.get(k) for k in lake.RETENTION} == {
            "history.expire.max-snapshot-age-ms": "432000000", "history.expire.min-snapshots-to-keep": "1"}
    _, partition_spec, sort_order, _ = lake._TABLES[lake.KPI_TABLE]
    catalog.drop_table(lake.KPI_TABLE)
    catalog.create_table(lake.KPI_TABLE, schema=lake.KPI_SCHEMA, partition_spec=partition_spec, sort_order=sort_order)
    assert not set(lake.RETENTION) & set(catalog.load_table(lake.KPI_TABLE).properties)
    lake.ensure_tables(catalog)
    assert all(catalog.load_table(lake.KPI_TABLE).properties[k] == v for k, v in lake.RETENTION.items())


def test_expiry_past_the_maximum_age_keeps_every_run_and_each_current_snapshot(catalog: SqlCatalog):
    runs = _three_runs(catalog)
    current = {t: catalog.load_table(t).current_snapshot().snapshot_id for t in lake._TABLES}
    before = _counts(catalog)
    assert lake.expire_snapshots(catalog, datetime.now(UTC)) == dict.fromkeys(before, 0)        # nothing is 5 days old yet
    expired = lake.expire_snapshots(catalog, datetime.now(UTC) + timedelta(days=6))
    after = _counts(catalog)
    print(f"snapshots before {before}, after {after}")
    assert after == dict.fromkeys(before, 1) and expired == {t: before[t] - 1 for t in before}
    assert {t: catalog.load_table(t).current_snapshot().snapshot_id for t in lake._TABLES} == current   # its parent pointer goes with the parent
    for (version, run), read in runs.items():
        assert all(_same(a, b) for a, b in zip(lake.read_result(catalog, version, run), read, strict=True))
    assert len(lake.read_headroom(catalog, "build-0")) == 1


def test_expiry_keeps_the_newest_to_keep_a_tagged_snapshot_and_the_named_kpi_snapshot(catalog: SqlCatalog):
    runs = _three_runs(catalog)
    hourly = catalog.load_table(lake.HOURLY_TABLE)
    tagged = hourly.snapshots()[0].snapshot_id
    hourly.manage_snapshots().create_tag(tagged, "kept").commit()
    with catalog.load_table(lake.VERSION_TABLE).transaction() as tx:
        tx.set_properties({"history.expire.min-snapshots-to-keep": "2"})
    kpi = catalog.load_table(lake.KPI_TABLE)
    named = kpi.current_snapshot().snapshot_id
    kpi.append(lake._arrow(kpi, {"scenario_version": ["v"], "run_id": ["other"], "station_id": ["s9"], "kpi": ["k"], "value": [0.0]}, 1))
    later = datetime.now(UTC) + timedelta(days=6)
    lake.expire_snapshots(catalog, later)
    assert {s.snapshot_id for s in catalog.load_table(lake.HOURLY_TABLE).snapshots()} == {tagged, hourly.current_snapshot().snapshot_id}
    assert len(catalog.load_table(lake.VERSION_TABLE).snapshots()) == 2
    kept = catalog.load_table(lake.KPI_TABLE)
    assert {s.snapshot_id for s in kept.snapshots()} == {named, kept.current_snapshot().snapshot_id} and named != kept.current_snapshot().snapshot_id
    for (version, run), read in runs.items():
        assert all(_same(a, b) for a, b in zip(lake.read_result(catalog, version, run), read, strict=True))
    assert set(lake.expire_snapshots(catalog, later).values()) == {0}                           # a second expiry expires nothing


def test_expiry_keeps_every_snapshot_when_min_snapshots_to_keep_exceeds_their_count(catalog: SqlCatalog):
    _three_runs(catalog)
    with catalog.load_table(lake.VERSION_TABLE).transaction() as tx:
        tx.set_properties({"history.expire.min-snapshots-to-keep": "5"})                          # 3 snapshots, 5 to keep
    expired = lake.expire_snapshots(catalog, datetime.now(UTC) + timedelta(days=6))
    assert expired[".".join(lake.VERSION_TABLE)] == 0 and len(catalog.load_table(lake.VERSION_TABLE).snapshots()) == 3


# A 2,500-station area screening's write (#2113), run in a fresh interpreter so its peak resident memory is its own and not an earlier test's on
# the same xdist worker. The stations' deltas are distinct arrays, as run_area's are: about 1.3 GB of the peak is the input itself.
_AREA_WRITE = """
import json, resource, sys
from pathlib import Path
import numpy as np
from pyiceberg.catalog.sql import SqlCatalog
from pddt_scenarios import lake
from pddt_scenarios.base_case import HOURS, Delta
from pddt_scenarios.spec import ScenarioSpec

folder, stations = Path(sys.argv[1]), int(sys.argv[2])
cat = SqlCatalog("test", uri=f"sqlite:///{folder / 'catalog.db'}", warehouse=(folder / "warehouse").as_uri())
lake.ensure_tables(cat)
spec = ScenarioSpec.model_validate({"base_case": {"model_name": "m", "weather_year": 2024},
                                    "modifications": [{"type": "add_pv", "station_id": "s1", "size_kw": 1.5}]})
version = lake.register(cat, spec, "utility-a", registered_by="tester")
zero = np.zeros(HOURS)
deltas = [Delta(f"kanto-{i}", zero + i, zero, zero, kpis={"k": float(i)}) for i in range(stations)]
lake.write_result(cat, version, "r" * 64, deltas)
print(json.dumps({"peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}))
"""
AREA_STATIONS = 2500
AREA_WRITE_PEAK_BYTES = 4 * 1024**3


def test_a_2500_station_result_is_one_snapshot_written_within_4_gb(tmp_path: Path):
    import json
    import subprocess
    import sys

    if not sys.platform.startswith("linux"):
        pytest.skip("ru_maxrss is in KiB on Linux only")
    (tmp_path / "warehouse").mkdir()
    done = subprocess.run(
        [sys.executable, "-c", _AREA_WRITE, str(tmp_path), str(AREA_STATIONS)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    peak = json.loads(done.stdout.strip().splitlines()[-1])["peak_kib"] * 1024
    print(f"write_result at {AREA_STATIONS} stations: peak resident memory {peak / 1024**3:.2f} GiB")
    cat = SqlCatalog("test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=(tmp_path / "warehouse").as_uri())
    hourly = cat.load_table(lake.HOURLY_TABLE)
    (snapshot,) = hourly.snapshots()
    assert snapshot.summary is not None and int(snapshot.summary["total-records"]) == AREA_STATIONS * HOURS
    assert hourly.scan(selected_fields=("hour",)).to_arrow().num_rows == AREA_STATIONS * HOURS
    assert peak < AREA_WRITE_PEAK_BYTES


# --- the served KPIs: dbt/models/scenario/scenario_result_kpi.sql (#1400) ------------------------------------------------------------------------------
# The model rendered with jinja2 and a stand-in dbt context, as dbt-duckdb would compile it for the lake target, and run in DuckDB. The Iceberg table is
# read by PyIceberg from the SqlCatalog fixture into DuckDB under the name the source renders to (DuckDB's own iceberg extension reads the REST catalog in
# production and is fetched from DuckDB's extension host, which a unit test does not reach); the served table is a DuckDB table of the migration's columns.

REPO = Path(__file__).resolve().parents[2]
MODEL = REPO / "dbt" / "models" / "scenario" / "scenario_result_kpi.sql"
RUN_A, RUN_B = "0b7c3a52-4d1e-4f7a-9c2b-1e5f6a7b8c9d", "5e6f7a8b-9c0d-4e1f-8a2b-3c4d5e6f7a8b"


def _compiled(run_id: str, incremental: bool, snapshot: str = "", model: Path = MODEL) -> str:
    import re
    import types

    import jinja2
    import yaml

    pins = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
    environ = {"PGDT_SCENARIO_RUN_ID": run_id, "PGDT_SCENARIO_KPI_SNAPSHOT": snapshot}

    def refuse(msg):
        raise ValueError(msg)

    return jinja2.Environment().from_string(model.read_text(encoding="utf-8")).render(
        config=lambda **kw: "", var=lambda key: pins[key], env_var=lambda key, default=None: environ.get(key, default), execute=True,
        modules=types.SimpleNamespace(re=re), source=lambda s, t: f"lake_{t.removeprefix('scenario_result_')}_source", is_incremental=lambda: incremental,
        this="served",
        exceptions=types.SimpleNamespace(raise_compiler_error=refuse))


def _serve(con, run_id: str) -> None:
    """One dbt build of the lake target: the migration made the table, so every build is incremental, and dbt-duckdb's append strategy appends the
    model's rows."""
    con.execute(f"INSERT INTO served {_compiled(run_id, incremental=True)}")


def test_the_model_serves_that_runs_rows_and_no_other_runs_and_a_second_build_adds_nothing(catalog: SqlCatalog):
    duckdb = pytest.importorskip("duckdb")
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    lake.write_result(catalog, version, RUN_A, [_delta("s2", 2, {"reverse_flow_hours": 12.0}), _delta("s1", 1, {"curtailed_kwh": 3.5, "x": 1.0})])
    lake.write_result(catalog, version, RUN_B, [_delta("s1", 3, {"curtailed_kwh": 9.0})])
    con = duckdb.connect()
    kpis = catalog.load_table(lake.KPI_TABLE).scan().to_arrow()
    con.register("lake_kpi_source", kpis)
    con.execute("CREATE TABLE served (run_id uuid NOT NULL, scenario_version text NOT NULL, station_id text NOT NULL, kpi text NOT NULL, "
                "value double NOT NULL, PRIMARY KEY (run_id, station_id, kpi))")
    _serve(con, RUN_A)
    rows = con.execute("SELECT run_id::text, scenario_version, station_id, kpi, value FROM served ORDER BY station_id, kpi").fetchall()
    assert rows == [(RUN_A, version, "s1", "curtailed_kwh", 3.5), (RUN_A, version, "s1", "x", 1.0), (RUN_A, version, "s2", "reverse_flow_hours", 12.0)]
    _serve(con, RUN_A)                                                                                        # the same run again: nothing added
    assert con.execute("SELECT count(*) FROM served").fetchone() == (3,)
    _serve(con, RUN_B)
    assert con.execute("SELECT run_id::text, count(*) FROM served GROUP BY 1 ORDER BY 1").fetchall() == [(RUN_A, 3), (RUN_B, 1)]


def test_the_model_reads_at_the_logged_kpi_snapshot_and_refuses_what_is_not_a_run_id_or_a_snapshot_id():
    assert " at (version => 123)" in _compiled(RUN_A, incremental=True, snapshot="123") and " at (version" not in _compiled(RUN_A, incremental=False)
    assert "from served" not in _compiled(RUN_A, incremental=False) and f"where k.run_id = '{RUN_A}'" in _compiled(RUN_A, incremental=False)
    for bad in ("", "run-1", f"{RUN_A}'; select 1; --"):
        with pytest.raises(ValueError, match="is not a scenario run id"):
            _compiled(bad, incremental=True)
    with pytest.raises(ValueError, match="is not an Iceberg snapshot id"):
        _compiled(RUN_A, incremental=True, snapshot="1 or 1=1")


# --- the served hours: dbt/models/scenario/scenario_result_hourly.sql (#1564) -------------------------------------------------------------------------

HOURLY_MODEL = MODEL.with_name("scenario_result_hourly.sql")


def test_the_hourly_model_serves_that_runs_hours_once_and_nothing_for_a_run_over_the_bound(catalog: SqlCatalog):
    duckdb = pytest.importorskip("duckdb")
    import yaml

    bound = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["lake_target"]["hourly_stations_max"]
    version = lake.register(catalog, _spec(), "utility-a", registered_by="tester")
    lake.write_result(catalog, version, RUN_A, [_delta("s2", 2), _delta("s1", 1)])
    lake.write_result(catalog, version, RUN_B, [_delta(f"t{i}", i) for i in range(bound + 1)])
    con = duckdb.connect()
    con.register("lake_hourly_source", catalog.load_table(lake.HOURLY_TABLE).scan().to_arrow())
    con.execute("CREATE TABLE served (run_id uuid NOT NULL, scenario_version text NOT NULL, station_id text NOT NULL, hour int NOT NULL, "
                "net_flow_kw double NOT NULL, demand_kw double NOT NULL, pv_kw double NOT NULL, pv_curtailed_kw double, load_curtailed_kw double, "
                "storage_kw double, storage_soc_kwh double, PRIMARY KEY (run_id, station_id, hour))")
    for run in (RUN_A, RUN_A, RUN_B):                                                                         # the same run twice: added once
        con.execute(f"INSERT INTO served {_compiled(run, incremental=True, model=HOURLY_MODEL)}")
    assert con.execute("SELECT run_id::text, station_id, count(*), min(hour), max(hour) FROM served GROUP BY 1, 2 ORDER BY 2").fetchall() == [
        (RUN_A, "s1", HOURS, 0, HOURS - 1), (RUN_A, "s2", HOURS, 0, HOURS - 1)]
    s1 = _delta("s1", 1)
    served = np.array(con.execute("SELECT net_flow_kw FROM served WHERE station_id = 's1' ORDER BY hour").fetchall())[:, 0]
    assert np.allclose(served, s1.net_flow_kw) and served.size == HOURS
    curtailed = np.array(con.execute("SELECT pv_curtailed_kw, load_curtailed_kw FROM served WHERE station_id = 's1' ORDER BY hour").fetchall())
    assert np.array_equal(curtailed[:, 0], s1.pv_curtailed_kw) and np.array_equal(curtailed[:, 1], s1.load_curtailed_kw)
    storage = np.array(con.execute("SELECT storage_kw, storage_soc_kwh FROM served WHERE station_id = 's1' ORDER BY hour").fetchall())
    assert np.array_equal(storage[:, 0], s1.storage_kw) and np.array_equal(storage[:, 1], s1.storage_soc_kwh)
    for bad in ("", f"{RUN_A}'; select 1; --"):
        with pytest.raises(ValueError, match="is not a scenario run id"):
            _compiled(bad, incremental=True, model=HOURLY_MODEL)
