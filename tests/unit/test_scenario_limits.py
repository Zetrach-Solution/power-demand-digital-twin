"""The spec's input bounds and the per-run cost cap (decision 0081 point 6, `pddt_scenarios.limits`): every spec that validates stays under
the cap and the byte limit, each bound refuses just past it and takes what is just inside it, the JSON Schema carries each bound, and a
spec inside the bounds keeps its hash."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.spec import (
    ALIAS_MAX,
    CUSTOM_PROFILES_MAX,
    MODEL_NAME_MAX,
    MODIFICATIONS_MAX,
    PARAMETER_NAME_MAX,
    PARAMETER_TEXT_MAX,
    PARAMETERS_MAX,
    RUN_COST_MAX,
    SHAPE_HOURS_MAX,
    SIZE_KW_MAX,
    SPEC_JSON_BYTES_MAX,
    STATION_ID_MAX,
    STATIONS_ROUNDED_UP,
    ScenarioSpec,
    canonical_json,
    run_cost,
    spec_hash,
    spec_json_schema,
)
from tests.unit.scenario_strategies import modifications, specs, station_ids

KEY_NUMBERS = Path(__file__).resolve().parents[2] / "docs" / "key_numbers.json"
BASE = {"model_name": "m", "weather_year": 2024}
# The longest shortest-form double JSON writes (17 significant digits and a three-digit exponent), inside every float's bounds.
LONG_FLOAT = 1.2345678901234567e-300


def _spec(mods: list[dict[str, Any]] | None = None, **fields: Any) -> dict[str, Any]:
    return {"base_case": BASE, "modifications": mods or [], **fields}


def _pv(station: str = "S1", size_kw: float = 1.0) -> dict[str, Any]:
    return {"type": "add_pv", "station_id": station, "size_kw": size_kw}


def _national(stations: int, per_station: int) -> dict[str, Any]:
    """A run of `per_station` added PVs at each of `stations` stations."""
    return _spec([_pv(f"AREA/{i}") for i in range(stations) for _ in range(per_station)])


def _valid(spec: dict[str, Any]) -> bool:
    try:
        ScenarioSpec.model_validate(spec)
    except ValidationError:
        return False
    return True


# ---- every spec that validates is under the cap and the byte limit ----------------------------------------------------------------------


def _held(spec: ScenarioSpec) -> None:
    assert run_cost(spec) <= RUN_COST_MAX
    assert len(canonical_json(spec)) <= SPEC_JSON_BYTES_MAX


@given(specs)
def test_every_drawn_spec_is_under_the_cost_cap_and_the_byte_limit(spec: ScenarioSpec):
    _held(spec)


@st.composite
def _large(draw: st.DrawFn) -> dict[str, Any]:
    """A spec of up to the most modifications, over any number of stations: drawn modifications repeated over drawn station ids, so a
    spec near the cost cap is drawn without drawing thousands of examples."""
    n = draw(st.integers(0, MODIFICATIONS_MAX))
    k = draw(st.integers(1, max(1, n)))
    prefix = draw(station_ids.filter(lambda s: "/" not in s and len(s) <= STATION_ID_MAX - 6))
    templates = draw(st.lists(modifications, min_size=1, max_size=3))
    return _spec(
        [
            templates[i % len(templates)].model_dump() | {"station_id": f"{prefix}{i % k}"}
            for i in range(n)
        ]
    )


@settings(max_examples=12)  # the profile (tests/conftest.py) has no deadline and no too_slow check
@given(_large())
def test_a_large_spec_validates_exactly_when_it_is_under_the_cost_cap(spec: dict[str, Any]):
    n = len(spec["modifications"])
    k = len({m["station_id"] for m in spec["modifications"]})
    if k * n > RUN_COST_MAX:
        with pytest.raises(ValidationError, match="RUN_COST_MAX"):
            ScenarioSpec.model_validate(spec)
    else:
        _held(ScenarioSpec.model_validate(spec))


def test_the_largest_spec_the_bounds_allow_is_under_the_byte_limit():
    # The largest canonical form: the most modifications, each the longest type at the longest station id and the longest numbers,
    # over as many stations as the cost cap allows; the most parameters at the longest names and the longest values, each character one
    # that RFC 8785 escapes as six bytes; the longest model name and alias. Of the modifications, the most custom load profiles a spec
    # carries, each of the longest weather year's hours at the longest numbers.
    stations = RUN_COST_MAX // MODIFICATIONS_MAX
    station = "S" * (STATION_ID_MAX - 6)
    mods: list[dict[str, Any]] = [
        {
            "type": "add_storage",
            "station_id": f"{station}{i % stations:06d}",
            "power_kw": LONG_FLOAT,
            "duration_h": LONG_FLOAT,
            "round_trip_efficiency": LONG_FLOAT,
        }
        for i in range(MODIFICATIONS_MAX)
    ]
    for i in range(CUSTOM_PROFILES_MAX):
        mods[i] = {
            "type": "add_load",
            "station_id": mods[i]["station_id"],
            "size_kw": LONG_FLOAT,
            "profile": "custom",
            "shape_kw": [LONG_FLOAT] * SHAPE_HOURS_MAX,
            "connection": "flexible",
            "non_firm_share": LONG_FLOAT,
        }
    parameters = {
        f"p{i:02d}".ljust(PARAMETER_NAME_MAX, "x"): "\x01" * PARAMETER_TEXT_MAX
        for i in range(PARAMETERS_MAX)
    }
    leap = 2023  # FY2023 holds 29 February 2024: its hours are SHAPE_HOURS_MAX
    base = {"model_name": "m" * MODEL_NAME_MAX, "alias": "a" * ALIAS_MAX, "weather_year": leap}
    spec = ScenarioSpec.model_validate(
        {"base_case": base, "modifications": mods, "parameters": parameters}
    )
    assert run_cost(spec) == RUN_COST_MAX
    size = len(canonical_json(spec))
    assert (
        SPEC_JSON_BYTES_MAX // 2 < size <= SPEC_JSON_BYTES_MAX
    )  # the limit is the bounds' own, not a loose guess


# ---- the cost cap against the register ----------------------------------------------------------------------------------------------


def _register() -> int:
    """The distribution register's stations, read from the published figures (CLAUDE.md, discipline 2)."""
    count = json.loads(KEY_NUMBERS.read_text(encoding="utf-8"))["stations"]["registry_daicho"]
    assert isinstance(count, int) and count > 0
    return count


