"""D2, added load: its own monotonicity, firm and flexible, and examples computed by hand. Its property under composition is in
test_engine.py."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from pddt_scenarios.base_case import HOURS, BaseCase, Delta, apply_delta
from pddt_scenarios.d2_added_load import AddLoad, apply
from pddt_scenarios.limits import SHAPE_HOURS_MAX, SIZE_KW_MAX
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


def _flexible(base: BaseCase, size: float, profile: str = "flat", share: float = 1.0):
    return apply(
        base,
        AddLoad(
            station_id="S1",
            size_kw=size,
            profile=profile,
            connection="flexible",
            non_firm_share=share,
        ),
    )


@given(base_cases(), _size, _size, _profile)
def test_a_larger_flexible_load_never_lowers_its_curtailed_energy(
    base: BaseCase, a: float, b: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    small, large = sorted((a, b))
    k_small, k_large = _flexible(base, small, profile).kpis, _flexible(base, large, profile).kpis
    assert k_large["load_curtailed_energy_kwh"] >= k_small["load_curtailed_energy_kwh"] - 1e-6
    assert k_large["load_curtailed_hours"] >= k_small["load_curtailed_hours"]


@given(base_cases(), _size, _profile)
def test_a_flexible_load_adds_no_hour_above_the_margin_and_loses_what_the_firm_one_would_add(
    base: BaseCase, size: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    flexible = _flexible(base, size, profile)
    firm = apply(base, AddLoad(station_id="S1", size_kw=size, profile=profile))
    net, limit = base.net_flow_kw, base.limit_kw
    scenario = apply_delta(base, flexible).net_flow_kw
    # No forward hour above the margin that the frame did not have, and none raised where the frame had one.
    assert np.all((scenario <= limit + 1e-6) | (scenario <= net + 1e-6))
    assert np.all(flexible.demand_kw >= 0) and np.all(flexible.demand_kw <= firm.demand_kw + 1e-9)
    lost = firm.demand_kw.sum() - flexible.demand_kw.sum()
    assert lost == pytest.approx(flexible.kpis["load_curtailed_energy_kwh"], rel=1e-9, abs=1e-6)
    assert flexible.kpis["overload_energy_kwh"] == pytest.approx(
        flexible.kpis["overload_energy_kwh_base"], abs=1e-6
    )
    assert 0 <= flexible.kpis["load_curtailed_share"] <= 1
    assert flexible.kpis["firm_size_kw"] == firm.kpis["firm_size_kw"]
    assert "load_curtailed_energy_kwh" not in firm.kpis


@given(base_cases(), _size, _profile)
def test_the_curtailment_profile_sums_to_the_curtailed_energy_and_stays_within_the_added_load(
    base: BaseCase, size: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    flexible = _flexible(base, size, profile)
    firm = apply(base, AddLoad(station_id="S1", size_kw=size, profile=profile))
    curtailed = flexible.load_curtailed_kw
    assert curtailed.sum() == pytest.approx(
        flexible.kpis["load_curtailed_energy_kwh"], rel=1e-9, abs=1e-6
    )
    assert np.all(curtailed >= 0) and np.all(curtailed <= firm.demand_kw)
    assert np.allclose(flexible.demand_kw + curtailed, firm.demand_kw, rtol=1e-12, atol=1e-9)
    assert not np.any(firm.load_curtailed_kw) and not np.any(flexible.pv_curtailed_kw)


@given(base_cases())
def test_a_flexible_load_of_size_0_gives_the_empty_delta(base: BaseCase):
    delta = _flexible(base, 0)
    assert delta.is_empty()
    assert delta.kpis["load_curtailed_energy_kwh"] == 0 and delta.kpis["load_curtailed_share"] == 0


@given(base_cases(), _profile)
def test_a_flexible_load_at_its_firm_size_is_not_curtailed_and_one_kw_above_it_is(
    base: BaseCase, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    firm_size = _flexible(base, 0, profile).kpis["firm_size_kw"]
    assume(firm_size > 0)
    assert _flexible(base, firm_size, profile).kpis["load_curtailed_energy_kwh"] == pytest.approx(
        0, abs=1e-6
    )
    assert _flexible(base, firm_size + 1, profile).kpis["load_curtailed_energy_kwh"] > 0


def test_a_flexible_load_by_hand():
    # Margin 90 kW. Demand and net flow 100 kW in hour 0 (already 10 kW over) and 50 kW in the other 23 hours.
    # A flat flexible 60 kW load: hour 0 is the frame's overload, so all 60 kW is curtailed; in the others 50 + 60 = 110 kW, so 20 kW is
    # curtailed. Curtailed in every hour: 8,760 hours, (60 + 23 * 20) * 365 = 189,800 kWh of 60 * 8,760 = 525,600 kWh added.
    # The firm size: hour 0 already over the margin, so 0. The base case's overload stands: 365 hours, 3,650 kWh.
    base = _station([100.0] + [50.0] * 23, 100)
    delta = _flexible(base, 60)
    assert delta.kpis["load_curtailed_hours"] == HOURS
    assert delta.kpis["load_curtailed_energy_kwh"] == pytest.approx(189_800)
    assert delta.kpis["load_curtailed_share"] == pytest.approx(189_800 / 525_600)
    assert delta.kpis["firm_size_kw"] == 0
    assert delta.kpis["overload_hours"] == 365
    assert delta.kpis["overload_energy_kwh"] == pytest.approx(3_650)
    assert apply_delta(base, delta).net_flow_kw[:24] == pytest.approx([100.0] + [90.0] * 23)


def test_the_firm_size_by_hand_for_each_profile():
    # Margin 180 kW. Demand 50 kW in hours 0 to 11 and 100 kW in hours 12 to 23. Flat: 180 - 100 = 80 kW. Shaped by demand (0.5 then 1):
    # min((180 - 50) / 0.5, (180 - 100) / 1) = min(260, 80) = 80 kW as well.
    base = _station([50.0] * 12 + [100.0] * 12, 200)
    assert apply(base, AddLoad(station_id="S1", size_kw=1)).kpis["firm_size_kw"] == pytest.approx(
        80
    )
    assert apply(base, AddLoad(station_id="S1", size_kw=1, profile="demand")).kpis[
        "firm_size_kw"
    ] == pytest.approx(80)
    # Demand 20 kW in hours 0 to 11 and 170 kW in hours 12 to 23. Flat: 180 - 170 = 10 kW. Shaped by demand (20/170, then 1):
    # min((180 - 20) * 170 / 20, (180 - 170) / 1) = min(1,360, 10) = 10 kW. Demand 170 then 20 is the same by symmetry.
    evening = _station([20.0] * 12 + [170.0] * 12, 200)
    assert apply(evening, AddLoad(station_id="S1", size_kw=1)).kpis[
        "firm_size_kw"
    ] == pytest.approx(10)
    assert apply(evening, AddLoad(station_id="S1", size_kw=1, profile="demand")).kpis[
        "firm_size_kw"
    ] == pytest.approx(10)
    # Demand never above zero: the demand profile adds to no hour, so its firm size is the model's cap.
    none = _station([0.0] * 24, 100)
    assert (
        apply(none, AddLoad(station_id="S1", size_kw=0, profile="demand")).kpis["firm_size_kw"]
        == SIZE_KW_MAX
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"size_kw": -1.0},
        {"size_kw": float("inf")},
        {"size_kw": float("nan")},
        {"size_kw": 1.0, "profile": "pv"},
        {"size_kw": 1.0, "connection": "interruptible"},
        {"size_kw": 1.0, "non_firm_share": 0.5},
        {"size_kw": 1.0, "connection": "firm", "non_firm_share": 0.5},
        {"size_kw": 1.0, "connection": "flexible", "non_firm_share": 0.0},
        {"size_kw": 1.0, "connection": "flexible", "non_firm_share": 1.01},
        {"size_kw": 1.0, "connection": "flexible", "non_firm_share": float("nan")},
        # a custom profile needs its shape, a shape needs the custom profile, and every value is finite, within the size bound, and not
        # all of them 0 when the load has a size
        {"size_kw": 1.0, "profile": "custom"},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [0.0] * 24},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [1.0, -1.0]},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [1.0, float("nan")]},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [1.0, float("inf")]},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [SIZE_KW_MAX * 2]},
        {"size_kw": 1.0, "profile": "custom", "shape_kw": [1.0] * (SHAPE_HOURS_MAX + 1)},
        {"size_kw": 1.0, "shape_kw": [1.0] * 24},
        {"size_kw": 1.0, "profile": "flat", "shape_kw": [1.0] * 24},
        {"size_kw": 1.0, "profile": "demand", "shape_kw": [1.0] * 24},
    ],
)
def test_the_size_and_profile_are_bounded_by_the_model(fields: dict[str, object]):
    with pytest.raises(ValueError):
        AddLoad.model_validate({"station_id": "S1"} | fields)


_share = st.floats(min_value=0.01, max_value=1, allow_nan=False, allow_infinity=False)


@given(base_cases(), _size, _profile)
def test_a_share_of_1_is_the_flexible_load_of_before_the_share(
    base: BaseCase, size: float, profile: str
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    spec = AddLoad(station_id="S1", size_kw=size, profile=profile, connection="flexible")
    whole, named = apply(base, spec), _flexible(base, size, profile, 1.0)
    assert whole.kpis == named.kpis
    assert whole.load_curtailed_kw.tobytes() == named.load_curtailed_kw.tobytes()
    assert "non_firm_share" not in spec.model_dump()


@given(base_cases(), _size, _profile, _share, _share)
def test_a_lower_share_never_lowers_overload_energy_nor_raises_curtailed_energy(
    base: BaseCase, size: float, profile: str, a: float, b: float
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    low, high = sorted((a, b))
    k_low = _flexible(base, size, profile, low).kpis
    k_high = _flexible(base, size, profile, high).kpis
    assert k_low["overload_energy_kwh"] >= k_high["overload_energy_kwh"] - 1e-6
    assert k_low["overload_hours"] >= k_high["overload_hours"]
    assert k_low["load_curtailed_energy_kwh"] <= k_high["load_curtailed_energy_kwh"] + 1e-6
    assert k_low["non_firm_share_needed"] == k_high["non_firm_share_needed"]


@given(base_cases(), _size, _profile, _share)
def test_at_the_needed_share_or_above_the_load_adds_no_overload_hour(
    base: BaseCase, size: float, profile: str, share: float
):
    assume(profile == "flat" or base.demand_kw.max() > 0)
    needed = _flexible(base, size, profile).kpis["non_firm_share_needed"]
    assert 0 <= needed <= 1
    # A hair above the needed share, so that rounding in 1 - firm / size cannot leave an excess. The hours are counted against a 1e-6 kW
    # tolerance, as in the test of the flexible load above: net + added - curtailed can land a rounding error above the margin, at any share.
    delta = _flexible(base, size, profile, min(1.0, max(share, needed + 1e-9)))
    scenario, net, limit = apply_delta(base, delta).net_flow_kw, base.net_flow_kw, base.limit_kw
    assert np.count_nonzero(scenario > limit + 1e-6) == np.count_nonzero(net > limit + 1e-6)
    # Below the needed share, an hour above the margin is added.
    if 0.01 < needed < 1 and size > 0:
        below = apply_delta(base, _flexible(base, size, profile, needed * 0.5)).net_flow_kw
        assert np.any((below > limit) & (net <= limit))


def test_a_partially_firm_load_and_its_needed_share_by_hand():
    # Margin 90 kW, demand and net flow 50 kW in every hour, so the firm size is 40 kW. A flat flexible 100 kW load needs a non-firm
    # share of 1 - 40 / 100 = 0.6. At a share of 0.3 only 30 kW may be curtailed of the 60 kW over the margin: 120 kW, 30 kW over in
    # every hour, 8,760 overload hours and 30 * 8,760 = 262,800 kWh; curtailed 262,800 kWh as well, 0.3 of what is added.
    base = _station([50.0] * 24, 100)
    kpis = _flexible(base, 100, share=0.3).kpis
    assert kpis["non_firm_share_needed"] == pytest.approx(0.6)
    assert kpis["overload_hours"] == HOURS
    assert kpis["overload_energy_kwh"] == pytest.approx(262_800)
    assert kpis["load_curtailed_energy_kwh"] == pytest.approx(262_800)
    assert kpis["load_curtailed_share"] == pytest.approx(0.3)
    assert _flexible(base, 100, share=0.6).kpis["overload_hours"] == 0
    # A firm load reports the same needed share; a load of size 0 needs none; one at a frame already over the margin needs all of it.
    firm = apply(base, AddLoad(station_id="S1", size_kw=100)).kpis
    assert firm["non_firm_share_needed"] == pytest.approx(0.6)
    assert apply(base, AddLoad(station_id="S1", size_kw=0)).kpis["non_firm_share_needed"] == 0
    over = _station([100.0] + [50.0] * 23, 100)
    assert apply(over, AddLoad(station_id="S1", size_kw=10)).kpis["non_firm_share_needed"] == 1


# ---- the custom profile: the developer's own hourly shape, normalised to its peak ----------------------------------------------------


def _custom(size: float, shape: np.ndarray, connection: str = "firm") -> AddLoad:
    return AddLoad(
        station_id="S1",
        size_kw=size,
        profile="custom",
        shape_kw=shape.tolist(),
        connection=connection,
    )


def _same(a: Delta, b: Delta) -> None:
    """Two deltas equal to the bit: every series and every KPI."""
    assert a.kpis == b.kpis
    for name in ("net_flow_kw", "demand_kw", "pv_kw", "load_curtailed_kw"):
        assert getattr(a, name).tobytes() == getattr(b, name).tobytes(), name


_connection = st.sampled_from(["firm", "flexible"])


@given(base_cases(), _size, _connection)
def test_a_custom_shape_equal_to_the_flat_one_is_the_flat_load(
    base: BaseCase, size: float, connection: str
):
    flat = apply(base, AddLoad(station_id="S1", size_kw=size, connection=connection))
    _same(apply(base, _custom(size, np.ones(HOURS), connection)), flat)


@given(base_cases(), _size, _connection)
def test_a_custom_shape_equal_to_the_demand_shape_is_the_demand_load(
    base: BaseCase, size: float, connection: str
):
    assume(base.demand_kw.max() > 0)
    spec = AddLoad(station_id="S1", size_kw=size, profile="demand", connection=connection)
    _same(
        apply(base, _custom(size, np.maximum(base.demand_kw, 0.0), connection)), apply(base, spec)
    )


@given(base_cases(), _size, st.sampled_from([0.25, 2.0, 32.0]))
def test_scaling_the_custom_shape_leaves_the_delta_unchanged(
    base: BaseCase, size: float, scale: float
):
    # The size is the peak, so the shape's own unit does not matter. Scaled by a power of two, the normalised shape is the same to the bit.
    assume(base.demand_kw.max() > 0)
    shape = np.maximum(base.demand_kw, 0.0)
    _same(apply(base, _custom(size, shape * scale)), apply(base, _custom(size, shape)))


def test_a_night_time_custom_load_by_hand():
    # Margin 180 kW; demand and net flow 100 kW in hours 0 to 11 and 170 kW in hours 12 to 23. A 100 kW load drawn only in hours 0 to 11
    # makes those hours 200 kW, 20 kW over the margin: 12 overload hours a day, 20 kWh each. Its firm size is 180 - 100 = 80 kW, so it
    # needs a non-firm share of 0.2; the flat load's firm size is 180 - 170 = 10 kW.
    base = _station([100.0] * 12 + [170.0] * 12, 200)
    kpis = apply(base, _custom(100, tile_day([5.0] * 12 + [0.0] * 12))).kpis
    assert kpis["overload_hours"] == 12 * DAYS
    assert kpis["overload_energy_kwh"] == pytest.approx(20 * 12 * DAYS)
    assert kpis["added_energy_kwh"] == pytest.approx(100 * 12 * DAYS)
    assert kpis["firm_size_kw"] == pytest.approx(80)
    assert kpis["non_firm_share_needed"] == pytest.approx(0.2)
    assert apply(base, AddLoad(station_id="S1", size_kw=100)).kpis["firm_size_kw"] == pytest.approx(
        10
    )


def test_a_custom_shape_of_another_length_than_the_base_case_is_refused():
    base = _station([40.0] * 24, 100)
    with pytest.raises(ValueError, match="custom profile has"):
        apply(base, _custom(10, np.ones(HOURS - 24)))
    # a load of size 0 may have a shape of zeros: it adds nothing
    assert apply(base, _custom(0, np.zeros(HOURS))).is_empty()
