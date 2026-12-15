"""Hypothesis strategies for synthetic base cases. Synthetic series only: no warehouse, no measured flows."""

from __future__ import annotations

import numpy as np
from hypothesis import strategies as st

from pddt_scenarios.base_case import HOURS, BaseCase

DAYS = HOURS // 24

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
