"""Ranks (dt/publish/station_rank.py) and findings (dt/publish/findings.py), against the worked examples of the Validator's note
(PGDT_state/validator/pub_rank_finding_definitions_2026-10-22.md, sections 1 and 2): the tests below are those examples, and mutants of the rules are shown to fail them."""
import pathlib
import sys

import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from dt.core.fiscal_calendar import fiscal_year_hours  # noqa: E402
from dt.publish import findings as fd  # noqa: E402
from dt.publish import station_rank as sr  # noqa: E402

H = fiscal_year_hours(2024)  # the fixtures' year, FY2024
NAN = float("nan")


def run_of(first, rest=0.0):
    """A float16 run: `first` is a list of the values of the first hours, every later hour is `rest`."""
    values = np.full(H, rest, dtype="<f2")
    values[: len(first)] = first
    return values.tobytes()


def station(key, area, member, strict, first):
    return {"key": key, "area": area, "member": member, "strict": strict, "net": run_of(first)}


def ranks_at(table, key, hour=0):
    return int(np.frombuffer(table[key], dtype="<u2")[hour])


# ---- ranks --------------------------------------------------------------------------------------------------------------------------------------
def worked_example():
    return [station("A/s1", "A", True, True, [-3.0]), station("A/s2", "A", True, False, [2.5]), station("A/s3", "A", True, True, [-3.0]),
            station("A/s4", "A", True, True, [0.0]), station("A/s5", "A", False, False, [-9.0]), station("A/s6", "A", True, True, [NAN])]


def test_the_validators_worked_example_for_member_and_strict_ranks():
    member, strict, facts = sr.plan(worked_example())
    assert {k: ranks_at(member, k) for k in member} == {"A/s1": 1, "A/s2": 4, "A/s3": 1, "A/s4": 3, "A/s6": 0}          # competition ranking, s6 not ranked, s5 has no row
    assert {k: ranks_at(strict, k) for k in strict} == {"A/s1": 1, "A/s3": 1, "A/s4": 3, "A/s6": 0}                    # T1 (s2) has no row and does not count
    assert "A/s5" not in member and "A/s2" not in strict and facts["areas"]["A"] == {"member": 5, "strict": 4}


def test_an_area_with_two_stations_has_rows_in_both_tables():
    stations = worked_example() + [station("B/b1", "B", True, True, [1.0]), station("B/b2", "B", True, True, [2.0])]
    member, strict, facts = sr.plan(stations)
    assert [k for k in member if k.startswith("B/")] == ["B/b1", "B/b2"] and [k for k in strict if k.startswith("B/")] == ["B/b1", "B/b2"]
    assert facts["areas"]["B"] == {"member": 2, "strict": 2} and set(facts) == {"areas"}
    assert ranks_at(member, "B/b1") == 1 and ranks_at(strict, "B/b2") == 2


def test_ranks_are_among_the_stations_of_the_same_area_only_and_a_missing_hour_is_zero():
    stations = [station("A/a", "A", True, True, [5.0]), station("B/b", "B", True, True, [-5.0]), station("A/c", "A", True, True, [1.0, NAN])]
    member, _, _ = sr.plan(stations)
    assert ranks_at(member, "A/a") == 2 and ranks_at(member, "B/b") == 1 and ranks_at(member, "A/c") == 1
    assert ranks_at(member, "A/c", hour=1) == 0 and ranks_at(member, "A/a", hour=1) == 1                                  # c is not finite at hour 1: a is alone
    assert len(member["A/a"]) == H * 2


def test_ranks_use_the_stored_float16_values_so_values_that_round_to_the_same_float16_share_a_rank():
    stations = [station("A/a", "A", True, True, [0.30001]), station("A/b", "A", True, True, [0.30002]), station("A/c", "A", True, True, [0.31])]
    member, _, _ = sr.plan(stations)
    assert ranks_at(member, "A/a") == ranks_at(member, "A/b") == 1 and ranks_at(member, "A/c") == 3


def test_the_plan_is_independent_of_the_order_it_is_given():
    stations = worked_example()
    a = sr.plan(stations)
    b = sr.plan(list(reversed(stations)))
    assert a[0] == b[0] and a[1] == b[1] and list(a[0]) == sorted(a[0])


