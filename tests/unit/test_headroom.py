"""Headroom (dt/publish/headroom.py) against the Validator's ruling (PGDT_state/validator/headroom_ruling_2026-10-22.md, sections 1 to 7 and the addendum): small worked
examples whose answers can be checked by hand, an independent pure-Python computation of the statistics, the exclusions of section 4 and the counts the build must reproduce."""
import math
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import headroom as hr  # noqa: E402

H = fiscal_year_hours(2024)  # the fixtures' year, FY2024


def flat(v):
    return np.full(H, v, dtype=np.float32)


def run(capacity, layer, net, kind):
    return hr.headroom_of(capacity, layer, net, kind)


# ---- the formulas and the statistics, worked by hand ----------------------------------------------------------------------------------------------
def test_the_load_side_is_c_minus_net_and_reverse_is_c_plus_net_with_no_factor():
    load = run(10, "z1", flat(3), "load")
    rev = run(10, "z2", flat(-3), "reverse")
    for got in (load, rev):
        assert got["reached90"] == got["median"] == got["lowest_value"] == 7.0 and got["hours_above"] == 0 and got["exceeds_capacity"] is False
        assert got["lowest_hour"] == 0 and got["duration"].dtype == np.float32 and len(got["duration"]) == H and set(got["duration"].tolist()) == {7.0}


def test_reverse_headroom_can_exceed_c_when_the_existing_flow_runs_the_other_way():
    got = run(10, "z1", flat(3), "reverse")                               # a net import of 3 MW: the room for export is C + 3
    assert got["reached90"] == 13.0 and got["exceeds_capacity"] is False


def test_a_value_below_zero_is_shown_as_zero_counted_and_marked():
    got = run(5, "z1", flat(9), "load")                                   # C - net = -4 in every hour
    assert got["reached90"] == 0.0 and got["median"] == 0.0 and got["lowest_value"] == 0.0 and got["exceeds_capacity"] is True and got["hours_above"] == H
    assert float(got["duration"].min()) == 0.0 and float(got["duration"].max()) == 0.0


def test_the_map_value_is_the_level_reached_in_at_least_90_percent_of_the_hours():
    five_percent = np.where(np.arange(H) < H * 0.05, 9, 1).astype(np.float32)                 # 5 percent of the hours are tight: headroom 1 there, 9 elsewhere
    assert run(10, "z1", five_percent, "load")["reached90"] == 9.0                              # the tight 5 percent do not lower it
    twenty = np.where(np.arange(H) < H * 0.2, 9.5, 1).astype(np.float32)
    assert run(10, "z1", twenty, "load")["reached90"] == 0.5                                    # 20 percent are tight: 90 percent of the hours cannot reach more than 0.5
    exactly = np.where(np.arange(H) < 876, 11, 1).astype(np.float32)                           # 876 hours are 10.0 percent of 8,760: the other 7,884 hours (90.0 percent) reach 9
    assert run(10, "z1", exactly, "load")["reached90"] == 9.0
    one_more = np.where(np.arange(H) < 877, 11, 1).astype(np.float32)                          # one hour more and only 89.99 percent of the hours reach 9
    assert run(10, "z1", one_more, "load")["reached90"] == 0.0


def test_the_lowest_hour_is_the_first_of_the_lowest_and_the_count_is_of_hours_below_zero_only():
    net = flat(1)
    net[[7, 1007, 2007]] = 20                                                                    # three hours at headroom -10 with C = 10: ties; zero is not below zero
    net[5] = 10                                                                                  # headroom exactly 0
    got = run(10, "z1", net, "load")
    assert got["lowest_hour"] == 7 and got["hours_above"] == 3 and got["lowest_value"] == 0.0 and got["reached90"] == 9.0


def test_the_duration_curve_is_the_sorted_hours_highest_first_floored_at_zero():
    net = np.arange(H, dtype=np.float32) % 17 - 4                                                # C + net from 6 to 22 ... and with C = 2: -2 to 14
    got = run(2, "z1", net, "reverse")
    curve = got["duration"]
    assert list(curve) == sorted(curve, reverse=True) and float(curve.min()) == 0.0 and float(curve.max()) == 14.0 and int((curve == 0).sum()) == int((net + 2 <= 0).sum())


def test_the_statistics_agree_with_an_independent_pure_python_computation_on_random_series():
    rng = np.random.default_rng(3)
    for cap, kind in ((40.0, "load"), (12.5, "reverse"), (7.3, "reverse")):
        net = rng.uniform(-30, 30, H).astype(np.float16).astype(np.float32)
        raw = sorted(np.float32((cap - float(v)) if kind == "load" else (cap + float(v))) for v in net)
        got = run(cap, "z1", net, kind)
        assert got["reached90"] == max(0.0, float(raw[876])) and got["median"] == max(0.0, float(raw[4380])) and got["hours_above"] == sum(1 for v in raw if v < 0)
        assert float(got["duration"][0]) == max(0.0, float(raw[-1])) and float(got["duration"][-1]) == max(0.0, float(raw[0]))


