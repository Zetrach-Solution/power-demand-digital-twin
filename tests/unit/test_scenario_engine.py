"""The scenario engine's composition: the empty-delta identity, a single modification, D2's and D3's properties with D1 held fixed in the
same spec (decision 0081 point 1), in both of D3's dispatch modes and only in the orders the spec admits, and composed examples computed
by hand."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from pydantic import BaseModel, ValidationError

from pddt_scenarios import d2_added_load, engine
from pddt_scenarios.base_case import AreaPrice, BaseCase, apply_delta
from pddt_scenarios.contract import ModificationType, apply_modification
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.engine import (
    EFFICIENCY_PERCENT,
    LOAD_CURTAILED,
    ONE_AT_A_TIME,
    STORAGE_BACKED,
    SWEEP_KPIS,
    SWEEP_PERCENT,
    one_at_a_time,
    run,
    sweep,
)
from pddt_scenarios.job import station_spec
from pddt_scenarios.sizing import ROUNDING
from pddt_scenarios.spec import SIZE_KW_MAX, BaseCaseRef, ScenarioSpec
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day
from tests.unit.test_scenario_contract import EMPTY

_size = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_profile = st.sampled_from(["flat", "demand"])
_duration = st.floats(min_value=0.25, max_value=24, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.05, max_value=1, allow_nan=False, allow_infinity=False)
_dispatch = st.sampled_from(["reverse_flow", "peak_shave"])


def _spec(*modifications: BaseModel) -> ScenarioSpec:
    return ScenarioSpec(
        base_case=BaseCaseRef(model_name="m", weather_year=2024), modifications=list(modifications)
    )


def _same_series(a, b) -> bool:
    return all(
        np.array_equal(getattr(a, s), getattr(b, s)) for s in ("net_flow_kw", "demand_kw", "pv_kw")
    )


@given(base_cases())
def test_the_empty_spec_gives_the_empty_delta(base: BaseCase):
    delta = run(base, _spec())
    assert delta.is_empty()
    assert apply_delta(base, delta).equals(base)
    assert delta.kpis["curtailed_energy_kwh"] == 0
    assert delta.kpis["overload_hours"] == delta.kpis["overload_hours_base"]


@given(base_cases())
def test_a_spec_of_every_types_empty_modification_gives_the_empty_delta(base: BaseCase):
    delta = run(base, _spec(*(empty(base.station_id) for empty in EMPTY.values())))
    assert delta.is_empty()
    assert apply_delta(base, delta).equals(base)


@given(base_cases(), _duration, _efficiency, _dispatch)
def test_a_store_of_no_power_in_either_mode_gives_the_empty_delta(
    base: BaseCase, duration: float, efficiency: float, dispatch: str
):
    store = AddStorage(
        station_id="S1",
        power_kw=0,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch=dispatch,
    )
    delta = run(base, _spec(store))
    assert delta.is_empty()
    assert apply_delta(base, delta).equals(base)


@given(
    base_cases(),
    st.one_of(
        st.builds(AddPV, station_id=st.just("S1"), size_kw=_size),
        st.builds(AddLoad, station_id=st.just("S1"), size_kw=_size, profile=_profile),
        st.builds(
            AddStorage,
            station_id=st.just("S1"),
            power_kw=_size,
            duration_h=_duration,
            round_trip_efficiency=_efficiency,
            dispatch=_dispatch,
        ),
    ),
)
def test_a_single_modification_through_run_is_that_modifications_delta(
    base: BaseCase, modification: BaseModel
):
    assume(
        not (isinstance(modification, AddLoad) and modification.profile == "demand")
        or base.demand_kw.max() > 0
    )
    alone = apply_modification(base, modification)
    composed = run(base, _spec(modification))
    assert _same_series(composed, alone)
    for name, value in alone.kpis.items():
        assert composed.kpis[f"0.{modification.type}.{name}"] == value
    assert composed.kpis["curtailed_energy_kwh"] == alone.kpis.get("curtailed_energy_kwh", 0.0)


@given(base_cases(), _size, _size, _size, _profile, st.booleans())
def test_a_larger_added_load_never_raises_curtailed_energy_with_the_added_pv_held_fixed(
    base: BaseCase, pv: float, a: float, b: float, profile: str, load_first: bool
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    small, large = sorted((a, b))

    def curtailed(load_kw: float) -> float:
        load = AddLoad(station_id="S1", size_kw=load_kw, profile=profile)
        added_pv = AddPV(station_id="S1", size_kw=pv)
        spec = _spec(load, added_pv) if load_first else _spec(added_pv, load)
        return run(base, spec).kpis["curtailed_energy_kwh"]

    assert curtailed(large) <= curtailed(small)


@given(base_cases(), _size, _size, _size, _duration, _efficiency, _dispatch, st.booleans())
def test_a_larger_storage_power_never_raises_curtailed_energy_with_the_added_pv_held_fixed(
    base: BaseCase,
    pv: float,
    a: float,
    b: float,
    duration: float,
    efficiency: float,
    dispatch: str,
    storage_first: bool,
):
    small, large = sorted((a, b))

    def storage(power_kw: float) -> AddStorage:
        return AddStorage(
            station_id="S1",
            power_kw=power_kw,
            duration_h=duration,
            round_trip_efficiency=efficiency,
            dispatch=dispatch,
        )

    added_pv = AddPV(station_id="S1", size_kw=pv)
    if storage_first and dispatch == "peak_shave":
        # The order the spec refuses: an added PV after a peak-shaving store.
        with pytest.raises(ValidationError, match="peak-shaving"):
            _spec(storage(small), added_pv)
        return

    def curtailed(power_kw: float) -> float:
        store = storage(power_kw)
        spec = _spec(store, added_pv) if storage_first else _spec(added_pv, store)
        return run(base, spec).kpis["curtailed_energy_kwh"]

    assert curtailed(large) <= curtailed(small)


@given(base_cases(), _size, _size, _size, _duration, _efficiency)
def test_a_peak_shaving_store_never_raises_overload_or_reverse_flow_hours_after_the_added_pv(
    base: BaseCase, pv: float, load: float, power: float, duration: float, efficiency: float
):
    parts = (AddPV(station_id="S1", size_kw=pv), AddLoad(station_id="S1", size_kw=load))
    store = AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch="peak_shave",
    )
    before, after = run(base, _spec(*parts)).kpis, run(base, _spec(*parts, store)).kpis
    for kpi in ("overload_hours", "reverse_flow_hours", "overload_energy_kwh"):
        assert after[kpi] <= before[kpi]
    assert after["curtailed_energy_kwh"] == before["curtailed_energy_kwh"]


def test_a_larger_store_that_a_greedy_dispatch_leaves_full_does_not_raise_curtailment_by_hand():
    # The review's counterexample to a greedy store (one store charging by min(power, -net, room / efficiency)). Capacity 10 kVA, so the
    # margin is 9 kW. Ten cycles of an export hour (PV 3, demand 1, net -2 kW) and an hour without PV importing 1 kW; five more export
    # hours; then hour 25, the PV peak (PV 12, demand 11, net -1 kW). Every other hour is 0. Storage of 1 kW and of 2 kW for 10 hours,
    # efficiency 1, then 12 kW of PV: 3 kW in the export hours, never past the margin, and 12 kW in hour 25, where the net flow before
    # the PV is -1 kW plus the store's charge, so the curtailment is 12 - (-1 + charge) - 9 = 4 kW less the charge.
    # Greedy, the 1 kW store ends each cycle empty and holds 5 kWh before hour 25, so it charges 1 kW there and 3 kWh are curtailed; the
    # 2 kW store gains 1 kWh a cycle, is full before hour 25, charges nothing there, and 4 kWh are curtailed: more for the larger store.
    # In layers, the 2 kW store's first band, 0 to 1 kW, is the 1 kW store and charges 1 kW in hour 25 as it does. Its second band, 1 to
    # 2 kW, charges 1 kW in each of the ten cycles' export hours, is full after them, and is never reached by an import of 1 kW nor by
    # hour 25's export of 1 kW. Both stores curtail 3 kWh, and the larger one charges 10 kWh more in the year.
    net, pv = np.zeros(DAYS * 24), np.zeros(DAYS * 24)
    net[0:20:2], pv[0:20:2] = -2.0, 3.0
    net[1:20:2] = 1.0
    net[20:25], pv[20:25] = -2.0, 3.0
    net[25], pv[25] = -1.0, 12.0
    base = BaseCase("S1", net, net + pv, pv, 10)

    def run_with(power_kw: float):
        storage = AddStorage(station_id="S1", power_kw=power_kw, duration_h=10)
        return run(base, _spec(storage, AddPV(station_id="S1", size_kw=12)))

    small, large = run_with(1), run_with(2)
    assert small.kpis["curtailed_energy_kwh"] == pytest.approx(3)
    assert large.kpis["curtailed_energy_kwh"] == pytest.approx(3)
    assert small.kpis["0.add_storage.charged_energy_kwh"] == pytest.approx(16)
    assert large.kpis["0.add_storage.charged_energy_kwh"] == pytest.approx(26)


def _station() -> BaseCase:
    """D1's hand-built station: demand 40 kW in every hour, PV 20, 50, 100, 50, 20 kW in hours 10 to 14, capacity 100 kVA."""
    pv = tile_day(
        [{10: 20.0, 11: 50.0, 12: 100.0, 13: 50.0, 14: 20.0}.get(h, 0.0) for h in range(24)]
    )
    demand = np.full(DAYS * 24, 40.0)
    return BaseCase("S1", demand - pv, demand, pv, 100)


