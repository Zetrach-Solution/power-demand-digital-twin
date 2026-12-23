"""D2, added load (decision 0081 point 7): add a load at a station, firm or flexible, and report forward overload hours and energy.

The size is in kW, the added load's highest hourly value in the year. The profile is one of three:

- `flat`: the added load is `size_kw` in every hour;
- `demand`: the base case's own demand shape, normalised as D1 normalises PV: the base case's demand divided by its peak hour, times the
  size, so the added load in hour h is `size_kw * max(demand_kw[h], 0) / max(demand_kw)` kW. An hour of negative demand adds nothing;
- `custom`: the developer's own hourly shape, `shape_kw`, one value per hour of the spec's weather year from its first hour, normalised to
  its own peak hour as NREL REopt's `loads_kw` is to a stated peak: the added load in hour h is `size_kw * shape_kw[h] / max(shape_kw)`
  kW. So the size stays the peak, and the shape's own scale (kW, MW or a fraction) does not matter.

An added load is demand, so it raises the demand and the net flow by the same amount in every hour and leaves PV unchanged. The overload
is the forward net flow above the operating margin, 90 percent of the operating capacity (`OPERATING_MARGIN`, the limit D1 curtails reverse
flow against): an hour is an overload hour when its net flow towards the load exceeds the margin, and the overload energy is the excess
summed over the hours.

The connection is one of two:

- `firm` (the default): the load is never curtailed, so it adds whatever overload it causes;
- `flexible`: a non-firm connection under active network management, curtailed last in, first out against the margin, as D1 curtails an
  added PV (UK Power Networks, *Curtailment Assessment: Methodology and Assumptions*, May 2024), mirrored to forward flow. Forward flow
  beyond the margin that the frame already has is not the added load's to curtail: in such an hour all of the added load is curtailed and
  the frame's flow stands. In each hour, with `net` the frame's net flow, `added` the added load and `limit` the margin, all in kW:

      scenario net flow = min(net + added, max(net, limit))
      curtailed         = min(added, max(0, net + added - limit))

A flexible load may name its non-firm share (`non_firm_share`, above 0 and at most 1, default 1): the part of it that may be curtailed in
any hour, as a partially firm connection offer has a firm part and a non-firm part. The rest is never curtailed, so in each hour

      curtailed         = min(share * added, max(0, net + added - limit))

and the share of 1 is the rule above. A firm load names no share.

Either way the part reports its firm size: the largest size of its profile that adds to no hour above the margin on this frame, so a
flexible load of that size is never curtailed; and the non-firm share it needs, the least share at which it adds no overload hour,
`1 - firm_size_kw / size_kw` clipped to 0 to 1. The profile scales the load and its non-firm part alike, so the one figure holds for every
profile.

A screening delta against the base case, not a connection study, a utility's capacity assessment or a utility's flexible connection offer.
The operating capacity in kVA is compared with flows in kW at unity power factor.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pddt_scenarios.base_case import BaseCase, Delta, Series, apply_delta, firm_size, flow_kpis
from pddt_scenarios.contract import ModificationType
from pddt_scenarios.limits import SHAPE_HOURS_MAX, SIZE_KW_MAX, STATION_ID_MAX, STATION_ID_PATTERN

ShapeValue = Annotated[float, Field(ge=0, le=SIZE_KW_MAX, allow_inf_nan=False)]


class AddLoad(BaseModel):
    """Add a load at one station: `size_kw` is its peak hourly value in kW, flat, shaped by the base case's own demand or by the
    developer's own hourly shape."""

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
    profile: Literal["flat", "demand", "custom"] = Field(
        default="flat",
        description=(
            "flat: the size in every hour; demand: the base case's demand divided by its peak hour, times the size; custom: shape_kw "
            "divided by its peak hour, times the size."
        ),
    )
    shape_kw: list[ShapeValue] | None = Field(
        default=None,
        max_length=SHAPE_HOURS_MAX,
        exclude_if=lambda shape: shape is None,
        description=(
            "With the custom profile only, and required with it: the load's own shape, one value per hour of the weather year's fiscal "
            "year from its first hour, in any unit; normalised to its peak hour, so size_kw stays the peak."
        ),
    )
    connection: Literal["firm", "flexible"] = Field(
        default="firm",
        exclude_if=lambda connection: connection == "firm",
        description=(
            "firm: the load is never curtailed; flexible: a non-firm connection, curtailed last in, first out where it would take the "
            "forward flow above the operating margin."
        ),
    )
    non_firm_share: float = Field(
        default=1.0,
        gt=0,
        le=1,
        allow_inf_nan=False,
        exclude_if=lambda share: share == 1.0,
        description=(
            "With a flexible connection, the share of the load that may be curtailed in any hour, a fraction; the rest is firm. "
            "1, the default, may curtail all of it."
        ),
    )

    @model_validator(mode="after")
    def _a_share_only_when_flexible(self) -> Self:
        if self.non_firm_share < 1 and self.connection == "firm":
            raise ValueError(
                "a non-firm share under 1 needs a flexible connection: a firm load is never curtailed"
            )
        return self

    @model_validator(mode="after")
    def _a_shape_exactly_with_the_custom_profile(self) -> Self:
        if self.profile != "custom":
            if self.shape_kw is not None:
                raise ValueError(
                    f"shape_kw is the custom profile's: the {self.profile} profile takes none"
                )
        elif self.shape_kw is None:
            raise ValueError(
                "the custom profile needs shape_kw, the load's value in each hour of the year"
            )
        elif self.size_kw > 0 and max(self.shape_kw, default=0.0) <= 0:
            raise ValueError(
                "shape_kw is never above zero, so there is no profile to shape the added load"
            )
        return self


