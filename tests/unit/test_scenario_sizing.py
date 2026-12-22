"""The storage sizing hint (`pddt_scenarios.sizing`): its rule checked by a reference dispatch written here, its smallest energy, its
monotonicity under a larger flat added load (D2), and examples computed by hand. Synthetic series only."""

from __future__ import annotations

import numpy as np
from hypothesis import assume, given
from hypothesis import strategies as st

from pddt_scenarios.base_case import BaseCase, Delta, apply_delta
from pddt_scenarios.d2_added_load import AddLoad, apply
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.sizing import EFFICIENCY, storage_hint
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


def _year(
    frame: BaseCase, power: float, energy: float, efficiency: float, state: float
) -> tuple[float, float]:
    """The rule's store over one year from `state` kWh, hour by hour: the state the year leaves, and the most energy in one hour it
    could not discharge (how far the flow stayed above the margin)."""
    limit, short = frame.limit_kw, 0.0
    for net in frame.net_flow_kw:
        excess, room = max(0.0, net - limit), max(0.0, limit - net)
        if excess > 0:
            short = max(short, excess - state)
            state = max(0.0, state - excess)
        else:
            state = min(energy, state + efficiency * min(power, room))
    return state, short


def _left(frame: BaseCase, power: float, energy: float, efficiency: float) -> float:
    """The state the year leaves: one year from full, which a store that never runs short repeats."""
    return _year(frame, power, energy, efficiency, energy)[0]


@given(_exceeding(), _efficiency)
def test_the_rule_keeps_every_hour_at_or_under_the_margin_and_its_power_is_the_largest_excess(
    frame: BaseCase, efficiency: float
):
    hint = storage_hint(frame, efficiency)
    excess = np.maximum(0.0, frame.net_flow_kw - frame.limit_kw)
    assume(SHORT not in hint)
    power, energy = hint[POWER], hint[ENERGY]
    assert power == excess.max()
    _, short = _year(frame, power, energy, efficiency, _left(frame, power, energy, efficiency))
    assert short <= 1e-9 * max(1.0, energy)


@given(_exceeding(), _efficiency)
def test_a_smaller_energy_leaves_an_hour_above_the_margin(frame: BaseCase, efficiency: float):
    hint = storage_hint(frame, efficiency)
    assume(SHORT not in hint and hint[ENERGY] > 0)
    power, energy = hint[POWER], hint[ENERGY] * (1 - 1e-6)
    state = _left(frame, power, energy, efficiency)
    state, first = _year(frame, power, energy, efficiency, state)
    _, second = _year(frame, power, energy, efficiency, state)
    assert max(first, second) > 0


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


def test_a_year_that_cannot_recharge_has_a_shortfall_and_no_sizes():
    # 12 hours at 100 kW (10 above) and 12 at 89 kW (1 kW of room): 120 kWh to give back a day, 12 kWh kept at efficiency 1.
    hint = storage_hint(_station([100.0] * 12 + [89.0] * 12, 100), 1.0)
    assert set(hint) == {"storage_hint.round_trip_efficiency", SHORT}
    assert abs(hint[SHORT] - (120.0 - 12.0) * DAYS) < 1e-6
