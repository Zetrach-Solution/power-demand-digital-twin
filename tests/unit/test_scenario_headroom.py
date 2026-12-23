"""The base case's headroom in the lake (decision 0081 point 7): `pddt_scenarios.lake.write_headroom` and `read_headroom` on PyIceberg's SQL
catalog over SQLite in a temporary folder, against the plan of `dt.publish.headroom.plan_rows`.

The parity test: the rows read back from the table, rendered by the retired loader's own `copy_rows` (LOADER at BASE, read
through git show; dbt's stg_pub__headroom serves the table since #1671, held to the loader in test_pub_headroom.py), are the COPY text it sent to
pub.station_headroom, pub.headroom_load and pub.headroom_flags, byte for byte. The mutant it catches: any value of the read-back off by one ulp, a
null where the plan has a value, a load row where the plan has none. A clone without BASE skips it.

The step of tier 1, `dt.publish.base_case_headroom.main`, is tested below on a stand-in for the build's inputs: it writes the plan once per
build, and refuses what the loader refuses before anything is written.
"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import base_case_headroom, headroom  # noqa: E402
from pddt_scenarios import lake  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "db" / "pub"))
BASE = "fc2e38a5653266a2d9e6f3d481a7f6eb1975efa6"  # main before #1671 retired the loader
LOADER = "db/pub/load_headroom.py"                  # the retired loader, read at BASE through git show

HOURS = fiscal_year_hours(2024)  # the fixtures' year, FY2024


@pytest.fixture(scope="module")
def loader(tmp_path_factory):
    """The retired loader as it was at BASE, imported from a copy."""
    got = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE}:{LOADER}"], capture_output=True, text=True, encoding="utf-8")
    if got.returncode != 0:
        pytest.skip(f"this clone does not hold {BASE}")
    path = tmp_path_factory.mktemp("base") / "loader_at_base.py"
    path.write_text(got.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("loader_at_base", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_the_table_holds_the_loaders_rows_byte_for_byte(catalog: SqlCatalog, loader):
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
        assert loader.copy_rows(got, columns) == loader.copy_rows(want, columns)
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


# ---- the step of the DAG scenario_run with base_run (tier 1): dt.publish.base_case_headroom.main, its inputs a stand-in for
# pddt_scenarios.pub_source.PubBaseCaseSource.headroom_inputs ----------------------------------------------------------------------------------
BASE_RUN = "fill1_2026-10-23"
DEFS = {"long_feeder_radius_km": "4", "long_feeder_flagged": "2", "headroom_claim_id": "headroom-indicative",
        "headroom_claim": "Indicative headroom is a screening value."}


def row(key, capacity, layer, basis, member, load, radius, reason=None):
    return {"key": key, "area": key.split("/")[0], "operating_capacity_mw": capacity, "operating_capacity_source": "opcap_mva", "member": member,
            "reverse_eligible": member, "load_eligible": load, "layer": layer, "series_basis": basis, "ineligible_reason": reason, "radius_km": radius}


def net(low, high, seed):
    return np.random.default_rng(seed).uniform(low, high, HOURS).astype("<f2").tobytes()


def inputs(**edit):
    """A build of three stations: t1 on z1 with a published flow, t2 on z2, k1 sharing a series; flagged at 4 km: t1 and k1."""
    base = {"model_version": "estimate.3", "as_of": "2026-10-23", "definitions": dict(DEFS),
            "roster": [row("TEPCO/t1", 200.0, "z1", "own", True, True, 5.0), row("TEPCO/t2", 10.0, "z2", "own", True, False, 1.0),
                       row("KANSAI/k1", 20.0, "z1s", "shared", False, False, 4.0, "no-own-series")],
            "nets": {"TEPCO/t1": net(50, 100, 1), "TEPCO/t2": net(-5, 5, 2), "KANSAI/k1": net(0, 1, 3)}}
    return {**base, **edit}


class Source:
    def __init__(self, given):
        self.given, self.asked = given, []

    def headroom_inputs(self, base_run, names):
        self.asked.append((base_run, tuple(names)))
        return self.given


def rows_of(catalog):
    return catalog.load_table(lake.HEADROOM_TABLE).scan().to_arrow().num_rows


def test_a_run_with_base_run_writes_the_builds_plan_and_a_second_run_refuses_and_writes_nothing(catalog, capsys):
    source = Source(inputs())
    assert base_case_headroom.main(["--base-run", BASE_RUN], source=source, catalog=catalog) == 0
    assert source.asked == [(BASE_RUN, headroom.DEFINITIONS)]
    assert rows_of(catalog) == 6                                  # a reverse and a load row per station
    plan, _ = headroom.plan_base_case(inputs())
    assert lake.read_headroom(catalog, BASE_RUN) == plan
    assert [k for k, e in plan.items() if e["pub"]["long_feeder_likely"]] == ["KANSAI/k1", "TEPCO/t1"]
    assert "3 stations, 6 rows written to scenario.base_case_headroom" in capsys.readouterr().err

    assert base_case_headroom.main(["--base-run", BASE_RUN], source=Source(inputs()), catalog=catalog) == 1
    assert "refused: base run 'fill1_2026-10-23' is already written" in capsys.readouterr().err
    assert rows_of(catalog) == 6


@pytest.mark.parametrize("edit, message", [
    ({"definitions": {k: v for k, v in DEFS.items() if k != "headroom_claim_id"}}, "records no headroom_claim_id"),
    ({"definitions": {**DEFS, "long_feeder_flagged": "3"}}, "flag 2 stations at 4 km and the build records long_feeder_flagged = 3"),
    ({"roster": [dict(r, radius_km=None) if r["key"] == "TEPCO/t2" else r for r in inputs()["roster"]]}, "TEPCO/t2 has no radius"),
    ({"nets": {k: v for k, v in inputs()["nets"].items() if k != "TEPCO/t2"}}, "TEPCO/t2 is reverse-eligible and the build has no series"),
    ({"roster": [dict(r, load_eligible=True) if r["key"] == "TEPCO/t2" else r for r in inputs()["roster"]]}, "headroom.eligibility\\(\\) says"),
    ({"roster": [row("TEPCO/t9", None, "z1", "own", False, False, 1.0)], "definitions": {**DEFS, "long_feeder_flagged": "0"}},
     "no value and no member reason"),
    ({"roster": []}, "no roster station"),
])
def test_a_build_the_rule_refuses_stops_before_anything_is_written(catalog, edit, message):
    with pytest.raises(headroom.HeadroomStop, match=message):
        base_case_headroom.main(["--base-run", BASE_RUN], source=Source(inputs(**edit)), catalog=catalog)
    assert rows_of(catalog) == 0


def test_a_load_value_above_the_reverse_scale_stops_before_anything_is_written(catalog):
    # t1's load side (200 - net, net near -100) sits far above its reverse side (200 + net): the map's scale would not cover it
    with pytest.raises(headroom.HeadroomStop, match="above the map's scale"):
        base_case_headroom.main(["--base-run", BASE_RUN], source=Source(inputs(nets={**inputs()["nets"], "TEPCO/t1": net(-110, -100, 4)})),
                                catalog=catalog)
    assert rows_of(catalog) == 0


@pytest.mark.parametrize("bad", ["", "a b", "x" * 65, "r1;drop", "$(id)"])
def test_a_base_run_that_is_not_a_run_id_is_refused_before_any_read(catalog, bad):
    source = Source(inputs())
    with pytest.raises(SystemExit) as stop:
        base_case_headroom.main(["--base-run", bad], source=source, catalog=catalog)
    assert stop.value.code == 2 and source.asked == []