def load_shape(base_case: BaseCase, spec: AddLoad) -> Series:
    """The added load of 1 kW peak in each hour, by the spec's profile.

    Raises ValueError when the profile is the demand's and the base case's demand is never above zero, unless the size is 0; and when
    the profile is custom and its shape has not one value for each of the base case's hours."""
    demand = base_case.demand_kw
    if spec.profile == "flat":
        return np.ones_like(demand)
    if spec.profile == "custom":
        shape = np.asarray(spec.shape_kw, dtype=np.float64)
        if shape.shape != demand.shape:
            raise ValueError(
                f"station {base_case.station_id!r}: the custom profile has {shape.size} hours, the base case {demand.size}"
            )
        top = float(shape.max())
        return shape / top if top > 0 else np.zeros_like(demand)
    peak = float(demand.max())
    if peak > 0:
        return np.maximum(demand, 0.0) / peak
    if spec.size_kw > 0:
        raise ValueError(
            f"station {base_case.station_id!r}: the base case's demand is never above zero, so there is no profile to shape added load"
        )
    return np.zeros_like(demand)


def apply(base_case: BaseCase, spec: AddLoad) -> Delta:
    """The delta of adding a `spec.size_kw` kW load at the base case's station.

    The delta's series, in kW per hour: net flow and demand rise by the added load less what is curtailed, PV is unchanged. Its
    curtailment profile, `load_curtailed_kw`, is the added load curtailed in each hour, zero with a firm connection. Its KPIs:

    - `overload_hours_base`, `overload_hours`: hours whose net flow towards the load is above the operating margin, in the base case and in
      the scenario (a count of hours);
    - `overload_energy_kwh_base`, `overload_energy_kwh`: the net flow above the operating margin summed over the hours, in the base case and
      in the scenario, in kWh;
    - `added_energy_kwh`: the added load's energy before curtailment, in kWh;
    - `firm_size_kw`: the largest size of this part's profile that adds to no hour above the operating margin on this frame, in kW, floored
      at 0 and capped at `limits.SIZE_KW_MAX` (the cap when the profile adds to no hour);
    - `non_firm_share_needed`: the least non-firm share at which a flexible load of this size and profile adds no overload hour,
      `1 - firm_size_kw / size_kw` clipped to 0 to 1, a fraction (0 when the size is 0);

    and with a flexible connection, never under D1's `curtailed_energy_kwh`, which is generation's:

    - `load_curtailed_hours`: hours in which part of the added load is curtailed (a count of hours);
    - `load_curtailed_energy_kwh`: the added load's energy curtailed against the operating margin, at most its non-firm share, in kWh;
    - `load_curtailed_share`: that energy over `added_energy_kwh`, a fraction (0 when nothing is added).

    Raises ValueError when the spec names another station, shapes a load by a base case's demand that is never above zero, or by a
    custom profile whose length is not the base case's hours.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    shape = load_shape(base_case, spec)
    added = spec.size_kw * shape
    net = base_case.net_flow_kw
    limit = base_case.limit_kw
    flexible = spec.connection == "flexible"
    curtailed = (
        np.minimum(spec.non_firm_share * added, np.maximum(0.0, net + added - limit))
        if flexible
        else np.zeros_like(added)
    )
    served = added - curtailed

    delta = Delta(base_case.station_id, served, served, np.zeros_like(added))
    before = flow_kpis(base_case)
    after = flow_kpis(apply_delta(base_case, delta))
    added_energy = float(added.sum())
    firm = firm_size(base_case, shape, "load")
    kpis = {
        "overload_hours_base": before["overload_hours"],
        "overload_hours": after["overload_hours"],
        "overload_energy_kwh_base": before["overload_energy_kwh"],
        "overload_energy_kwh": after["overload_energy_kwh"],
        "added_energy_kwh": added_energy,
        "firm_size_kw": firm,
        "non_firm_share_needed": (
            min(max(1.0 - firm / spec.size_kw, 0.0), 1.0) if spec.size_kw > 0 else 0.0
        ),
    }
    if flexible:
        energy = float(curtailed.sum())
        kpis |= {
            "load_curtailed_hours": float(np.count_nonzero(curtailed > 0)),
            "load_curtailed_energy_kwh": energy,
            "load_curtailed_share": energy / added_energy if added_energy > 0 else 0.0,
        }
    return replace(delta, kpis=kpis, load_curtailed_kw=curtailed)


MODIFICATION_TYPE = ModificationType(model=AddLoad, apply=apply, size_field="size_kw")
"""The entry point `add_load` of the group `pddt.scenarios`."""