def test_mutants_of_the_rule_are_not_the_answer():
    """A percentile one hour off, the maximum, a float64 median and a count that includes zero each give another answer on a series chosen to tell them apart."""
    net = np.where(np.arange(H) < 876, 11, 1).astype(np.float32)
    right = run(10, "z1", net, "load")
    raw = np.sort((np.float64(10) - net.astype(np.float64)).astype(np.float32))
    assert float(raw[875]) != right["reached90"]                                                          # the 876-th hour is the first outside the tight tenth
    varied = np.arange(H, dtype=np.float32) % 11
    assert float(np.sort(10 - varied)[-1]) != run(10, "z1", varied, "load")["reached90"]                  # the maximum is not the map value
    zeros = np.where(np.arange(H) < 5, 10, 1).astype(np.float32)
    assert run(10, "z1", zeros, "load")["hours_above"] == 0 and int(np.count_nonzero((np.float32(10) - zeros) <= 0)) == 5


# ---- who carries a value (section 4 and addendum A) ----------------------------------------------------------------------------------------------
def test_the_load_side_exists_on_z1_only_and_reverse_on_every_layer():
    assert run(10, "z1s", flat(1), "load") is None and run(10, "z2", flat(1), "load") is None and run(10, "z1", flat(1), "load") is not None
    assert all(run(10, layer, flat(1), "reverse") is not None for layer in hr.LAYERS)


def test_no_capacity_or_a_capacity_of_zero_gives_none():
    for capacity in (None, 0, 0.0, -1):
        assert run(capacity, "z1", flat(1), "reverse") is None and run(capacity, "z1", flat(1), "load") is None


def test_the_exclusions_in_the_order_of_the_ruling_with_their_codes():
    e = hr.eligibility
    assert e(10, "z1", True, False) == {"reverse": True, "load": True, "reasons": {"reverse": None, "load": None}}
    assert e(None, "z1", True, False)["reasons"] == {"reverse": "no-capacity", "load": "no-capacity"}
    assert e(10, "z1", False, False)["reasons"] == {"reverse": "series-shared", "load": "series-shared"}
    assert e(10, "z1", True, True)["reasons"] == {"reverse": "negative-demand", "load": "negative-demand"}
    assert e(None, "z1", False, True)["reasons"]["reverse"] == "no-capacity"                       # the first failing test names the reason
    assert e(10, "z1", False, True)["reasons"]["reverse"] == "series-shared"
    z1s, z2 = e(10, "z1s", True, False), e(10, "z2", True, False)
    assert z1s == z2 == {"reverse": True, "load": False, "reasons": {"reverse": None, "load": "no-published-flow"}}
    assert e(10, "z2", True, True)["reasons"]["load"] == "negative-demand"                          # a flagged z2 station says why first, not the layer
    with pytest.raises(ValueError, match="layer"):
        e(10, "z9", True, False)


def test_a_covariate_less_fallback_has_no_value_and_its_reason_sits_between_series_shared_and_negative_demand():
    e = hr.eligibility
    fb = e(10, "z2", True, False, True)
    assert fb == {"reverse": False, "load": False, "reasons": {"reverse": "no-covariates", "load": "no-covariates"}}
    assert e(10, "z2", True, True, True)["reasons"]["reverse"] == "no-covariates"                    # before negative demand
    assert e(10, "z2", False, False, True)["reasons"]["reverse"] == "series-shared"                  # after the series test
    assert e(None, "z2", True, False, True)["reasons"]["reverse"] == "no-capacity"                   # after the capacity test
    assert e(10, "z2", True, False)["reverse"] is True and e(10, "z2", True, False, False)["reverse"] is True       # the default is not a fallback
    assert hr.build(10, "z2", True, False, flat(3), "reverse", True) == (None, "no-covariates")
    assert hr.build(10, "z2", True, False, flat(3), "reverse")[1] is None
    assert hr.NO_COVARIATES == "no-covariates"


def test_tier_t1_is_not_an_exclusion_and_build_gives_a_record_or_the_reason():
    record, reason = hr.build(10, "z1", True, False, flat(3), "load")
    assert reason is None and record["reached90"] == 7.0 and record["basis"] == "built on a published flow"
    assert hr.build(10, "z2", True, False, flat(3), "reverse")[0]["basis"] == "model estimate"
    assert hr.build(10, "z1s", True, False, flat(3), "load") == (None, "no-published-flow")
    assert hr.build(10, "z1", True, True, flat(3), "reverse") == (None, "negative-demand")
    assert hr.build(None, "z1", True, False, flat(3), "reverse") == (None, "no-capacity")


