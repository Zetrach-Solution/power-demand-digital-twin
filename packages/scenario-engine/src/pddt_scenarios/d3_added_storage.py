"""D3, added storage (decision 0081 point 1): add a battery at a station, dispatched by a stated rule, and report its effect on the flow.

The size is the power in kW, the most the store charges or discharges in an hour, at a stated duration in hours: the energy capacity is
`power_kw * duration_h` kWh. The round-trip efficiency counts all of the loss on charge: an hour that charges `c` kW from the grid adds
`efficiency * c` kWh to the store, and an hour that discharges `d` kW takes `d` kWh from it.

The dispatch is a rule-based screening dispatch, not an optimisation, in one of five modes, the spec's `dispatch`:

- `reverse_flow`, the default (`dispatch`): charge from export, discharge to serve load, as below;
- `peak_shave` (`peak_shave`): discharge the forward flow above the operating margin and recharge from the grid below it, the rule the
  storage sizing hint (`pddt_scenarios.sizing`) sizes its store by;
- `capture` (`capture`): curtailment capture, a co-located PV plus battery behind one export-limited connection. The store charges only
  from the added PV the frame already curtails (`BaseCase.pv_curtailed_kw`) and releases it in hours with room under the reverse margin,
  the rule the PV side of the storage-backed firm size (`sizing.storage_backed_firm_size`) assumes;
- `schedule` (`schedule`): the developer's storage operating schedule, its own hourly flow from the grid (`schedule_kw`, charge positive),
  as a merchant battery that charges and discharges on prices declares it. Charging is screened as load and discharging as generation;
  the store does not read the frame's flow, only its own state of charge, which clips the plan;
- `arbitrage` (`arbitrage`): arbitrage dispatch on the developer's own price curve (`price_yen_per_kwh`, yen per kWh, one per hour), as
  a price taker: each day it plans to charge in the cheapest hours and discharge in the dearest, and the operating margin clips the plan.
  The curve is the store's own or, when the store carries none, the run's one curve (`ScenarioSpec.price_yen_per_kwh`), or with neither
  the JEPX area price of the station's area (`BaseCase.area_price`), which `engine.run` puts on the store before it applies it; so
  `apply` always reads the store's. A store with no curve at all is not dispatched (`engine.NO_MARKET_PRICE`).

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

Arbitrage dispatch. Each calendar day of the year (24 hours from the frame's first hour), with `k = ceil(duration_h)`, the day's hours are
ranked by price: the `i`-th cheapest hour is paired with the `i`-th dearest, for `i` below `k` and below half the day, so the two sets never
share an hour, and a pair is kept only while `efficiency * dear > cheap`, so no round trip that loses money is planned. The plan charges at
`power_kw` in the kept cheap hours and discharges at it in the kept dear ones. It runs through the schedule's state-of-charge clipping, in
hour order, two years from empty with the second kept, and in each hour the margin clips it too: a charge stops where the net flow would
pass `+limit_kw`, a discharge where it would pass `-limit_kw`. The revenue is the price times the energy discharged less the energy
charged, summed over the hours (`arbitrage_revenue_yen`); the same rule with no margin clip gives `arbitrage_revenue_unconstrained_yen`,
their difference `arbitrage_revenue_lost_to_margin_yen`, and the hours whose plan the margin cut `arbitrage_hours_limited`. A clip moves the
state of charge, so on a curve whose days differ the difference can, rarely, fall below zero: it is a difference, not a bound. A screening
rule on a price the developer supplies or the area's day-ahead price, not an optimisation, a market model, a revenue forecast or a degradation model.

A screening delta against the base case, not a connection study, a dispatch optimisation or a degradation model.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, Literal, Self

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pddt_scenarios.base_case import BaseCase, Delta, Series, apply_delta, flow_kpis
from pddt_scenarios.contract import ModificationType
from pddt_scenarios.limits import (
    PRICE_YEN_PER_KWH_MAX,
    SHAPE_HOURS_MAX,
    SIZE_KW_MAX,
    STATION_ID_MAX,
    STATION_ID_PATTERN,
)

ScheduleValue = Annotated[float, Field(ge=-SIZE_KW_MAX, le=SIZE_KW_MAX, allow_inf_nan=False)]
PriceValue = Annotated[
    float, Field(ge=-PRICE_YEN_PER_KWH_MAX, le=PRICE_YEN_PER_KWH_MAX, allow_inf_nan=False)
]


class AddStorage(BaseModel):
    """Add storage at one station: `power_kw` is its charge and discharge limit in kW, `duration_h` its energy capacity in hours at it,
    `dispatch` its mode, `reverse_flow` (charge from export, discharge into load), `peak_shave` (discharge above the operating margin,
    recharge from the grid below it), `capture` (charge from the curtailed PV listed before it, discharge under the reverse margin) or
    `schedule` (the developer's own hourly plan, `schedule_kw`) or `arbitrage` (charge in each day's cheapest hours of the developer's
    price curve, `price_yen_per_kwh`, discharge in its dearest, within the operating margin). The default mode, an absent schedule and an
    absent price curve are left out of the canonical JSON, so a spec without them keeps its hash."""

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
    dispatch: Literal["reverse_flow", "peak_shave", "capture", "schedule", "arbitrage"] = Field(
        default="reverse_flow",
        exclude_if=lambda mode: mode == "reverse_flow",
        description=(
            "The dispatch mode: reverse_flow charges from export and discharges into load; peak_shave discharges the flow above "
            "the operating margin and recharges from the grid below it; capture charges only from the curtailed output of the "
            "add_pv listed before it and discharges in hours with room under the reverse margin; schedule follows schedule_kw, "
            "the developer's own hourly plan, within the state of charge; arbitrage charges in each day's cheapest hours of "
            "price_yen_per_kwh and discharges in its dearest, within the state of charge and the operating margin."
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
    price_yen_per_kwh: list[PriceValue] | None = Field(
        default=None,
        max_length=SHAPE_HOURS_MAX,
        exclude_if=lambda price: price is None,
        description=(
            "With the arbitrage dispatch only: the store's own price curve, the developer's own price in yen per kWh in each hour of the "
            "weather year's fiscal year from its first hour; a negative price is allowed. Absent, the store takes the spec's "
            "price_yen_per_kwh, the run's one curve, and with neither the JEPX day-ahead area price of its station's area; the spec "
            "carries at most one of the two."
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

    @model_validator(mode="after")
    def _a_price_curve_only_with_the_arbitrage_dispatch(self) -> Self:
        # An arbitrage store with no curve of its own takes the run's (`ScenarioSpec.price_yen_per_kwh`): the spec checks it has one.
        if self.dispatch != "arbitrage" and self.price_yen_per_kwh is not None:
            raise ValueError(
                f"price_yen_per_kwh is the arbitrage dispatch's: the {self.dispatch} dispatch takes none"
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

    The frame's flow is not read: only the state of charge clips the target (`follow`).
    """
    target = schedule_target(frame, spec)
    flow, soc, _ = follow(target, spec)
    return flow, soc, target


