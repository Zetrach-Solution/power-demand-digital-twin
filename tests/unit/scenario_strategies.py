"""Hypothesis strategies for synthetic base cases and for scenario specs. Synthetic series only: no warehouse, no measured flows.

The spec strategies stay inside the bounds of `pddt_scenarios.limits`, so every spec they draw validates; the tests of the bounds draw
outside them on purpose.
"""

from __future__ import annotations

import string

import numpy as np
from hypothesis import strategies as st

from pddt_scenarios.base_case import HOURS, BaseCase
from pddt_scenarios.d1_added_pv import AddPV
from pddt_scenarios.d2_added_load import AddLoad
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.spec import (
    I_JSON_INT,
    MODEL_NAME_MAX,
    PARAMETER_NAME_MAX,
    PARAMETER_TEXT_MAX,
    PARAMETERS_MAX,
    SIZE_KW_MAX,
    STATION_ID_MAX,
    BaseCaseRef,
    ScenarioSpec,
)

DAYS = HOURS // 24

_ID_CHARS = string.ascii_letters + string.digits + "_-"
_NAME_CHARS = string.ascii_letters + string.digits + "._-"
_id_part = st.text(alphabet=_ID_CHARS, min_size=1, max_size=(STATION_ID_MAX - 1) // 2)
station_ids = st.one_of(
    st.text(alphabet=_ID_CHARS, min_size=1, max_size=STATION_ID_MAX),
    st.builds(lambda a, b: f"{a}/{b}", _id_part, _id_part),
)
"""A station identifier inside the bounds: a register id, or a register key `<utility>/<id>`."""

model_names = st.builds(
    lambda first, rest: first + rest,
    st.sampled_from(string.ascii_letters + string.digits),
    st.text(alphabet=_NAME_CHARS, max_size=MODEL_NAME_MAX - 1),
)
kilowatts = st.floats(min_value=0, max_value=SIZE_KW_MAX, allow_nan=False, allow_infinity=False)
parameters = st.dictionaries(
    st.builds(
        lambda first, rest: first + rest,
        st.sampled_from(string.ascii_letters),
        st.text(alphabet=_NAME_CHARS, max_size=PARAMETER_NAME_MAX - 1),
    ),
    st.one_of(
        st.booleans(),
        st.integers(-I_JSON_INT, I_JSON_INT),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(
            alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]),
            max_size=PARAMETER_TEXT_MAX,
        ),
    ),
    max_size=PARAMETERS_MAX,
)
modifications = st.one_of(
    st.builds(AddPV, station_id=station_ids, size_kw=kilowatts),
    st.builds(
        AddLoad,
        station_id=station_ids,
        size_kw=kilowatts,
        profile=st.sampled_from(["flat", "demand"]),
    ),
    st.builds(
        AddStorage,
        station_id=station_ids,
        power_kw=kilowatts,
        duration_h=st.floats(min_value=0, max_value=24, exclude_min=True, allow_nan=False),
        round_trip_efficiency=st.floats(
            min_value=0, max_value=1, exclude_min=True, allow_nan=False
        ),
    ),
)
specs = st.builds(
    ScenarioSpec,
    base_case=st.builds(BaseCaseRef, model_name=model_names, weather_year=st.integers(1940, 2100)),
    modifications=st.lists(modifications, max_size=6),
    parameters=parameters,
)
"""A scenario spec inside every bound: small lists of every installed modification type, at the longest names and largest sizes too."""

_kw = st.floats(min_value=0, max_value=5_000, allow_nan=False, allow_infinity=False)


def tile_day(day: list[float]) -> np.ndarray:
    """A 24-hour day repeated over the 365 days of the base case's year."""
    return np.tile(np.asarray(day, dtype=np.float64), DAYS)


@st.composite
def base_cases(draw: st.DrawFn, station_id: str = "S1") -> BaseCase:
    """A station's year: a drawn daily shape of demand and PV, scaled day by day by seeded factors, and a drawn capacity.

    The daily shapes keep a drawn example small for Hypothesis to shrink; the seeded day factors make the 365 days differ.
    PV has at least one hour above zero, so added PV has a profile.
    """
    demand_day = draw(st.lists(_kw, min_size=24, max_size=24))
    pv_day = draw(st.lists(_kw, min_size=24, max_size=24).filter(lambda d: max(d) > 0))
    seed = draw(st.integers(min_value=0, max_value=2**32 - 1))
    capacity = draw(st.floats(min_value=1, max_value=20_000, allow_nan=False, allow_infinity=False))
    rng = np.random.default_rng(seed)
    demand = tile_day(demand_day) * np.repeat(rng.uniform(0.5, 1.5, DAYS), 24)
    pv = tile_day(pv_day) * np.repeat(rng.uniform(0.0, 1.2, DAYS), 24)
    return BaseCase(station_id, demand - pv, demand, pv, capacity)
