"""The storage sizing hint: the battery power and energy that keep a frame's year at or under the operating margin, by a stated rule.

The store it sizes is added storage (D3) in its `peak_shave` mode (`d3_added_storage.peak_shave`): a run of the same spec with that store
listed last, at these sizes, keeps every hour at or under the operating margin within rounding.

The storage-backed firm size asks the other way round with the same backward pass: the largest added PV or added load of a given shape
that a given store keeps uncurtailed and under the margin (`storage_backed_firm_size`). It is never below the plain firm size
(`firm_size`, the one D1 and D2 report).

A screening figure at one station, not a connection study, a dispatch optimisation or a recommendation.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

import numpy as np

from pddt_scenarios.base_case import BaseCase, Series
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.limits import SIZE_KW_MAX

EFFICIENCY: float = AddStorage.model_fields["round_trip_efficiency"].default
"""The round-trip efficiency the hint is sized at: added storage's (D3) own default, read from its model."""

ROUNDING: float = 1e-9
""""Within rounding", relative: a run with the hinted store, in peak-shaving dispatch and listed last, at the hinted power and its energy
raised by this share, has no hour above the margin by more than this share of it, an overload energy of at most this share of the frame's
excess energy, and a hint of its own of 0 kW and 0 kWh within this share of the hint's sizes."""

TOLERANCE: float = 1e-6
"""The storage-backed firm size's bisection stops once its bracket is narrower than this share of its upper end (of 1 kW, below 1 kW);
it returns the bracket's lower end, the size the store keeps."""


def _need(take: Series, give: Series) -> float:
    """The smallest store in kWh that never runs short while `take` asks of it and `give` restores it hour by hour, the year repeating:
    the backward pass `need[t] = max(0, need[t+1] + take[t] - give[t])` run over the year twice (the second pass starts from the first
    pass's `need[0]`, which is the year's fixed point), and its largest value. Meaningful only when `sum(give) >= sum(take)`."""
    # The backward pass over two years in closed form: with `after[t]` the sum of the steps from hour t to the end (0 past it),
    # `need[t] = after[t] - min(after[t:])`.
    step = np.tile(take - give, 2)
    after = np.append(np.cumsum(step[::-1])[::-1], 0.0)
    need = after - np.minimum.accumulate(after[::-1])[::-1]
    return float(need.max())


def storage_hint(frame: BaseCase, efficiency: float) -> dict[str, float]:
    """The storage sizing hint of `frame`, on the forward side only, with `L = frame.limit_kw` and `net` the frame's net flow in kW:

    - the excess is `e = max(0, net - L)`, the room is `r = max(0, L - net)`, and the power is `P = max(e)`;
    - the store discharges `e` in every hour with excess. In every other hour it charges `min(P, r)` from the grid and keeps `efficiency`
      of it (all of the loss counted on charge, as D3 counts it), so charging never lifts the flow above `L`. It never charges past full.
      The year repeats, so the state at hour 0 is the state the year leaves;
    - the energy `E` is the smallest capacity under which that store never runs short: a backward pass,
      `need[t] = max(0, need[t+1] + e[t] - efficiency * min(P, r[t]))`, run over the year twice (the second pass starts from the first
      pass's `need[0]`, which is the year's fixed point), with `E = max(need)`.

    The KPIs: `storage_hint.power_kw` (`P`, kW), `storage_hint.energy_kwh` (`E`, kWh) and `storage_hint.round_trip_efficiency`; with no
    excess, both sizes are 0. When `efficiency * sum(min(P, r)) < sum(e)`, no store meets the rule: the KPIs are
    `storage_hint.recharge_short_kwh` (that shortfall, kWh) and the efficiency, and no sizes.
    """
    net = frame.net_flow_kw
    limit = frame.limit_kw
    excess = np.maximum(0.0, net - limit)
    power = float(excess.max())
    kept = efficiency * np.minimum(power, np.maximum(0.0, limit - net))
    out = {"storage_hint.round_trip_efficiency": float(efficiency)}
    short = float(excess.sum() - kept.sum())
    if short > 0:
        return out | {"storage_hint.recharge_short_kwh": short}
    return out | {"storage_hint.power_kw": power, "storage_hint.energy_kwh": _need(excess, kept)}