def test_bad_input_stops():
    with pytest.raises(SystemExit, match="strict set but not in the member set"):
        sr.plan([station("A/a", "A", False, True, [1.0])])
    with pytest.raises(SystemExit, match="repeats"):
        sr.plan([station("A/a", "A", True, True, [1.0])] * 2)


def test_mutants_of_the_rank_rule_fail_the_worked_example():
    """Dense ranking, ranking from the highest, or counting the non-member station would each change the example's answer."""
    member, _, _ = sr.plan(worked_example())
    keys = ("A/s1", "A/s2", "A/s3", "A/s4")
    column = np.array([-3.0, 2.5, -3.0, 0.0])
    dense = {v: i + 1 for i, v in enumerate(sorted(set(column)))}
    assert [dense[v] for v in column] != [ranks_at(member, k) for k in keys]                                              # dense ranking gives s4 rank 2, the rule says 3
    assert list(1 + np.array([(column > v).sum() for v in column])) != [ranks_at(member, k) for k in keys]
    with_s5 = np.array([-3.0, 2.5, -3.0, 0.0, -9.0])
    assert [1 + (with_s5 < v).sum() for v in with_s5[:4]] != [ranks_at(member, k) for k in keys]


# ---- findings -----------------------------------------------------------------------------------------------------------------------------------
def entry(key, area, first):
    values = np.zeros(H)
    values[: len(first)] = first
    return {"key": key, "area": area, "values": values}


def worked_findings():
    rows = {"A": [[-2, 0], [1, 0], [-1, 0], [3, 0]], "B": [[-5, -1], [-4, 0], [2, 0]], "C": [[1, 0], [2, 0]]}
    return [entry(f"{a}/{a.lower()}{i + 1}", a, v) for a, vs in rows.items() for i, v in enumerate(vs)]


def opening(entries, margin=2):
    return fd.opening_finding(entries, ["A", "B", "C"], margin_pp=margin, agreed=True, build_id="r1")


def test_the_validators_worked_opening_finding():
    body = opening(worked_findings())
    assert body["hour"]["index"] == 0 and body["areas"] == [{"area": "B", "share": pytest.approx(2 / 3)}] and body["station"] == {"key": "B/b1", "net_mw": -5.0}
    assert body["eligible"] == 9 and body["margin_pp"] == 2 and body["agreed"] is True and body["station_rule"] == "lowest_in_listed_areas" and body["rule_code"] == "lowest_total_net_flow"


def test_the_station_is_the_lowest_across_all_listed_areas_not_the_first_listed_area():
    a = [entry(f"A/a{i}", "A", [-1.0 if i < 33 else 1.0]) for i in range(50)]                       # A: 33 of 50 below zero = 0.66
    b = [entry(f"B/b{i}", "B", [-9.0 if i == 0 else -0.5 if i < 2 else 1.0]) for i in range(3)]      # B: 2 of 3 = 0.6667 leads; A is 0.0067 below it: both are listed
    body = opening(a + b, margin=2)
    assert [x["area"] for x in body["areas"]] == ["A", "B"] and body["station"]["key"] == "B/b0"       # the lowest is in B although A is listed first


def test_the_margin_is_inclusive_and_a_tie_in_value_takes_the_lower_key():
    a = [entry(f"A/a{i}", "A", [-1.0 if i < 2 else 1.0]) for i in range(4)]                         # 0.5
    b = [entry(f"B/b{i}", "B", [-1.0 if i < 3 else 1.0]) for i in range(4)]                         # 0.75: 25 points above A
    assert [x["area"] for x in opening(a + b, margin=25)["areas"]] == ["A", "B"] and [x["area"] for x in opening(a + b, margin=24.9)["areas"]] == ["B"]
    tie = [entry("B/z", "B", [-5.0]), entry("B/a", "B", [-5.0]), entry("B/m", "B", [1.0])]
    assert opening(tie)["station"]["key"] == "B/a"


def test_fallbacks_no_listed_area_no_station_no_hour():
    empty = opening([])
    assert empty["hour"] is None and empty["areas"] == [] and empty["station"] is None and empty["eligible"] == 0
    nobody = opening([entry(f"A/a{i}", "A", [NAN] * H) for i in range(3)])                          # no station is finite at any hour
    assert nobody["hour"] is None and nobody["areas"] == [] and nobody["station"] is None and nobody["eligible"] == 3