def test_the_order_of_a_load_and_a_pv_matters_by_hand():
    # The margin is 90 kW. The base net flow in hours 10 to 14 is 20, -10, -60, -10, 20 kW and 40 kW in the other 19 hours.
    # Load first: a flat 60 kW load makes them 80, 50, 0, 50, 80 kW and 100 kW. Then 150 kW of PV, shaped by the base PV over its peak:
    # 30, 75, 150, 75, 30 kW, so uncurtailed 50, -25, -150, -25, 50 kW. Only hour 12 passes -90 kW, by 60 kW: 60 * 365 = 21,900 kWh
    # curtailed. Reverse flow in hours 11 to 13: 3 * 365 = 1,095 hours. Overload: the 19 hours at 100 kW, 10 kW over each,
    # 19 * 365 = 6,935 hours and 69,350 kWh.
    # PV first: D1's own example, 43,800 kWh curtailed and net flow -10, -85, -90, -85, -10 kW; the load then raises the frame by 60 kW
    # and leaves the curtailment as it was set. So the load listed first halves the curtailed energy.
    base = _station()
    load = AddLoad(station_id="S1", size_kw=60)
    added_pv = AddPV(station_id="S1", size_kw=150)

    load_first = run(base, _spec(load, added_pv))
    assert load_first.kpis["curtailed_energy_kwh"] == pytest.approx(21_900)
    assert load_first.kpis["1.add_pv.curtailed_energy_kwh"] == pytest.approx(21_900)
    assert load_first.kpis["reverse_flow_hours_base"] == 1_095
    assert load_first.kpis["reverse_flow_hours"] == 1_095
    assert load_first.kpis["overload_hours"] == 6_935
    assert load_first.kpis["overload_energy_kwh"] == pytest.approx(69_350)
    assert load_first.kpis["0.add_load.overload_hours"] == 6_935
    scenario = apply_delta(base, load_first)
    assert scenario.net_flow_kw[10:15] == pytest.approx([50, -25, -90, -25, 50])

    pv_first = run(base, _spec(added_pv, load))
    assert pv_first.kpis["curtailed_energy_kwh"] == pytest.approx(43_800)
    assert apply_delta(base, pv_first).net_flow_kw[10:15] == pytest.approx([50, -25, -30, -25, 50])


def test_a_load_listed_before_the_pv_raises_its_firm_size_and_one_listed_after_leaves_it():
    # The PV is sized on the frame it is given. Alone, or before the load: D1's station, firm size 30 kW (hour 12, (-60 + 90) / 1).
    # After a flat 60 kW load the frame in hours 10 to 14 is 80, 50, 0, 50, 80 kW: (net + 90) / shape is 850, 280, 90, 280, 850 kW, so 90 kW.
    base = _station()
    load = AddLoad(station_id="S1", size_kw=60)
    added_pv = AddPV(station_id="S1", size_kw=150)
    alone = run(base, _spec(added_pv)).kpis["0.add_pv.firm_size_kw"]
    assert alone == pytest.approx(30)
    assert run(base, _spec(load, added_pv)).kpis["1.add_pv.firm_size_kw"] == pytest.approx(90)
    assert run(base, _spec(added_pv, load)).kpis["0.add_pv.firm_size_kw"] == alone


