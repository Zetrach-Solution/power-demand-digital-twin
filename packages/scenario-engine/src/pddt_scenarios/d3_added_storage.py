"""D3, added storage (decision 0081 point 1): add a battery at a station, dispatched by a stated rule, and report its effect on the flow.

The size is the power in kW, the most the store charges or discharges in an hour, at a stated duration in hours: the energy capacity is
`power_kw * duration_h` kWh. The round-trip efficiency counts all of the loss on charge: an hour that charges `c` kW from the grid adds
`efficiency * c` kWh to the store, and an hour that discharges `d` kW takes `d` kWh from it.

The dispatch is a rule-based screening dispatch, not an optimisation: charge from export, discharge to serve load. Hour by hour, in order,
with `net` and `pv` the frame's net flow and PV, `soc` the energy in the store at the end of the hour before and `capacity` the energy
capacity, all in kW or kWh:

- the store is empty at hour 0;
- it charges only in an hour whose net flow is below zero, by `min(power, -net, (capacity - soc) / efficiency)` kW, so charging lifts the
  reverse flow towards zero and never past it;
- it discharges only in an hour whose PV is zero and whose net flow is above zero, by `min(power, net, soc)` kW, so it never creates
  reverse flow;
- energy left at the end of the year stays stored.

The store's flow from the grid, charge minus discharge, is added to the net flow; demand and PV are unchanged. The store is never curtailed.

A screening delta against the base case, not a connection study, a dispatch optimisation or a degradation model.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from pddt_scenarios.base_case import BaseCase, Delta, Series, apply_delta, flow_kpis
from pddt_scenarios.contract import ModificationType


class AddStorage(BaseModel):
    """Add storage at one station: `power_kw` is its charge and discharge limit in kW, `duration_h` its energy capacity in hours at it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["add_storage"] = "add_storage"
    station_id: str = Field(min_length=1, description="The station the storage is added at.")
    power_kw: float = Field(
        ge=0,
        allow_inf_nan=False,
        description="The most the store charges or discharges in an hour, in kW; 0 adds nothing.",
    )
    duration_h: float = Field(
        gt=0,
        le=24,
        allow_inf_nan=False,
        description="Hours at full power: the energy capacity is power_kw * duration_h kWh.",
    )
    round_trip_efficiency: float = Field(
        default=1.0,
        gt=0,
        le=1,
        allow_inf_nan=False,
        description="The share of the energy charged that can be discharged; all of the loss is counted on charge.",
    )

    @property
    def energy_capacity_kwh(self) -> float:
        """The energy capacity in kWh: the power times the duration."""
        return self.power_kw * self.duration_h


def dispatch(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series]:
    """The store's hourly flow from the grid in kW (charge positive, discharge negative) and its state of charge in kWh at the end of
    each hour, by the module's dispatch rule on `frame`."""
    power = spec.power_kw
    capacity = spec.energy_capacity_kwh
    efficiency = spec.round_trip_efficiency
    net, pv = frame.net_flow_kw.tolist(), frame.pv_kw.tolist()
    flow = np.zeros(len(net))
    soc = np.zeros(len(net))
    stored = 0.0
    for h, (n, p) in enumerate(zip(net, pv, strict=True)):
        if n < 0:
            charge = min(power, -n, (capacity - stored) / efficiency)
            stored = min(capacity, stored + efficiency * charge)
            flow[h] = charge
        elif n > 0 and p == 0:
            discharge = min(power, n, stored)
            stored -= discharge
            flow[h] = -discharge
        soc[h] = stored
    return flow, soc


def apply(base_case: BaseCase, spec: AddStorage) -> Delta:
    """The delta of adding `spec.power_kw` kW of storage for `spec.duration_h` hours at the base case's station.

    The delta's series, in kW per hour: net flow changes by the store's flow (plus for charging, minus for discharging), demand and PV are
    unchanged. Its KPIs:

    - `reverse_flow_hours_base`, `reverse_flow_hours`, `overload_hours_base`, `overload_hours`, `overload_energy_kwh_base`,
      `overload_energy_kwh`: the flow KPIs (`base_case.flow_kpis`) of the base case and of the scenario;
    - `charged_energy_kwh`: the energy taken from the grid to charge, before the loss, in kWh;
    - `discharged_energy_kwh`: the energy the store gives back, in kWh;
    - `energy_capacity_kwh`: the store's energy capacity, in kWh.

    Raises ValueError when the spec names another station.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    flow, _ = dispatch(base_case, spec)
    zero = np.zeros_like(flow)
    delta = Delta(base_case.station_id, flow, zero, zero)
    before = flow_kpis(base_case)
    after = flow_kpis(apply_delta(base_case, delta))
    return replace(
        delta,
        kpis={f"{k}_base": v for k, v in before.items()}
        | after
        | {
            "charged_energy_kwh": float(np.maximum(flow, 0.0).sum()),
            "discharged_energy_kwh": float(np.maximum(-flow, 0.0).sum()),
            "energy_capacity_kwh": spec.energy_capacity_kwh,
        },
    )


MODIFICATION_TYPE = ModificationType(model=AddStorage, apply=apply)
"""The entry point `add_storage` of the group `pddt.scenarios`."""
