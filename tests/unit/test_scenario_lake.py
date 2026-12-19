"""Scenario results as Iceberg tables (decision 0081 points 1 and 2), on PyIceberg's SQL catalog over SQLite in a temporary folder.

Nothing here reaches a network or a database server. The tests need the `lake` extra (PyIceberg with PyArrow) and SQLAlchemy.
"""

from __future__ import annotations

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
    return Delta(station, *(rng.normal(size=HOURS) for _ in range(3)), kpis=kpis or {})


def _same(a: Delta, b: Delta) -> bool:
    return (
        a.station_id == b.station_id
        and dict(a.kpis) == dict(b.kpis)
        and all(np.array_equal(getattr(a, s), getattr(b, s)) for s in lake._SERIES)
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