def test_a_one_pv_run_carries_its_curtailed_hours_and_share():
    # D1's own example: 150 kW at its station curtails 120 kWh in hour 12 of each day, 365 hours and 43,800 of 131,400 kWh, a third.
    kpis = run(_station(), _spec(AddPV(station_id="S1", size_kw=150))).kpis
    assert kpis["0.add_pv.curtailed_hours"] == 365
    assert kpis["0.add_pv.curtailed_share"] == pytest.approx(1 / 3)


@given(base_cases(), _size, _size)
def test_the_pv_firm_size_adds_one_kpi_and_leaves_every_other_as_it_was(
    base: BaseCase, pv_kw: float, load_kw: float
):
    # Every KPI but the firm size is the pre-#1801 expression, recomputed here from D1's documented rule.
    spec = _spec(AddLoad(station_id="S1", size_kw=load_kw), AddPV(station_id="S1", size_kw=pv_kw))
    kpis = run(base, spec).kpis
    frame = apply_delta(base, run(base, _spec(spec.modifications[0])))
    net, limit = frame.net_flow_kw, frame.limit_kw
    added = pv_kw * (base.pv_kw / base.pv_kw.max())
    scenario_net = np.maximum(net - added, np.minimum(net, -limit))
    curtailed = np.minimum(added, np.maximum(0.0, (added - net) - limit))
    assert {k: v for k, v in kpis.items() if k.startswith("1.add_pv.")} == {
        "1.add_pv.reverse_flow_hours_base": float(np.count_nonzero(net < 0)),
        "1.add_pv.reverse_flow_hours": float(np.count_nonzero(scenario_net < 0)),
        "1.add_pv.added_energy_kwh": float(added.sum()),
        "1.add_pv.curtailed_energy_kwh": float(curtailed.sum()),
        "1.add_pv.curtailed_hours": float(np.count_nonzero(curtailed > 0)),
        "1.add_pv.curtailed_share": kpis["1.add_pv.curtailed_share"],
        "1.add_pv.firm_size_kw": kpis["1.add_pv.firm_size_kw"],
    }
    assert kpis["curtailed_energy_kwh"] == float(curtailed.sum())


def test_a_store_in_the_run_lifts_a_30_kw_firm_pv_by_hand():
    # D1's station: the PV's firm size is 30 kW, bound by hour 12 (net -60 kW, margin 90 kW, shape 1). A co-located store charges what D1
    # would curtail, S - 30 kW in hour 12 (hours 11 and 13 curtail only past 160 kW), and empties into the room of hour 11 before it,
    # -10 + 90 - 0.5 * S kW, at least 50 kW here. 30 kW for 2 hours: the power binds, S - 30 <= 30, so 60 kW. 40 kW for half an hour,
    # 20 kWh: the energy binds, S - 30 <= 20, so 50 kW. The store's dispatch mode does not matter, and the PV's curtailment is unchanged.
    base = _station()
    added_pv = AddPV(station_id="S1", size_kw=150)
    power_bound = run(base, _spec(added_pv, AddStorage(station_id="S1", power_kw=30, duration_h=2)))
    assert power_bound.kpis["0.add_pv.firm_size_kw"] == pytest.approx(30)
    assert power_bound.kpis[f"0.add_pv.{STORAGE_BACKED}"] == pytest.approx(60, rel=1e-6)
    store = AddStorage(station_id="S1", power_kw=40, duration_h=0.5, dispatch="peak_shave")
    energy_bound = run(base, _spec(added_pv, store))
    assert energy_bound.kpis[f"0.add_pv.{STORAGE_BACKED}"] == pytest.approx(50, rel=1e-6)
    assert (
        power_bound.kpis["curtailed_energy_kwh"]
        == run(base, _spec(added_pv)).kpis["curtailed_energy_kwh"]
    )


@given(base_cases(), _size, _size, _size, _duration, _efficiency, _dispatch)
def test_storage_adds_one_kpi_to_each_pv_and_load_and_leaves_every_other_as_it_was(
    base: BaseCase,
    pv_kw: float,
    load_kw: float,
    power: float,
    duration: float,
    efficiency: float,
    dispatch: str,
):
    parts = [AddPV(station_id="S1", size_kw=pv_kw), AddLoad(station_id="S1", size_kw=load_kw)]
    store = AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch=dispatch,
    )
    plain = run(base, _spec(*parts)).kpis
    assert not any(k.endswith(STORAGE_BACKED) for k in plain)
    kpis = run(base, _spec(*parts, store)).kpis
    for name, value in plain.items():
        if name.startswith(("0.", "1.")):
            assert kpis[name] == value
    backed = {k: v for k, v in kpis.items() if k.endswith(STORAGE_BACKED)}
    assert set(backed) == {f"0.add_pv.{STORAGE_BACKED}", f"1.add_load.{STORAGE_BACKED}"}
    assert backed[f"0.add_pv.{STORAGE_BACKED}"] >= kpis["0.add_pv.firm_size_kw"]
    assert backed[f"1.add_load.{STORAGE_BACKED}"] >= kpis["1.add_load.firm_size_kw"]


@given(base_cases(), _size, _duration, _efficiency)
def test_a_store_of_no_power_gives_the_pv_its_firm_size_exactly(
    base: BaseCase, pv_kw: float, duration: float, efficiency: float
):
    store = AddStorage(
        station_id="S1", power_kw=0, duration_h=duration, round_trip_efficiency=efficiency
    )
    kpis = run(base, _spec(AddPV(station_id="S1", size_kw=pv_kw), store)).kpis
    assert kpis[f"0.add_pv.{STORAGE_BACKED}"] == kpis["0.add_pv.firm_size_kw"]


