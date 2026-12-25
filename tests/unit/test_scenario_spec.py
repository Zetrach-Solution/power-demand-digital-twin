"""The scenario spec: its discriminated union of modifications, its JSON Schema and its identity (decision 0081 point 1)."""

from __future__ import annotations

import hashlib
import json

import pytest
from hypothesis import given
from pydantic import ValidationError

from dt.core.fiscal_calendar import fiscal_year_hours
from pddt_scenarios import spec as spec_module
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.spec import (
    CUSTOM_PROFILES_MAX,
    PRICE_YEN_PER_KWH_MAX,
    SHAPE_HOURS_MAX,
    SIZE_KW_MAX,
    BaseCaseRef,
    ScenarioSpec,
    canonical_json,
    spec_hash,
    spec_json_schema,
)
from tests.unit.scenario_fixture_specs import fixture_specs
from tests.unit.scenario_strategies import specs


def _spec(size_kw: float = 1.5) -> ScenarioSpec:
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": 2024},
            "modifications": [{"type": "add_pv", "station_id": "s1", "size_kw": size_kw}],
        }
    )


def test_the_hash_is_the_sha256_of_the_rfc8785_canonical_json():
    # Written by hand: keys sorted by code point, no whitespace, defaults included (alias "champion", parameters {}).
    canonical = (
        '{"base_case":{"alias":"champion","model_name":"m","weather_year":2024},'
        '"modifications":[{"size_kw":1.5,"station_id":"s1","type":"add_pv"}],"parameters":{}}'
    )
    assert canonical_json(_spec()) == canonical.encode()
    assert spec_hash(_spec()) == hashlib.sha256(canonical.encode()).hexdigest()


def _storage(**fields: object) -> ScenarioSpec:
    storage = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2}
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": 2024},
            "modifications": [storage | fields],
        }
    )


def test_a_storage_spec_keeps_its_hash_without_a_dispatch_and_writes_peak_shave_out():
    # Written by hand. The default dispatch, reverse_flow, is left out, so a storage spec's canonical JSON, and its hash, is the one it
    # had before the mode existed, whether reverse_flow is written out or not.
    canonical = (
        '{"base_case":{"alias":"champion","model_name":"m","weather_year":2024},'
        '"modifications":[{"duration_h":2,"power_kw":30,"round_trip_efficiency":1,"station_id":"s1","type":"add_storage"}],'
        '"parameters":{}}'
    )
    assert canonical_json(_storage()) == canonical.encode()
    assert canonical_json(_storage(dispatch="reverse_flow")) == canonical.encode()
    assert spec_hash(_storage()) == (
        "4b8537584fb6e10b33c883b85b82f2bd87cbe02b801e23db13c835ba742ab6f8"
    )
    shaving = canonical.replace('"duration_h":2,', '"dispatch":"peak_shave","duration_h":2,')
    assert canonical_json(_storage(dispatch="peak_shave")) == shaving.encode()
    assert ScenarioSpec.model_validate_json(shaving) == _storage(dispatch="peak_shave")


def test_a_load_spec_keeps_its_hash_without_a_connection_and_writes_flexible_out():
    # The default connection, firm, is left out, so a load spec's canonical JSON, and its hash, is the one it had before the connection
    # existed, whether firm is written out or not.
    load = {"type": "add_load", "station_id": "s1", "size_kw": 60}

    def spec(**fields: object) -> ScenarioSpec:
        return ScenarioSpec.model_validate(
            {
                "base_case": {"model_name": "m", "weather_year": 2024},
                "modifications": [load | fields],
            }
        )

    canonical = (
        '{"base_case":{"alias":"champion","model_name":"m","weather_year":2024},'
        '"modifications":[{"profile":"flat","size_kw":60,"station_id":"s1","type":"add_load"}],'
        '"parameters":{}}'
    )
    assert canonical_json(spec()) == canonical.encode()
    assert canonical_json(spec(connection="firm")) == canonical.encode()
    assert spec_hash(spec(connection="firm")) == (
        "37b2a24a5c2968ec52d6b91a50e747585f8a5dd82e5ef8f5f33f1b32db020f4c"
    )
    flexible = canonical.replace('{"profile"', '{"connection":"flexible","profile"')
    assert canonical_json(spec(connection="flexible")) == flexible.encode()
    assert ScenarioSpec.model_validate_json(flexible) == spec(connection="flexible")
    with pytest.raises(ValidationError):
        spec(connection="interruptible")


