"""The base case's headroom in the lake (decision 0081 point 7): `pddt_scenarios.lake.write_headroom` and `read_headroom` on PyIceberg's SQL
catalog over SQLite in a temporary folder, against the plan of `dt.publish.headroom.plan_rows`.

The parity test is the parallel run before the cut-over: the rows read back from the table, rendered by the loader's own `copy_rows`, are
the COPY text db/pub/load_headroom.py sends to pub.station_headroom, pub.headroom_load and pub.headroom_flags, byte for byte. The mutant
it catches: any value of the read-back off by one ulp, a null where the plan has a value, a load row where the plan has none.
"""

from __future__ import annotations

import pathlib
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

from dt.publish import headroom  # noqa: E402
from pddt_scenarios import lake  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "db" / "pub"))
import load_headroom  # noqa: E402

HOURS = headroom.HOURS


@pytest.fixture
def catalog(tmp_path: Path) -> SqlCatalog:
    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    cat = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri()
    )
    lake.ensure_tables(cat)
    return cat


def roster_row(key, capacity, layer, basis, member, reason):
    return {
        "key": key,
        "area": key.split("/")[0],
        "operating_capacity_mw": capacity,
        "operating_capacity_source": "opcap_mva" if capacity is not None else None,
        "member": member,
        "reverse_eligible": member and capacity is not None,
        "load_eligible": member and layer == "z1",
        "layer": layer,
        "series_basis": basis,
        "ineligible_reason": reason,
    }


ROSTER = [
    roster_row(
        "A/z1", 50.0, "z1", "own", True, None
    ),  # load and reverse values; load exceeds capacity
    roster_row("A/z1s", 20.0, "z1s", "own", True, None),  # reverse only: no published flow for load
    roster_row("B/z2", 10.0, "z2", "own", True, None),
    roster_row(
        "B/éz2", 8.5, "z2", "own", True, None
    ),  # a key whose UTF-8 order is not its ASCII-only order
    roster_row("B/shared", 15.0, "z1", "shared", False, "no-own-series"),
    roster_row("C/fallback", 10.0, "z2", "own", False, "no-covariates"),
    roster_row("C/nocap", None, "z2", "own", False, None),
    roster_row("C/negative", 12.0, "z1", "own", False, "negative-demand"),
]


def nets():
    rng = np.random.default_rng(1302)
    means = {"A/z1": 45.0, "C/negative": -2.0}
    return {
        r["key"]: rng.normal(means.get(r["key"], 3.0), 10.0, HOURS).astype("<f2").tobytes()
        for r in ROSTER
    }


def the_plan():
    long_feeder = {r["key"]: i % 2 == 0 for i, r in enumerate(ROSTER)}
    plan, _, _ = headroom.plan_rows(
        ROSTER, nets(), long_feeder, "2026-10-23", "headroom-indicative"
    )
    return plan


def tables(plan):
    """The three tables' rows and columns as the loader sends them."""
    return (
        ([e["pub"] for e in plan.values()], headroom.PUB_COLUMNS),
        ([e["load"] for e in plan.values() if e["load"] is not None], headroom.LOAD_COLUMNS),
        ([f for e in plan.values() for f in e["flags"]], headroom.FLAG_COLUMNS),
    )


def test_the_table_holds_the_loaders_rows_byte_for_byte(catalog: SqlCatalog):
    plan = the_plan()
    pubs = [e["pub"] for e in plan.values()]
    assert any(p["exceeds_capacity"] for p in pubs) and any(p["reached90"] is None for p in pubs)
    assert {e["pub"]["member_reason"] for e in plan.values()} == {
        None,
        "noOwnSeries",
        "negativeDemand",
    }
    assert 0 < sum(e["load"] is not None for e in plan.values()) < len(plan)

    assert lake.write_headroom(catalog, "r1", "m.1", plan) == 2 * len(plan)
    back = lake.read_headroom(catalog, "r1")
    assert list(back) == list(plan)
    for (got, columns), (want, _) in zip(tables(back), tables(plan), strict=True):
        assert load_headroom.copy_rows(got, columns) == load_headroom.copy_rows(want, columns)
    assert back == plan
    assert all(back[k]["pub"]["duration_curve"] == plan[k]["pub"]["duration_curve"] for k in plan)
    assert lake.read_headroom(catalog, "no-such-run") == {}


def test_a_build_already_written_is_refused_and_nothing_is_written(catalog: SqlCatalog):
    plan = the_plan()
    lake.write_headroom(catalog, "r1", "m.1", plan)
    table = catalog.load_table(lake.HEADROOM_TABLE)
    snapshot = table.current_snapshot()
    with pytest.raises(ValueError, match="already written"):
        lake.write_headroom(catalog, "r1", "m.2", plan)
    assert table.refresh().current_snapshot() == snapshot
    assert lake.read_headroom(catalog, "r1") == plan
    lake.write_headroom(catalog, "r2", "m.2", plan)  # another build is its own partition
    assert lake.read_headroom(catalog, "r2") == plan
    for run, version, rows in (("", "m.1", plan), ("r3", "", plan), ("r3", "m.1", {})):
        with pytest.raises(ValueError):
            lake.write_headroom(catalog, run, version, rows)