def test_the_station_basis_leaves_the_register_room_to_grow():
    assert _register() * 3 // 2 <= STATIONS_ROUNDED_UP < _register() * 10


def test_a_national_run_of_one_modification_per_station_passes_and_ten_per_station_fails():
    register = _register()
    one = ScenarioSpec.model_validate(_national(register, 1))
    assert run_cost(one) == register * register <= RUN_COST_MAX
    # the register grown to the basis still passes, at the cap exactly
    assert run_cost(ScenarioSpec.model_validate(_national(STATIONS_ROUNDED_UP, 1))) == RUN_COST_MAX
    assert not _valid(_national(register, 10))


def test_the_cost_cap_refuses_a_spec_the_list_length_allows():
    spec = _national(STATIONS_ROUNDED_UP, 2)
    assert len(spec["modifications"]) <= MODIFICATIONS_MAX
    with pytest.raises(ValidationError, match=f"over the cap of {RUN_COST_MAX}"):
        ScenarioSpec.model_validate(spec)


def test_the_cost_is_distinct_stations_times_modifications():
    spec = ScenarioSpec.model_validate(_spec([_pv("A"), _pv("B"), _pv("A")]))
    assert run_cost(spec) == 2 * 3
    assert run_cost(ScenarioSpec.model_validate(_spec())) == 0


def test_just_inside_and_just_outside_the_cost_cap():
    side = math.isqrt(RUN_COST_MAX)
    assert side * side == RUN_COST_MAX
    assert _valid(_national(side, 1))
    assert not _valid(_national(side + 1, 1))


# ---- just inside and just outside each bound ----------------------------------------------------------------------------------------

_OVER = math.nextafter(SIZE_KW_MAX, math.inf)
_MODIFICATION_TYPES = {
    "add_pv": {"type": "add_pv", "station_id": "S1", "size_kw": 1.0},
    "add_load": {"type": "add_load", "station_id": "S1", "size_kw": 1.0},
    "add_storage": {"type": "add_storage", "station_id": "S1", "power_kw": 1.0, "duration_h": 2.0},
}
_SIZES = [("add_pv", "size_kw"), ("add_load", "size_kw"), ("add_storage", "power_kw")]
_FLOATS = [*_SIZES, ("add_storage", "duration_h"), ("add_storage", "round_trip_efficiency")]