def test_a_flexible_load_keeps_its_hash_without_a_share_and_writes_a_share_under_1_out():
    # The default non-firm share, 1, is left out, so a flexible load spec hashes as it did before the share existed (the canonical JSON
    # pinned above), whether 1 is written out or not. A share under 1 is written; a firm load with one is refused.
    load = {"type": "add_load", "station_id": "s1", "size_kw": 60}

    def spec(**fields: object) -> ScenarioSpec:
        return ScenarioSpec.model_validate(
            {
                "base_case": {"model_name": "m", "weather_year": 2024},
                "modifications": [load | fields],
            }
        )

    flexible = (
        '{"base_case":{"alias":"champion","model_name":"m","weather_year":2024},'
        '"modifications":[{"connection":"flexible","profile":"flat","size_kw":60,"station_id":"s1","type":"add_load"}],'
        '"parameters":{}}'
    )
    assert canonical_json(spec(connection="flexible")) == flexible.encode()
    assert canonical_json(spec(connection="flexible", non_firm_share=1)) == flexible.encode()
    assert spec_hash(spec(connection="flexible", non_firm_share=1)) == spec_hash(
        spec(connection="flexible")
    )
    assert spec_hash(spec()) == "37b2a24a5c2968ec52d6b91a50e747585f8a5dd82e5ef8f5f33f1b32db020f4c"
    partial = flexible.replace(
        '"connection":"flexible",', '"connection":"flexible","non_firm_share":0.3,'
    )
    assert canonical_json(spec(connection="flexible", non_firm_share=0.3)) == partial.encode()
    assert ScenarioSpec.model_validate_json(partial) == spec(
        connection="flexible", non_firm_share=0.3
    )
    for refused in (
        {"non_firm_share": 0.3},
        {"connection": "firm", "non_firm_share": 0.3},
        {"connection": "flexible", "non_firm_share": 0},
        {"connection": "flexible", "non_firm_share": 1.5},
    ):
        with pytest.raises(ValidationError):
            spec(**refused)


def _load_spec(weather_year: int = 2024, **fields: object) -> ScenarioSpec:
    load = {"type": "add_load", "station_id": "s1", "size_kw": 60}
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "m", "weather_year": weather_year},
            "modifications": [load | fields],
        }
    )


def test_a_load_spec_without_a_shape_keeps_its_hash():
    # shape_kw is left out when it is None, so a flat or demand load hashes as it did before the custom profile existed (pinned above).
    for profile in ("flat", "demand"):
        assert canonical_json(_load_spec(profile=profile, shape_kw=None)) == canonical_json(
            _load_spec(profile=profile)
        )
        assert b"shape_kw" not in canonical_json(_load_spec(profile=profile))
    assert (
        spec_hash(_load_spec(shape_kw=None))
        == "37b2a24a5c2968ec52d6b91a50e747585f8a5dd82e5ef8f5f33f1b32db020f4c"
    )


ARBITRAGE_FIXTURES = 3
"""The fixtures' accepted specs with an arbitrage store (#2048): one order case and the two compare cases."""


def test_every_spec_of_the_shared_fixtures_keeps_its_hash():
    # The digest of the hashes of every accepted spec in tests/fixtures/scenario_*_cases.json, computed before the custom profile existed;
    # the cases of a storage operating schedule (#1968) and of an arbitrage store (#2048), named so, came after it and are the only ones
    # left out.
    specs = fixture_specs(without=("schedule", "arbitrage"))
    assert len(specs) == 27 and len(fixture_specs()) > len(specs)
    assert sum(b"schedule_kw" in canonical_json(s) for s in fixture_specs()) == 4
    assert sum(b"price_yen_per_kwh" in canonical_json(s) for s in fixture_specs()) == ARBITRAGE_FIXTURES
    assert not any(b"shape_kw" in canonical_json(s) for s in specs)
    digest = hashlib.sha256(" ".join(spec_hash(s) for s in specs).encode()).hexdigest()
    assert digest == "94c3572e71b864aa2bc009081f8ce7d768ad2ee526774dcc7492efa7f28ff2ff"


