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

OPERATING_MARGIN = 0.9
"""UK Power Networks' default operating margin: a flow beyond 90 percent of the operating capacity is curtailed (D1) or an overload (D2)."""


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

    @property
    def limit_kw(self) -> float:
        """The operating margin's flow in kW, either way: `OPERATING_MARGIN` times the operating capacity, at unity power factor."""
        return OPERATING_MARGIN * self.capacity_kva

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

    The curtailment profiles, in kW per hour, zero where nothing is curtailed: `pv_curtailed_kw`, what curtailment takes of an added PV
    (D1), and `load_curtailed_kw`, of a flexible added load (D2). They are what the change of PV and of demand leave out, not a change of
    the frame, so `is_empty` and `apply_delta` do not read them.
    """

    station_id: str
    net_flow_kw: Series
    demand_kw: Series
    pv_kw: Series
    kpis: Mapping[str, float] = field(default_factory=dict)
    pv_curtailed_kw: Series = field(default_factory=lambda: np.zeros(HOURS))
    load_curtailed_kw: Series = field(default_factory=lambda: np.zeros(HOURS))

    def __post_init__(self) -> None:
        for name in ("net_flow_kw", "demand_kw", "pv_kw", "pv_curtailed_kw", "load_curtailed_kw"):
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


def flow_kpis(frame: BaseCase) -> dict[str, float]:
    """The flow KPIs of one hourly frame, a base case or a scenario:

    - `reverse_flow_hours`: hours whose net flow is below zero (a count of hours);
    - `overload_hours`: hours whose forward net flow is above the operating margin, `limit_kw` (a count of hours);
    - `overload_energy_kwh`: the forward net flow above the operating margin, summed over the hours, in kWh.
    """
    net = frame.net_flow_kw
    above = np.maximum(0.0, net - frame.limit_kw)
    return {
        "reverse_flow_hours": float(np.count_nonzero(net < 0)),
        "overload_hours": float(np.count_nonzero(above > 0)),
        "overload_energy_kwh": float(above.sum()),
    }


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
