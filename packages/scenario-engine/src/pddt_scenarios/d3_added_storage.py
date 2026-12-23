"""D3, added storage (decision 0081 point 1): add a battery at a station, dispatched by a stated rule, and report its effect on the flow.

The size is the power in kW, the most the store charges or discharges in an hour, at a stated duration in hours: the energy capacity is
`power_kw * duration_h` kWh. The round-trip efficiency counts all of the loss on charge: an hour that charges `c` kW from the grid adds
`efficiency * c` kWh to the store, and an hour that discharges `d` kW takes `d` kWh from it.

The dispatch is a rule-based screening dispatch, not an optimisation, in one of two modes, the spec's `dispatch`:

- `reverse_flow`, the default (`dispatch`): charge from export, discharge to serve load, as below;
- `peak_shave` (`peak_shave`): discharge the forward flow above the operating margin and recharge from the grid below it, the rule the
  storage sizing hint (`pddt_scenarios.sizing`) sizes its store by.

Reverse-flow dispatch. The store is a stack of layers of power: the layer at depth `x` kW, for every `x` from 0 up to `power`, is a store of its own at the same duration and efficiency
that serves only the part of the flow deeper than `x`. Hour by hour, in order, with `net` and `pv` the frame's net flow and PV in kW:

- every layer is empty at hour 0;
- in an hour whose net flow is below zero, every layer shallower than the export (`x < -net`) charges at its full power, or by what fills
  it; so the store charges at most `min(power, -net)` kW, which lifts the reverse flow towards zero and never past it;
- in an hour whose PV is zero and whose net flow is above zero, every layer shallower than the import (`x < net`) discharges at its full
  power, or what it holds; so the store discharges at most `min(power, net)` kW and never creates reverse flow;
- energy left at the end of the year stays stored.

Why layers. A layer's state depends only on its depth and the frame, never on the store's power, so a larger power at the same duration
and efficiency keeps every layer of the smaller one and adds deeper ones: in every hour it charges at least as much. It discharges only in
hours without PV, where a PV added after it produces nothing, so in every hour that PV produces it finds a net flow at least as high, and
decision 0081's property (a larger store never raises curtailed energy) holds by construction. One greedy store, charging by
`min(power, -net, room / efficiency)`, does not have it: a larger store can be fuller than a smaller one at the hour that matters. The price
is that a layer with room does not charge from export shallower than its depth, so the store can charge less than a greedy one would.
Layers between two consecutive depths at which the frame's flow lies behave alike, so they are computed together as one band.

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
from pddt_scenarios.limits import SIZE_KW_MAX, STATION_ID_MAX, STATION_ID_PATTERN


class AddStorage(BaseModel):
    """Add storage at one station: `power_kw` is its charge and discharge limit in kW, `duration_h` its energy capacity in hours at it,
    `dispatch` its mode, `reverse_flow` (charge from export, discharge into load) or `peak_shave` (discharge above the operating margin,
    recharge from the grid below it). The default mode is left out of the canonical JSON, so a spec without it keeps its hash."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["add_storage"] = "add_storage"
    station_id: str = Field(
        min_length=1,
        max_length=STATION_ID_MAX,
        pattern=STATION_ID_PATTERN,
        description="The station the storage is added at.",
    )
    power_kw: float = Field(
        ge=0,
        le=SIZE_KW_MAX,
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
    dispatch: Literal["reverse_flow", "peak_shave"] = Field(
        default="reverse_flow",
        exclude_if=lambda mode: mode == "reverse_flow",
        description=(
            "The dispatch mode: reverse_flow charges from export and discharges into load; peak_shave discharges the flow above "
            "the operating margin and recharges from the grid below it."
        ),
    )

    @property
    def energy_capacity_kwh(self) -> float:
        """The energy capacity in kWh: the power times the duration."""
        return self.power_kw * self.duration_h


def dispatch(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series]:
    """The store's hourly flow from the grid in kW (charge positive, discharge negative) and its state of charge in kWh at the end of
    each hour, by the module's reverse-flow dispatch on `frame`."""
    power = spec.power_kw
    hours = spec.duration_h
    efficiency = spec.round_trip_efficiency
    capacity = spec.energy_capacity_kwh
    net = frame.net_flow_kw
    # The depth of the flow an hour offers the store: its export, or its import in an hour without PV; 0 in any other hour.
    depth = np.where(net < 0, -net, np.where((net > 0) & (frame.pv_kw == 0), net, 0.0))
    # The bands: from 0 and from each depth below the power, up to the next one; the top band ends at the power.
    lower = np.unique(np.concatenate(([0.0], depth[(depth > 0) & (depth < power)])))
    width = np.diff(np.append(lower, power))
    # The number of bands shallower than the hour's depth, which are the bands that act in it; none at all for a store of no power.
    served = np.searchsorted(lower, depth, side="left") * (power > 0)
    # Each band's energy in hours at the band's own power, so it is the same in a store of any power.
    held = np.zeros_like(lower)
    flow = np.zeros_like(net)
    soc = np.zeros_like(net)
    stored = 0.0
    for h in np.flatnonzero(served):
        k = int(served[h])
        if net[h] < 0:
            share = np.minimum(1.0, (hours - held[:k]) / efficiency)
            held[:k] = np.minimum(hours, held[:k] + efficiency * share)
        else:
            share = np.minimum(1.0, held[:k])
            held[:k] -= share
        # A running sum, not numpy's pairwise one: over a larger store's bands it is never below a smaller store's, even in floating point.
        total = float(np.cumsum(width[:k] * share)[-1])
        if net[h] < 0:
            charge = min(total, float(-net[h]), power)
            stored = min(capacity, stored + efficiency * charge)
            flow[h] = charge
        else:
            discharge = min(total, float(net[h]), power, stored)
            stored = max(0.0, stored - discharge)
            flow[h] = -discharge
        soc[h] = stored
    # An hour the store does not act in keeps the state of charge of the last hour it did.
    acted = np.maximum.accumulate(np.where(served > 0, np.arange(len(net)), 0))
    return flow, soc[acted]


def peak_shave(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series]:
    """The store's hourly flow from the grid in kW (charge positive, discharge negative) and its state of charge in kWh at the end of
    each hour, by peak-shaving dispatch on `frame`: the storage sizing hint's rule (`pddt_scenarios.sizing`) with a finite store.

    With `L = frame.limit_kw`, `net` the frame's net flow in kW, the excess `e = max(0, net - L)` and the room `r = max(0, L - net)`:

    - an hour with `e > 0` discharges `min(e, power, stored)`, so it never pushes the flow below `L`, nor into reverse flow;
    - every other hour charges `min(power, r, room / efficiency)` from the grid and keeps `efficiency` of it (all of the loss counted on
      charge), so it never lifts the flow above `L`;
    - the year repeats: the store starts the year full, runs it twice, and the second year is kept. The state in every hour is monotone
      in the starting state, so it never falls below the hint's own periodic dispatch, and a store of the hint's sizes keeps every hour
      at or under `L` within rounding.
    """
    power = spec.power_kw
    efficiency = spec.round_trip_efficiency
    capacity = spec.energy_capacity_kwh
    net = frame.net_flow_kw
    limit = frame.limit_kw
    excess = np.maximum(0.0, net - limit).tolist()
    room = np.maximum(0.0, limit - net)
    # A room whose sum with the flow rounds above the margin is trimmed by the last digit, so no charge makes an overload hour.
    over = (net + room > limit) & (room > 0)
    while over.any():
        room[over] = np.nextafter(room[over], 0.0)
        over = (net + room > limit) & (room > 0)
    flow = np.zeros_like(net)
    soc = np.zeros_like(net)
    stored = capacity
    for _ in range(2):
        for h, (e, r) in enumerate(zip(excess, room.tolist(), strict=True)):
            if e > 0:
                discharge = min(e, power, stored)
                stored = max(0.0, stored - discharge)
                flow[h] = -discharge
            else:
                flow[h] = min(power, r, (capacity - stored) / efficiency)
                # The state by the uncapped charge, capped at full: monotone in the state before it, in floating point too.
                stored = min(capacity, stored + efficiency * min(power, r))
            soc[h] = stored
    return flow, soc


def apply(base_case: BaseCase, spec: AddStorage) -> Delta:
    """The delta of adding `spec.power_kw` kW of storage for `spec.duration_h` hours at the base case's station, dispatched by
    `spec.dispatch`: `dispatch` for `reverse_flow`, `peak_shave` for `peak_shave`; the KPIs are the same in both modes.

    The delta's series, in kW per hour: net flow changes by the store's flow (plus for charging, minus for discharging), demand and PV are
    unchanged. Its storage operating profile is the dispatch's own: `storage_kw` the store's flow, `storage_soc_kwh` its state of charge.
    Its KPIs:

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
    flow, soc = (peak_shave if spec.dispatch == "peak_shave" else dispatch)(base_case, spec)
    zero = np.zeros_like(flow)
    delta = Delta(base_case.station_id, flow, zero, zero, storage_kw=flow, storage_soc_kwh=soc)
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


MODIFICATION_TYPE = ModificationType(model=AddStorage, apply=apply, size_field="power_kw")
"""The entry point `add_storage` of the group `pddt.scenarios`."""