def test_a_custom_load_spec_round_trips_with_one_hash():
    hours = fiscal_year_hours(2024)
    shape = [
        round(0.5 + 0.5 * ((h % 24) < 6), 3) for h in range(hours)
    ]  # a night-time load: 1 from 00:00 to 06:00, 0.5 otherwise
    spec = _load_spec(profile="custom", shape_kw=shape)
    assert b'"profile":"custom","shape_kw":[1,1,1,1,1,1,0.5,' in canonical_json(spec)
    again = ScenarioSpec.model_validate_json(spec.model_dump_json())
    assert again == spec and spec_hash(again) == spec_hash(spec)
    _assert_strict_round_trip(spec)
    assert spec_hash(_load_spec(profile="custom", shape_kw=[2 * v for v in shape])) != spec_hash(
        spec
    )


def test_the_hours_of_a_custom_profile_are_the_weather_years_from_the_calendar():
    # FY2023 holds 29 February 2024, FY2024 does not; the spec's count is dt.core.fiscal_calendar's.
    for year in (2023, 2024):
        hours = fiscal_year_hours(year)
        assert spec_module._fiscal_year_hours(year) == hours
        _load_spec(year, profile="custom", shape_kw=[1.0] * hours)
        for wrong in (hours - 24, hours + 24, 1):
            # past SHAPE_HOURS_MAX the list's own bound refuses it first
            match = (
                "at most" if wrong > SHAPE_HOURS_MAX else f"fiscal year {year} has {hours} hours"
            )
            with pytest.raises(ValidationError, match=match):
                _load_spec(year, profile="custom", shape_kw=[1.0] * wrong)
    assert fiscal_year_hours(2023) == fiscal_year_hours(2024) + 24


def test_a_custom_profile_is_refused_without_its_shape_and_a_shape_without_it():
    hours = fiscal_year_hours(2024)
    for refused, match in (
        ({"profile": "custom"}, "needs shape_kw"),
        ({"profile": "flat", "shape_kw": [1.0] * hours}, "takes none"),
        ({"profile": "demand", "shape_kw": [1.0] * hours}, "takes none"),
        ({"shape_kw": [1.0] * hours}, "takes none"),
        ({"profile": "custom", "shape_kw": [0.0] * hours}, "never above zero"),
        ({"profile": "custom", "shape_kw": [1.0] * (hours - 1) + [-1.0]}, "greater than or equal"),
        ({"profile": "custom", "shape_kw": [1.0] * (hours - 1) + [float("nan")]}, "finite"),
        ({"profile": "custom", "shape_kw": [1.0] * (hours - 1) + [float("inf")]}, "finite"),
        (
            {"profile": "custom", "shape_kw": [1.0] * (hours - 1) + [SIZE_KW_MAX + 1]},
            "less than or equal",
        ),
    ):
        with pytest.raises(ValidationError, match=match):
            _load_spec(**refused)
    # a load of size 0 may have a shape of zeros: it adds nothing
    _load_spec(size_kw=0, profile="custom", shape_kw=[0.0] * hours)


def test_a_spec_carries_at_most_the_bound_of_custom_profiles():
    shape = [1.0] * fiscal_year_hours(2024)
    load = {
        "type": "add_load",
        "station_id": "s1",
        "size_kw": 1,
        "profile": "custom",
        "shape_kw": shape,
    }
    base = {"model_name": "m", "weather_year": 2024}
    ScenarioSpec.model_validate({"base_case": base, "modifications": [load] * CUSTOM_PROFILES_MAX})
    with pytest.raises(ValidationError, match="CUSTOM_PROFILES_MAX"):
        ScenarioSpec.model_validate(
            {"base_case": base, "modifications": [load] * (CUSTOM_PROFILES_MAX + 1)}
        )


def test_a_storage_spec_without_a_schedule_keeps_its_hash_and_one_with_it_round_trips():
    # schedule_kw is left out when it is None, so every store without it hashes as before the schedule existed (pinned above).
    assert canonical_json(_storage(schedule_kw=None)) == canonical_json(_storage())
    assert spec_hash(_storage(schedule_kw=None)) == (
        "4b8537584fb6e10b33c883b85b82f2bd87cbe02b801e23db13c835ba742ab6f8"
    )
    for mode in ("peak_shave", "reverse_flow"):
        assert b"schedule_kw" not in canonical_json(_storage(dispatch=mode))
    plan = [1.0, -0.5] + [0.0] * (fiscal_year_hours(2024) - 2)
    spec = _storage(dispatch="schedule", schedule_kw=plan)
    assert b'"dispatch":"schedule","duration_h":2,"power_kw":30,' in canonical_json(spec)
    assert b'"schedule_kw":[1,-0.5,0,' in canonical_json(spec)
    _assert_strict_round_trip(spec)
    assert spec_hash(_storage(dispatch="schedule", schedule_kw=[2 * v for v in plan])) != spec_hash(
        spec
    )


