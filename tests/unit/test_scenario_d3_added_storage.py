"""D3, added storage: its energy and power limits in every hour, that storage alone never raises reverse-flow or overload hours, and
examples computed by hand. Its property under composition is in test_engine.py."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from pddt_scenarios import d1_added_pv
from pddt_scenarios.base_case import BaseCase, apply_delta
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d3_added_storage import AddStorage, apply, capture, dispatch, peak_shave
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day

_power = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_duration = st.floats(min_value=0.25, max_value=24, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.05, max_value=1, allow_nan=False, allow_infinity=False)
_dispatch = st.sampled_from(["reverse_flow", "peak_shave"])
_storages = st.builds(
    AddStorage,
    station_id=st.just("S1"),
    power_kw=_power,
    duration_h=_duration,
    round_trip_efficiency=_efficiency,
    dispatch=_dispatch,
)


def _flow(base: BaseCase, spec: AddStorage):
    return (peak_shave if spec.dispatch == "peak_shave" else dispatch)(base, spec)


@given(base_cases(), _storages)
def test_the_store_stays_within_its_power_and_energy_limits_in_every_hour(
    base: BaseCase, spec: AddStorage
):
    flow, soc = _flow(base, spec)
    capacity = spec.energy_capacity_kwh
    tol = 1e-9 * max(1.0, capacity)
    charge, discharge = np.maximum(flow, 0.0), np.maximum(-flow, 0.0)
    assert np.all(np.abs(flow) <= spec.power_kw)
    assert np.all(soc >= 0) and np.all(soc <= capacity)
    # Reverse-flow dispatch starts the year empty; peak-shaving dispatch starts its kept year where the year before it left the store.
    start = soc[0] - spec.round_trip_efficiency * charge[0] + discharge[0]
    if spec.dispatch == "reverse_flow":
        start = 0.0
    assert -tol <= start <= capacity + tol
    before = np.concatenate(([start], soc[:-1]))
    expected = before + spec.round_trip_efficiency * charge - discharge
    np.testing.assert_allclose(soc, expected, rtol=0, atol=tol)
    year = spec.round_trip_efficiency * charge.sum() - discharge.sum()
    assert year == pytest.approx(soc[-1] - start, rel=1e-9, abs=tol * len(soc))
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
def test_a_peak_shaving_store_discharges_only_above_the_margin_and_charges_only_up_to_it(
    base: BaseCase, spec: AddStorage
):
    flow, _ = peak_shave(base, spec)
    limit, net = base.limit_kw, base.net_flow_kw
    assert np.all(net[flow < 0] > limit)
    assert np.all(net[flow > 0] <= limit)
    scenario = net + flow
    assert np.all(scenario[flow < 0] >= limit * (1 - 1e-12))
    assert np.all(scenario[flow > 0] <= limit * (1 + 1e-12))


@given(base_cases(), _storages, _duration, _duration)
def test_a_longer_duration_at_the_same_power_never_raises_overload_energy(
    base: BaseCase, spec: AddStorage, a: float, b: float
):
    short, long = (apply(base, spec.model_copy(update={"duration_h": d})) for d in sorted((a, b)))
    assert long.kpis["overload_energy_kwh"] <= short.kpis["overload_energy_kwh"]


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


@given(base_cases(), _storages)
def test_the_delta_keeps_the_dispatchs_flow_and_state_of_charge_as_its_operating_profile(
    base: BaseCase, spec: AddStorage
):
    delta = apply(base, spec)
    flow, soc = _flow(base, spec)
    assert np.array_equal(delta.storage_kw, flow) and np.array_equal(delta.storage_soc_kwh, soc)
    assert np.array_equal(delta.net_flow_kw, delta.storage_kw)


def _curtailed_frame(base: BaseCase, pv_kw: float) -> BaseCase:
    """The base case with `pv_kw` kW of added PV (D1): a frame that carries the PV's curtailment."""
    return apply_delta(base, d1_added_pv.apply(base, AddPV(station_id="S1", size_kw=pv_kw)))


def _capture(power: float, duration: float, efficiency: float) -> AddStorage:
    return AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch="capture",
    )


@given(base_cases(), _power, _power, _duration, _efficiency)
def test_a_capture_store_charges_only_curtailed_pv_and_discharges_only_down_to_the_reverse_margin(
    base: BaseCase, pv_kw: float, power: float, duration: float, efficiency: float
):
    frame = _curtailed_frame(base, pv_kw)
    spec = _capture(power, duration, efficiency)
    flow, soc, taken = capture(frame, spec)
    assert np.all(taken <= frame.pv_curtailed_kw) and np.all(taken <= power)
    assert np.all(flow <= 0) and np.all(flow[taken > 0] == 0)
    assert np.all(soc >= 0) and np.all(soc <= spec.energy_capacity_kwh)
    scenario = frame.net_flow_kw + flow
    assert np.all(scenario[flow < 0] >= -frame.limit_kw)
    kpis = apply(frame, spec).kpis
    assert kpis["charged_energy_kwh"] == 0
    assert kpis["captured_energy_kwh"] == pytest.approx(taken.sum())
    assert 0 <= kpis["captured_share"] <= 1 + 1e-12