def _with(kind: str, **fields: Any) -> dict[str, Any]:
    return _spec([_MODIFICATION_TYPES[kind] | fields])


INSIDE_OUTSIDE = {
    "modifications": (
        _spec([_pv()] * MODIFICATIONS_MAX),
        _spec([_pv()] * (MODIFICATIONS_MAX + 1)),
    ),
    "parameter count": (
        _spec(parameters={f"p{i}": i for i in range(PARAMETERS_MAX)}),
        _spec(parameters={f"p{i}": i for i in range(PARAMETERS_MAX + 1)}),
    ),
    "parameter name length": (
        _spec(parameters={"p" * PARAMETER_NAME_MAX: 1}),
        _spec(parameters={"p" * (PARAMETER_NAME_MAX + 1): 1}),
    ),
    "parameter name pattern": (
        _spec(parameters={"a.b-c_1": 1}),
        _spec(parameters={"1a": 1}),
    ),
    "parameter name space": (_spec(parameters={"ab": 1}), _spec(parameters={"a b": 1})),
    "parameter text": (
        _spec(parameters={"p": "x" * PARAMETER_TEXT_MAX}),
        _spec(parameters={"p": "x" * (PARAMETER_TEXT_MAX + 1)}),
    ),
    "model name length": (
        {"base_case": BASE | {"model_name": "m" * MODEL_NAME_MAX}},
        {"base_case": BASE | {"model_name": "m" * (MODEL_NAME_MAX + 1)}},
    ),
    "model name at": (
        {"base_case": BASE | {"model_name": "pgdt-estimate.v_1"}},
        {"base_case": BASE | {"model_name": "pgdt@estimate"}},
    ),
    "model name slash": (
        {"base_case": BASE | {"model_name": "estimate-candidates"}},
        {"base_case": BASE | {"model_name": "a/b"}},
    ),
    "model name colon": (
        {"base_case": BASE | {"model_name": "a"}},
        {"base_case": BASE | {"model_name": "a:b"}},
    ),
    "alias length": (
        {"base_case": BASE | {"alias": "a" * ALIAS_MAX}},
        {"base_case": BASE | {"alias": "a" * (ALIAS_MAX + 1)}},
    ),
}
for _kind in _MODIFICATION_TYPES:
    INSIDE_OUTSIDE[f"{_kind} station length"] = (
        _with(_kind, station_id="S" * STATION_ID_MAX),
        _with(_kind, station_id="S" * (STATION_ID_MAX + 1)),
    )
    INSIDE_OUTSIDE[f"{_kind} register key"] = (
        _with(_kind, station_id="HOKKAIDO/HL_673"),
        _with(_kind, station_id="HOKKAIDO/HL 673"),
    )
    INSIDE_OUTSIDE[f"{_kind} one slash"] = (
        _with(_kind, station_id="kanto-1"),
        _with(_kind, station_id="A/B/C"),
    )
    INSIDE_OUTSIDE[f"{_kind} no leading slash"] = (
        _with(_kind, station_id="A/1"),
        _with(_kind, station_id="/1"),
    )
    INSIDE_OUTSIDE[f"{_kind} ASCII only"] = (
        _with(_kind, station_id="A_1"),
        _with(_kind, station_id="A_\u99c5"),  # a kanji: the register's ids are ASCII
    )
for _kind, _field in _SIZES:
    INSIDE_OUTSIDE[f"{_kind} {_field}"] = (
        _with(_kind, **{_field: SIZE_KW_MAX}),
        _with(_kind, **{_field: _OVER}),
    )


@pytest.mark.parametrize("inside, outside", INSIDE_OUTSIDE.values(), ids=INSIDE_OUTSIDE.keys())
def test_each_bound_takes_just_inside_and_refuses_just_outside(
    inside: dict[str, Any], outside: dict[str, Any]
):
    ScenarioSpec.model_validate(inside)
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate(outside)


@pytest.mark.parametrize("kind, field", _FLOATS)
@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_infinity_and_nan_are_refused_for_every_float(kind: str, field: str, value: float):
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate(_with(kind, **{field: value}))
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate_json(json.dumps(_with(kind, **{field: value})))


