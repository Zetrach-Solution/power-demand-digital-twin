"""The scenario spec: its discriminated union of modifications, its JSON Schema and its identity (decision 0081 point 1)."""

from __future__ import annotations

import hashlib
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.spec import (
    BaseCaseRef,
    ScenarioSpec,
    canonical_json,
    spec_hash,
    spec_json_schema,
)

_names = st.text(
    alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]), min_size=1, max_size=12
)
_params = st.dictionaries(
    _names,
    st.one_of(
        st.booleans(),
        st.integers(-(2**53) + 1, 2**53 - 1),
        st.floats(allow_nan=False, allow_infinity=False),
        _names,
    ),
    max_size=4,
)
specs = st.builds(
    ScenarioSpec,
    base_case=st.builds(BaseCaseRef, model_name=_names, weather_year=st.integers(1940, 2100)),
    modifications=st.lists(
        st.builds(
            AddPV,
            station_id=_names,
            size_kw=st.floats(0, 1e6, allow_nan=False, allow_infinity=False),
        ),
        max_size=4,
    ),
    parameters=_params,
)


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
