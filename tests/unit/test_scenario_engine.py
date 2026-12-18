"""The scenario engine's composition: the empty-delta identity, a single modification, D2's and D3's properties with D1 held fixed in the
same spec (decision 0081 point 1), and composed examples computed by hand."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from pddt_scenarios.base_case import BaseCase, apply_delta
from pddt_scenarios.contract import apply_modification
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.engine import run
from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day
from tests.unit.test_scenario_contract import EMPTY

_size = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_profile = st.sampled_from(["flat", "demand"])
_duration = st.floats(min_value=0.25, max_value=24, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.05, max_value=1, allow_nan=False, allow_infinity=False)
# D3's dispatch walks a year of hours over as many bands as the frame has depths below the power: an example with storage can take longer
# than Hypothesis's default deadline of 200 ms, which would fail a correct example.
_no_deadline = settings(deadline=None)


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


@_no_deadline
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


@_no_deadline
@given(base_cases(), _size, _size, _size, _duration, _efficiency, st.booleans())
def test_a_larger_storage_power_never_raises_curtailed_energy_with_the_added_pv_held_fixed(
    base: BaseCase,
    pv: float,
    a: float,
    b: float,
    duration: float,
    efficiency: float,
    storage_first: bool,
):
    small, large = sorted((a, b))

    def curtailed(power_kw: float) -> float:
        storage = AddStorage(
            station_id="S1",
            power_kw=power_kw,
            duration_h=duration,
            round_trip_efficiency=efficiency,
        )
        added_pv = AddPV(station_id="S1", size_kw=pv)
        spec = _spec(storage, added_pv) if storage_first else _spec(added_pv, storage)
        return run(base, spec).kpis["curtailed_energy_kwh"]

    assert curtailed(large) <= curtailed(small)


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


def test_a_modification_for_another_station_is_refused():
    with pytest.raises(ValueError, match="S2"):
        run(
            _station(),
            _spec(AddLoad(station_id="S1", size_kw=1), AddLoad(station_id="S2", size_kw=1)),
        )