def test_a_schedule_is_refused_without_its_mode_out_of_bounds_or_of_another_length():
    hours = fiscal_year_hours(2024)
    plan = [1.0] * hours
    for refused, match in (
        ({"dispatch": "schedule"}, "needs schedule_kw"),
        ({"schedule_kw": plan}, "takes none"),
        ({"dispatch": "peak_shave", "schedule_kw": plan}, "takes none"),
        ({"dispatch": "schedule", "schedule_kw": [0.0] * hours}, "zero in every hour"),
        ({"dispatch": "schedule", "schedule_kw": plan[:-1] + [float("nan")]}, "finite"),
        ({"dispatch": "schedule", "schedule_kw": plan[:-1] + [-SIZE_KW_MAX - 1]}, "greater than"),
        ({"dispatch": "schedule", "schedule_kw": plan[:-1] + [SIZE_KW_MAX + 1]}, "less than"),
        ({"dispatch": "schedule", "schedule_kw": plan[:-24]}, "storage operating schedule has"),
        ({"dispatch": "schedule", "schedule_kw": plan * 2}, "at most"),
    ):
        with pytest.raises(ValidationError, match=match):
            _storage(**refused)
    # negative values are a discharge, and a store of no power may follow a plan of zeros
    _storage(dispatch="schedule", schedule_kw=[-1.0] * hours)
    _storage(power_kw=0, dispatch="schedule", schedule_kw=[0.0] * hours)


def test_schedules_and_custom_profiles_share_the_bound_of_hourly_series():
    hours = fiscal_year_hours(2024)
    load = {"type": "add_load", "station_id": "s1", "size_kw": 1, "profile": "custom", "shape_kw": [1.0] * hours}
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 1, "duration_h": 1, "dispatch": "schedule",
             "schedule_kw": [1.0] * hours}
    base = {"model_name": "m", "weather_year": 2024}
    half = CUSTOM_PROFILES_MAX // 2
    ScenarioSpec.model_validate({"base_case": base, "modifications": [load] * half + [store] * half})
    with pytest.raises(ValidationError, match="CUSTOM_PROFILES_MAX"):
        ScenarioSpec.model_validate(
            {"base_case": base, "modifications": [load] * half + [store] * (half + 1)}
        )


def test_a_schedule_store_adds_no_order_rule():
    # It reads no flow of the frame: a PV after it, or a capture store after it with its PV before both, is taken.
    pv = {"type": "add_pv", "station_id": "s1", "size_kw": 1}
    plan = [1.0, -1.0] * (fiscal_year_hours(2024) // 2)
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2, "dispatch": "schedule",
             "schedule_kw": plan}
    capture = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2, "dispatch": "capture"}
    ref = {"model_name": "m", "weather_year": 2024}
    for order in ([store, pv], [store, pv, store], [pv, store, capture]):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": order})
    with pytest.raises(ValidationError, match="capture store with no add_pv before it"):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": [store, capture]})


def test_a_storage_spec_without_a_price_curve_keeps_its_hash_and_one_with_it_round_trips():
    # price_yen_per_kwh is left out when it is None, so every store without it hashes as before the price curve existed.
    assert canonical_json(_storage(price_yen_per_kwh=None)) == canonical_json(_storage())
    assert spec_hash(_storage(price_yen_per_kwh=None)) == (
        "4b8537584fb6e10b33c883b85b82f2bd87cbe02b801e23db13c835ba742ab6f8"
    )
    for mode in ("peak_shave", "reverse_flow"):
        assert b"price_yen_per_kwh" not in canonical_json(_storage(dispatch=mode))
    price = [12.5, -3.0] + [10.0] * (fiscal_year_hours(2024) - 2)
    spec = _storage(dispatch="arbitrage", price_yen_per_kwh=price)
    assert b'"dispatch":"arbitrage","duration_h":2,"power_kw":30,"price_yen_per_kwh":[12.5,-3,10,' in canonical_json(spec)
    _assert_strict_round_trip(spec)
    assert spec_hash(_storage(dispatch="arbitrage", price_yen_per_kwh=[2 * v for v in price])) != spec_hash(spec)


