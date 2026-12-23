"""The storage sizing hint (`pddt_scenarios.sizing`): its rule checked by D3's own peak-shaving dispatch, which reproduces it in a run, its
smallest energy, its monotonicity under a larger flat added load (D2), and examples computed by hand. Synthetic series only."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from hypothesis import assume, given
from hypothesis import strategies as st

from pddt_scenarios.base_case import OPERATING_MARGIN, BaseCase, Delta, apply_delta
from pddt_scenarios.d1_added_pv import pv_shape
from pddt_scenarios.d2_added_load import AddLoad, apply, load_shape
from pddt_scenarios.d3_added_storage import AddStorage, peak_shave
from pddt_scenarios.engine import run
from pddt_scenarios.limits import SIZE_KW_MAX
from pddt_scenarios.sizing import (
    EFFICIENCY,
    ROUNDING,
    TOLERANCE,
    firm_size,
    storage_backed_firm_size,
    storage_hint,
)
from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec
from tests.unit.scenario_strategies import DAYS, base_cases, tile_day

POWER, ENERGY, SHORT = (
    "storage_hint.power_kw",
    "storage_hint.energy_kwh",
    "storage_hint.recharge_short_kwh",
)

_load = st.floats(min_value=0, max_value=30_000, allow_nan=False, allow_infinity=False)
_efficiency = st.floats(min_value=0.5, max_value=1, allow_nan=False)


def _with_load(base: BaseCase, size_kw: float) -> BaseCase:
    """The base case's frame with a flat added load (D2)."""
    return apply_delta(
        base, apply(base, AddLoad(station_id=base.station_id, size_kw=size_kw, profile="flat"))
    )


@st.composite
def _exceeding(draw: st.DrawFn) -> BaseCase:
    """A frame whose flat added load lifts a drawn share of its hours, from a third to all but one percent, to above the margin."""
    base = draw(base_cases())
    share = draw(st.floats(min_value=0.67, max_value=0.99))
    return _with_load(base, max(0.0, base.limit_kw - float(np.quantile(base.net_flow_kw, share))))


def _store(power: float, energy: float, efficiency: float) -> AddStorage:
    """Added storage (D3) in peak-shaving dispatch at `power` kW and `energy` kWh; a size the model refuses is not drawn."""
    assume(0 < power <= SIZE_KW_MAX and energy / power <= 24)
    return AddStorage(
        station_id="S1",
        power_kw=power,
        duration_h=energy / power,
        round_trip_efficiency=efficiency,
        dispatch="peak_shave",
    )


@given(base_cases(), st.floats(min_value=0.67, max_value=0.99), _efficiency)
def test_a_run_with_the_hinted_store_listed_last_reproduces_the_hint_within_rounding(
    base: BaseCase, share: float, efficiency: float
):
    load = AddLoad(
        station_id="S1",
        size_kw=max(0.0, base.limit_kw - float(np.quantile(base.net_flow_kw, share))),
    )
    frame = apply_delta(base, apply(base, load))
    hint = storage_hint(frame, efficiency)
    assume(SHORT not in hint)
    power, energy = hint[POWER], hint[ENERGY]
    excess = np.maximum(0.0, frame.net_flow_kw - frame.limit_kw)
    assert power == excess.max()
    store = _store(power, energy * (1 + ROUNDING), efficiency)
    spec = ScenarioSpec(
        base_case=BaseCaseRef(model_name="m", weather_year=2024), modifications=[load, store]
    )
    delta = run(base, spec)
    scenario = apply_delta(base, delta)
    assert np.all(scenario.net_flow_kw <= frame.limit_kw * (1 + ROUNDING))
    assert delta.kpis["overload_energy_kwh"] <= ROUNDING * excess.sum()
    own = storage_hint(scenario, efficiency)
    if SHORT in own:
        assert own[SHORT] <= ROUNDING * excess.sum()
    else:
        assert own[POWER] <= ROUNDING * power and own[ENERGY] <= ROUNDING * energy


@given(_exceeding(), _efficiency)
def test_a_smaller_energy_leaves_an_hour_above_the_margin_or_drains_the_store(
    frame: BaseCase, efficiency: float
):
    # Peak-shaving dispatch keeps the second year from full. A store smaller than the hint's that kept it at or under the margin and
    # ended it where it started would repeat it: a periodic store that never runs short, smaller than the smallest one.
    hint = storage_hint(frame, efficiency)
    assume(SHORT not in hint and hint[ENERGY] > 0)
    flow, soc = peak_shave(frame, _store(hint[POWER], hint[ENERGY] * (1 - 1e-6), efficiency))
    above = frame.net_flow_kw + flow - frame.limit_kw
    start = soc[0] - efficiency * max(0.0, flow[0]) + max(0.0, -flow[0])
    assert above.max() > 0 or soc[-1] < start


@given(base_cases(), _load, _load, _efficiency)
def test_a_larger_flat_load_never_lowers_the_sizes_or_turns_a_shortfall_into_a_size(
    base: BaseCase, a: float, b: float, efficiency: float
):
    small, large = (storage_hint(_with_load(base, s), efficiency) for s in sorted((a, b)))
    if SHORT in small:
        assert SHORT in large and large[SHORT] >= small[SHORT] * (1 - 1e-9)
    elif SHORT not in large:
        assert large[POWER] >= small[POWER]
        assert large[ENERGY] >= small[ENERGY] * (1 - 1e-9)


