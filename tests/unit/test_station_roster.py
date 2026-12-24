"""The station roster: the rules that turn the facts, the tier file and the municipality into pub.station and pub_internal.station_internal
(dt/publish/station_roster.py). dbt's target pub builds the two tables from them (dbt/models/pub_build/, tests/unit/test_pub_station_roster.py)."""
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.publish import station_roster as roster  # noqa: E402


def fact(key, utility="A", name="n", opcap=40.0, layer="z1", neg=False, fallback=False, radius=0.9772050238058398):
    return {"key": key, "utility": utility, "name": name, "opcap_mva": opcap, "layer": layer, "neg_gross": neg, "series_fallback": fallback, "radius_km": radius}


def entry(series="own", tier="T3_proxy"):
    return {"series": series, "tier_code": tier}


def derive(**kw):
    return roster.derive(fact("A/1", **{k: v for k, v in kw.items() if k in ("opcap", "layer", "neg", "fallback", "radius")}), entry(kw.get("series", "own"), kw.get("tier", "T3_proxy")), kw.get("municipality"), kw.get("municipality_code"))


def test_a_station_with_its_own_series_no_negative_demand_and_no_measurement_is_eligible_for_both_sets():
    st, si = derive()
    assert st["rank_eligible_member"] is True and si["rank_eligible_strict"] is True and si["ineligible_reason"] is None
    assert st["operating_capacity_mw"] == 40.0 and st["operating_capacity_source"] == "opcap_mva" and si["validation_tier"] == "T3" and si["layer"] == "z1"


def test_a_validated_station_stays_in_the_member_set_and_leaves_the_strict_set_with_its_reason():
    st, si = derive(tier="T1_measured")
    assert st["rank_eligible_member"] is True and si["rank_eligible_strict"] is False
    assert si["ineligible_reason"] == "compared-with-measurements" and si["validation_tier"] == "T1"


def test_negative_total_demand_leaves_both_sets_and_a_series_that_is_not_its_own_leaves_both_first():
    st, si = derive(neg=True)
    assert (st["rank_eligible_member"], si["rank_eligible_strict"], si["ineligible_reason"]) == (False, False, "negative-demand")
    for series in ("shared", "not_available"):
        st, si = derive(series=series, neg=True, tier="T1_measured")
        assert (st["rank_eligible_member"], si["rank_eligible_strict"], si["ineligible_reason"]) == (False, False, "no-own-series")      # the filter's order: series first
    st, si = derive(neg=True, tier="T1_measured")
    assert si["ineligible_reason"] == "compared-with-measurements"                                                                  # then the tier, then negative demand


def test_a_covariate_less_fallback_is_in_neither_set_has_no_headroom_and_its_reason_is_internal():
    """The Validator's ruling of 2026-10-23: layer z2, no mesh allocation and PV zero in every hour (the fact series_fallback) means no series of its own."""
    st, si = derive(layer="z2", fallback=True)
    assert (st["rank_eligible_member"], si["rank_eligible_strict"], st["reverse_eligible"], si["load_eligible"]) == (False, False, False, False)
    assert si["ineligible_reason"] == "no-covariates"
    assert derive(layer="z2", fallback=True, tier="T1_measured")[1]["ineligible_reason"] == "no-covariates"                         # before the tier
    assert derive(layer="z2", fallback=True, neg=True)[1]["ineligible_reason"] == "no-covariates"                                   # before negative demand
    for series in ("shared", "not_available"):
        assert derive(layer="z2", fallback=True, series=series)[1]["ineligible_reason"] == "no-own-series"                         # after the series test
    assert derive(layer="z2", fallback=False)[0]["rank_eligible_member"] is True                                                   # a z2 station with covariates is a member as before
    for key in ("series_fallback", "radius_km"):
        with pytest.raises(KeyError):
            roster.derive({k: v for k, v in fact("A/1").items() if k != key}, entry(), None, None)                                      # a facts line made before the ruling has none


def test_the_internal_row_carries_the_radius_and_a_negative_or_nan_radius_stops():
    assert derive()[1]["radius_km"] == 0.9772050238058398 and derive(radius=0)[1]["radius_km"] == 0.0                                 # no inhabited mesh: 0, and the station is kept
    for bad in (-0.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="radius_km"):
            derive(radius=bad)