@pytest.mark.parametrize("value", [math.inf, -math.inf, math.nan])
def test_infinity_and_nan_are_refused_as_a_parameter(value: float):
    with pytest.raises(ValidationError):
        ScenarioSpec.model_validate(_spec(parameters={"p": value}))


@pytest.mark.parametrize("model", [AddPV, AddLoad, AddStorage])
def test_the_bounds_hold_on_each_modification_model_alone(model: type[Any]):
    fields = (
        {"station_id": "S1", "duration_h": 2.0} if model is AddStorage else {"station_id": "S1"}
    )
    size = "power_kw" if model is AddStorage else "size_kw"
    model.model_validate(fields | {size: SIZE_KW_MAX})
    with pytest.raises(ValidationError):
        model.model_validate(fields | {size: _OVER})
    with pytest.raises(ValidationError):
        model.model_validate(fields | {size: 1.0, "station_id": "S" * (STATION_ID_MAX + 1)})


# ---- the JSON Schema carries each bound ---------------------------------------------------------------------------------------------


def test_the_json_schema_carries_every_bound():
    schema = spec_json_schema()
    defs, props = schema["$defs"], schema["properties"]
    assert props["modifications"]["maxItems"] == MODIFICATIONS_MAX
    params = props["parameters"]
    assert params["maxProperties"] == PARAMETERS_MAX
    assert params["propertyNames"]["maxLength"] == PARAMETER_NAME_MAX
    assert "pattern" in params["propertyNames"]
    [values] = params["patternProperties"].values()
    assert {"type": "string", "maxLength": PARAMETER_TEXT_MAX} in values["anyOf"]
    base = defs["BaseCaseRef"]["properties"]
    assert base["model_name"]["maxLength"] == MODEL_NAME_MAX and "pattern" in base["model_name"]
    assert base["alias"]["maxLength"] == ALIAS_MAX
    for name in ("AddPV", "AddLoad", "AddStorage"):
        station = defs[name]["properties"]["station_id"]
        assert station["maxLength"] == STATION_ID_MAX and "pattern" in station
    for name, field in (("AddPV", "size_kw"), ("AddLoad", "size_kw"), ("AddStorage", "power_kw")):
        assert defs[name]["properties"][field]["maximum"] == SIZE_KW_MAX
    storage = defs["AddStorage"]["properties"]
    assert (
        storage["duration_h"]["maximum"] == 24 and storage["round_trip_efficiency"]["maximum"] == 1
    )


def test_a_client_validating_against_the_schema_agrees_with_the_model():
    jsonschema = pytest.importorskip("jsonschema")
    validator = jsonschema.Draft202012Validator(spec_json_schema())
    for name, (inside, outside) in INSIDE_OUTSIDE.items():
        if name == "modifications":
            continue  # the same verdict, and too slow to check item by item against the schema
        assert validator.is_valid(inside), name
        assert not validator.is_valid(outside), name


# ---- a spec inside the bounds keeps its identity ------------------------------------------------------------------------------------


def test_a_spec_inside_the_bounds_keeps_its_canonical_form_and_hash():
    # Written by hand: keys sorted by code point, no whitespace, every default included. The bounds change no field and no default, so this
    # is the form, and the hash, the spec had before them: a stored scenario version keeps its key (decision 0081 point 1).
    spec = ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": "pgdt-estimate", "weather_year": 2024},
            "modifications": [
                {"type": "add_pv", "station_id": "TEPCO/A_1", "size_kw": 120.5},
                {"type": "add_load", "station_id": "kanto-1", "size_kw": 40},
                {"type": "add_storage", "station_id": "kanto-1", "power_kw": 50, "duration_h": 2},
            ],
            "parameters": {"note": "x", "n": 3, "share": 0.25, "flag": True},
        }
    )
    canonical = (
        '{"base_case":{"alias":"champion","model_name":"pgdt-estimate","weather_year":2024},"modifications":['
        '{"size_kw":120.5,"station_id":"TEPCO/A_1","type":"add_pv"},'
        '{"profile":"flat","size_kw":40,"station_id":"kanto-1","type":"add_load"},'
        '{"duration_h":2,"power_kw":50,"round_trip_efficiency":1,"station_id":"kanto-1","type":"add_storage"}],'
        '"parameters":{"flag":true,"n":3,"note":"x","share":0.25}}'
    )
    assert canonical_json(spec) == canonical.encode()
    assert spec_hash(spec) == hashlib.sha256(canonical.encode()).hexdigest()
