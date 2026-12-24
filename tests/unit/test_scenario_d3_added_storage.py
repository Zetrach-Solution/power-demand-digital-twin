"""D3, added storage: its energy and power limits in every hour, that storage alone never raises reverse-flow or overload hours, and
examples computed by hand. Its property under composition is in test_engine.py."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from pddt_scenarios import d1_added_pv, d2_added_load
from pddt_scenarios.base_case import AreaPrice, BaseCase, apply_delta
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import (
    AddStorage,
    apply,
    arbitrage,
    arbitrage_plan,
    capture,
    dispatch,
    follow,
    peak_shave,
    schedule,
)
from pddt_scenarios.limits import PRICE_YEN_PER_KWH_MAX, SIZE_KW_MAX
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


def _schedule(plan, power: float = 30, duration: float = 2, efficiency: float = 1.0) -> AddStorage:
    return AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch="schedule",
        schedule_kw=list(plan),
    )


def test_a_schedule_of_the_reverse_flow_dispatchs_own_flow_reproduces_its_delta():
    # On the hand-built station the reverse-flow store ends every day empty, so the schedule's second year starts as the dispatch's first.
    base = _station()
    rule = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.8)
    flow, soc = dispatch(base, rule)
    assert np.abs(flow).max() == 30
    own = apply(base, _schedule(flow, efficiency=0.8))
    by_rule = apply(base, rule)
    np.testing.assert_allclose(own.net_flow_kw, by_rule.net_flow_kw, rtol=0, atol=1e-9)
    np.testing.assert_allclose(own.storage_soc_kwh, soc, rtol=0, atol=1e-9)
    for k, v in by_rule.kpis.items():
        assert own.kpis[k] == pytest.approx(v)
    assert own.kpis["schedule_clipped_energy_kwh"] == pytest.approx(0, abs=1e-6)
    assert "schedule_clipped_energy_kwh" not in by_rule.kpis


def _loaded() -> BaseCase:
    """Demand 80 kW in every hour, no PV, capacity 100 kVA: the margin is 90 kW, so a charge of 30 kW is an overload of 20 kW."""
    demand = np.full(DAYS * 24, 80.0)
    return BaseCase("S1", demand.copy(), demand, np.zeros_like(demand), 100)


def test_a_charge_is_load_until_the_store_is_full_and_a_plan_that_overfills_it_is_clipped():
    # Each day charges at full power in hours 0 to 3 and discharges in hours 20 and 21. A 2-hour store fills in hours 0 and 1, so
    # hours 2 and 3 are refused (60 kWh a day). Until it is full the charge is a flat added load at power_kw in those hours.
    base = _loaded()
    day = [1.0] * 4 + [0.0] * 16 + [-1.0] * 2 + [0.0] * 2
    delta = apply(base, _schedule(tile_day(day)))
    shape = tile_day([1.0] * 2 + [0.0] * 22)
    load = d2_added_load.apply(
        base, AddLoad(station_id="S1", size_kw=30, profile="custom", shape_kw=shape.tolist())
    )
    for k in ("overload_hours", "overload_energy_kwh"):
        assert delta.kpis[k] == pytest.approx(load.kpis[k])
    assert delta.kpis["overload_hours"] == 2 * DAYS
    assert delta.kpis["schedule_clipped_energy_kwh"] == pytest.approx(60 * DAYS)
    assert delta.kpis["charged_energy_kwh"] == pytest.approx(60 * DAYS)
    # An all-charge plan never discharges: its kept second year starts full, and the whole plan is refused.
    full = apply(base, _schedule(np.ones(DAYS * 24)))
    assert full.is_empty() and full.kpis["schedule_clipped_energy_kwh"] == pytest.approx(30 * DAYS * 24)


@given(st.floats(min_value=1e-3, max_value=1e3, allow_nan=False, allow_infinity=False))
def test_scaling_the_schedule_leaves_the_delta_unchanged(scale: float):
    base = _station()
    plan = tile_day([0.0] * 10 + [0.5, 1.0, 1.0, 0.5] + [0.0] * 2 + [-1.0, -1.0, -0.5] + [0.0] * 5)
    one, scaled = apply(base, _schedule(plan)), apply(base, _schedule(plan * scale))
    np.testing.assert_allclose(scaled.net_flow_kw, one.net_flow_kw, rtol=1e-9, atol=1e-9)
    for k, v in one.kpis.items():
        assert scaled.kpis[k] == pytest.approx(v, rel=1e-9, abs=1e-6)


@given(base_cases(), _power, _duration, _efficiency)
def test_a_schedule_store_stays_within_its_limits_and_clips_only_what_its_state_refuses(
    base: BaseCase, power: float, duration: float, efficiency: float
):
    hours = base.net_flow_kw.size
    plan = np.sin(np.arange(hours) * 2 * np.pi / 24)
    spec = _schedule(plan, power, duration, efficiency)
    flow, soc, target = schedule(base, spec)
    assert np.all(np.abs(flow) <= np.abs(target)) and np.all(flow * target >= 0)
    assert np.all(soc >= 0) and np.all(soc <= spec.energy_capacity_kwh)
    kpis = apply(base, spec).kpis
    assert kpis["schedule_clipped_energy_kwh"] == pytest.approx(
        np.abs(target).sum() - np.abs(flow).sum(), abs=1e-6 * max(1.0, np.abs(target).sum())
    )
    assert kpis["schedule_clipped_energy_kwh"] >= 0


def test_a_schedule_of_another_length_than_the_base_case_is_refused():
    with pytest.raises(ValueError, match="storage operating schedule has 24 hours"):
        apply(_station(), _schedule([1.0] * 24))


@pytest.mark.parametrize(
    "fields, match",
    [
        ({"dispatch": "schedule"}, "needs schedule_kw"),
        ({"schedule_kw": [1.0, -1.0]}, "reverse_flow dispatch takes none"),
        ({"dispatch": "peak_shave", "schedule_kw": [1.0, -1.0]}, "takes none"),
        ({"dispatch": "schedule", "schedule_kw": [0.0, 0.0]}, "zero in every hour"),
        ({"dispatch": "schedule", "schedule_kw": [1.0, float("nan")]}, "finite"),
        ({"dispatch": "schedule", "schedule_kw": [1.0, -2 * SIZE_KW_MAX]}, "greater than or equal"),
        ({"dispatch": "schedule", "schedule_kw": [1.0, 2 * SIZE_KW_MAX]}, "less than or equal"),
    ],
)
def test_a_schedule_is_refused_without_its_mode_and_its_mode_without_it(fields, match):
    with pytest.raises(ValueError, match=match):
        AddStorage.model_validate({"station_id": "S1", "power_kw": 1.0, "duration_h": 2.0} | fields)
    # a store of no power may follow a plan of zeros: it does nothing
    AddStorage(station_id="S1", power_kw=0, duration_h=2, dispatch="schedule", schedule_kw=[0.0])


REVENUE = (
    "arbitrage_revenue_yen",
    "arbitrage_revenue_unconstrained_yen",
    "arbitrage_revenue_lost_to_margin_yen",
    "arbitrage_hours_limited",
)


def _arbitrage(price, power: float = 30, duration: float = 2, efficiency: float = 1.0) -> AddStorage:
    return AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch="arbitrage",
        price_yen_per_kwh=list(price),
    )


# Cheap in hours 0 and 1, dear in hours 18 and 19, middling in the rest.
_DAY = [5.0, 5.0] + [15.0] * 16 + [30.0, 30.0] + [15.0] * 4


def _far_below() -> BaseCase:
    """Demand 10 kW in every hour, no PV, capacity 1,000 kVA: the margin is 900 kW, far above anything a 30 kW store does."""
    demand = np.full(DAYS * 24, 10.0)
    return BaseCase("S1", demand.copy(), demand, np.zeros_like(demand), 1000)


def test_a_flat_curve_plans_nothing_and_earns_zero():
    delta = apply(_far_below(), _arbitrage(np.full(DAYS * 24, 12.5)))
    assert delta.is_empty()
    assert [delta.kpis[k] for k in REVENUE] == [0, 0, 0, 0]
    assert str(delta.kpis["arbitrage_revenue_yen"]) == "0.0"  # never -0


def test_a_round_trip_that_loses_money_is_not_planned():
    # The dearest hour, 11 yen, is cheaper than the cheapest over the efficiency, 10 / 0.8: no pair earns.
    price = tile_day([10.0] * 12 + [11.0] * 12)
    assert not arbitrage_plan(_far_below(), _arbitrage(price, efficiency=0.8)).any()
    # At an efficiency of 1 each pair earns 1 yen per kWh: two hours a day at 30 kW.
    delta = apply(_far_below(), _arbitrage(price, efficiency=1.0))
    assert delta.kpis["arbitrage_revenue_yen"] == pytest.approx(2 * 30 * 1 * DAYS)


@pytest.mark.parametrize("duration, pairs", [(0.5, 1), (1.5, 2), (2, 2), (11.2, 12), (24, 12)])
def test_the_plan_trades_ceil_duration_hours_a_day_and_never_charges_and_discharges_in_one_hour(duration: float, pairs: int):
    price = tile_day([float(h) for h in range(24)])
    plan = arbitrage_plan(_far_below(), _arbitrage(price, duration=duration)).reshape(-1, 24)
    assert np.all(plan[:, :pairs] == 30) and np.all(plan[:, 24 - pairs :] == -30)
    assert np.all(plan[:, pairs : 24 - pairs] == 0)


def test_far_below_the_margin_the_revenue_is_the_unconstrained_one():
    delta = apply(_far_below(), _arbitrage(tile_day(_DAY)))
    kpis = delta.kpis
    # 60 kWh a day charged at 5 yen and discharged at 30.
    assert kpis["arbitrage_revenue_yen"] == pytest.approx((30 - 5) * 60 * DAYS)
    assert kpis["arbitrage_revenue_yen"] == kpis["arbitrage_revenue_unconstrained_yen"]
    assert kpis["arbitrage_revenue_lost_to_margin_yen"] == 0 and kpis["arbitrage_hours_limited"] == 0


@given(st.floats(min_value=1e-3, max_value=30, allow_nan=False, allow_infinity=False))
def test_scaling_the_curve_scales_the_revenue_and_leaves_the_delta_unchanged(scale: float):
    base = _loaded()
    one, scaled = apply(base, _arbitrage(tile_day(_DAY))), apply(base, _arbitrage(tile_day(_DAY) * scale))
    np.testing.assert_array_equal(scaled.net_flow_kw, one.net_flow_kw)
    for k in REVENUE[:3]:
        assert scaled.kpis[k] == pytest.approx(one.kpis[k] * scale, rel=1e-9)
    assert scaled.kpis["arbitrage_hours_limited"] == one.kpis["arbitrage_hours_limited"]


def test_at_the_margin_the_store_loses_revenue_and_never_overloads():
    # Net flow 80 kW under a margin of 90: each cheap hour charges 10 kW, not 30, so the store holds 20 kWh, not 60, for the dear hours.
    base = _loaded()
    delta = apply(base, _arbitrage(tile_day(_DAY)))
    kpis = delta.kpis
    assert kpis["arbitrage_revenue_unconstrained_yen"] == pytest.approx((30 - 5) * 60 * DAYS)
    assert kpis["arbitrage_revenue_yen"] == pytest.approx((30 * 20 - 5 * 20) * DAYS)
    assert kpis["arbitrage_revenue_lost_to_margin_yen"] == pytest.approx(1000 * DAYS)
    assert kpis["arbitrage_revenue_lost_to_margin_yen"] >= 0
    assert kpis["arbitrage_hours_limited"] == 2 * DAYS
    assert kpis["overload_hours"] == kpis["overload_hours_base"] == 0


_prices = st.lists(
    st.floats(min_value=-50, max_value=100, allow_nan=False, allow_infinity=False), min_size=24, max_size=24
)


@given(base_cases(), _power, _duration, _efficiency, _prices)
def test_an_arbitrage_store_stays_within_its_limits_and_both_margins(
    base: BaseCase, power: float, duration: float, efficiency: float, day: list[float]
):
    spec = _arbitrage(tile_day(day), power, duration, efficiency)
    flow, soc, free, cut = arbitrage(base, spec)
    net, limit = base.net_flow_kw, base.limit_kw
    assert np.all(np.abs(flow) <= power) and np.all(np.abs(free) <= power)
    assert np.all(soc >= 0) and np.all(soc <= spec.energy_capacity_kwh * (1 + 1e-12))
    # A charge never lifts the flow past +limit, a discharge never pushes it past -limit; an hour already past stays where it was.
    assert np.all((flow <= 0) | (net + flow <= np.maximum(limit, net)))
    assert np.all((flow >= 0) | (net + flow >= np.minimum(-limit, net)))
    plan = arbitrage_plan(base, spec)
    assert np.all(flow * plan >= 0) and not np.any(cut & (plan == 0))
    kpis = apply(base, spec).kpis
    assert kpis["arbitrage_revenue_lost_to_margin_yen"] == pytest.approx(
        kpis["arbitrage_revenue_unconstrained_yen"] - kpis["arbitrage_revenue_yen"]
    )


def _follow_every_hour(target, spec, up, down):
    """`follow`'s rule stepped through every hour, idle ones included: the reference its active-hours-only stepping must equal."""
    efficiency, capacity = spec.round_trip_efficiency, spec.energy_capacity_kwh
    flow, soc = np.zeros_like(target), np.zeros_like(target)
    cut = np.zeros(target.shape, dtype=bool)
    hours = list(zip(target.tolist(), up.tolist(), down.tolist(), strict=True))
    stored = 0.0
    for _ in range(2):
        for h, (t, u, d) in enumerate(hours):
            if t > 0:
                charge = min(t, (capacity - stored) / efficiency)
                cut[h] = u < charge
                charge = min(charge, u)
                stored = min(capacity, stored + efficiency * charge)
                flow[h] = charge
            elif t < 0:
                discharge = min(-t, stored)
                cut[h] = d < discharge
                discharge = min(discharge, d)
                stored = max(0.0, stored - discharge)
                flow[h] = -discharge
            else:
                flow[h] = 0.0
            soc[h] = stored
    return flow, soc, cut