def test_the_counts_reproduce_the_rulings_shape_on_a_register_built_to_its_proportions():
    """The ruling of 2026-10-23: 5,968 stations, 5,924 with their own series, 1,832 of those flagged for negative demand, 46 covariate-less fallback stations among the rest, 44 whose
    series is shared or missing; 4,046 left with a reverse value, of which 924 (z1) with a load value, 569 z1s and 2,553 z2. The fallback fact also holds for 4 of the flagged stations,
    so 50 stations have the reason no-covariates and 46 of them would otherwise have been members. The register below has exactly those; the build reports its own counts next to these."""
    def many(n, **kw):
        return [{"capacity": 10.0, "layer": "z1", "series_own": True, "neg_gross": False, "series_fallback": False, **kw} for _ in range(n)]
    register = (many(924) + many(569, layer="z1s") + many(2553, layer="z2")                                   # left with a value
                + many(1828, layer="z2", neg_gross=True)                                                       # flagged
                + many(4, layer="z2", neg_gross=True, series_fallback=True)                                    # flagged, and the fallback fact holds
                + many(46, layer="z2", series_fallback=True)                                                   # the fallback, otherwise members
                + many(44, series_own=False))                                                                  # series not its own; every station has a positive capacity (addendum G)
    c = hr.counts(register)
    assert c["stations"] == 5968 and c["own_series"] == 5924
    assert c["reverse"] == 4046 and c["load"] == 924 and c["by_layer"] == {"z1": 924, "z1s": 569, "z2": 2553}
    assert c["flagged"] == 1832 and c["no_covariates"] == 50
    without = [dict(s, series_fallback=False) for s in register]
    assert hr.counts(without)["reverse"] == 4092 and hr.counts(without)["by_layer"]["z2"] == 2599 and hr.counts(without)["no_covariates"] == 0         # before the ruling: the 46 were members


def test_surviving_mutants_are_pinned():
    assert hr.build(10, "z1s", True, False, flat(3), "reverse")[0]["basis"] == "built on a published flow"                 # z1s is a published flow, not a model estimate
    assert run(10, "z1", flat(10), "load")["exceeds_capacity"] is False                                                     # headroom of exactly 0 does not exceed the capacity
    assert run(10, "z1", flat(10.5), "load")["exceeds_capacity"] is True
    c = hr.counts([{"capacity": 10.0, "layer": "z1", "series_own": False, "neg_gross": True}])
    assert c["flagged"] == 0 and c["own_series"] == 0                                                                       # a shared series is not "flagged"


def test_bad_input_stops():
    for args, message in (((10, "z1", flat(1), "other"), "kind"), ((10, "z9", flat(1), "load"), "layer"), ((10, "z1", np.ones(5), "load"), "8760"),
                          ((10, "z1", np.full(H, np.inf), "load"), "finite")):
        with pytest.raises(ValueError, match=message):
            hr.headroom_of(*args)
    assert math.isfinite(hr.headroom_of(1e6, "z1", flat(0), "load")["reached90"])


def test_the_map_scale_is_the_largest_value_rounded_up_to_a_whole_mw_and_never_zero():
    assert hr.map_scale_mw([3.2, 90.0, None, 56.4]) == 90
    assert hr.map_scale_mw([0.0, 36.01, float("nan")]) == 37                                      # up, never to the nearest; a non-finite value is not a value
    for none in ([], [None], [0.0], [0.0, None]):
        with pytest.raises(ValueError):
            hr.map_scale_mw(none)


def test_the_gridlines_are_quarters_of_the_scale_in_the_form_the_store_reads():
    assert hr.gridlines_mw(40) == [10, 20, 30, 40]
    assert hr.map_definitions([37.2, 5.0], [30.0]) == [("headroom_map_scale_mw", "38", "MW"), ("headroom_gridlines_mw", "9.5,19,28.5,38", "MW")]


def test_the_scale_comes_from_the_reverse_kind_and_a_load_value_above_it_stops_instead_of_moving_it():
    assert hr.map_definitions([10.0], [10.0])[0][1] == "10"                                             # equal to the scale is covered
    assert hr.map_definitions([10.0], [])[0][1] == "10" and hr.map_definitions([10.0])[0][1] == "10"
    for load in ([10.5], [41.0, 3.0], [11.0, None]):
        with pytest.raises(ValueError, match="above the map's scale"):
            hr.map_definitions([10.0], load)
    with pytest.raises(ValueError):
        hr.map_definitions([], [5.0])                                                                   # no reverse value: no scale, whatever the load side holds
