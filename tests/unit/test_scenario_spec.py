"""The scenario spec: its discriminated union of modifications, its JSON Schema and its identity (decision 0081 point 1)."""

from __future__ import annotations

import hashlib
import json

import pytest
from hypothesis import given
from pydantic import ValidationError

from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.spec import (
    BaseCaseRef,
    ScenarioSpec,
    canonical_json,
    spec_hash,
    spec_json_schema,
)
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
            {"base_case": {"model_name": "m", "weather_year": 2024}, "modifications": [load | fields]}
        )

    flexible = (
        '{"base_case":{"alias":"champion","model_name":"m","weather_year":2024},'
        '"modifications":[{"connection":"flexible","profile":"flat","size_kw":60,"station_id":"s1","type":"add_load"}],'
        '"parameters":{}}'
    )
    assert canonical_json(spec(connection="flexible")) == flexible.encode()
    assert canonical_json(spec(connection="flexible", non_firm_share=1)) == flexible.encode()
    assert spec_hash(spec(connection="flexible", non_firm_share=1)) == spec_hash(spec(connection="flexible"))
    assert spec_hash(spec()) == "37b2a24a5c2968ec52d6b91a50e747585f8a5dd82e5ef8f5f33f1b32db020f4c"
    partial = flexible.replace('"connection":"flexible",', '"connection":"flexible","non_firm_share":0.3,')
    assert canonical_json(spec(connection="flexible", non_firm_share=0.3)) == partial.encode()
    assert ScenarioSpec.model_validate_json(partial) == spec(connection="flexible", non_firm_share=0.3)
    for refused in ({"non_firm_share": 0.3}, {"connection": "firm", "non_firm_share": 0.3},
                    {"connection": "flexible", "non_firm_share": 0}, {"connection": "flexible", "non_firm_share": 1.5}):
        with pytest.raises(ValidationError):
            spec(**refused)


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
        ScenarioSpec.model_validate({"base_case": ref, "modifications": [load | {"connection": "flexible"}]}),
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
    assert set(schema["properties"]) == {"base_case", "modifications", "parameters"}
    assert schema["$defs"]["AddPV"]["properties"]["type"]["const"] == "add_pv"
