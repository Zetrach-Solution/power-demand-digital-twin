"""D3, added storage: its energy and power limits in every hour, that storage alone never raises reverse-flow or overload hours, and
examples computed by hand. Its property under composition is in test_engine.py."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from strategies import DAYS, base_cases, tile_day

from pddt_scenarios.base_case import BaseCase, apply_delta
from pddt_scenarios.d3_added_storage import AddStorage, apply, dispatch

_power = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_duration = st.floats(min_value=0.25, max_value=24, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.05, max_value=1, allow_nan=False, allow_infinity=False)
_storages = st.builds(
    AddStorage,
    station_id=st.just("S1"),
    power_kw=_power,
    duration_h=_duration,
    round_trip_efficiency=_efficiency,
)


@given(base_cases(), _storages)
def test_the_store_stays_within_its_power_and_energy_limits_in_every_hour(
    base: BaseCase, spec: AddStorage
):
    flow, soc = dispatch(base, spec)
    capacity = spec.energy_capacity_kwh
    tol = 1e-9 * max(1.0, capacity)
    charge, discharge = np.maximum(flow, 0.0), np.maximum(-flow, 0.0)
    assert np.all(np.abs(flow) <= spec.power_kw)
    assert np.all(soc >= 0) and np.all(soc <= capacity)
    before = np.concatenate(([0.0], soc[:-1]))
    expected = before + spec.round_trip_efficiency * charge - discharge
    np.testing.assert_allclose(soc, expected, rtol=0, atol=tol)
    year = spec.round_trip_efficiency * charge.sum() - discharge.sum()
    assert year == pytest.approx(soc[-1], rel=1e-9, abs=tol * len(soc))
    kpis = apply(base, spec).kpis
    assert kpis["charged_energy_kwh"] == pytest.approx(charge.sum())
    assert kpis["discharged_energy_kwh"] == pytest.approx(discharge.sum())
    assert kpis["energy_capacity_kwh"] == capacity


@given(base_cases(), _storages)
def test_the_store_charges_only_from_export_and_discharges_only_into_load_without_pv(
    base: BaseCase, spec: AddStorage
):
    flow, _ = dispatch(base, spec)
    net = base.net_flow_kw
    assert np.all(net[flow > 0] < 0)
    assert np.all((net[flow < 0] > 0) & (base.pv_kw[flow < 0] == 0))
    scenario = net + flow
    assert np.all(scenario[flow > 0] <= 0)
    assert np.all(scenario[flow < 0] >= 0)


@given(base_cases(), _storages)
def test_storage_alone_never_raises_reverse_flow_or_overload_hours(
    base: BaseCase, spec: AddStorage
):
    delta = apply(base, spec)
    k = delta.kpis
    assert k["reverse_flow_hours"] <= k["reverse_flow_hours_base"]
    assert k["overload_hours"] <= k["overload_hours_base"]
    assert k["overload_energy_kwh"] <= k["overload_energy_kwh_base"]
    assert not np.any(delta.demand_kw) and not np.any(delta.pv_kw)


def _station() -> BaseCase:
    """D1's hand-built station: demand 40 kW in every hour, PV 20, 50, 100, 50, 20 kW in hours 10 to 14, capacity 100 kVA."""
    pv = tile_day(
        [{10: 20.0, 11: 50.0, 12: 100.0, 13: 50.0, 14: 20.0}.get(h, 0.0) for h in range(24)]
    )
    demand = np.full(DAYS * 24, 40.0)
    return BaseCase("S1", demand - pv, demand, pv, 100)


def test_one_daily_cycle_by_hand():
    # Net flow 20, -10, -60, -10, 20 kW in hours 10 to 14 and 40 kW in the other hours. Storage of 30 kW for 2 hours: 60 kWh, at a
    # round-trip efficiency of 0.8. Hours 0 to 9 have no PV and import, but the store is empty. Hour 10 imports with PV: nothing.
    # Hour 11 charges min(30, 10, 60 / 0.8) = 10 kW, storing 8 kWh; hour 12 charges min(30, 60, 52 / 0.8) = 30 kW, storing 24 kWh, 32 in
    # all; hour 13 charges 10 kW, 40 kWh in all. Hour 14 imports with PV: nothing. Hour 15, no PV, imports 40 kW: discharges 30 kW,
    # leaving 10 kWh; hour 16 discharges those 10 kWh. Each day the store ends empty, so every day is the same.
    # Charged 50 kWh a day, 50 * 365 = 18,250 kWh; discharged 40 kWh a day, 14,600 kWh. Reverse flow: hours 11 to 13 in the base case,
    # 3 * 365 = 1,095 hours; hour 12 alone after, at -30 kW, 365 hours.
    base = _station()
    spec = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.8)
    flow, soc = dispatch(base, spec)
    assert flow[:24] == pytest.approx([0] * 11 + [10, 30, 10, 0, -30, -10] + [0] * 7)
    assert soc[:24] == pytest.approx([0] * 11 + [8, 32, 40, 40, 10, 0] + [0] * 7)
    kpis = apply(base, spec).kpis
    assert kpis["charged_energy_kwh"] == pytest.approx(18_250)
    assert kpis["discharged_energy_kwh"] == pytest.approx(14_600)
    assert kpis["energy_capacity_kwh"] == 60
    assert kpis["reverse_flow_hours_base"] == 1_095
    assert kpis["reverse_flow_hours"] == 365
    scenario = apply_delta(base, apply(base, spec))
    assert scenario.net_flow_kw[10:17] == pytest.approx([20, 0, -30, 0, 20, 10, 30])
    assert np.array_equal(scenario.pv_kw, base.pv_kw)
    assert np.array_equal(scenario.demand_kw, base.demand_kw)


def test_a_full_store_charges_no_more_by_hand():
    # 30 kW for 1 hour, 30 kWh, efficiency 1: hour 11 charges 10 kW, hour 12 fills the remaining 20 kWh, hour 13 finds the store full.
    flow, soc = dispatch(_station(), AddStorage(station_id="S1", power_kw=30, duration_h=1))
    assert flow[10:17] == pytest.approx([0, 10, 20, 0, 0, -30, 0])
    assert soc[10:17] == pytest.approx([0, 10, 30, 30, 30, 0, 0])


def test_a_modification_for_another_station_is_refused():
    with pytest.raises(ValueError, match="S2"):
        apply(_station(), AddStorage(station_id="S2", power_kw=10, duration_h=2))


@pytest.mark.parametrize(
    "fields",
    [
        {"power_kw": -1.0},
        {"power_kw": float("inf")},
        {"power_kw": float("nan")},
        {"duration_h": 0.0},
        {"duration_h": 25.0},
        {"duration_h": float("nan")},
        {"round_trip_efficiency": 0.0},
        {"round_trip_efficiency": 1.1},
        {"round_trip_efficiency": float("nan")},
        {"capacity_kwh": 10.0},
    ],
)
def test_the_size_duration_and_efficiency_are_bounded_by_the_model(fields: dict[str, object]):
    with pytest.raises(ValueError):
        AddStorage.model_validate({"station_id": "S1", "power_kw": 1.0, "duration_h": 2.0} | fields)