def test_the_order_of_a_storage_and_a_pv_matters_by_hand():
    # The margin is 90 kW. The base net flow in hours 10 to 14 is 20, -10, -60, -10, 20 kW and 40 kW in the other 19 hours; PV is zero
    # outside hours 10 to 14. Storage of 30 kW for 2 hours, 60 kWh, efficiency 1; 150 kW of PV adds 30, 75, 150, 75, 30 kW.
    # Storage first: its bands are 0 to 10 kW (20 kWh) and 10 to 30 kW (40 kWh). It charges 10 kW in hour 11 (the first band), 30 kW in
    # hour 12 (both; the first is then full) and nothing in hour 13, whose 10 kW export reaches only the full first band: 40 kWh. It
    # discharges 30 kW in hour 15 and the first band's last 10 kWh in hour 16, so the frame is 20, 0, -30, -10, 20 kW in hours 10 to 14.
    # The PV makes that -10, -75, -180, -85, -10 kW: hour 12 passes -90 kW by 90 kW, so 90 * 365 = 32,850 kWh curtailed.
    # PV first: D1's own example, 120 kW curtailed in hour 12, 43,800 kWh, and net flow -10, -85, -90, -85, -10 kW. The storage then
    # absorbs only the export left: 10, 30, 20 kW in hours 10 to 12, full at 60 kWh, nothing in hours 13 and 14; 30 and 30 kW out in
    # hours 15 and 16. The curtailment stays as the PV set it.
    base = _station()
    storage = AddStorage(station_id="S1", power_kw=30, duration_h=2)
    added_pv = AddPV(station_id="S1", size_kw=150)

    storage_first = run(base, _spec(storage, added_pv))
    assert storage_first.kpis["curtailed_energy_kwh"] == pytest.approx(32_850)
    assert storage_first.kpis["0.add_storage.charged_energy_kwh"] == pytest.approx(40 * 365)
    assert apply_delta(base, storage_first).net_flow_kw[10:17] == pytest.approx(
        [-10, -75, -90, -85, -10, 10, 30]
    )

    pv_first = run(base, _spec(added_pv, storage))
    assert pv_first.kpis["curtailed_energy_kwh"] == pytest.approx(43_800)
    assert pv_first.kpis["1.add_storage.charged_energy_kwh"] == pytest.approx(60 * 365)
    assert apply_delta(base, pv_first).net_flow_kw[10:17] == pytest.approx(
        [0, -55, -70, -85, -10, 10, 10]
    )


def _never_exports() -> BaseCase:
    """D1's station with demand 100 kW: net flow 80, 50, 0, 50, 80 kW in hours 10 to 14 and 100 kW in the others, never below zero."""
    base = _station()
    demand = np.full(DAYS * 24, 100.0)
    return BaseCase("S1", demand - base.pv_kw, demand, base.pv_kw, 100)


def test_only_a_capture_store_recovers_curtailment_at_a_frame_that_never_exports_by_hand():
    # 150 kW of PV adds 30, 75, 150, 75, 30 kW: the frame becomes 50, -25, -150, -25, 50 kW and hour 12 is curtailed by 60 kW to -90 kW,
    # 60 * 365 = 21,900 kWh. A capture store of 30 kW for 2 hours charges 30 kW of it in hour 12 and releases it in hour 13, whose room
    # under the margin is -25 + 90 = 65 kW: 30 * 365 = 10,950 kWh captured, half. A reverse-flow store before the PV finds no export to
    # charge from, and a peak-shaving store after it finds the curtailment set: neither captures anything.
    base = _never_exports()
    added_pv = AddPV(station_id="S1", size_kw=150)
    alone = run(base, _spec(added_pv)).kpis["curtailed_energy_kwh"]
    assert alone == pytest.approx(21_900)
    store = AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="capture")
    captured = run(base, _spec(added_pv, store))
    assert captured.kpis["1.add_storage.captured_energy_kwh"] == pytest.approx(10_950)
    assert captured.kpis["1.add_storage.captured_share"] == pytest.approx(0.5)
    assert captured.kpis["1.add_storage.charged_energy_kwh"] == 0
    assert captured.kpis["curtailed_energy_kwh"] == alone
    assert apply_delta(base, captured).net_flow_kw[10:15] == pytest.approx([50, -25, -90, -55, 50])
    for spec in (
        _spec(AddStorage(station_id="S1", power_kw=30, duration_h=2), added_pv),
        _spec(added_pv, store.model_copy(update={"dispatch": "peak_shave"})),
    ):
        kpis = run(base, spec).kpis
        assert kpis["curtailed_energy_kwh"] == alone
        assert not any(k.endswith("captured_energy_kwh") for k in kpis)


@given(base_cases(), _size, _size, _duration, _efficiency)
def test_a_capture_store_reproduces_the_pvs_storage_backed_firm_size(
    base: BaseCase, pv_kw: float, power: float, duration: float, efficiency: float
):
    store = AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=duration,
        round_trip_efficiency=efficiency,
        dispatch="capture",
    )
    backed = run(base, _spec(AddPV(station_id="S1", size_kw=pv_kw), store)).kpis
    size = backed[f"0.add_pv.{STORAGE_BACKED}"]
    kpis = run(base, _spec(AddPV(station_id="S1", size_kw=size), store)).kpis
    # Within rounding of the curtailed energy, or of the PV's own energy where the curtailment is itself rounding (at the plain firm size).
    assert kpis["1.add_storage.captured_energy_kwh"] == pytest.approx(
        kpis["0.add_pv.curtailed_energy_kwh"],
        rel=ROUNDING,
        abs=ROUNDING * kpis["0.add_pv.added_energy_kwh"],
    )


@given(base_cases(), _size)
def test_the_sweep_of_a_lone_flat_load_never_lowers_overload_hours_as_the_size_rises(
    base: BaseCase, size: float
):
    spec = _spec(AddLoad(station_id="S1", size_kw=size))
    kpis, curve = run(base, spec).kpis, sweep(base, spec)
    firm = [
        k for k in SWEEP_KPIS if k != LOAD_CURTAILED
    ]  # a firm load's run has no load curtailment to sweep
    assert set(curve) == {f"sweep.{p}.{k}" for p in SWEEP_PERCENT for k in firm}
    points = {0: kpis["overload_hours_base"], 100: kpis["overload_hours"]} | {
        p: curve[f"sweep.{p}.overload_hours"] for p in SWEEP_PERCENT
    }
    hours = [points[p] for p in sorted(points)]
    assert hours == sorted(hours)


