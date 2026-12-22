"""The base case's headroom as a step of the DAG scenario_run (tier 1, decision 0081 point 7): dt.publish.headroom.base_case_main plans a
published build's rows from its inputs (pddt_scenarios.pub_source.PubBaseCaseSource.headroom_inputs, a stand-in here) and writes them to
scenario.base_case_headroom (pddt_scenarios.lake) in a SQLite catalogue. No database and no network."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("pyiceberg")
pytest.importorskip("sqlalchemy")

from pyiceberg.catalog.sql import SqlCatalog  # noqa: E402

from dt.publish import headroom  # noqa: E402
from pddt_scenarios import lake  # noqa: E402

HOURS = headroom.HOURS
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


@pytest.fixture
def catalog(tmp_path):
    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    cat = SqlCatalog("test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri())
    lake.ensure_tables(cat)
    return cat


def rows_of(catalog):
    return catalog.load_table(lake.HEADROOM_TABLE).scan().to_arrow().num_rows


def test_a_run_with_base_run_writes_the_builds_plan_and_a_second_run_refuses_and_writes_nothing(catalog, capsys):
    source = Source(inputs())
    assert headroom.base_case_main(["--base-run", BASE_RUN], source=source, catalog=catalog) == 0
    assert source.asked == [(BASE_RUN, headroom.DEFINITIONS)]
    assert rows_of(catalog) == 6                                  # a reverse and a load row per station
    plan, _ = headroom.plan_base_case(inputs())
    got = lake.read_headroom(catalog, BASE_RUN)
    assert list(got) == list(plan)
    for key, entry in plan.items():
        assert got[key]["flags"] == entry["flags"] and (got[key]["load"] is None) == (entry["load"] is None), key
        assert got[key]["pub"]["duration_curve"] == entry["pub"]["duration_curve"] and got[key]["pub"]["member_reason"] == entry["pub"]["member_reason"], key
        assert got[key]["pub"]["long_feeder_likely"] == (key in ("TEPCO/t1", "KANSAI/k1")), key
    assert "3 stations, 6 rows written to scenario.base_case_headroom" in capsys.readouterr().err

    assert headroom.base_case_main(["--base-run", BASE_RUN], source=Source(inputs()), catalog=catalog) == 1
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
        headroom.base_case_main(["--base-run", BASE_RUN], source=Source(inputs(**edit)), catalog=catalog)
    assert rows_of(catalog) == 0


def test_a_load_value_above_the_reverse_scale_stops_before_anything_is_written(catalog):
    # t1's load side (200 - net, net near -100) sits far above its reverse side (200 + net): the scale would not cover it
    with pytest.raises(headroom.HeadroomStop, match="above the map's scale"):
        headroom.base_case_main(["--base-run", BASE_RUN], source=Source(inputs(nets={**inputs()["nets"], "TEPCO/t1": net(-110, -100, 4)})),
                                catalog=catalog)
    assert rows_of(catalog) == 0


@pytest.mark.parametrize("bad", ["", "a b", "x" * 65, "r1;drop", "$(id)"])
def test_a_base_run_that_is_not_a_run_id_is_refused_before_any_read(catalog, bad):
    source = Source(inputs())
    with pytest.raises(SystemExit) as stop:
        headroom.base_case_main(["--base-run", bad], source=source, catalog=catalog)
    assert stop.value.code == 2 and source.asked == []
