"""D2, added load (decision 0081 point 7): add a load at a station and report forward overload hours and energy.

The size is in kW, the added load's highest hourly value in the year. The profile is one of two:

- `flat`: the added load is `size_kw` in every hour;
- `demand`: the base case's own demand shape, normalised as D1 normalises PV: the base case's demand divided by its peak hour, times the
  size, so the added load in hour h is `size_kw * max(demand_kw[h], 0) / max(demand_kw)` kW. An hour of negative demand adds nothing.

An added load is demand, so it raises the demand and the net flow by the same amount in every hour and leaves PV unchanged. It is never
curtailed. The overload is the forward net flow above the operating margin, 90 percent of the operating capacity (`OPERATING_MARGIN`, the
limit D1 curtails reverse flow against): an hour is an overload hour when its net flow towards the load exceeds the margin, and the
overload energy is the excess summed over the hours.

A screening delta against the base case, not a connection study or a utility's capacity assessment. The operating capacity in kVA is
compared with flows in kW at unity power factor.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from pddt_scenarios.base_case import BaseCase, Delta, apply_delta, flow_kpis
from pddt_scenarios.contract import ModificationType
from pddt_scenarios.limits import SIZE_KW_MAX, STATION_ID_MAX, STATION_ID_PATTERN


class AddLoad(BaseModel):
    """Add a load at one station: `size_kw` is its peak hourly value in kW, flat or shaped by the base case's own demand."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["add_load"] = "add_load"
    station_id: str = Field(
        min_length=1,
        max_length=STATION_ID_MAX,
        pattern=STATION_ID_PATTERN,
        description="The station the load is added at.",
    )
    size_kw: float = Field(
        ge=0,
        le=SIZE_KW_MAX,
        allow_inf_nan=False,
        description="The added load's highest hourly value in the year, in kW; 0 adds nothing.",
    )
    profile: Literal["flat", "demand"] = Field(
        default="flat",
        description="flat: the size in every hour; demand: the base case's demand divided by its peak hour, times the size.",
    )


def apply(base_case: BaseCase, spec: AddLoad) -> Delta:
    """The delta of adding a `spec.size_kw` kW load at the base case's station.

    The delta's series, in kW per hour: net flow and demand rise by the added load, PV is unchanged. Its KPIs:

    - `overload_hours_base`, `overload_hours`: hours whose net flow towards the load is above the operating margin, in the base case and in
      the scenario (a count of hours);
    - `overload_energy_kwh_base`, `overload_energy_kwh`: the net flow above the operating margin summed over the hours, in the base case and
      in the scenario, in kWh;
    - `added_energy_kwh`: the added load's energy, in kWh.

    Raises ValueError when the spec names another station, or shapes a load by a base case's demand that is never above zero.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    demand = base_case.demand_kw
    peak = float(demand.max())
    if spec.profile == "flat":
        added = np.full_like(demand, spec.size_kw)
    elif peak > 0:
        added = spec.size_kw * (np.maximum(demand, 0.0) / peak)
    elif spec.size_kw > 0:
        raise ValueError(
            f"station {base_case.station_id!r}: the base case's demand is never above zero, so there is no profile to shape added load"
        )
    else:
        added = np.zeros_like(demand)

    delta = Delta(base_case.station_id, added, added, np.zeros_like(added))
    before = flow_kpis(base_case)
    after = flow_kpis(apply_delta(base_case, delta))
    return replace(
        delta,
        kpis={
            "overload_hours_base": before["overload_hours"],
            "overload_hours": after["overload_hours"],
            "overload_energy_kwh_base": before["overload_energy_kwh"],
            "overload_energy_kwh": after["overload_energy_kwh"],
            "added_energy_kwh": float(added.sum()),
        },
    )


MODIFICATION_TYPE = ModificationType(model=AddLoad, apply=apply, size_field="size_kw")
"""The entry point `add_load` of the group `pddt.scenarios`."""