def test_headroom_eligibility_is_the_member_filter_plus_a_capacity_and_load_adds_layer_z1():
    assert derive(layer="z1")[1]["load_eligible"] is True and derive(layer="z1s")[1]["load_eligible"] is False and derive(layer="z2")[1]["load_eligible"] is False
    assert all(derive(layer=layer)[0]["reverse_eligible"] for layer in ("z1", "z1s", "z2"))
    st, si = derive(opcap=None)
    assert st["operating_capacity_mw"] is None and st["operating_capacity_source"] is None and st["reverse_eligible"] is False and si["load_eligible"] is False
    assert derive(opcap=0)[0]["operating_capacity_mw"] is None and derive(opcap=-3)[0]["operating_capacity_mw"] is None
    assert derive(layer="z9")[0]["reverse_eligible"] is True and derive(layer="z9")[1]["layer"] is None               # a layer outside z1, z1s, z2 is stored as none; reverse does not read it
    # not the member set: no own series, or an hour of negative total demand, means no headroom record, whatever the capacity and layer
    for kw in ({"series": "shared"}, {"series": "not_available"}, {"neg": True}):
        st, si = derive(**kw)
        assert st["reverse_eligible"] is False and si["load_eligible"] is False, kw
    # a validated station is in the member set, so it keeps headroom, though it leaves the strict set
    st, si = derive(tier="T1_measured")
    assert st["reverse_eligible"] is True and si["load_eligible"] is True and si["rank_eligible_strict"] is False


def test_a_population_with_the_recorded_proportions_gives_the_counts_the_rules_give():
    """The Validator's recorded data: 5,968 stations, member 4,092, strict 3,078, reverse 4,092 and load 924. The population here is built from the same shares
    (hand-counted); the real figures are checked by the Validator on the real query."""
    kinds = [  # (count, series, tier, neg_gross, layer)
        (40, "own", "T3_proxy", False, "z1"), (20, "own", "T3_proxy", False, "z2"), (15, "own", "T3_proxy", True, "z2"), (10, "own", "T1_measured", False, "z1"),
        (8, "own", "T1_measured", False, "z1s"), (5, "own", "T1_measured", True, "z1"), (12, "shared", None, False, "z1"), (6, "not_available", None, False, "z2")]
    facts, tiers = [], {}
    for n, (count, series, tier, neg, layer) in enumerate(kinds):
        for i in range(count):
            key = f"A/{n}-{i}"
            facts.append(fact(key, layer=layer, neg=neg))
            tiers[key] = entry(series, tier)
    stations, internals = roster.build(facts, tiers, {}, {})
    assert len(stations) == 116
    assert sum(s["rank_eligible_member"] for s in stations) == 40 + 20 + 10 + 8 == 78
    assert sum(i["rank_eligible_strict"] for i in internals) == 40 + 20 == 60
    assert sum(s["reverse_eligible"] for s in stations) == 78
    assert sum(i["load_eligible"] for i in internals) == 40 + 10 == 50                      # reverse-eligible and layer z1; the z1 with negative demand and the shared z1 are out


def test_taking_the_fallback_stations_out_moves_the_counts_the_way_the_ruling_says():
    """The ruling: member 4,092 -> 4,046 and strict 3,078 -> 3,059 (46 of the z2 members, 27 of them T1, 19 T3), reverse 4,046, load 924 unchanged. The same shape at small scale:
    a population of z2 members, 6 of which are fallback stations (4 T1, 2 T3) next to 3 z1 members."""
    facts, tiers = [], {}
    for n, (count, tier, layer, fallback) in enumerate([(10, "T3_proxy", "z2", False), (4, "T1_measured", "z2", True), (2, "T3_proxy", "z2", True), (6, "T1_measured", "z2", False),
                                                          (3, "T3_proxy", "z1", False)]):
        for i in range(count):
            key = f"A/{n}-{i}"
            facts.append(fact(key, layer=layer, fallback=fallback))
            tiers[key] = entry("own", tier)
    stations, internals = roster.build(facts, tiers, {}, {})
    assert len(stations) == 25
    assert sum(s["rank_eligible_member"] for s in stations) == 10 + 6 + 3 == 19                  # was 25 before the fallback
    assert sum(i["rank_eligible_strict"] for i in internals) == 10 + 3 == 13                      # was 10 + 3 + 2 = 15 (the 2 T3 fallback)
    assert sum(s["reverse_eligible"] for s in stations) == 19 and sum(i["load_eligible"] for i in internals) == 3
    assert sum(1 for i in internals if i["ineligible_reason"] == "no-covariates") == 6