def test_the_sweep_scales_every_part_and_matches_a_run_at_that_size():
    base = _station()
    spec = _spec(AddLoad(station_id="S1", size_kw=60), AddPV(station_id="S1", size_kw=150))
    scaled = _spec(AddLoad(station_id="S1", size_kw=120), AddPV(station_id="S1", size_kw=300))
    at_200 = run(base, scaled).kpis
    curve = sweep(base, spec)
    assert {k: curve[f"sweep.200.{k}"] for k in SWEEP_KPIS if k in at_200} == {
        k: at_200[k] for k in SWEEP_KPIS if k in at_200
    }
    assert f"sweep.200.{LOAD_CURTAILED}" not in curve
    storage = sweep(base, _spec(AddStorage(station_id="S1", power_kw=30, duration_h=2)))
    power_60 = run(base, _spec(AddStorage(station_id="S1", power_kw=60, duration_h=2))).kpis
    assert storage["sweep.200.reverse_flow_hours"] == power_60["reverse_flow_hours"]


def test_a_flexible_load_by_hand_its_curtailment_summed_over_the_parts_and_swept():
    # The margin is 90 kW; the net flow is 40 kW outside hours 10 to 14 and 20, -10, -60, -10, 20 kW in them. A flat flexible 60 kW load
    # makes those 80, 50, 0, 50, 80 kW, under the margin, and the other 19 hours 100 kW, so 10 kW is curtailed in each: 19 * 365 = 6,935
    # hours and 69,350 kWh of 525,600 kWh added. The firm size is 90 - 40 = 50 kW. No hour is then over the margin.
    base = _station()
    flexible = AddLoad(station_id="S1", size_kw=60, connection="flexible")
    one = run(base, _spec(flexible)).kpis
    assert one["0.add_load.load_curtailed_hours"] == 6_935
    assert one["0.add_load.load_curtailed_energy_kwh"] == pytest.approx(69_350)
    assert one["0.add_load.load_curtailed_share"] == pytest.approx(69_350 / 525_600)
    assert one["0.add_load.firm_size_kw"] == pytest.approx(50)
    assert one[LOAD_CURTAILED] == pytest.approx(69_350)
    assert one["overload_hours"] == 0 and one["curtailed_energy_kwh"] == 0
    # Two flexible loads of 30 kW: the first finds 40 + 30 = 70 kW and none is curtailed; the second, last in, is curtailed first, 10 kW
    # in the 19 hours. The scenario's figure is the sum over the parts.
    half = AddLoad(station_id="S1", size_kw=30, connection="flexible")
    two = run(base, _spec(half, half)).kpis
    assert two["0.add_load.load_curtailed_energy_kwh"] == 0
    assert two["1.add_load.load_curtailed_energy_kwh"] == pytest.approx(69_350)
    assert two[LOAD_CURTAILED] == pytest.approx(69_350)
    # A firm load listed after the flexible one finds its curtailment set; a firm load alone has no load curtailment at all.
    firm = AddLoad(station_id="S1", size_kw=30)
    assert run(base, _spec(half, firm)).kpis[LOAD_CURTAILED] == 0
    assert run(base, _spec(firm, half)).kpis[LOAD_CURTAILED] == pytest.approx(69_350)
    assert LOAD_CURTAILED not in run(base, _spec(firm)).kpis
    # The sensitivity curve carries the curtailment at each size: at 200 percent, the run of a 120 kW flexible load.
    curve = sweep(base, _spec(flexible))
    at_200 = run(base, _spec(flexible.model_copy(update={"size_kw": 120}))).kpis
    assert curve[f"sweep.200.{LOAD_CURTAILED}"] == at_200[LOAD_CURTAILED]
    assert curve[f"sweep.25.{LOAD_CURTAILED}"] == 0


