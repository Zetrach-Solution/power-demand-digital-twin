"""Tests for the disclosure rules.

Written from the failure side: each case is something that must not be handed out,
or something that must not be blocked by accident. A rule that only ever says yes
protects nobody; one that says no to everything gets removed within a week.

The project lead decided on 2026-11-13 that the public-data estimates are open data behind
member login. There is no capacity floor and no coarser grain on offer; what stays is the
member-login rule for station hours, the label on simulated values, and a refusal of anything the policy does not name.
"""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt import disclosure  # noqa: E402
from dt.core import disclosure_rules  # noqa: E402
from dt.core.disclosure_rules import decide  # noqa: E402


def test_internal_work_is_not_restricted():
    assert decide("internal", "station_hourly")



def test_a_stations_hourly_estimate_is_open_data_whatever_its_capacity():
    # No floor: the capacity is not an argument of the rule any more, so a small station and a station with no filed capacity are served like any other.
    for aud in ("authenticated", "partner"):
        assert decide(aud, "station_hourly")
    for aud in ("authenticated", "partner", "public"):
        assert decide(aud, "station_summary")
        assert decide(aud, "area_hourly")
    d = decide("public", "station_hourly")                      # behind member login: the public audience is not served station hours
    assert not d and "signed-in members" in d.reason
    with pytest.raises(TypeError):
        decide("public", "station_hourly", station_capacity_mw=5.0)


def test_the_grains_are_the_three_a_delivery_can_hold_and_no_coarser_grain_is_offered():
    assert disclosure_rules.GRAINS == ("station_hourly", "station_summary", "area_hourly")
    assert not hasattr(disclosure_rules, "coarsen") and not hasattr(disclosure, "floor_mw")
    assert "single_customer_risk" not in disclosure.policy()
    assert not [g for g in ("station_daily", "city_daily", "pref_daily") if decide("partner", g)]


def test_simulated_values_must_be_labelled():
    assert not decide("partner", "area_hourly", evidence_class="simulated", labelled=False)
    assert decide("partner", "area_hourly", evidence_class="simulated", labelled=True)


def test_unknown_grain_fails_closed():
    # A new, finer slice is the likelier reason for an unrecognised grain, so
    # guessing permissively is how a disclosure rule quietly stops applying.
    d = decide("public", "station_15min")
    assert not d
    assert "add it to the policy" in d.reason


@pytest.mark.parametrize("bad", ["everyone", "", None])
def test_unknown_audience_is_refused(bad):
    assert not decide(bad, "area_hourly")


def test_refusal_always_explains_itself():
    # A refusal nobody can explain gets overridden by the next person in a hurry.
    for d in (decide("public", "station_15min"),
              decide("public", "station_hourly"),
              decide("public", "area_hourly", evidence_class="simulated", labelled=False)):
        assert not d
        assert len(d.reason) > 20


def test_a_frame_unit_has_a_series_and_a_place_or_it_is_a_gap_and_the_capacity_decides_nothing():
    assert disclosure_rules.station_grain(True, True) == "hourly"
    assert disclosure_rules.station_grain(False, True) is None and disclosure_rules.station_grain(True, False) is None and disclosure_rules.station_grain(True, None) is None


def test_the_policy_the_rules_are_applied_from_is_there_and_parses():
    # dt/disclosure loads it for the API and every export; a missing or broken policy hands nothing out under a declared rule.
    path = pathlib.Path(__file__).resolve().parents[2] / "governance" / "policies" / "disclosure.yaml"
    assert disclosure.POLICY == path and path.is_file()
    assert isinstance(disclosure.policy(), dict) and disclosure.policy()


def test_a_held_back_family_is_held_for_its_keys_and_its_check_ids_and_nothing_else_is():
    assert disclosure_rules.key_number_held_back("freshness")
    assert disclosure_rules.key_number_held_back("freshness.TEPCO.status") and disclosure_rules.key_number_held_back("freshness.loaded_vs_published")
    assert not disclosure_rules.key_number_held_back("freshness_extra.x")              # a prefix of the name is not the family
    assert not disclosure_rules.key_number_held_back("stations.headline") and not disclosure_rules.key_number_held_back("C31")
    assert not disclosure_rules.key_number_held_back("restore.key_numbers")