def test_a_station_with_no_decision_layer_node_has_no_tier_and_the_municipality_and_its_code_are_carried_as_they_are():
    st, si = roster.derive(fact("A/1"), {"series": "not_available", "tier_code": None}, "Shibuya", "13113")
    assert si["validation_tier"] is None and st["municipality"] == "Shibuya" and st["municipality_code"] == "13113"
    none = roster.derive(fact("A/1"), entry(), None, None)[0]
    assert none["municipality"] is None and none["municipality_code"] is None


def test_a_code_without_a_name_is_refused_and_two_towns_of_one_name_keep_their_own_codes():
    with pytest.raises(ValueError, match="code without a municipality name"):
        roster.derive(fact("A/1"), entry(), None, "13113")
    facts = [fact("A/1"), fact("A/2")]
    stations, _ = roster.build(facts, {"A/1": entry(), "A/2": entry()}, {"A/1": "Ikeda", "A/2": "Ikeda"}, {"A/1": "27204", "A/2": "28585"})
    assert [(s["municipality"], s["municipality_code"]) for s in stations] == [("Ikeda", "27204"), ("Ikeda", "28585")]


def test_the_rows_come_in_byte_order_of_the_key_whatever_order_the_facts_came_in():
    facts = [fact("B/2", "B"), fact("A/10", "A"), fact("A/2", "A"), fact("A/1", "A")]
    tiers = {f["key"]: entry() for f in facts}
    stations, internals = roster.build(facts, tiers, {}, {})
    assert [s["station_key"] for s in stations] == ["A/1", "A/10", "A/2", "B/2"] == [i["station_key"] for i in internals]


def test_the_roster_is_unfit_when_the_count_the_tier_file_the_areas_or_the_names_are_wrong():
    facts = [fact("A/1"), fact("A/2")]
    tiers = {"A/1": entry(), "A/2": entry()}
    assert roster.problems(facts, tiers, ["A"], 2) == []
    assert "published register coverage is 3" in roster.problems(facts, tiers, ["A"], 3)[0]
    assert "no entry in the tier file" in roster.problems(facts, {"A/1": entry()}, ["A"], 2)[0]
    assert "not in the facts" in roster.problems(facts, {**tiers, "Z/9": entry()}, ["A"], 2)[0]
    assert "pub.area does not hold" in roster.problems(facts, tiers, ["B"], 2)[0]
    assert "repeated station keys" in roster.problems(facts + [fact("A/1")], tiers, ["A"], 2)[0]
    assert "does not start with its area" in roster.problems([fact("A/1", "B")], {"A/1": entry()}, ["B"], 1)[0]
    assert "no name" in " ".join(roster.problems([fact("A/1", name="")], {"A/1": entry()}, ["A"], 1))
    assert "tab or a line break" in " ".join(roster.problems([fact("A/1", name="a\tb")], {"A/1": entry()}, ["A"], 1))
    assert "layers other than" in " ".join(roster.problems([fact("A/1", layer=None)], {"A/1": entry()}, ["A"], 1))


def test_the_facts_query_is_read_only_names_the_register_basis_and_the_champion_runs_and_reads_no_tier_or_voltage():
    sql = (REPO / "db" / "pub" / "station_roster_input.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert code.lstrip().startswith("BEGIN READ ONLY;") and code.rstrip().endswith("ROLLBACK;")
    assert "SELECT run_id FROM canonical.v_champion_run" in code and "kind = 'master'" in code and "node_type = 'haihen'" in code
    assert "is_published" not in code and "stage2_pvaware_fy2024_" not in code   # the run is the area's champion, never a literal prefix (#2101)
    assert "voltage_kv" not in code and "valid_tier" not in code and "canonical.demand" not in code
    assert 'ORDER BY sm.utility, sm.station_id, e.station_id COLLATE "C"' in code        # the register station keeps the smallest estimate key: no dependence on row order
    assert not any(word in code.upper() for word in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER ", "CREATE ", "GRANT "))
    assert "pub_inputs.station_roster" in sql and "PGDT_PUB_ROSTER_INPUT" in sql