@given(base_cases(), _power, _duration, _efficiency)
def test_a_capture_store_of_no_power_captures_nothing(
    base: BaseCase, pv_kw: float, duration: float, efficiency: float
):
    delta = apply(_curtailed_frame(base, pv_kw), _capture(0, duration, efficiency))
    assert delta.is_empty() and delta.kpis["captured_energy_kwh"] == 0


@given(base_cases(), _power, _power, _power, _duration, _duration, _efficiency)
def test_a_larger_power_or_duration_never_captures_less(
    base: BaseCase, pv_kw: float, a: float, b: float, c: float, d: float, efficiency: float
):
    frame = _curtailed_frame(base, pv_kw)
    (low, high), (short, long) = sorted((a, b)), sorted((c, d))

    def captured(power: float, duration: float) -> float:
        return apply(frame, _capture(power, duration, efficiency)).kpis["captured_energy_kwh"]

    smaller = captured(low, short)
    assert captured(high, short) >= smaller * (1 - 1e-12)
    assert captured(low, long) >= smaller * (1 - 1e-12)


def test_a_capture_store_on_a_frame_without_curtailment_does_nothing():
    delta = apply(_station(), _capture(30, 2, 1))
    assert delta.is_empty()
    assert delta.kpis["captured_energy_kwh"] == 0 and delta.kpis["captured_share"] == 0


def _station() -> BaseCase:
    """D1's hand-built station: demand 40 kW in every hour, PV 20, 50, 100, 50, 20 kW in hours 10 to 14, capacity 100 kVA."""
    pv = tile_day(
        [{10: 20.0, 11: 50.0, 12: 100.0, 13: 50.0, 14: 20.0}.get(h, 0.0) for h in range(24)]
    )
    demand = np.full(DAYS * 24, 40.0)
    return BaseCase("S1", demand - pv, demand, pv, 100)


def test_one_daily_cycle_by_hand():
    # Net flow 20, -10, -60, -10, 20 kW in hours 10 to 14 and 40 kW in the other hours. Storage of 30 kW for 2 hours: 60 kWh, at a
    # round-trip efficiency of 0.8. The flow's depths below 30 kW are 10 kW (the export of hours 11 and 13), so the layers form two bands:
    # 0 to 10 kW (10 kW, 20 kWh) and 10 to 30 kW (20 kW, 40 kWh). Hours 0 to 9 have no PV and import, but the store is empty. Hour 10
    # imports with PV: nothing. Hour 11 exports 10 kW, which reaches the first band only: it charges 10 kW, storing 8 kWh. Hour 12 exports
    # 60 kW: both bands charge at full power, 30 kW, storing 24 kWh, 32 in all (the first band holds 16 of its 20 kWh). Hour 13 exports
    # 10 kW: the first band fills with its last 4 kWh, charging 5 kW; the second band has room but the export does not reach it, where a
    # greedy store would charge 10 kW. 36 kWh in all. Hour 14 imports with PV: nothing. Hour 15, no PV, imports 40 kW, deeper than both
    # bands: the first discharges 10 kW, the second its 16 kWh, 26 kW in all, leaving 10 kWh; hour 16 discharges those 10 kWh.
    # Each day the store ends empty, so every day is the same.
    # Charged 45 kWh a day, 45 * 365 = 16,425 kWh; discharged 36 kWh a day, 13,140 kWh. Reverse flow: hours 11 to 13 in the base case,
    # 3 * 365 = 1,095 hours; hours 12 and 13 after, at -30 and -5 kW, 730 hours.
    base = _station()
    spec = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.8)
    flow, soc = dispatch(base, spec)
    assert flow[:24] == pytest.approx([0] * 11 + [10, 30, 5, 0, -26, -10] + [0] * 7)
    assert soc[:24] == pytest.approx([0] * 11 + [8, 32, 36, 36, 10, 0] + [0] * 7)
    kpis = apply(base, spec).kpis
    assert kpis["charged_energy_kwh"] == pytest.approx(16_425)
    assert kpis["discharged_energy_kwh"] == pytest.approx(13_140)
    assert kpis["energy_capacity_kwh"] == 60
    assert kpis["reverse_flow_hours_base"] == 1_095
    assert kpis["reverse_flow_hours"] == 730
    scenario = apply_delta(base, apply(base, spec))
    assert scenario.net_flow_kw[10:17] == pytest.approx([20, 0, -30, -5, 20, 14, 30])
    assert np.array_equal(scenario.pv_kw, base.pv_kw)
    assert np.array_equal(scenario.demand_kw, base.demand_kw)


def test_a_full_store_charges_no_more_by_hand():
    # 30 kW for 1 hour, 30 kWh, efficiency 1, in two bands, 0 to 10 kW and 10 to 30 kW: hour 11 fills the first band with 10 kWh, hour 12
    # fills the second with 20 kWh and finds the first full, hour 13 finds the store full. Hour 15 imports 40 kW and empties both.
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