def test_a_small_area_with_one_station_is_listed_and_names_its_station():
    body = opening([entry("A/a", "A", [-1.0])])
    assert body["hour"]["index"] == 0 and body["areas"] == [{"area": "A", "share": 1.0}] and body["station"] == {"key": "A/a", "net_mw": -1.0}


def test_the_national_sum_counts_the_small_area_and_skips_non_finite_values():
    entries = worked_findings() + [entry("C/nan", "C", [NAN])]
    sums = fd.national_sums(fd.matrix(entries)[1])
    assert sums[0] == -3.0                                                                          # 1 + (-7) + 3: the small area counts, the non-finite value is left out
    assert np.isnan(fd.national_sums(fd.matrix([entry("A/x", "A", [NAN] * H)])[1])).all()


def test_the_peak_finder_names_the_lowest_and_the_highest_national_hour_ties_to_the_earliest():
    entries = [entry("A/a", "A", [3.0, -2.0, -2.0, 3.0]), entry("A/b", "A", [0.0, 0.0, 0.0, 0.0])]
    body = fd.peak_finder(entries, build_id="r1")
    assert body["lowest"] == {"hour": 1, "sum_mw": -2.0} and body["highest"] == {"hour": 0, "sum_mw": 3.0} and body["eligible"] == 2
    assert fd.peak_finder([], build_id="r1")["lowest"] is None


def test_the_opening_hour_is_the_peak_finders_lowest_hour():
    entries = worked_findings()
    assert opening(entries)["hour"]["index"] == fd.peak_finder(entries, build_id="r1")["lowest"]["hour"]


def test_the_share_below_zero_has_none_for_an_hour_with_no_finite_station_and_zero_is_not_below_zero():
    entries = worked_findings()
    body = fd.share_below_zero(entries, ["A", "B", "C"], register_count=12, agreed=True, build_id="r1")
    assert body["areas"]["C"][0] == 0.0 and body["areas"]["A"][0] == 0.5 and body["areas"]["B"][0] == pytest.approx(2 / 3) and body["areas"]["A"][1] == 0.0
    assert body["eligible"] == 9 and body["left_out"] == 3 and body["rule_agreed"] is True and len(body["areas"]["B"]) == H
    nan_hour = fd.share_below_zero([entry(f"A/a{i}", "A", [NAN]) for i in range(3)], ["A"], register_count=3, agreed=False, build_id="r1")
    assert nan_hour["areas"]["A"][0] is None and nan_hour["areas"]["A"][1] == 0.0


def test_the_share_below_zero_is_taken_over_the_stations_finite_at_the_hour_however_few():
    """Three stations in the set, one finite at hour 0: that hour has a share of one station; at hour 1 all three are finite."""
    entries = [entry("A/a0", "A", [-1.0, -1.0]), entry("A/a1", "A", [NAN, 1.0]), entry("A/a2", "A", [NAN, 1.0])]
    body = fd.share_below_zero(entries, ["A"], register_count=3, agreed=True, build_id="r1")["areas"]["A"]
    assert body[0] == 1.0 and body[1] == pytest.approx(1 / 3)


def test_a_station_in_an_unknown_area_or_bad_parameters_stop():
    with pytest.raises(SystemExit, match="not among the register's areas"):
        opening([entry("Z/z", "Z", [1.0])])
    with pytest.raises(SystemExit, match="opening_finding_margin_pp"):
        opening(worked_findings(), margin=-1)


def test_mutants_of_the_findings_rules_change_the_worked_answer():
    """Counting zero as below zero, or an exclusive margin, would each give another answer."""
    zeros = [entry(f"A/a{i}", "A", [0.0]) for i in range(3)]
    assert fd.share_below_zero(zeros, ["A"], register_count=3, agreed=True, build_id="r1")["areas"]["A"][0] == 0.0           # a mutant with <= 0 would give 1.0
    a = [entry(f"A/a{i}", "A", [-1.0 if i < 2 else 1.0]) for i in range(4)]
    b = [entry(f"B/b{i}", "B", [-1.0 if i < 2 else 1.0]) for i in range(4)]
    assert len(opening(a + b, margin=0)["areas"]) == 2                                                                      # equal shares are both listed at margin 0 (inclusive)