@given(base_cases(), _size, _size, _profile, st.booleans())
def test_a_larger_flexible_load_never_lowers_the_scenarios_load_curtailment_with_a_pv_held_fixed(
    base: BaseCase, pv: float, size: float, profile: str, load_first: bool
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    assume(base.pv_kw.max() > 0 or pv == 0)

    def curtailed(size_kw: float) -> float:
        load = AddLoad(station_id="S1", size_kw=size_kw, profile=profile, connection="flexible")
        added_pv = AddPV(station_id="S1", size_kw=pv)
        return run(base, _spec(load, added_pv) if load_first else _spec(added_pv, load)).kpis[
            LOAD_CURTAILED
        ]

    assert curtailed(size * 1.5) >= curtailed(size) - 1e-6
    assert curtailed(0) == 0


_parts = st.lists(
    st.one_of(
        st.builds(AddPV, station_id=st.just("S1"), size_kw=_size),
        st.builds(
            AddLoad,
            station_id=st.just("S1"),
            size_kw=_size,
            connection=st.sampled_from(["firm", "flexible"]),
        ),
    ),
    max_size=4,
)


@given(base_cases(), _parts)
def test_the_curtailment_profiles_are_the_parts_summed_and_sum_to_the_scenarios_curtailed_energy(
    base: BaseCase, parts: list[BaseModel]
):
    delta = run(base, _spec(*parts))
    kpis = delta.kpis
    assert delta.pv_curtailed_kw.sum() == pytest.approx(
        kpis["curtailed_energy_kwh"], rel=1e-9, abs=1e-6
    )
    assert delta.load_curtailed_kw.sum() == pytest.approx(
        kpis.get(LOAD_CURTAILED, 0.0), rel=1e-9, abs=1e-6
    )
    assert np.all(delta.pv_curtailed_kw >= 0) and np.all(delta.load_curtailed_kw >= 0)
    if all(not isinstance(p, AddLoad) or p.connection == "firm" for p in parts):
        assert not np.any(delta.load_curtailed_kw)


_stores = st.builds(
    AddStorage,
    station_id=st.just("S1"),
    power_kw=_size,
    duration_h=_duration,
    round_trip_efficiency=_efficiency,
    dispatch=_dispatch,
)


def _storage_spec(parts: list[BaseModel]) -> ScenarioSpec:
    try:
        return _spec(*parts)
    except ValidationError:  # an added PV listed after a peak-shaving store
        assume(False)
        raise


@given(base_cases(), _parts, st.lists(_stores, max_size=3), st.randoms())
def test_the_storage_operating_profile_sums_to_the_storage_parts_charged_and_discharged_energy(
    base: BaseCase, others: list[BaseModel], stores: list[AddStorage], order
):
    parts = [*others, *stores]
    order.shuffle(parts)
    delta = run(base, _storage_spec(parts))
    kpis = delta.kpis
    own = [(p, m) for p, m in enumerate(parts) if isinstance(m, AddStorage)]
    charged = sum(kpis[f"{p}.add_storage.charged_energy_kwh"] for p, _ in own)
    discharged = sum(kpis[f"{p}.add_storage.discharged_energy_kwh"] for p, _ in own)
    capacity = sum(m.energy_capacity_kwh for _, m in own)
    tol = 1e-6 * max(1.0, capacity)
    assert np.maximum(delta.storage_kw, 0.0).sum() == pytest.approx(charged, rel=1e-9, abs=tol)
    assert np.maximum(-delta.storage_kw, 0.0).sum() == pytest.approx(discharged, rel=1e-9, abs=tol)
    assert np.all(delta.storage_soc_kwh >= 0) and np.all(delta.storage_soc_kwh <= capacity + tol)
    if not own:
        assert not np.any(delta.storage_kw) and not np.any(delta.storage_soc_kwh)
    if not others:
        assert np.array_equal(delta.net_flow_kw, delta.storage_kw)


@given(base_cases(), _parts, _stores)
def test_one_stores_state_of_charge_moves_by_its_charge_after_the_loss_less_its_discharge(
    base: BaseCase, others: list[BaseModel], store: AddStorage
):
    delta = run(base, _storage_spec([*others, store]))
    flow, soc = delta.storage_kw, delta.storage_soc_kwh
    tol = 1e-6 * max(1.0, store.energy_capacity_kwh)
    expected = store.round_trip_efficiency * np.maximum(flow, 0.0) - np.maximum(-flow, 0.0)
    np.testing.assert_allclose(np.diff(soc), expected[1:], rtol=0, atol=tol)


def test_the_curtailment_profile_of_a_flexible_load_by_hand():
    # The station of the test above: a flat flexible 60 kW load loses 10 kW in the 19 hours outside 10 to 14 and nothing in them.
    delta = run(_station(), _spec(AddLoad(station_id="S1", size_kw=60, connection="flexible")))
    day = delta.load_curtailed_kw.reshape(DAYS, 24)
    assert np.allclose(
        day, tile_day([0.0 if 10 <= h <= 14 else 10.0 for h in range(24)]).reshape(DAYS, 24)
    )
    assert not np.any(delta.pv_curtailed_kw)
    assert not np.any(
        run(_station(), _spec(AddLoad(station_id="S1", size_kw=60))).load_curtailed_kw
    )


def test_a_sweep_step_over_the_size_bound_is_left_out_not_clipped():
    curve = sweep(_station(), _spec(AddLoad(station_id="S1", size_kw=SIZE_KW_MAX / 2)))
    assert {k.split(".")[1] for k in curve} == {"25", "50", "75", "150", "200"}


def test_a_spec_with_a_type_without_a_size_field_or_with_no_part_has_no_curve(
    monkeypatch: pytest.MonkeyPatch,
):
    base = _station()
    assert sweep(base, _spec()) == {}
    sizeless = ModificationType(model=AddLoad, apply=d2_added_load.apply)
    monkeypatch.setattr(engine, "modification_types", lambda: {"add_load": sizeless})
    assert sweep(base, _spec(AddLoad(station_id="S1", size_kw=60))) == {}


def _efficiency_rows(base: BaseCase, spec: ScenarioSpec) -> dict[str, float]:
    return {k: v for k, v in one_at_a_time(base, spec).items() if k.startswith("efficiency.")}


def test_the_efficiency_sensitivity_names_its_points_and_skips_the_one_entered():
    base = _station()
    pv, store = (
        AddPV(station_id="S1", size_kw=150),
        AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.9),
    )
    rows = _efficiency_rows(base, _spec(pv, store))
    kpis = [k for k in SWEEP_KPIS if k != LOAD_CURTAILED]
    assert set(rows) == {f"efficiency.{p}.{k}" for p in (80, 85, 95, 100) for k in kpis}
    at_80 = run(base, _spec(pv, store.model_copy(update={"round_trip_efficiency": 0.8}))).kpis
    assert {k: rows[f"efficiency.80.{k}"] for k in kpis} == {k: at_80[k] for k in kpis}
    # Two stores entered at different efficiencies: no point is either's alone, so every point runs.
    other = store.model_copy(update={"round_trip_efficiency": 0.8})
    assert {k.split(".")[1] for k in _efficiency_rows(base, _spec(pv, store, other))} == {
        str(p) for p in EFFICIENCY_PERCENT
    }


def test_a_spec_without_storage_has_no_efficiency_sensitivity():
    base = _station()
    assert _efficiency_rows(base, _spec()) == {}
    assert _efficiency_rows(base, _spec(AddPV(station_id="S1", size_kw=150))) == {}


def test_the_100_point_is_a_run_entered_at_1():
    base = _station()
    store = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.85)
    lossless = run(base, _spec(store.model_copy(update={"round_trip_efficiency": 1.0}))).kpis
    rows = _efficiency_rows(base, _spec(store))
    assert {k: rows[f"efficiency.100.{k}"] for k in SWEEP_KPIS if k in lossless} == {
        k: lossless[k] for k in SWEEP_KPIS if k in lossless
    }
    # Entered at the default, lossless: the 100 point is the run's own and is skipped.
    assert "efficiency.100.overload_hours" not in _efficiency_rows(
        base, _spec(store.model_copy(update={"round_trip_efficiency": 1.0}))
    )


@given(base_cases(), _size, _size, _duration)
def test_a_lower_efficiency_never_lowers_a_peak_shaving_stores_overload_energy(
    base: BaseCase, load: float, power: float, duration: float
):
    store = AddStorage(station_id="S1", power_kw=power, duration_h=duration, dispatch="peak_shave")
    rows = _efficiency_rows(base, _spec(AddLoad(station_id="S1", size_kw=load), store))
    energy = [rows[f"efficiency.{p}.overload_energy_kwh"] for p in EFFICIENCY_PERCENT[:-1]]
    energy.append(
        run(base, _spec(AddLoad(station_id="S1", size_kw=load), store)).kpis["overload_energy_kwh"]
    )
    assert all(lower >= higher - 1e-6 for lower, higher in zip(energy, energy[1:], strict=False))


def _rows(rows: dict[str, float], prefix: str) -> dict[str, float]:
    return {k.removeprefix(prefix): v for k, v in rows.items() if k.startswith(prefix)}


