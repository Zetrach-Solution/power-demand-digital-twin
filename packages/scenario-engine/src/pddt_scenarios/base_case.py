"""The base case a modification reads, and the delta it returns.

`BaseCase` is a frozen dataclass of numpy arrays, validated when it is built: one station, 8,760 hourly values of net flow, demand and PV,
and the station's operating capacity. The series are copied and made read-only, so a modification cannot change the base case it is given.

Units and signs:

- every series is in kW, the mean power of the hour, so a series summed over its hours is energy in kWh;
- net flow is positive towards the station's load (import from the higher voltage) and negative in reverse (export towards it);
- PV is generation, never negative;
- the operating capacity is in kVA. The modification types compare it with flows in kW at unity power factor (1 kVA per kW).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np
from numpy.typing import ArrayLike, NDArray

HOURS = 8760
"""Hours in a base case's year: FY2024, April 2024 to March 2025, has no 29 February."""

Series = NDArray[np.float64]


def _series(name: str, values: ArrayLike) -> Series:
    """A read-only float64 copy of `values`, checked to be 8,760 finite numbers."""
    a = np.array(values, dtype=np.float64)
    if a.shape != (HOURS,):
        raise ValueError(f"{name}: expected {HOURS} hourly values, got shape {a.shape}")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name}: every hour must be a finite number")
    a.setflags(write=False)
    return a


@dataclass(frozen=True, eq=False)
class BaseCase:
    """One station's base case: 8,760 hours of net flow, demand and PV in kW, and the operating capacity in kVA."""

    station_id: str
    net_flow_kw: Series
    demand_kw: Series
    pv_kw: Series
    capacity_kva: float

    def __post_init__(self) -> None:
        if not self.station_id:
            raise ValueError("station_id: must not be empty")
        for name in ("net_flow_kw", "demand_kw", "pv_kw"):
            object.__setattr__(self, name, _series(name, getattr(self, name)))
        if np.any(self.pv_kw < 0):
            raise ValueError("pv_kw: PV generation is never negative")
        capacity = float(self.capacity_kva)
        if not (np.isfinite(capacity) and capacity > 0):
            raise ValueError("capacity_kva: must be a positive finite number")
        object.__setattr__(self, "capacity_kva", capacity)

    def equals(self, other: BaseCase) -> bool:
        """True when both base cases hold the same station, the same capacity and exactly the same hourly values."""
        return (
            self.station_id == other.station_id
            and self.capacity_kva == other.capacity_kva
            and all(
                np.array_equal(getattr(self, s), getattr(other, s))
                for s in ("net_flow_kw", "demand_kw", "pv_kw")
            )
        )


@dataclass(frozen=True, eq=False)
class Delta:
    """What a modification changes at one station: the hourly change of net flow, demand and PV in kW, and the modification's KPIs.

    `kpis` maps a KPI's name to its value; each modification type documents its KPIs and their units.
    """

    station_id: str
    net_flow_kw: Series
    demand_kw: Series
    pv_kw: Series
    kpis: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("net_flow_kw", "demand_kw", "pv_kw"):
            object.__setattr__(self, name, _series(name, getattr(self, name)))
        object.__setattr__(self, "kpis", MappingProxyType(dict(self.kpis)))

    @classmethod
    def empty(cls, base_case: BaseCase) -> Delta:
        """The empty scenario delta at the base case's station: every hour unchanged, no KPIs."""
        zero = np.zeros(HOURS)
        return cls(base_case.station_id, zero, zero, zero)

    def is_empty(self) -> bool:
        """True when no hour of any series changes."""
        return not any(np.any(getattr(self, s)) for s in ("net_flow_kw", "demand_kw", "pv_kw"))


def apply_delta(base_case: BaseCase, delta: Delta) -> BaseCase:
    """The scenario's hourly frame: the base case plus the delta, hour by hour. The capacity is unchanged."""
    if delta.station_id != base_case.station_id:
        raise ValueError(
            f"the delta is for station {delta.station_id!r}, the base case for {base_case.station_id!r}"
        )
    return BaseCase(
        station_id=base_case.station_id,
        net_flow_kw=base_case.net_flow_kw + delta.net_flow_kw,
        demand_kw=base_case.demand_kw + delta.demand_kw,
        pv_kw=base_case.pv_kw + delta.pv_kw,
        capacity_kva=base_case.capacity_kva,
    )
