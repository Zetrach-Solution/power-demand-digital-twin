"""The kept sums of /v1/aggregate: they equal the sums the earlier code built, bit for bit, for every variable, every scope of whole areas, both views and every window tried; they are
kept per sealed run. No database: a fake `query` that answers the area statements
from synthetic series (float16, with NaN), in the way the real statements read them.
"""
import itertools
import pathlib
import re
import sys
import threading
import time

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.api import disclose  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402

HOURS = fiscal_year_hours(2024)  # the fixtures' fiscal year (the build record's, metadata.build_info)

AREAS = {"NORTH": 24, "MIDDLE": 31, "SOUTH": 6}                    # SOUTH is a small area: it is summed like any other
COLUMN_OF = {"net": "net", "pv": "pv", "demand": "gross"}


class FakeSeries:
    """Answers the statements store.aggregate sends. Both forms are understood: the earlier one (substring of the window, parameters start, length, run, area) and the present one
    (the whole series, parameters run, area), so the earlier code can be replayed against the same data."""
    def __init__(self, seed=7, run="r1"):
        rng = np.random.default_rng(seed)
        self.run, self.series_queries, self.delay = run, 0, 0.0
        self.stations = {}
        for area, n in AREAS.items():
            for i in range(n):
                key = f"{area}/{i:03d}"
                cols = {}
                for col in ("net", "pv", "gross"):
                    v = (rng.standard_normal(HOURS) * 40 + rng.integers(-3, 4) * 10).astype("<f2")
                    v[rng.integers(0, HOURS, 30)] = np.nan
                    cols[col] = v.tobytes()
                self.stations[key] = {"utility": area, "eligible": bool(i % 5 != 4), "cols": cols}

    def __call__(self, view, sql, params=()):
        if sql == pubstore.RUN_YEAR:
            return [{"fiscal_year": 2024}]  # the build record's year (#1924)
        if sql == pubstore.LATEST_RUN:
            return [{"run_id": self.run}]
        if sql.startswith("SELECT i.run_id FROM metadata.build_info i") and "WHERE i.run_id = %s" in sql:
            return [{"run_id": params[0]}] if params[0] == self.run else []
        if "FROM pub.area" in sql:
            return [{"utility": a} for a in AREAS]
        m = re.search(r"ss\.(net|pv|gross)\b", sql)
        if m and "pub.station_series" in sql:
            self.series_queries += 1
            time.sleep(self.delay)
            col = m.group(1)
            if "substring(" in sql:
                start, length, _run, area = params
            else:
                _run, area = params
                start, length = 1, 2 * HOURS
            keys = sorted(k for k, s in self.stations.items() if s["utility"] == area and (s["eligible"] or " AND s.rank_eligible_member" not in sql))
            return [{"v": self.stations[k]["cols"][col][start - 1:start - 1 + length]} for k in keys]
        return []


def earlier_aggregate(query, variable, areas, eligible_only, first, last, view):
    """The code before the sums were kept, as it stood (dt/api/store.py at 417c4078), returning the raw float64 total as well as the answer."""
    column = pubstore.SERIES_COLUMN[variable]
    run = query(view, pubstore.LATEST_RUN)[0]["run_id"]
    known = [a["utility"] for a in query(view, 'SELECT utility FROM pub.area WHERE run_id = %s ORDER BY north_south, utility COLLATE "C"', (run,))]
    scope = [a for a in known if not areas or a in areas]
    eligible_only = eligible_only or view != disclose.INTERNAL
    total, n = np.zeros(last - first + 1, dtype=np.float64), 0
    for area in scope:
        rows = query(view, f"SELECT substring(ss.{column} FROM %s FOR %s) AS v FROM pub.station s "
                           f"JOIN pub.station_series ss ON ss.run_id = s.run_id AND ss.station_key = s.station_key "
                           f"WHERE s.run_id = %s AND s.utility = %s" + (" AND s.rank_eligible_member" if eligible_only else "") + ' ORDER BY s.station_key COLLATE "C"',
                     (2 * first + 1, 2 * (last - first + 1), run, area))
        for r in rows:
            total += np.nan_to_num(np.frombuffer(bytes(r["v"]), dtype="<f2").astype(np.float64))
            n += 1
    if n == 0:
        return ("no-stations", None), total
    return {"values": [round(float(v), 3) for v in total], "runId": run}, total


def scopes():
    names = list(AREAS)
    yield []
    for r in (1, 2):
        for combo in itertools.combinations(names, r):
            yield list(combo)
    yield names


WINDOWS = [(0, HOURS - 1), (0, 0), (HOURS - 1, HOURS - 1), (100, 200), (4000, 4500), (8000, 8759)]


@pytest.mark.parametrize("view", [disclose.MEMBER, disclose.INTERNAL])
@pytest.mark.parametrize("variable", ["net", "pv", "demand"])
def test_the_kept_sum_equals_the_earlier_one_bit_for_bit_for_every_scope_and_window(variable, view):
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    compared = 0
    for areas in scopes():
        for eligible_only in (True, False):
            for first, last in WINDOWS:
                want, raw = earlier_aggregate(db, variable, areas, eligible_only, first, last, view)
                got = store.aggregate(variable, areas, eligible_only, first, last, None, view)
                assert got == want, (variable, view, areas, eligible_only, first, last)
                if isinstance(want, dict):
                    year, _counts = store._scope_sum(view, pubstore.SERIES_COLUMN[variable], "r1", [a for a in AREAS if not areas or a in areas], eligible_only or view != disclose.INTERNAL)
                    assert year[first:last + 1].tobytes() == raw.tobytes(), (variable, view, areas, eligible_only, first, last)      # the float64 values are the same bits, before any rounding
                compared += 1
    assert compared == len(list(scopes())) * 2 * len(WINDOWS)