@pytest.mark.parametrize("idle", [0.0, 0.5, 0.9, 1.0])
@pytest.mark.parametrize("bounded", [False, True])
def test_follow_steps_only_the_active_hours_and_equals_the_rule_of_every_hour(
    idle: float, bounded: bool
):
    # The arbitrage plan is idle in most hours (#2077: a 2,500-station screening is that loop); a plan that starts and ends idle, one that
    # is never idle and one that is always idle all keep the hour-by-hour flow, state of charge and cut exactly.
    rng = np.random.default_rng(2077)
    target = rng.uniform(-40, 40, 24 * 30) * (rng.uniform(0, 1, 24 * 30) >= idle)
    if idle:
        target[:3] = 0.0
        target[-3:] = 0.0
    spec = AddStorage(station_id="S1", power_kw=40, duration_h=2, round_trip_efficiency=0.85)
    unbound = np.full(target.size, np.inf)
    up = rng.uniform(0, 30, target.size) if bounded else unbound
    down = rng.uniform(0, 30, target.size) if bounded else unbound
    got = follow(target, spec, up, down) if bounded else follow(target, spec)
    want = _follow_every_hour(target, spec, up, down)
    for g, w in zip(got, want, strict=True):
        np.testing.assert_array_equal(g, w)


def test_a_price_curve_of_another_length_than_the_base_case_is_refused():
    with pytest.raises(ValueError, match="price curve has 24 hours"):
        apply(_station(), _arbitrage([1.0] * 24))


