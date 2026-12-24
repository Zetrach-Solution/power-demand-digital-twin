"""D3, added storage (decision 0081 point 1): add a battery at a station, dispatched by a stated rule, and report its effect on the flow.

The size is the power in kW, the most the store charges or discharges in an hour, at a stated duration in hours: the energy capacity is
`power_kw * duration_h` kWh. The round-trip efficiency counts all of the loss on charge: an hour that charges `c` kW from the grid adds
`efficiency * c` kWh to the store, and an hour that discharges `d` kW takes `d` kWh from it.

The dispatch is a rule-based screening dispatch, not an optimisation, in one of four modes, the spec's `dispatch`:

- `reverse_flow`, the default (`dispatch`): charge from export, discharge to serve load, as below;
- `peak_shave` (`peak_shave`): discharge the forward flow above the operating margin and recharge from the grid below it, the rule the
  storage sizing hint (`pddt_scenarios.sizing`) sizes its store by;
- `capture` (`capture`): curtailment capture, a co-located PV plus battery behind one export-limited connection. The store charges only
  from the added PV the frame already curtails (`BaseCase.pv_curtailed_kw`) and releases it in hours with room under the reverse margin,
  the rule the PV side of the storage-backed firm size (`sizing.storage_backed_firm_size`) assumes;
- `schedule` (`schedule`): the developer's storage operating schedule, its own hourly flow from the grid (`schedule_kw`, charge positive),
  as a merchant battery that charges and discharges on prices declares it. Charging is screened as load and discharging as generation;
  the store does not read the frame's flow, only its own state of charge, which clips the plan.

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
In `capture` mode the charge comes from the curtailed PV, not the grid, so the flow from the grid is the discharge alone.

Schedule dispatch. The hourly target is `schedule_kw / max(|schedule_kw|) * power_kw`, so `power_kw` stays the size field the sensitivity
curve scales, and the schedule's own unit does not matter. The state of charge clips the target: a charge adds `efficiency * c` up to the
capacity, and a discharge takes no more than the store holds. The target energy it refuses is reported (`schedule_clipped_energy_kwh`).
The store reads no flow of the frame, so where it stands in the spec's order changes only what later parts find; a plan that discharges in
PV hours can raise reverse flow, and one that charges at the peak can raise overload: that is the operation a utility studies.

A screening delta against the base case, not a connection study, a dispatch optimisation or a degradation model.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated, Literal, Self

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pddt_scenarios.base_case import BaseCase, Delta, Series, apply_delta, flow_kpis
from pddt_scenarios.contract import ModificationType
from pddt_scenarios.limits import SHAPE_HOURS_MAX, SIZE_KW_MAX, STATION_ID_MAX, STATION_ID_PATTERN

ScheduleValue = Annotated[float, Field(ge=-SIZE_KW_MAX, le=SIZE_KW_MAX, allow_inf_nan=False)]


class AddStorage(BaseModel):
    """Add storage at one station: `power_kw` is its charge and discharge limit in kW, `duration_h` its energy capacity in hours at it,
    `dispatch` its mode, `reverse_flow` (charge from export, discharge into load), `peak_shave` (discharge above the operating margin,
    recharge from the grid below it), `capture` (charge from the curtailed PV listed before it, discharge under the reverse margin) or
    `schedule` (the developer's own hourly plan, `schedule_kw`). The default mode and an absent schedule are left out of the canonical JSON,
    so a spec without them keeps its hash."""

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
    dispatch: Literal["reverse_flow", "peak_shave", "capture", "schedule"] = Field(
        default="reverse_flow",
        exclude_if=lambda mode: mode == "reverse_flow",
        description=(
            "The dispatch mode: reverse_flow charges from export and discharges into load; peak_shave discharges the flow above "
            "the operating margin and recharges from the grid below it; capture charges only from the curtailed output of the "
            "add_pv listed before it and discharges in hours with room under the reverse margin; schedule follows schedule_kw, "
            "the developer's own hourly plan, within the state of charge."
        ),
    )
    schedule_kw: list[ScheduleValue] | None = Field(
        default=None,
        max_length=SHAPE_HOURS_MAX,
        exclude_if=lambda schedule: schedule is None,
        description=(
            "With the schedule dispatch only, and required with it: the storage operating schedule, the store's own flow from the grid "
            "in each hour of the weather year's fiscal year from its first hour, charge positive and discharge negative, in any unit; "
            "normalised to its largest magnitude, so power_kw stays the size."
        ),
    )

    @model_validator(mode="after")
    def _a_schedule_exactly_with_the_schedule_dispatch(self) -> Self:
        if self.dispatch != "schedule":
            if self.schedule_kw is not None:
                raise ValueError(
                    f"schedule_kw is the schedule dispatch's: the {self.dispatch} dispatch takes none"
                )
        elif self.schedule_kw is None:
            raise ValueError(
                "the schedule dispatch needs schedule_kw, the store's flow from the grid in each hour of the year"
            )
        elif self.power_kw > 0 and not any(self.schedule_kw):
            raise ValueError(
                "schedule_kw is zero in every hour, so there is no plan to charge or discharge by"
            )
        return self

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


def capture(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series, Series]:
    """The store's hourly flow from the grid in kW (discharge negative, never positive), its state of charge in kWh at the end of each
    hour, and the curtailed PV it charges in kW, by curtailment-capture dispatch on `frame`.

    With `c = frame.pv_curtailed_kw`, `L = frame.limit_kw` and `net` the frame's net flow in kW:

    - an hour with `c > 0` charges `min(power, c, room / efficiency)` from the curtailed PV and keeps `efficiency` of it (all of the loss
      counted on charge), with no flow from the grid;
    - every other hour discharges `min(power, stored, max(0, net + L))`, so it never pushes the flow past the reverse margin `-L`, and
      never raises the forward flow;
    - the year runs twice from empty, and the second year is kept, as in `peak_shave`.

    This is the PV side of `sizing.storage_backed_firm_size` as a dispatch: an added PV of its storage-backed firm size followed by this
    store, of the same power, energy and efficiency, captures all of its curtailed energy within rounding.
    """
    power = spec.power_kw
    efficiency = spec.round_trip_efficiency
    capacity = spec.energy_capacity_kwh
    net = frame.net_flow_kw
    limit = frame.limit_kw
    curtailed = frame.pv_curtailed_kw.tolist()
    room = np.maximum(0.0, net + limit)
    # A room whose discharge rounds the flow past the reverse margin is trimmed by the last digit.
    over = (net - room < -limit) & (room > 0)
    while over.any():
        room[over] = np.nextafter(room[over], 0.0)
        over = (net - room < -limit) & (room > 0)
    flow = np.zeros_like(net)
    soc = np.zeros_like(net)
    taken = np.zeros_like(net)
    stored = 0.0
    for _ in range(2):
        for h, (c, r) in enumerate(zip(curtailed, room.tolist(), strict=True)):
            if c > 0:
                charge = min(power, c, (capacity - stored) / efficiency)
                stored = min(capacity, stored + efficiency * charge)
                taken[h], flow[h] = charge, 0.0
            else:
                discharge = min(power, stored, r)
                stored = max(0.0, stored - discharge)
                taken[h], flow[h] = 0.0, -discharge
            soc[h] = stored
    return flow, soc, taken


def schedule_target(frame: BaseCase, spec: AddStorage) -> Series:
    """The schedule's hourly target flow from the grid in kW, charge positive: `schedule_kw / max(|schedule_kw|) * power_kw`, so the
    schedule's own scale does not matter and `power_kw` stays the size. Zero in every hour for a schedule of zeros.

    Raises ValueError when the schedule has not one value for each of the frame's hours."""
    plan = np.asarray(spec.schedule_kw, dtype=np.float64)
    if plan.shape != frame.net_flow_kw.shape:
        raise ValueError(
            f"station {frame.station_id!r}: the storage operating schedule has {plan.size} hours, the base case {frame.net_flow_kw.size}"
        )
    top = float(np.abs(plan).max(initial=0.0))
    return plan / top * spec.power_kw if top > 0 else np.zeros_like(plan)


def schedule(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series, Series]:
    """The store's hourly flow from the grid in kW (charge positive, discharge negative), its state of charge in kWh at the end of each
    hour, and its target flow (`schedule_target`), by the developer's storage operating schedule.

    The frame's flow is not read: only the state of charge clips the target `t`. An hour with `t > 0` charges `min(t, room / efficiency)`
    and keeps `efficiency` of it (all of the loss counted on charge); an hour with `t < 0` discharges `min(-t, stored)`. The year runs twice
    from empty, and the second year is kept, as in `peak_shave` and `capture`.
    """
    efficiency = spec.round_trip_efficiency
    capacity = spec.energy_capacity_kwh
    target = schedule_target(frame, spec)
    flow = np.zeros_like(target)
    soc = np.zeros_like(target)
    stored = 0.0
    for _ in range(2):
        for h, t in enumerate(target.tolist()):
            if t > 0:
                charge = min(t, (capacity - stored) / efficiency)
                stored = min(capacity, stored + efficiency * charge)
                flow[h] = charge
            elif t < 0:
                discharge = min(-t, stored)
                stored = max(0.0, stored - discharge)
                flow[h] = -discharge
            else:
                flow[h] = 0.0
            soc[h] = stored
    return flow, soc, target


def apply(base_case: BaseCase, spec: AddStorage) -> Delta:
    """The delta of adding `spec.power_kw` kW of storage for `spec.duration_h` hours at the base case's station, dispatched by
    `spec.dispatch`: `dispatch` for `reverse_flow`, `peak_shave` for `peak_shave`, `capture` for `capture`, `schedule` for `schedule`.

    The delta's series, in kW per hour: net flow changes by the store's flow (plus for charging, minus for discharging), demand and PV are
    unchanged. Its storage operating profile is the dispatch's own: `storage_kw` the store's flow, `storage_soc_kwh` its state of charge.
    Its KPIs:

    - `reverse_flow_hours_base`, `reverse_flow_hours`, `overload_hours_base`, `overload_hours`, `overload_energy_kwh_base`,
      `overload_energy_kwh`: the flow KPIs (`base_case.flow_kpis`) of the base case and of the scenario;
    - `charged_energy_kwh`: the energy taken from the grid to charge, before the loss, in kWh;
    - `discharged_energy_kwh`: the energy the store gives back, in kWh;
    - `energy_capacity_kwh`: the store's energy capacity, in kWh;

    and only in `capture` mode, where `charged_energy_kwh` is 0:

    - `captured_energy_kwh`: the curtailed PV the store charges, before the loss, in kWh;
    - `captured_share`: `captured_energy_kwh` over the frame's curtailed PV summed over the year, from 0 to 1; 0 when nothing is curtailed;

    and only in `schedule` mode:

    - `schedule_clipped_energy_kwh`: the schedule's target energy the state of charge refused, charge and discharge summed, in kWh; 0 for a
      plan the store can follow.

    Raises ValueError when the spec names another station, or in `schedule` mode when the schedule's length is not the base case's hours.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    captured: dict[str, float] = {}
    if spec.dispatch == "schedule":
        flow, soc, target = schedule(base_case, spec)
        # Hour by hour, so the sum of refusals that are each at least zero is never below zero.
        clipped = float((np.abs(target) - np.abs(flow)).sum())
        captured = {"schedule_clipped_energy_kwh": clipped}
    elif spec.dispatch == "capture":
        flow, soc, taken = capture(base_case, spec)
        energy, curtailed = float(taken.sum()), float(base_case.pv_curtailed_kw.sum())
        captured = {
            "captured_energy_kwh": energy,
            "captured_share": energy / curtailed if curtailed > 0 else 0.0,
        }
    else:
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
        }
        | captured,
    )


MODIFICATION_TYPE = ModificationType(model=AddStorage, apply=apply, size_field="power_kw")
"""The entry point `add_storage` of the group `pddt.scenarios`."""
