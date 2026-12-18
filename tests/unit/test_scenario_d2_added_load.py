"""D2, added load: its own monotonicity, and examples computed by hand. Its property under composition is in test_engine.py."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from pddt_scenarios.base_case import HOURS, BaseCase, apply_delta
from pddt_scenarios.d2_added_load import AddLoad, apply
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day

_size = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_profile = st.sampled_from(["flat", "demand"])


@given(base_cases(), _size, _size, _profile)
def test_a_larger_load_never_lowers_overload_hours_or_energy(
    base: BaseCase, a: float, b: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    small, large = sorted((a, b))
    k_small = apply(base, AddLoad(station_id="S1", size_kw=small, profile=profile)).kpis
    k_large = apply(base, AddLoad(station_id="S1", size_kw=large, profile=profile)).kpis
    assert k_large["overload_hours"] >= k_small["overload_hours"]
    assert k_large["overload_energy_kwh"] >= k_small["overload_energy_kwh"]


@given(base_cases(), _size, _profile)
def test_the_load_raises_net_flow_and_demand_alike_and_leaves_pv(
    base: BaseCase, size: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    delta = apply(base, AddLoad(station_id="S1", size_kw=size, profile=profile))
    assert np.array_equal(delta.net_flow_kw, delta.demand_kw)
    assert np.all(delta.demand_kw >= 0) and np.all(delta.demand_kw <= size)
    assert not np.any(delta.pv_kw)
    assert delta.kpis["overload_hours"] >= delta.kpis["overload_hours_base"]


def _station(day_kw: list[float], capacity_kva: float) -> BaseCase:
    """A station without PV whose every day is the same: demand by hour of day, and net flow equal to it."""
    demand = tile_day(day_kw)
    return BaseCase("S1", demand, demand, np.zeros(DAYS * 24), capacity_kva)


def test_a_flat_load_by_hand():
    # Capacity 100 kVA, so the margin is 90 kW. Demand and net flow 40 kW in every hour; a flat 60 kW load makes them 100 kW, 10 kW
    # above the margin in each of the 24 hours: 24 * 365 = 8,760 overload hours and 10 * 8,760 = 87,600 kWh above the margin.
    # The base case has none. Added energy: 60 * 8,760 = 525,600 kWh.
    base = _station([40.0] * 24, 100)
    delta = apply(base, AddLoad(station_id="S1", size_kw=60))
    assert delta.kpis["overload_hours_base"] == 0
    assert delta.kpis["overload_energy_kwh_base"] == 0
    assert delta.kpis["overload_hours"] == HOURS
    assert delta.kpis["overload_energy_kwh"] == pytest.approx(87_600)
    assert delta.kpis["added_energy_kwh"] == pytest.approx(525_600)
    assert apply_delta(base, delta).net_flow_kw == pytest.approx(np.full(HOURS, 100.0))


def test_a_load_shaped_by_demand_by_hand():
    # Capacity 200 kVA, margin 180 kW. Demand 50 kW in hours 0 to 11 and 100 kW in hours 12 to 23, so the peak is 100 kW.
    # A 100 kW load shaped by demand over its peak adds 50 kW and 100 kW: net flow 100 kW, then 200 kW, 20 kW above the margin in 12
    # hours a day: 12 * 365 = 4,380 overload hours, 20 * 4,380 = 87,600 kWh. Added energy: (12 * 50 + 12 * 100) * 365 = 657,000 kWh.
    base = _station([50.0] * 12 + [100.0] * 12, 200)
    delta = apply(base, AddLoad(station_id="S1", size_kw=100, profile="demand"))
    assert delta.kpis["overload_hours"] == 4_380
    assert delta.kpis["overload_energy_kwh"] == pytest.approx(87_600)
    assert delta.kpis["added_energy_kwh"] == pytest.approx(657_000)
    assert delta.demand_kw[:24] == pytest.approx([50.0] * 12 + [100.0] * 12)


def test_the_base_cases_own_overload_is_reported_beside_the_scenarios():
    # Margin 90 kW. Demand 100 kW in hour 0 and 50 kW otherwise: the base case is 10 kW over in one hour a day, 365 hours and 3,650 kWh.
    # A flat 45 kW load: 145 kW in hour 0 (55 kW over) and 95 kW otherwise (5 kW over): 8,760 hours, (55 + 23 * 5) * 365 = 62,050 kWh.
    base = _station([100.0] + [50.0] * 23, 100)
    kpis = apply(base, AddLoad(station_id="S1", size_kw=45)).kpis
    assert kpis["overload_hours_base"] == 365
    assert kpis["overload_energy_kwh_base"] == pytest.approx(3_650)
    assert kpis["overload_hours"] == HOURS
    assert kpis["overload_energy_kwh"] == pytest.approx(62_050)


def test_hours_of_negative_demand_add_no_load():
    base = _station([-10.0] * 12 + [20.0] * 12, 100)
    delta = apply(base, AddLoad(station_id="S1", size_kw=10, profile="demand"))
    assert delta.demand_kw[:24] == pytest.approx([0.0] * 12 + [10.0] * 12)


def test_a_demand_that_is_never_above_zero_has_no_profile_to_shape_a_load():
    base = _station([0.0] * 24, 100)
    with pytest.raises(ValueError, match="no profile"):
        apply(base, AddLoad(station_id="S1", size_kw=10, profile="demand"))
    assert apply(base, AddLoad(station_id="S1", size_kw=0, profile="demand")).is_empty()
    assert not apply(base, AddLoad(station_id="S1", size_kw=10)).is_empty()


def test_a_modification_for_another_station_is_refused():
    with pytest.raises(ValueError, match="S2"):
        apply(_station([40.0] * 24, 100), AddLoad(station_id="S2", size_kw=10))


@pytest.mark.parametrize(
    "fields",
    [
        {"size_kw": -1.0},
        {"size_kw": float("inf")},
        {"size_kw": float("nan")},
        {"size_kw": 1.0, "profile": "pv"},
    ],
)
def test_the_size_and_profile_are_bounded_by_the_model(fields: dict[str, object]):
    with pytest.raises(ValueError):
        AddLoad.model_validate({"station_id": "S1"} | fields)