def follow(
    target: Series, spec: AddStorage, up: Series | None = None, down: Series | None = None
) -> tuple[Series, Series, Series]:
    """The store's hourly flow from the grid and state of charge following the target flow `t` in kW, and the hours a room cut it.

    An hour with `t > 0` charges `min(t, room / efficiency, up)` and keeps `efficiency` of it (all of the loss counted on charge); an hour
    with `t < 0` discharges `min(-t, stored, down)`. `up` and `down` are the most an hour's charge and discharge may take, without bound when
    absent; an hour is cut when one of them, not the state of charge, is what stops it. The year runs twice from empty, and the second year
    is kept, as in `peak_shave` and `capture`.

    An hour of `t == 0` moves nothing, so only the other hours are stepped and each hour's state of charge is that of the last stepped hour
    at or before it: the same arithmetic in the same order, so an arbitrage plan, idle in most hours, costs its active hours only."""
    efficiency = spec.round_trip_efficiency
    capacity = spec.energy_capacity_kwh
    active = np.flatnonzero(target)
    unbound = [math.inf] * active.size
    ups = unbound if up is None else up[active].tolist()
    downs = unbound if down is None else down[active].tolist()
    flow = np.zeros_like(target)
    level = np.zeros(active.size, dtype=np.float64)
    cut = np.zeros(target.shape, dtype=bool)
    stored = 0.0
    carried = 0.0  # the state of charge the first year ends on, which the kept year's hours before its first stepped hour hold
    for year in range(2):
        if year:
            carried = stored
        for i, (h, t, u, d) in enumerate(
            zip(active.tolist(), target[active].tolist(), ups, downs, strict=True)
        ):
            if t > 0:
                charge = min(t, (capacity - stored) / efficiency)
                cut[h] = u < charge
                charge = min(charge, u)
                stored = min(capacity, stored + efficiency * charge)
                flow[h] = charge
            elif t < 0:
                discharge = min(-t, stored)
                cut[h] = d < discharge
                discharge = min(discharge, d)
                stored = max(0.0, stored - discharge)
                flow[h] = -discharge
            else:  # a NaN target, which flatnonzero keeps: no move, as before
                flow[h] = 0.0
            level[i] = stored
    last = np.searchsorted(active, np.arange(target.size), side="right") - 1
    soc = np.where(last >= 0, level[np.maximum(last, 0)] if active.size else 0.0, carried)
    return flow, soc, cut