def test_a_price_curve_is_refused_without_its_mode_out_of_bounds_or_of_another_length():
    hours = fiscal_year_hours(2024)
    price = [10.0] * hours
    # With no curve at all the store trades its station's area price (#2102): accepted, and no curve is written.
    assert b"price_yen_per_kwh" not in canonical_json(_storage(dispatch="arbitrage"))
    for refused, match in (
        ({"price_yen_per_kwh": price}, "takes none"),
        ({"dispatch": "peak_shave", "price_yen_per_kwh": price}, "takes none"),
        ({"dispatch": "schedule", "schedule_kw": price, "price_yen_per_kwh": price}, "takes none"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": price[:-1] + [float("nan")]}, "finite"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": price[:-1] + [-PRICE_YEN_PER_KWH_MAX - 1]}, "greater than"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": price[:-1] + [PRICE_YEN_PER_KWH_MAX + 1]}, "less than"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": price[:-24]}, "price curve has"),
        ({"dispatch": "arbitrage", "price_yen_per_kwh": price * 2}, "at most"),
    ):
        with pytest.raises(ValidationError, match=match):
            _storage(**refused)
    # a negative price is a price, at the bound either way
    _storage(dispatch="arbitrage", price_yen_per_kwh=[-PRICE_YEN_PER_KWH_MAX] * (hours - 1) + [PRICE_YEN_PER_KWH_MAX])


def test_price_curves_share_the_bound_of_hourly_series():
    hours = fiscal_year_hours(2024)
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 1, "duration_h": 1, "dispatch": "arbitrage",
             "price_yen_per_kwh": [1.0] * hours}
    base = {"model_name": "m", "weather_year": 2024}
    ScenarioSpec.model_validate({"base_case": base, "modifications": [store] * CUSTOM_PROFILES_MAX})
    with pytest.raises(ValidationError, match="price curves, over the"):
        ScenarioSpec.model_validate({"base_case": base, "modifications": [store] * (CUSTOM_PROFILES_MAX + 1)})


def _shared(stores: int = 2, **fields: object) -> ScenarioSpec:
    """An area screening's spec (#2073): `stores` arbitrage stores at stations s0, s1, ... and the run's one price curve, or `fields`."""
    store = {"type": "add_storage", "power_kw": 30, "duration_h": 2, "dispatch": "arbitrage"}
    spec = {
        "base_case": {"model_name": "m", "weather_year": 2024},
        "modifications": [store | {"station_id": f"s{i}"} for i in range(stores)],
        "price_yen_per_kwh": [10.0] * fiscal_year_hours(2024),
    }
    return ScenarioSpec.model_validate(spec | fields)


def test_the_runs_one_curve_is_written_once_round_trips_and_is_absent_from_every_spec_without_it():
    spec = _shared()
    text = canonical_json(spec)
    # Once, after the parameters (keys sorted), and on neither store.
    assert text.count(b"price_yen_per_kwh") == 1
    assert b'"parameters":{},"price_yen_per_kwh":[10,10,' in text and text.endswith(b",10]}")
    _assert_strict_round_trip(spec)
    assert spec_hash(_shared(price_yen_per_kwh=[11.0] * fiscal_year_hours(2024))) != spec_hash(spec)
    # None is left out, so every spec written before the field (the fixtures' digest above) keeps its hash.
    assert canonical_json(_storage().model_copy(update={"price_yen_per_kwh": None})) == canonical_json(_storage())
    assert b"price_yen_per_kwh" not in canonical_json(_spec())