def _kept(spec: ScenarioSpec) -> dict[str, float]:
    kpis = run(_station(), spec).kpis
    return {k: kpis[k] for k in SWEEP_KPIS if k in kpis}


def test_the_duration_sensitivity_is_a_run_at_half_and_one_and_a_half_times_each_stores_own():
    load = AddLoad(station_id="S1", size_kw=60)
    a = AddStorage(station_id="S1", power_kw=30, duration_h=2, dispatch="peak_shave")
    b = AddStorage(station_id="S1", power_kw=10, duration_h=4)
    rows = one_at_a_time(_station(), _spec(load, a, b))
    for percent in (50, 150):
        moved = [s.model_copy(update={"duration_h": s.duration_h * percent / 100}) for s in (a, b)]
        assert _rows(rows, f"duration.{percent}.") == _kept(_spec(load, *moved))


def test_the_profile_sensitivity_runs_every_added_load_with_the_other_profile():
    flat = AddLoad(station_id="S1", size_kw=60)
    shaped = AddLoad(station_id="S1", size_kw=20, profile="demand")
    rows = one_at_a_time(_station(), _spec(flat, shaped))
    other = [
        flat.model_copy(update={"profile": "demand"}),
        shaped.model_copy(update={"profile": "flat"}),
    ]
    assert _rows(rows, "profile.other.") == _kept(_spec(*other))


def test_a_custom_load_runs_sweeps_and_has_no_profile_row():
    # A custom profile is the developer's own load: the profile sensitivity has no other to give it, while a flat part beside it still
    # takes its other. The sweep scales the size, the peak, and keeps the shape; a custom shape that is the flat one runs as the flat load.
    night = tile_day([1.0] * 6 + [0.25] * 18).tolist()
    custom = AddLoad(
        station_id="S1", size_kw=60, profile="custom", shape_kw=night, connection="flexible"
    )
    flat = AddLoad(station_id="S1", size_kw=20)
    assert {k.split(".")[0] for k in one_at_a_time(_station(), _spec(custom))} == {"non_firm"}
    rows = one_at_a_time(_station(), _spec(custom, flat))
    assert _rows(rows, "profile.other.") == _kept(
        _spec(custom, flat.model_copy(update={"profile": "demand"}))
    )
    curve = sweep(_station(), _spec(custom))
    for percent in SWEEP_PERCENT:
        scaled = custom.model_copy(update={"size_kw": 60 * percent / 100})
        assert _rows(curve, f"sweep.{percent}.") == _kept(_spec(scaled))
    as_flat = AddLoad(station_id="S1", size_kw=60, profile="custom", shape_kw=[3.0] * len(night))
    assert (
        run(_station(), _spec(as_flat)).kpis
        == run(_station(), _spec(AddLoad(station_id="S1", size_kw=60))).kpis
    )


def test_a_schedule_store_runs_sweeps_and_takes_the_duration_and_efficiency_rows():
    # The developer's plan (#1968): charge at the PV peak, discharge in the evening. The sweep scales its power, the plan's size, and the
    # duration and efficiency rows move its state of charge, each a run of the spec with that input moved.
    plan = tile_day([0.0] * 11 + [1.0, 1.0, 1.0] + [0.0] * 4 + [-1.0, -1.0, -1.0] + [0.0] * 3).tolist()
    store = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.9, dispatch="schedule",
                       schedule_kw=plan)
    pv = AddPV(station_id="S1", size_kw=150)
    spec = _spec(store, pv)
    kpis = run(_station(), spec).kpis
    assert kpis["0.add_storage.schedule_clipped_energy_kwh"] > 0  # three hours at 30 kW overfill a 60 kWh store
    curve = sweep(_station(), spec)
    for percent in SWEEP_PERCENT:
        scaled = store.model_copy(update={"power_kw": 30 * percent / 100})
        assert _rows(curve, f"sweep.{percent}.") == _kept(
            _spec(scaled, pv.model_copy(update={"size_kw": 150 * percent / 100}))
        )
    rows = one_at_a_time(_station(), spec)
    assert {k.split(".")[0] for k in rows} == {"efficiency", "duration"}
    for percent in (50, 150):
        moved = store.model_copy(update={"duration_h": 2 * percent / 100})
        assert _rows(rows, f"duration.{percent}.") == _kept(_spec(moved, pv))
    for percent in EFFICIENCY_PERCENT:
        if percent == 90:
            assert not _rows(rows, f"efficiency.{percent}.")
            continue
        moved = store.model_copy(update={"round_trip_efficiency": percent / 100})
        assert _rows(rows, f"efficiency.{percent}.") == _kept(_spec(moved, pv))


def test_an_arbitrage_store_runs_sweeps_and_takes_the_duration_and_efficiency_rows():
    # The developer's price curve (#2048), listed after its PV: cheap at the PV peak, dear in the evening. The sweep scales its power, and
    # the duration and efficiency rows move how many hours a day it trades and which round trips earn, each a run with that input moved.
    price = tile_day([10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3).tolist()
    store = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.9, dispatch="arbitrage",
                       price_yen_per_kwh=price)
    pv = AddPV(station_id="S1", size_kw=150)
    spec = _spec(pv, store)
    kpis = run(_station(), spec).kpis
    assert kpis["1.add_storage.arbitrage_revenue_yen"] > 0
    assert kpis["1.add_storage.arbitrage_revenue_lost_to_margin_yen"] == pytest.approx(
        kpis["1.add_storage.arbitrage_revenue_unconstrained_yen"] - kpis["1.add_storage.arbitrage_revenue_yen"]
    )
    assert "1.add_storage.arbitrage_hours_limited" in kpis
    curve = sweep(_station(), spec)
    for percent in SWEEP_PERCENT:
        scaled = store.model_copy(update={"power_kw": 30 * percent / 100})
        assert _rows(curve, f"sweep.{percent}.") == _kept(
            _spec(pv.model_copy(update={"size_kw": 150 * percent / 100}), scaled)
        )
    rows = one_at_a_time(_station(), spec)
    assert {k.split(".")[0] for k in rows} == {"efficiency", "duration"}
    for percent in (50, 150):
        moved = store.model_copy(update={"duration_h": 2 * percent / 100})
        assert _rows(rows, f"duration.{percent}.") == _kept(_spec(pv, moved))
    for percent in EFFICIENCY_PERCENT:
        if percent == 90:
            assert not _rows(rows, f"efficiency.{percent}.")
            continue
        moved = store.model_copy(update={"round_trip_efficiency": percent / 100})
        assert _rows(rows, f"efficiency.{percent}.") == _kept(_spec(pv, moved))