def arbitrage_plan(frame: BaseCase, spec: AddStorage) -> Series:
    """The arbitrage dispatch's planned flow from the grid in kW, charge positive, before any clipping: in each calendar day, `power_kw` in
    its kept cheapest hours and `-power_kw` in its kept dearest ones (the module's arbitrage dispatch); zero in every other hour.

    Raises ValueError when the store carries no price curve (`engine.run` gives it the spec's) or one that has not one value for each of
    the frame's hours."""
    if spec.price_yen_per_kwh is None:
        raise ValueError(
            f"station {frame.station_id!r}: the arbitrage store carries no price curve"
        )
    price = np.asarray(spec.price_yen_per_kwh, dtype=np.float64)
    if price.shape != frame.net_flow_kw.shape or price.size % 24:
        raise ValueError(
            f"station {frame.station_id!r}: the price curve has {price.size} hours, the base case {frame.net_flow_kw.size}"
        )
    days = price.reshape(-1, 24)
    pairs = min(math.ceil(spec.duration_h), 12)
    # Stable ranks, so of two hours at one price the earlier is the cheaper; the i-th cheapest hour pairs with the i-th dearest.
    order = np.argsort(days, axis=1, kind="stable")
    cheap, dear = order[:, :pairs], order[:, ::-1][:, :pairs]
    rows = np.arange(days.shape[0])[:, None]
    earns = spec.round_trip_efficiency * days[rows, dear] > days[rows, cheap]
    plan = np.zeros_like(days)
    plan[rows, cheap] = np.where(earns, spec.power_kw, 0.0)
    plan[rows, dear] = np.where(earns, -spec.power_kw, 0.0)
    return plan.reshape(-1)


def _trimmed(room: Series, past: Callable[[Series], npt.NDArray[np.bool_]]) -> Series:
    """`room` with each value whose flow `past` finds beyond the margin trimmed by its last digit until none is, as in `peak_shave`."""
    over = past(room) & (room > 0)
    while over.any():
        room[over] = np.nextafter(room[over], 0.0)
        over = past(room) & (room > 0)
    return room


def arbitrage(frame: BaseCase, spec: AddStorage) -> tuple[Series, Series, Series, Series]:
    """The store's hourly flow from the grid in kW (charge positive, discharge negative), its state of charge in kWh at the end of each
    hour, the same rule's flow with no margin clip, and the hours whose plan the margin cut, by arbitrage dispatch on `frame`.

    With `L = frame.limit_kw` and `net` the frame's net flow in kW, the plan (`arbitrage_plan`) follows the schedule's state-of-charge
    clipping (`follow`), and in each hour a charge takes at most `max(0, L - net)` and a discharge at most `max(0, net + L)`, so the store
    never pushes the flow past either margin."""
    net = frame.net_flow_kw
    limit = frame.limit_kw
    up = _trimmed(np.maximum(0.0, limit - net), lambda r: net + r > limit)
    down = _trimmed(np.maximum(0.0, net + limit), lambda r: net - r < -limit)
    plan = arbitrage_plan(frame, spec)
    flow, soc, cut = follow(plan, spec, up, down)
    free, _, _ = follow(plan, spec)
    return flow, soc, free, cut


def apply(base_case: BaseCase, spec: AddStorage) -> Delta:
    """The delta of adding `spec.power_kw` kW of storage for `spec.duration_h` hours at the base case's station, dispatched by
    `spec.dispatch`: `dispatch` for `reverse_flow`, `peak_shave` for `peak_shave`, `capture` for `capture`, `schedule` for `schedule`,
    `arbitrage` for `arbitrage`.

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
      plan the store can follow;

    and only in `arbitrage` mode, in yen at the price curve's own prices:

    - `arbitrage_revenue_yen`: the price times the energy discharged less the energy charged, summed over the hours;
    - `arbitrage_revenue_unconstrained_yen`: the same by the same rule with no margin clip;
    - `arbitrage_revenue_lost_to_margin_yen`: the unconstrained revenue less the revenue;
    - `arbitrage_hours_limited`: the hours whose plan the margin cut.

    Raises ValueError when the spec names another station, or in `schedule` or `arbitrage` mode when the schedule's or the price curve's
    length is not the base case's hours.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    captured: dict[str, float] = {}
    if spec.dispatch == "arbitrage":
        flow, soc, free, cut = arbitrage(base_case, spec)
        price = np.asarray(spec.price_yen_per_kwh, dtype=np.float64)
        # Discharge earns and charge pays; from 0.0, so a store that plans nothing earns 0, never -0.
        revenue, unconstrained = 0.0 - float(price @ flow), 0.0 - float(price @ free)
        captured = {
            "arbitrage_revenue_yen": revenue,
            "arbitrage_revenue_unconstrained_yen": unconstrained,
            "arbitrage_revenue_lost_to_margin_yen": unconstrained - revenue,
            "arbitrage_hours_limited": float(cut.sum()),
        }
    elif spec.dispatch == "schedule":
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