def test_the_runs_curve_is_refused_without_an_arbitrage_store_beside_a_stores_own_or_of_another_length():
    hours = fiscal_year_hours(2024)
    own = {"type": "add_storage", "station_id": "s9", "power_kw": 1, "duration_h": 1, "dispatch": "arbitrage",
           "price_yen_per_kwh": [1.0] * hours}
    pv = {"type": "add_pv", "station_id": "s9", "size_kw": 1}
    for refused, match in (
        ({"modifications": [pv]}, "holds no arbitrage store"),
        ({"modifications": []}, "holds no arbitrage store"),
        ({"modifications": [own]}, "modification 0: the arbitrage store carries its own"),
        ({"price_yen_per_kwh": [1.0] * (hours - 24)}, "the run's price curve has"),
        ({"price_yen_per_kwh": [1.0] * (hours - 1) + [PRICE_YEN_PER_KWH_MAX + 1]}, "less than"),
        ({"price_yen_per_kwh": [1.0] * (hours - 1) + [float("inf")]}, "finite"),
    ):
        with pytest.raises(ValidationError, match=match):
            _shared(**refused)
    # A store without its own curve and a spec without one trades its station's area price (#2102): accepted, no curve written. The
    # spec and a store both carrying one stays refused.
    assert b"price_yen_per_kwh" not in canonical_json(_shared(price_yen_per_kwh=None))
    with pytest.raises(ValidationError, match="modification 1: the arbitrage store carries its own"):
        _shared(modifications=[_shared().modifications[0], own])
    # The run's curve beside a store of another mode is fine, so long as an arbitrage store takes it.
    _shared(modifications=[pv, _shared().modifications[0]])


def test_the_runs_curve_counts_once_towards_the_bound_of_hourly_series():
    # However many stores take it: a screening of more stations than CUSTOM_PROFILES_MAX sends one curve.
    hours = fiscal_year_hours(2024)
    assert len(_shared(stores=CUSTOM_PROFILES_MAX * 4).modifications) == CUSTOM_PROFILES_MAX * 4
    own = {"type": "add_storage", "station_id": "x", "power_kw": 1, "duration_h": 1, "dispatch": "schedule",
           "schedule_kw": [1.0] * hours}
    stores = list(_shared().modifications)
    _shared(modifications=stores + [own] * (CUSTOM_PROFILES_MAX - 1))
    with pytest.raises(ValidationError, match="CUSTOM_PROFILES_MAX"):
        _shared(modifications=stores + [own] * CUSTOM_PROFILES_MAX)


def test_an_added_pv_after_an_arbitrage_store_is_refused_and_before_it_is_taken():
    # It reads the flow to clip its plan and discharges in PV hours: it takes the peak-shaving store's rule.
    pv = {"type": "add_pv", "station_id": "s1", "size_kw": 1}
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2, "dispatch": "arbitrage",
             "price_yen_per_kwh": [10.0] * fiscal_year_hours(2024)}
    ref = {"model_name": "m", "weather_year": 2024}
    with pytest.raises(ValidationError, match="adds PV after the arbitrage store at 0"):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": [store, pv]})
    for order in ([pv, store], [pv, store, store]):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": order})


def test_an_added_pv_after_a_peak_shaving_store_is_refused_and_before_it_is_taken():
    pv = {"type": "add_pv", "station_id": "s1", "size_kw": 1}
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2}
    ref = {"model_name": "m", "weather_year": 2024}
    shaving = store | {"dispatch": "peak_shave"}
    with pytest.raises(ValidationError, match="peak-shaving store at 0"):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": [shaving, pv]})
    for order in ([pv, shaving], [store, pv], [pv, store, shaving]):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": order})


def test_a_capture_store_is_written_out_and_needs_one_added_pv_before_it_and_no_other_capture_store():
    pv = {"type": "add_pv", "station_id": "s1", "size_kw": 1}
    store = {"type": "add_storage", "station_id": "s1", "power_kw": 30, "duration_h": 2}
    ref = {"model_name": "m", "weather_year": 2024}
    capture = store | {"dispatch": "capture"}
    taken = ScenarioSpec.model_validate({"base_case": ref, "modifications": [pv, capture]})
    assert b'"dispatch":"capture","duration_h":2,' in canonical_json(taken)
    _assert_strict_round_trip(taken)
    for order in ([pv, store, capture], [pv, pv, capture, store]):
        ScenarioSpec.model_validate({"base_case": ref, "modifications": order})
    for order, refusal in (
        ([pv, capture, pv], "adds PV after the capture store at 1"),
        ([capture], "capture store with no add_pv before it"),
        ([store, capture, pv], "capture store with no add_pv before it"),
        ([pv, capture, capture], "second capture store"),
    ):
        with pytest.raises(ValidationError, match=refusal):
            ScenarioSpec.model_validate({"base_case": ref, "modifications": order})