@pytest.mark.parametrize(
    "fields, match",
    [
        ({"price_yen_per_kwh": [1.0, 2.0]}, "reverse_flow dispatch takes none"),
        ({"dispatch": "schedule", "schedule_kw": [1.0], "price_yen_per_kwh": [1.0]}, "takes none"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": [1.0, float("inf")]}, "finite"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": [1.0, -PRICE_YEN_PER_KWH_MAX - 1]}, "greater than or equal"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": [1.0, PRICE_YEN_PER_KWH_MAX + 1]}, "less than or equal"),
    ],
)
def test_a_price_curve_is_refused_without_its_mode(fields, match):
    with pytest.raises(ValueError, match=match):
        AddStorage.model_validate({"station_id": "S1", "power_kw": 1.0, "duration_h": 2.0} | fields)
    # a negative price is a price, and a store of no power trades nothing
    AddStorage(station_id="S1", power_kw=0, duration_h=2, dispatch="arbitrage", price_yen_per_kwh=[-PRICE_YEN_PER_KWH_MAX])


def test_an_arbitrage_store_without_a_curve_is_a_model_the_spec_completes_and_apply_refuses_alone():
    # The store may take the run's curve (ScenarioSpec.price_yen_per_kwh, put on it by engine.run); applied bare, it has none to trade.
    store = AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="arbitrage")
    assert "price_yen_per_kwh" not in store.model_dump(mode="json")
    with pytest.raises(ValueError, match="carries no price curve"):
        apply(_far_below(), store)
    # The frame's area price (#2102) is a curve of the frame's hours: engine.run puts it on the store, and the store's KPIs are those of
    # the store carrying it. Applied bare, the store still has none, whatever the frame holds.
    from pddt_scenarios.engine import run
    from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec

    frame = _far_below()
    price = tile_day([10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3)
    priced = replace(frame, area_price=AreaPrice("kansai", 2024, price))
    carried = apply(frame, store.model_copy(update={"price_yen_per_kwh": price.tolist()}))
    spec = ScenarioSpec(base_case=BaseCaseRef(model_name="m", weather_year=2024), modifications=[store])
    own = {k.removeprefix("0.add_storage."): v for k, v in run(priced, spec).kpis.items() if k.startswith("0.")}
    assert own == dict(carried.kpis) and carried.kpis["arbitrage_revenue_yen"] > 0
    with pytest.raises(ValueError, match="carries no price curve"):
        apply(priced, store)
    with pytest.raises(ValueError, match="yen_per_kwh: expected"):
        AreaPrice("kansai", 2024, price[:-24])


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