def test_a_store_taking_the_runs_curve_gives_the_kpis_of_one_carrying_it():
    # An area screening sends the curve once, at spec level (#2073): run, sweep, one_at_a_time and the job's one-station spec all put it on
    # the store, so each KPI is the one the store carrying the same curve gives.
    price = tile_day([10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3).tolist()
    pv = AddPV(station_id="S1", size_kw=150)
    own = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.9, dispatch="arbitrage",
                     price_yen_per_kwh=price)
    bare = own.model_copy(update={"price_yen_per_kwh": None})
    carried = _spec(pv, own)
    elsewhere = AddStorage(station_id="S2", power_kw=30, duration_h=2, dispatch="arbitrage")
    shared = ScenarioSpec(
        base_case=carried.base_case, modifications=[pv, bare, elsewhere], price_yen_per_kwh=price
    )
    one = station_spec(shared, "S1")
    assert one.price_yen_per_kwh == price and len(one.modifications) == 2
    for f in (lambda s: run(_station(), s).kpis, lambda s: sweep(_station(), s), lambda s: one_at_a_time(_station(), s)):
        assert f(one) == f(carried)
    assert run(_station(), one).kpis["1.add_storage.arbitrage_revenue_yen"] > 0


def test_a_store_taking_the_area_price_gives_the_kpis_of_one_carrying_it_and_with_none_is_not_dispatched():
    # #2102: with no curve on the store or the spec, the frame's area price is the curve; with no area price, the store's part is empty
    # and flagged, in run, sweep and one_at_a_time alike, and backs no firm size.
    price = tile_day([10.0] * 11 + [2.0, 1.0, 2.0] + [10.0] * 4 + [30.0, 40.0, 30.0] + [10.0] * 3)
    pv = AddPV(station_id="S1", size_kw=150)
    own = AddStorage(station_id="S1", power_kw=30, duration_h=2, round_trip_efficiency=0.9, dispatch="arbitrage",
                     price_yen_per_kwh=price.tolist())
    bare = _spec(pv, own.model_copy(update={"price_yen_per_kwh": None}))
    priced = replace(_station(), area_price=AreaPrice("tokyo", 2024, price))
    for f in (lambda b, s: run(b, s).kpis, sweep, one_at_a_time):
        assert f(priced, bare) == f(_station(), _spec(pv, own))
    unpriced = run(_station(), bare)
    assert unpriced.kpis["1.add_storage.arbitrage_no_market_price"] == 1
    assert [k for k in unpriced.kpis if k.startswith("1.")] == ["1.add_storage.arbitrage_no_market_price"]
    assert "0.add_pv.storage_backed_firm_size_kw" not in unpriced.kpis
    alone = run(_station(), _spec(pv))
    assert _same_series(unpriced, alone)
    assert sweep(_station(), bare) == sweep(_station(), _spec(pv))
    rows = one_at_a_time(_station(), bare)  # the store's efficiency and duration move nothing it does
    assert rows and all(v == alone.kpis[k.split(".", 2)[2]] for k, v in rows.items())


def test_the_non_firm_sensitivity_skips_the_share_entered_and_leaves_firm_loads_as_entered():
    firm = AddLoad(station_id="S1", size_kw=30)
    flexible = AddLoad(station_id="S1", size_kw=40, connection="flexible", non_firm_share=0.5)
    rows = one_at_a_time(_station(), _spec(firm, flexible))
    assert {k.split(".")[1] for k in rows if k.startswith("non_firm.")} == {"100"}
    at_1 = flexible.model_copy(update={"non_firm_share": 1.0})
    assert _rows(rows, "non_firm.100.") == _kept(_spec(firm, at_1))


def test_an_input_without_a_part_gives_no_rows():
    assert {i.prefix for i in ONE_AT_A_TIME} == {"efficiency", "duration", "profile", "non_firm"}
    assert one_at_a_time(_station(), _spec()) == {}
    assert one_at_a_time(_station(), _spec(AddPV(station_id="S1", size_kw=150))) == {}
    firm = one_at_a_time(_station(), _spec(AddLoad(station_id="S1", size_kw=30)))
    assert {k.split(".")[0] for k in firm} == {"profile"}


def test_a_point_its_model_refuses_or_a_shape_that_cannot_be_built_is_left_out():
    # 150 percent of 20 hours is past D3's 24-hour bound: left out, never clipped to 24.
    store = AddStorage(station_id="S1", power_kw=30, duration_h=20)
    rows = one_at_a_time(_station(), _spec(store))
    assert {k.split(".")[1] for k in rows if k.startswith("duration.")} == {"50"}
    # Demand never above zero: a flat load has no demand profile to take, so the profile point is left out.
    hours = np.zeros(DAYS * 24)
    dark = BaseCase("S1", hours - 10.0, hours - 10.0, hours, 100)
    assert one_at_a_time(dark, _spec(AddLoad(station_id="S1", size_kw=10))) == {}


@given(base_cases(), _size, _size, st.floats(min_value=0.05, max_value=1))
def test_a_higher_non_firm_share_never_raises_the_overload_energy(
    base: BaseCase, firm: float, flexible: float, share: float
):
    spec = _spec(
        AddLoad(station_id=base.station_id, size_kw=firm),
        AddLoad(
            station_id=base.station_id,
            size_kw=flexible,
            connection="flexible",
            non_firm_share=share,
        ),
    )
    rows = one_at_a_time(base, spec)
    entered = run(base, spec).kpis["overload_energy_kwh"]
    by_share = sorted(
        [(share, entered)]
        + [
            (p / 100, rows[f"non_firm.{p}.overload_energy_kwh"])
            for p in (50, 100)
            if f"non_firm.{p}.overload_energy_kwh" in rows
        ]
    )
    energy = [e for _, e in by_share]
    assert all(lower >= higher - 1e-6 for lower, higher in zip(energy, energy[1:], strict=False))


def test_a_modification_for_another_station_is_refused():
    with pytest.raises(ValueError, match="S2"):
        run(
            _station(),
            _spec(AddLoad(station_id="S1", size_kw=1), AddLoad(station_id="S2", size_kw=1)),
        )