def test_a_second_call_reads_nothing_and_a_new_run_never_finds_the_old_sums():
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    first = store.aggregate("net", [], True, 0, HOURS - 1, None, disclose.INTERNAL)
    asked = db.series_queries
    assert asked == len(AREAS)
    assert store.aggregate("net", [], True, 100, 200, None, disclose.INTERNAL)["values"] == first["values"][100:201]
    assert db.series_queries == asked                              # a window of a kept year: no statement
    db.run = "r2"
    store.aggregate("net", [], True, 0, 10, None, disclose.INTERNAL)
    assert db.series_queries == asked + len(AREAS)                 # another run: built again, from its own rows


def test_a_small_area_is_summed_for_a_member_and_for_internal_alike_and_a_hit_serves_what_a_cold_call_did():
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    cold = store.aggregate("net", ["SOUTH"], True, 0, 5, None, disclose.MEMBER)
    assert isinstance(cold, dict) and len(cold["values"]) == 6
    assert store.aggregate("net", ["SOUTH"], True, 0, 5, None, disclose.MEMBER) == cold                   # kept
    assert store.aggregate("net", [], True, 0, 5, None, disclose.MEMBER)["runId"] == "r1"                  # the all-areas scope includes it
    assert store.aggregate("net", ["SOUTH"], True, 0, 5, None, disclose.INTERNAL) == cold


def test_the_kept_year_cannot_be_changed_by_a_caller():
    store = pubstore.PubStore(FakeSeries(), "0.4.1")
    year, counts = store._scope_sum(disclose.MEMBER, "net", "r1", ["NORTH"], True)
    assert not year.flags.writeable and counts == (sum(1 for s in FakeSeries().stations.values() if s["utility"] == "NORTH" and s["eligible"]),)
    with pytest.raises(ValueError):
        year[0] = 1.0


def test_calls_for_the_same_missing_sum_wait_for_one_build():
    db = FakeSeries()
    db.delay = 0.05
    store = pubstore.PubStore(db, "0.4.1")
    out = []
    ts = [threading.Thread(target=lambda: out.append(store.aggregate("net", [], True, 0, 9, None, disclose.INTERNAL))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(out) == 6 and all(o == out[0] for o in out)
    assert db.series_queries == len(AREAS)                         # six calls, one read of each area


def test_the_number_of_kept_scopes_is_bounded_and_the_least_recently_used_goes_first(monkeypatch):
    monkeypatch.setattr(pubstore, "AGGREGATE_CACHE_MAX", 2)
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    for areas in (["NORTH"], ["MIDDLE"], ["NORTH"], ["SOUTH"]):
        store.aggregate("net", areas, True, 0, 1, None, disclose.INTERNAL)
    assert len(store._sums) == 2
    kept = [k[3] for k in store._sums]
    assert kept == [("NORTH",), ("SOUTH",)]                        # MIDDLE was the least recently used


def test_a_failed_build_keeps_nothing_and_the_next_call_builds_again():
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    real = db.__call__
    boom = {"on": True}

    def flaky(view, sql, params=()):
        if boom["on"] and "pub.station_series" in sql:
            raise RuntimeError("database away")
        return real(view, sql, params)
    store.query = flaky
    with pytest.raises(RuntimeError):
        store.aggregate("net", [], True, 0, 1, None, disclose.INTERNAL)
    assert not store._sums and not store._sums_building
    boom["on"] = False
    assert isinstance(store.aggregate("net", [], True, 0, 1, None, disclose.INTERNAL), dict)


def test_warm_builds_the_all_areas_member_sum_of_each_variable_and_reports_a_failure_without_raising():
    db = FakeSeries()
    store = pubstore.PubStore(db, "0.4.1")
    assert store.warm() == []
    assert {k[2] for k in store._sums} == {"net", "pv", "gross"} and all(k[0] == disclose.MEMBER and k[3] == tuple(AREAS) and k[4] is True for k in store._sums)
    asked = db.series_queries
    store.aggregate("pv", [], True, 0, HOURS - 1, None, disclose.MEMBER)
    assert db.series_queries == asked

    def broken(view, sql, params=()):
        raise RuntimeError("not ready")
    down = pubstore.PubStore(broken, "0.4.1")
    assert down.warm() == ["net: RuntimeError", "pv: RuntimeError", "demand: RuntimeError"]


def test_a_float64_sum_of_float16_series_does_not_depend_on_the_order_of_addition():
    """Why the kept sum can equal the earlier one without copying its order: every float16 value is a multiple of 2**-24 and below 2**16, so a running sum of fewer than 2**13 of them
    stays a multiple of 2**-24 below 2**29, which float64's 53 bits hold exactly. Every addition is exact, so any order gives the same bits. The test draws float16 values over their whole
    range (all finite bit patterns) for 6,000 stations and adds them in three orders."""
    rng = np.random.default_rng(3)
    bits = rng.integers(0, 2 ** 16, size=(6000, 64), dtype=np.uint16)
    vals = bits.view("<f2").astype(np.float64)
    vals = np.nan_to_num(vals)
    vals = np.where(np.abs(vals) > 65504, 0.0, vals)
    seq = np.zeros(64)
    for row in vals:
        seq += row
    rev = np.zeros(64)
    for row in vals[::-1]:
        rev += row
    perm = vals[rng.permutation(len(vals))]
    shuffled = np.zeros(64)
    for row in perm:
        shuffled += row
    assert seq.tobytes() == rev.tobytes() == shuffled.tobytes()
    assert np.abs(seq).max() < 2 ** 29
