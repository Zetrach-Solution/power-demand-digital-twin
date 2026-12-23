"""The range-mean share rule (dt/publish/findings.py, share_below_zero_range), against the Validator's tests of 2026-11-06.

The rule: in a range, a station counts if it has a finite value in every hour; it is below zero when its mean over the range is below zero (zero is not); n is the counted stations;
an area with no counted station has no share; a one-hour range is the hour mode. It is never a share of hours."""
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import findings as fd  # noqa: E402

H = fiscal_year_hours(2024)  # the fixtures' year, FY2024
NAN = float("nan")
AREAS = ["a", "b"]


def entry(key, area, first, rest=0.0):
    values = np.full(H, rest, dtype=np.float64)
    values[: len(first)] = first
    return {"key": key, "area": area, "capacity_mw": 30.0, "values": values}


def rng(entries, first, last):
    return fd.share_below_zero_range(entries, AREAS, first_hour=first, last_hour=last)


def test_a_one_hour_range_is_the_hour_mode_for_every_area_and_hour_tried():
    entries = [entry("a1", "a", [-1, 2, 0]), entry("a2", "a", [3, -2, 0]), entry("a3", "a", [-4, -5, 0]), entry("b1", "b", [1, NAN, -1]), entry("b2", "b", [-1, -1, -1])]
    hourly = fd.share_below_zero(entries, AREAS, register_count=5, agreed=True, build_id="t")["areas"]
    for h in range(3):
        got = rng(entries, h, h)
        for area in AREAS:
            assert got[area]["share"] == hourly[area][h], (area, h)


def test_a_station_with_one_missing_hour_in_the_range_is_out_of_both_counts_and_in_when_the_range_avoids_the_gap():
    entries = [entry("a1", "a", [-1, NAN, -1, -1]), entry("a2", "a", [-1, -1, -1, 5]), entry("a3", "a", [2, 2, 2, 2])]
    assert rng(entries, 0, 2)["a"] == {"n": 2, "share": 0.5}                    # a1 is out: numerator and denominator
    assert rng(entries, 2, 3)["a"] == {"n": 3, "share": pytest.approx(1 / 3)}    # the range avoids the gap: a1 is in


def test_the_rule_is_the_mean_not_the_share_of_hours():
    mostly_above_mean_below = entry("a1", "a", [1, 1, 1, -10])           # three of four hours above zero, mean -1.75
    mostly_below_mean_above = entry("a2", "a", [-1, -1, -1, 10])         # three of four hours below zero, mean +1.75
    assert rng([mostly_above_mean_below, mostly_below_mean_above], 0, 3)["a"] == {"n": 2, "share": 0.5}
    assert rng([mostly_above_mean_below], 0, 3)["a"]["share"] == 1.0
    assert rng([mostly_below_mean_above], 0, 3)["a"]["share"] == 0.0


def test_a_mean_of_exactly_zero_is_not_below_zero():
    assert rng([entry("a1", "a", [-2, 2])], 0, 1)["a"] == {"n": 1, "share": 0.0}


def test_an_area_with_no_counted_station_has_no_share_and_one_counted_station_is_enough():
    entries = [entry("a1", "a", [-1, -1]), entry("a2", "a", [-1, NAN]), entry("a3", "a", [1, 1])]
    assert rng(entries, 0, 1)["a"] == {"n": 2, "share": 0.5}                    # three stations in the set, but only two count in this range
    assert rng(entries, 0, 1)["b"] == {"n": 0, "share": None}
    one = [entry("a1", "a", [-1]), entry("a2", "a", [NAN]), entry("a3", "a", [NAN])]
    assert rng(one, 0, 0)["a"] == {"n": 1, "share": 1.0}                        # no minimum group size: one finite station gives a share


def test_a_one_hour_range_equals_the_hour_mode_over_several_hours_with_gaps():
    entries = [entry("a1", "a", [-1, NAN, -1, 2]), entry("a2", "a", [NAN, NAN, 1, -2]), entry("a3", "a", [NAN, 3, -3, NAN]), entry("b1", "b", [-1, -1, NAN, NAN]), entry("b2", "b", [1, NAN, NAN, NAN])]
    hourly = fd.share_below_zero(entries, AREAS, register_count=5, agreed=True, build_id="t")["areas"]
    for h in range(4):
        got = rng(entries, h, h)
        for area in AREAS:
            assert got[area]["share"] == hourly[area][h], (area, h)


def test_n_is_the_denominator_of_the_share_in_every_case():
    entries = [entry("a1", "a", [-1, -1, 2]), entry("a2", "a", [3, NAN, 3]), entry("a3", "a", [-3, -3, -3]), entry("a4", "a", [0, 0, 0])]
    for first, last in ((0, 0), (0, 1), (0, 2), (1, 2), (2, 2)):
        r = rng(entries, first, last)["a"]
        assert r["share"] is None or r["share"] * r["n"] == pytest.approx(round(r["share"] * r["n"]))
        assert r["n"] == sum(1 for e in entries if np.isfinite(e["values"][first:last + 1]).all())


def test_no_share_is_ever_a_share_of_hours():
    entries = [entry("a1", "a", [-1, -1, -1, 9])]
    assert rng(entries, 0, 3)["a"]["share"] in (0.0, 1.0, None)               # one station: a share of stations is 0 or 1, never 3/4 of its hours


def test_a_bad_range_stops():
    entries = [entry("a1", "a", [1])]
    for first, last in ((-1, 0), (3, 2), (0, H), (0.5, 1), (True, 1)):
        with pytest.raises(fd.FindingStop):
            rng(entries, first, last)
