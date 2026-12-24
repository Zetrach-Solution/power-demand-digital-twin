"""The base case a modification reads, and the delta it returns.

`BaseCase` is a frozen dataclass of numpy arrays, validated when it is built: one station, `HOURS` hourly values of net flow, demand and PV,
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
from datetime import date
from types import MappingProxyType
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from pddt_scenarios.limits import PUBLISHED_WEATHER_YEAR, SIZE_KW_MAX

HOURS = 24 * (date(PUBLISHED_WEATHER_YEAR + 1, 4, 1) - date(PUBLISHED_WEATHER_YEAR, 4, 1)).days
"""Hours in a base case's year, the published weather year's (April to March), from the calendar: 8,784 when it holds 29 February.
The package may not import `dt`, so this is `dt.core.fiscal_calendar.fiscal_year_hours` restated; a test holds the two equal."""

Series = NDArray[np.float64]

OPERATING_MARGIN = 0.9
"""UK Power Networks' default operating margin: a flow beyond 90 percent of the operating capacity is curtailed (D1) or an overload (D2)."""


def _series(name: str, values: ArrayLike) -> Series:
    """A read-only float64 copy of `values`, checked to be `HOURS` finite numbers."""
    a = np.array(values, dtype=np.float64)
    if a.shape != (HOURS,):
        raise ValueError(f"{name}: expected {HOURS} hourly values, got shape {a.shape}")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{name}: every hour must be a finite number")
    a.setflags(write=False)
    return a


@dataclass(frozen=True, eq=False)
class AreaPrice:
    """The JEPX day-ahead price of a station's price area for one fiscal year, in yen per kWh, one value per hour of the base case's
    year from 1 April 00:00 JST: the curve an arbitrage store with none of its own trades (`engine._priced`)."""

    price_area: str
    fiscal_year: int
    yen_per_kwh: Series

    def __post_init__(self) -> None:
        if not self.price_area:
            raise ValueError("price_area: must not be empty")
        object.__setattr__(self, "yen_per_kwh", _series("yen_per_kwh", self.yen_per_kwh))


@dataclass(frozen=True, eq=False)
class BaseCase:
    """One station's base case: `HOURS` hours of net flow, demand and PV in kW, and the operating capacity in kVA.

    `pv_curtailed_kw` is the added PV curtailed in each hour by the modifications already applied to this frame (`apply_delta`), zero in a
    base case: never read from the lake, and not part of `equals`. Only D3's `capture` mode reads it.

    `area_price` is the station's area price (`AreaPrice`), attached by the job only where an arbitrage store needs it, and None otherwise
    or where JEPX prices no area of the station (Okinawa); not part of `equals`."""

    station_id: str
    net_flow_kw: Series
    demand_kw: Series
    pv_kw: Series
    capacity_kva: float
    pv_curtailed_kw: Series = field(default_factory=lambda: np.zeros(HOURS))
    area_price: AreaPrice | None = None

    def __post_init__(self) -> None:
        if not self.station_id:
            raise ValueError("station_id: must not be empty")
        for name in ("net_flow_kw", "demand_kw", "pv_kw", "pv_curtailed_kw"):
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
    the net flow, demand or PV, so `is_empty` does not read them; `apply_delta` carries `pv_curtailed_kw` into the frame's own.

    The storage operating profile, zero where no storage is added: `storage_kw`, the added storage's flow from the grid in kW (charge
    positive, discharge negative), and `storage_soc_kwh`, the energy it holds at the end of each hour in kWh (D3). The store's flow is
    already in the change of net flow, so `is_empty` and `apply_delta` do not read them either.
    """

    station_id: str
    net_flow_kw: Series
    demand_kw: Series
    pv_kw: Series
    kpis: Mapping[str, float] = field(default_factory=dict)
    pv_curtailed_kw: Series = field(default_factory=lambda: np.zeros(HOURS))
    load_curtailed_kw: Series = field(default_factory=lambda: np.zeros(HOURS))
    storage_kw: Series = field(default_factory=lambda: np.zeros(HOURS))
    storage_soc_kwh: Series = field(default_factory=lambda: np.zeros(HOURS))

    def __post_init__(self) -> None:
        for name in (
            "net_flow_kw",
            "demand_kw",
            "pv_kw",
            "pv_curtailed_kw",
            "load_curtailed_kw",
            "storage_kw",
            "storage_soc_kwh",
        ):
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


Side = Literal["pv", "load"]
"""The side a size is added on: `pv` moves the flow towards reverse (D1), `load` towards forward (D2)."""


def firm_size(frame: BaseCase, shape: Series, side: Side) -> float:
    """The firm size in kW: the largest size of `shape` (1 kW at its peak) that the operating margin never binds on `frame`.

    With `L = frame.limit_kw` and `net` the frame's net flow, `min((net + L) / shape)` on the `pv` side and `min((L - net) / shape)` on the
    `load` side, over the hours the shape is above zero; floored at 0 and capped at `limits.SIZE_KW_MAX`, the cap when the shape is never
    above zero. D1 and D2 report it as `firm_size_kw`; the storage-backed firm size (`sizing`) starts from it."""
    net, limit = frame.net_flow_kw, frame.limit_kw
    adds = shape > 0
    if not np.any(adds):
        return SIZE_KW_MAX
    room = net[adds] + limit if side == "pv" else limit - net[adds]
    # An hour of a vanishing share of the peak bounds nothing: its quotient overflows to infinity.
    with np.errstate(over="ignore"):
        firm = float(np.min(room / shape[adds]))
    return min(max(firm, 0.0), SIZE_KW_MAX)


def apply_delta(base_case: BaseCase, delta: Delta) -> BaseCase:
    """The scenario's hourly frame: the base case plus the delta, hour by hour, its curtailed PV included. The capacity is unchanged."""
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
        pv_curtailed_kw=base_case.pv_curtailed_kw + delta.pv_curtailed_kw,
        area_price=base_case.area_price,
    )