@given(base_cases())
def test_an_empty_deltas_hint_is_the_base_cases_own(base: BaseCase):
    assert storage_hint(apply_delta(base, Delta.empty(base)), EFFICIENCY) == storage_hint(
        base, EFFICIENCY
    )


def test_the_efficiency_is_added_storages_default():
    assert EFFICIENCY == AddStorage.model_fields["round_trip_efficiency"].default
    assert (
        storage_hint(_station([0.0] * 24, 100), EFFICIENCY)["storage_hint.round_trip_efficiency"]
        == EFFICIENCY
    )


def _station(day_kw: list[float], capacity_kva: float) -> BaseCase:
    """A station without PV whose every day is the same: net flow and demand by hour of day."""
    flow = tile_day(day_kw)
    return BaseCase("S1", flow, flow, np.zeros(DAYS * 24), capacity_kva)


def test_no_excess_gives_sizes_of_zero():
    hint = storage_hint(_station([50.0] * 24, 100), 0.9)
    assert hint == {"storage_hint.round_trip_efficiency": 0.9, POWER: 0.0, ENERGY: 0.0}


def test_sizes_by_hand():
    # Capacity 100 kVA, so the margin is 90 kW. Two hours a day at 110 kW (20 kW above), then 22 hours at 80 kW (10 kW of room).
    # P = 20 kW; each hour of room charges min(20, 10) = 10 kW and keeps 0.5 of it, 5 kWh: 22 hours keep 110 kWh a day, enough.
    # The two hours in a row need 40 kWh from a store the hours before have filled: E = 40 kWh.
    hint = storage_hint(_station([110.0, 110.0] + [80.0] * 22, 100), 0.5)
    assert hint[POWER] == 20.0 and hint[ENERGY] == 40.0


@given(
    base_cases(),
    st.sampled_from(["flat", "demand"]),
    st.floats(min_value=1, max_value=20_000),
    st.floats(min_value=0.25, max_value=24),
    _efficiency,
)
def test_a_load_of_the_storage_backed_firm_size_and_a_peak_shaving_store_add_no_hour_above_the_margin(
    base: BaseCase, profile: str, power: float, duration: float, efficiency: float
):
    # A frame with no hour above the margin of its own, so the firm size is kept and every hour above it is the load's.
    frame = replace(
        base, capacity_kva=max(base.capacity_kva, base.net_flow_kw.max() / OPERATING_MARGIN)
    )
    assume(profile == "flat" or frame.demand_kw.max() > 0)
    load = AddLoad(station_id="S1", size_kw=1, profile=profile)
    shape = load_shape(frame, load)
    size = storage_backed_firm_size(frame, shape, "load", power, power * duration, efficiency)
    assert size >= firm_size(frame, shape, "load")
    store = _store(power, power * duration * (1 + ROUNDING), efficiency)
    spec = ScenarioSpec(
        base_case=BaseCaseRef(model_name="m", weather_year=2024),
        modifications=[load.model_copy(update={"size_kw": size}), store],
    )
    scenario = apply_delta(frame, run(frame, spec))
    assert np.all(scenario.net_flow_kw <= frame.limit_kw * (1 + ROUNDING))


@given(base_cases(), st.floats(min_value=0, max_value=20_000), _efficiency, st.booleans())
def test_the_storage_backed_firm_size_is_never_below_the_firm_size_and_is_it_without_power(
    base: BaseCase, energy: float, efficiency: float, pv: bool
):
    shape = pv_shape(base) if pv else np.ones(DAYS * 24)
    side = "pv" if pv else "load"
    firm = firm_size(base, shape, side)
    assert storage_backed_firm_size(base, shape, side, 0.0, energy, efficiency) == firm
    assert storage_backed_firm_size(base, shape, side, 100.0, energy, efficiency) >= firm


def test_a_larger_store_never_lowers_the_storage_backed_firm_size_by_hand():
    # D1's station: demand 40 kW, PV 20, 50, 100, 50, 20 kW in hours 10 to 14, margin 90 kW; the PV firm size is 30 kW (hour 12).
    pv = tile_day(
        [{10: 20.0, 11: 50.0, 12: 100.0, 13: 50.0, 14: 20.0}.get(h, 0.0) for h in range(24)]
    )
    base = BaseCase("S1", 40.0 - pv, np.full(DAYS * 24, 40.0), pv, 100)
    sizes = [
        storage_backed_firm_size(base, pv_shape(base), "pv", power, energy, 1.0)
        for power, energy in ((0, 0), (10, 10), (30, 20), (30, 60))
    ]
    assert sizes == sorted(sizes)
    assert sizes[0] == 30.0 and abs(sizes[-1] - 60.0) <= 60.0 * TOLERANCE


def test_a_year_that_cannot_recharge_has_a_shortfall_and_no_sizes():
    # 12 hours at 100 kW (10 above) and 12 at 89 kW (1 kW of room): 120 kWh to give back a day, 12 kWh kept at efficiency 1.
    hint = storage_hint(_station([100.0] * 12 + [89.0] * 12, 100), 1.0)
    assert set(hint) == {"storage_hint.round_trip_efficiency", SHORT}
    assert abs(hint[SHORT] - (120.0 - 12.0) * DAYS) < 1e-6
