"""The modification-type contract: discovery through the entry-point group, and the empty-delta identity of every type (decision 0081 point 1)."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pytest
from hypothesis import given
from pydantic import BaseModel

from pddt_scenarios.base_case import HOURS, BaseCase, Delta, apply_delta
from pddt_scenarios.contract import ModificationType, apply_modification, modification_types
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from tests.unit.scenario_strategies import base_cases

# Each registered type's empty modification at a station: the one that changes nothing. A new type adds its row here, or the first test fails.
EMPTY: dict[str, Callable[[str], BaseModel]] = {
    "add_pv": lambda station: AddPV(station_id=station, size_kw=0),
    "add_load": lambda station: AddLoad(station_id=station, size_kw=0, profile="demand"),
    "add_storage": lambda station: AddStorage(station_id=station, power_kw=0, duration_h=4),
}


def test_every_registered_type_has_an_empty_modification_here():
    assert set(modification_types()) == set(EMPTY)


def test_the_types_are_found_through_the_entry_point_group():
    types = modification_types()
    assert "add_pv" in types
    mt = types["add_pv"]
    assert isinstance(mt, ModificationType) and mt.model is AddPV and mt.name == "add_pv"


def test_each_types_size_field_is_a_field_of_its_model_and_storage_scales_its_power():
    types = modification_types()
    assert {n: t.size_field for n, t in types.items()} == {
        "add_load": "size_kw",
        "add_pv": "size_kw",
        "add_storage": "power_kw",
    }
    assert all(t.size_field in t.model.model_fields for t in types.values())
    assert ModificationType(model=AddPV, apply=lambda b, m: Delta.empty(b)).size_field is None


@given(base_cases())
def test_the_empty_delta_reproduces_the_base_case_exactly(base: BaseCase):
    assert apply_delta(base, Delta.empty(base)).equals(base)


@given(base_cases())
def test_every_types_empty_modification_gives_the_empty_delta(base: BaseCase):
    for name, empty in EMPTY.items():
        delta = apply_modification(base, empty(base.station_id))
        assert delta.is_empty(), name
        assert apply_delta(base, delta).equals(base), name


def _flat(station: str) -> BaseCase:
    return BaseCase(station, np.zeros(HOURS), np.zeros(HOURS), np.zeros(HOURS), 100)


def test_a_delta_for_another_station_is_refused():
    with pytest.raises(ValueError, match="S2"):
        apply_delta(_flat("S1"), Delta.empty(_flat("S2")))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"net_flow_kw": np.zeros(HOURS - 1)}, "8760 hourly values"),
        ({"demand_kw": np.full(HOURS, np.nan)}, "finite"),
        ({"pv_kw": np.full(HOURS, -1.0)}, "never negative"),
        ({"capacity_kva": 0}, "positive"),
        ({"station_id": ""}, "station_id"),
    ],
)
def test_a_base_case_is_checked_when_it_is_built(change: dict[str, object], message: str):
    fields: dict[str, object] = {
        "station_id": "S1",
        "net_flow_kw": np.zeros(HOURS),
        "demand_kw": np.zeros(HOURS),
        "pv_kw": np.zeros(HOURS),
        "capacity_kva": 100,
    } | change
    with pytest.raises(ValueError, match=message):
        BaseCase(**fields)


def test_a_base_case_is_a_read_only_copy():
    pv = np.ones(HOURS)
    base = BaseCase("S1", np.zeros(HOURS), np.zeros(HOURS), pv, 100)
    pv[0] = 5.0
    assert base.pv_kw[0] == 1.0
    with pytest.raises(ValueError, match="read-only"):
        base.pv_kw[0] = 5.0
