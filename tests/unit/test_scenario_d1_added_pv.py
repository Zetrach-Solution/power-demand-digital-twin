"""D1, added PV: its metamorphic property (decision 0081 point 1), and examples computed by hand."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from pddt_scenarios.base_case import OPERATING_MARGIN, BaseCase, apply_delta
from pddt_scenarios.d1_added_pv import AddPV, apply
from pddt_scenarios.limits import SIZE_KW_MAX
from pddt_scenarios.sizing import ROUNDING
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day

_size = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)


@given(base_cases(), _size, _size)
def test_a_larger_addition_never_lowers_curtailed_energy_or_reverse_flow_hours(
    base: BaseCase, a: float, b: float
):
    small, large = sorted((a, b))
    k_small = apply(base, AddPV(station_id="S1", size_kw=small)).kpis
    k_large = apply(base, AddPV(station_id="S1", size_kw=large)).kpis
    assert k_large["curtailed_energy_kwh"] >= k_small["curtailed_energy_kwh"]
    assert k_large["reverse_flow_hours"] >= k_small["reverse_flow_hours"]
    # Each hour's curtailed fraction of the added PV only grows with the size, and the hours' weights are the shape's, not the size's.
    assert k_large["curtailed_share"] >= k_small["curtailed_share"] - 1e-9
    assert k_large["curtailed_hours"] >= k_small["curtailed_hours"]


@given(base_cases(), _size)
def test_the_curtailed_share_and_hours_follow_the_curtailment_profile(base: BaseCase, size: float):
    delta = apply(base, AddPV(station_id="S1", size_kw=size))
    k = delta.kpis
    assert 0 <= k["curtailed_share"] <= 1
    assert k["curtailed_hours"] == np.count_nonzero(delta.pv_curtailed_kw)
    assert k["curtailed_share"] * k["added_energy_kwh"] == pytest.approx(
        k["curtailed_energy_kwh"], rel=1e-9, abs=1e-6
    )


@given(base_cases(), _size)
def test_the_scenario_keeps_reverse_flow_within_the_margin_unless_the_base_case_exceeds_it(
    base: BaseCase, size: float
):
    scenario = apply_delta(base, apply(base, AddPV(station_id="S1", size_kw=size)))
    limit = OPERATING_MARGIN * base.capacity_kva
    # The base case's own excess stands; nothing added goes beyond it.
    worst = np.minimum(base.net_flow_kw, -limit)
    assert np.all(scenario.net_flow_kw >= worst - 1e-9 * (1 + np.abs(worst)))
    # Added PV never raises the flow towards the load.
    assert np.all(scenario.net_flow_kw <= base.net_flow_kw)
    assert np.array_equal(scenario.demand_kw, base.demand_kw)


@given(base_cases(), _size)
def test_the_curtailment_profile_sums_to_the_curtailed_energy_and_stays_within_the_added_pv(
    base: BaseCase, size: float
):
    delta = apply(base, AddPV(station_id="S1", size_kw=size))
    added = size * (base.pv_kw / base.pv_kw.max())  # d1_added_pv's own expression, so the bound is exact
    curtailed = delta.pv_curtailed_kw
    assert curtailed.sum() == pytest.approx(delta.kpis["curtailed_energy_kwh"], rel=1e-9, abs=1e-6)
    assert np.all(curtailed >= 0) and np.all(curtailed <= added)
    assert np.allclose(delta.pv_kw + curtailed, added, rtol=1e-9, atol=1e-6)
    assert not np.any(delta.load_curtailed_kw)


@given(base_cases())
def test_a_pv_of_its_firm_size_is_not_curtailed_and_one_a_little_larger_is(base: BaseCase):
    firm_size = apply(base, AddPV(station_id="S1", size_kw=0)).kpis["firm_size_kw"]
    at = apply(base, AddPV(station_id="S1", size_kw=firm_size)).kpis
    assert at["firm_size_kw"] == firm_size  # the frame, not the size, sets it
    assert at["curtailed_energy_kwh"] <= ROUNDING * max(at["added_energy_kwh"], 1.0)
    assume(firm_size + 1e-6 <= SIZE_KW_MAX)
    above = apply(base, AddPV(station_id="S1", size_kw=firm_size + 1e-6)).kpis
    assert above["curtailed_energy_kwh"] > 0


def _station(demand_kw: float, pv_day: dict[int, float], capacity_kva: float) -> BaseCase:
    """A station whose every day is the same: constant demand, and PV in the hours given (hour of day: kW), zero in the others."""
    pv = tile_day([pv_day.get(h, 0.0) for h in range(24)])
    demand = np.full(DAYS * 24, demand_kw)
    return BaseCase("S1", demand - pv, demand, pv, capacity_kva)


def test_curtailment_by_hand():
    # Capacity 100 kVA, so the limit is 90% of it: reverse flow beyond 90 kW is curtailed. Demand 40 kW in every hour; base PV in hours
    # 10 to 14 is 20, 50, 100, 50, 20 kW, so the base net flow there is 20, -10, -60, -10, 20 kW and 40 kW in every other hour.
    # Added 150 kW, shaped by the base PV divided by its peak (100 kW): 30, 75, 150, 75, 30 kW.
    # Uncurtailed net flow: 20-30, -10-75, -60-150, -10-75, 20-30 = -10, -85, -210, -85, -10 kW.
    # Only hour 12 passes -90 kW, by 210 - 90 = 120 kW, which the added PV (150 kW that hour) covers: 120 kWh curtailed a day,
    # 120 * 365 = 43,800 kWh in the year. Scenario net flow: -10, -85, -90, -85, -10 kW.
    # Reverse-flow hours: the base case has 3 a day (11, 12, 13): 3 * 365 = 1,095; the scenario 5 a day (10 to 14): 5 * 365 = 1,825.
    # Added energy before curtailment: 30 + 75 + 150 + 75 + 30 = 360 kWh a day, 360 * 365 = 131,400 kWh.
    base = _station(40, {10: 20, 11: 50, 12: 100, 13: 50, 14: 20}, 100)
    delta = apply(base, AddPV(station_id="S1", size_kw=150))
    assert delta.kpis["curtailed_energy_kwh"] == pytest.approx(43_800)
    assert delta.kpis["reverse_flow_hours_base"] == 1_095
    assert delta.kpis["reverse_flow_hours"] == 1_825
    assert delta.kpis["added_energy_kwh"] == pytest.approx(131_400)
    # Curtailed in hour 12 alone, 365 hours; 43,800 of 131,400 kWh is a third.
    assert delta.kpis["curtailed_hours"] == 365
    assert delta.kpis["curtailed_share"] == pytest.approx(1 / 3)
    scenario = apply_delta(base, delta)
    assert scenario.net_flow_kw[10:15] == pytest.approx([-10, -85, -90, -85, -10])
    # Base PV plus the added PV that is not curtailed.
    assert scenario.pv_kw[10:15] == pytest.approx([50, 125, 130, 125, 50])
    assert np.array_equal(scenario.net_flow_kw[15:24], base.net_flow_kw[15:24])


def test_the_firm_size_by_hand():
    # The station of test_curtailment_by_hand: limit 90 kW, net flow 20, -10, -60, -10, 20 kW and shape 0.2, 0.5, 1, 0.5, 0.2 in hours
    # 10 to 14. (net + limit) / shape: 550, 160, 30, 160, 550 kW, so the firm size is 30 kW, set by hour 12; the hours of no PV bound nothing.
    base = _station(40, {10: 20, 11: 50, 12: 100, 13: 50, 14: 20}, 100)
    assert apply(base, AddPV(station_id="S1", size_kw=150)).kpis["firm_size_kw"] == pytest.approx(30)
    assert apply(base, AddPV(station_id="S1", size_kw=0)).kpis["firm_size_kw"] == pytest.approx(30)
    assert apply(base, AddPV(station_id="S1", size_kw=30)).kpis["curtailed_energy_kwh"] == 0
    # A station that never exports and whose margin is large: the firm size is the model's cap.
    assert apply(_station(40, {12: 1}, 2e9), AddPV(station_id="S1", size_kw=1)).kpis[
        "firm_size_kw"
    ] == SIZE_KW_MAX


def test_an_hour_already_beyond_the_reverse_margin_gives_a_firm_size_of_0():
    # The station of the test below: hour 12 already exports 160 kW against a 90 kW limit, so any added PV is curtailed there.
    base = _station(40, {11: 100, 12: 200, 13: 100}, 100)
    assert apply(base, AddPV(station_id="S1", size_kw=50)).kpis["firm_size_kw"] == 0


def test_the_added_pv_is_curtailed_first_last_in_first_out():
    # Capacity 100 kVA, limit 90 kW. Demand 40 kW; base PV in hours 11 to 13 is 100, 200, 100 kW, so the base net flow there is
    # -60, -160, -60 kW: hour 12 already exports 70 kW beyond the limit, and that excess is the base case's, not the added PV's.
    # Added 50 kW, shaped by the base PV over its peak (200 kW): 25, 50, 25 kW. Uncurtailed: -85, -210, -85 kW.
    # Hour 12: the excess is 210 - 90 = 120 kW, and the added PV is last in, so all of its 50 kW is curtailed and the base case's
    # -160 kW stands. Hours 11 and 13 stay within the limit. Curtailed: 50 kWh a day, 50 * 365 = 18,250 kWh.
    base = _station(40, {11: 100, 12: 200, 13: 100}, 100)
    delta = apply(base, AddPV(station_id="S1", size_kw=50))
    assert delta.kpis["curtailed_energy_kwh"] == pytest.approx(18_250)
    # Hour 12's added PV, 50 of 100 kWh a day, is curtailed whole: 365 hours, half the energy.
    assert delta.pv_curtailed_kw[12] == pytest.approx(50)
    assert delta.kpis["curtailed_hours"] == 365
    assert delta.kpis["curtailed_share"] == pytest.approx(0.5)
    scenario = apply_delta(base, delta)
    assert scenario.net_flow_kw[11:14] == pytest.approx([-85, -160, -85])


def test_a_station_without_pv_has_no_profile_to_shape_added_pv():
    base = _station(40, {}, 100)
    with pytest.raises(ValueError, match="no PV"):
        apply(base, AddPV(station_id="S1", size_kw=10))
    assert apply(base, AddPV(station_id="S1", size_kw=0)).is_empty()
    assert "firm_size_kw" not in apply(base, AddPV(station_id="S1", size_kw=0)).kpis


def test_a_size_of_0_curtails_no_hour_and_no_share():
    k = apply(_station(40, {11: 100, 12: 200, 13: 100}, 100), AddPV(station_id="S1", size_kw=0)).kpis
    assert k["curtailed_hours"] == 0
    assert k["curtailed_share"] == 0


def test_a_modification_for_another_station_is_refused():
    base = _station(40, {12: 10}, 100)
    with pytest.raises(ValueError, match="S2"):
        apply(base, AddPV(station_id="S2", size_kw=10))


@pytest.mark.parametrize("size", [-1.0, float("inf"), float("nan")])
def test_the_size_is_bounded_by_the_model(size: float):
    with pytest.raises(ValueError):
        AddPV(station_id="S1", size_kw=size)
