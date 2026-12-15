"""The scenario engine's composition: the empty-delta identity, a single modification, D2's and D3's properties with D1 held fixed in the
same spec (decision 0081 point 1), and composed examples computed by hand."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from pydantic import BaseModel
from strategies import DAYS, base_cases, tile_day
from test_contract import EMPTY

from pddt_scenarios.base_case import BaseCase, apply_delta
from pddt_scenarios.contract import apply_modification
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.engine import run
from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec

_size = st.floats(min_value=0, max_value=50_000, allow_nan=False, allow_infinity=False)
_profile = st.sampled_from(["flat", "demand"])
_duration = st.floats(min_value=0.25, max_value=24, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.05, max_value=1, allow_nan=False, allow_infinity=False)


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
    # Storage first: it charges 10, 30, 10 kW in hours 11 to 13 (50 kWh) and discharges 30 and 20 kW in hours 15 and 16, so the frame is
    # 20, 0, -30, 0, 20 kW in hours 10 to 14. The PV makes that -10, -75, -180, -75, -10 kW: hour 12 passes -90 kW by 90 kW, so
    # 90 * 365 = 32,850 kWh curtailed.
    # PV first: D1's own example, 120 kW curtailed in hour 12, 43,800 kWh, and net flow -10, -85, -90, -85, -10 kW. The storage then
    # absorbs only the export left: 10, 30, 20 kW in hours 10 to 12, full at 60 kWh, nothing in hours 13 and 14; 30 and 30 kW out in
    # hours 15 and 16. The curtailment stays as the PV set it.
    base = _station()
    storage = AddStorage(station_id="S1", power_kw=30, duration_h=2)
    added_pv = AddPV(station_id="S1", size_kw=150)

    storage_first = run(base, _spec(storage, added_pv))
    assert storage_first.kpis["curtailed_energy_kwh"] == pytest.approx(32_850)
    assert storage_first.kpis["0.add_storage.charged_energy_kwh"] == pytest.approx(50 * 365)
    assert apply_delta(base, storage_first).net_flow_kw[10:17] == pytest.approx(
        [-10, -75, -90, -75, -10, 10, 20]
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