def test_registering_the_same_spec_twice_gives_the_same_hash():
    written_out = ScenarioSpec.model_validate_json(
        '{ "parameters": {}, "modifications": [ {"size_kw": 1.5, "type": "add_pv", "station_id": "s1"} ],'
        '  "base_case": {"weather_year": 2024, "alias": "champion", "model_name": "m"} }'
    )
    assert spec_hash(written_out) == spec_hash(_spec())
    assert spec_hash(_spec(2.0)) != spec_hash(_spec())


@given(specs)
def test_a_spec_and_its_json_round_trip_have_one_hash(spec: ScenarioSpec):
    again = ScenarioSpec.model_validate_json(spec.model_dump_json())
    assert again == spec
    assert spec_hash(again) == spec_hash(spec)
    assert len(spec_hash(spec)) == 64
    # strict refuses no canonical spec the lax parse takes, and reads each it takes to the same spec. Both refuse a float parameter of magnitude
    # 2**53 or more, which RFC 8785 writes as an integer past the I-JSON bound: a gap of the canonical form, not of the strict parse
    canonical = canonical_json(spec)
    try:
        lax = ScenarioSpec.model_validate_json(canonical)
    except ValidationError:
        with pytest.raises(ValidationError):
            ScenarioSpec.model_validate_json(canonical, strict=True)
    else:
        assert lax == spec
        _assert_strict_round_trip(spec)


def _assert_strict_round_trip(spec: ScenarioSpec) -> None:
    # the API parses a submit strictly (#1768); a stored canonical spec, where RFC 8785 writes 500.0 as 500, must still parse to itself
    again = ScenarioSpec.model_validate_json(canonical_json(spec), strict=True)
    assert again == spec and canonical_json(again) == canonical_json(spec)


def test_every_spec_built_here_round_trips_through_its_canonical_json_in_strict_mode():
    ref = {"model_name": "m", "weather_year": 2024}
    load = {"type": "add_load", "station_id": "s1", "size_kw": 60}
    for spec in (
        _spec(),
        _spec(2.0),
        _storage(),
        _storage(dispatch="peak_shave"),
        ScenarioSpec.model_validate({"base_case": ref, "modifications": [load]}),
        ScenarioSpec.model_validate(
            {"base_case": ref, "modifications": [load | {"connection": "flexible"}]}
        ),
        ScenarioSpec.model_validate({"base_case": ref, "parameters": {"n": 2**53 - 1}}),
    ):
        _assert_strict_round_trip(spec)


def test_the_order_of_modifications_is_part_of_the_identity():
    a = AddPV(station_id="s1", size_kw=1)
    b = AddPV(station_id="s2", size_kw=1)
    ref = BaseCaseRef(model_name="m", weather_year=2024)
    assert spec_hash(ScenarioSpec(base_case=ref, modifications=[a, b])) != spec_hash(
        ScenarioSpec(base_case=ref, modifications=[b, a])
    )


def test_the_modifications_are_the_registered_types():
    spec = _spec()
    assert isinstance(spec.modifications[0], AddPV)
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate(
            {
                "base_case": {"model_name": "m", "weather_year": 2024},
                "modifications": [{"type": "no_such_type"}],
            }
        )
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate(
            {"base_case": {"model_name": "m", "weather_year": 2024}, "extra": 1}
        )


def test_an_integer_parameter_without_a_canonical_form_is_refused():
    base = {"model_name": "m", "weather_year": 2024}
    ScenarioSpec.model_validate({"base_case": base, "parameters": {"n": 2**53 - 1}})
    with pytest.raises(ValidationError, match="canonical"):
        ScenarioSpec.model_validate({"base_case": base, "parameters": {"n": 2**53}})


def test_the_base_case_resolves_through_its_alias():
    ref = BaseCaseRef(model_name="pgdt-estimate", weather_year=2024)
    assert ref.alias == "champion" and ref.model_uri == "models:/pgdt-estimate@champion"


def test_the_json_schema_is_the_models_own():
    schema = spec_json_schema()
    assert schema == ScenarioSpec.model_json_schema()
    json.dumps(schema)  # plain JSON, as an Airflow Param schema and an OpenAPI request body need
    assert set(schema["required"]) == {"base_case"}
    assert set(schema["properties"]) == {
        "base_case",
        "modifications",
        "parameters",
        "price_yen_per_kwh",
    }
    assert schema["$defs"]["AddPV"]["properties"]["type"]["const"] == "add_pv"