Side = Literal["pv", "load"]
"""The side a size is added on: `pv` moves the flow towards reverse (D1), `load` towards forward (D2)."""


def firm_size(frame: BaseCase, shape: Series, side: Side) -> float:
    """The firm size in kW: the largest size of `shape` (1 kW at its peak) that the operating margin never binds on `frame`.

    With `L = frame.limit_kw` and `net` the frame's net flow, `min((net + L) / shape)` on the `pv` side and `min((L - net) / shape)` on the
    `load` side, over the hours the shape is above zero; floored at 0 and capped at `limits.SIZE_KW_MAX`, the cap when the shape is never
    above zero. D1 and D2 report it as `firm_size_kw`."""
    net, limit = frame.net_flow_kw, frame.limit_kw
    adds = shape > 0
    if not np.any(adds):
        return SIZE_KW_MAX
    room = net[adds] + limit if side == "pv" else limit - net[adds]
    # An hour of a vanishing share of the peak bounds nothing: its quotient overflows to infinity.
    with np.errstate(over="ignore"):
        firm = float(np.min(room / shape[adds]))
    return min(max(firm, 0.0), SIZE_KW_MAX)


def _kept(
    frame: BaseCase,
    shape: Series,
    side: Side,
    size: float,
    store: tuple[float, float, float],
) -> bool:
    """Whether a store of (power kW, energy kWh, efficiency) keeps `size` kW of `shape` on `side`, by `storage_backed_firm_size`'s rule."""
    power, energy, efficiency = store
    net, limit = frame.net_flow_kw, frame.limit_kw
    added = size * shape
    if side == "load":
        hint = storage_hint(replace(frame, net_flow_kw=net + added), efficiency)
        return (
            "storage_hint.recharge_short_kwh" not in hint
            and hint["storage_hint.power_kw"] <= power
            and hint["storage_hint.energy_kwh"] <= energy
        )
    excess = np.minimum(added, np.maximum(0.0, added - net - limit))
    if excess.max() > power:
        return False
    given = np.minimum(power, np.maximum(0.0, net + limit - added))
    taken = efficiency * excess
    return bool(taken.sum() <= given.sum()) and _need(taken, given) <= energy


def storage_backed_firm_size(
    frame: BaseCase,
    shape: Series,
    side: Side,
    power_kw: float,
    energy_kwh: float,
    efficiency: float,
) -> float:
    """The storage-backed firm size in kW: the largest size `S` of `shape` (1 kW at its peak) on `side` that a co-located store of
    `power_kw` kW and `energy_kwh` kWh at round-trip `efficiency` keeps uncurtailed and at or under the margin on `frame`. With
    `L = frame.limit_kw` and `net` the frame's net flow in kW:

    - `load`: `S` is kept when `storage_hint` of the frame with `S * shape` added has sizes, its power at most `power_kw` and its energy
      at most `energy_kwh`: a peak-shaving store of those sizes listed after the load keeps every hour at or under the margin;
    - `pv`: the excess `e = min(S * shape, max(0, S * shape - net - L))` is what D1 would curtail, and the room is
      `r = max(0, net + L - S * shape)`. The store charges `e`, keeps `efficiency` of it, and discharges `min(power_kw, r)`: the hint's
      pass with the roles exchanged. `S` is kept when `max(e) <= power_kw`, `efficiency * sum(e) <= sum(min(power_kw, r))` and the empty
      space the backward pass needs is at most `energy_kwh`.

    Being kept is monotone in `S`, so the size is bisected between `firm_size` and `limits.SIZE_KW_MAX` to `TOLERANCE`, keeping the kept
    end. It is never below `firm_size` and equals it exactly at `power_kw = 0`. A screening bound, not a dispatch or a recommendation.
    """
    store = (power_kw, energy_kwh, efficiency)
    low, high = firm_size(frame, shape, side), float(SIZE_KW_MAX)
    if _kept(frame, shape, side, high, store):
        return high
    while high - low > TOLERANCE * max(high, 1.0):
        middle = (low + high) / 2
        if _kept(frame, shape, side, middle, store):
            low = middle
        else:
            high = middle
    return low
