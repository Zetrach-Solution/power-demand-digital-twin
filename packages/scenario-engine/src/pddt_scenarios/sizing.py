"""The storage sizing hint: the battery power and energy that keep a frame's year at or under the operating margin, by a stated rule.

The store it sizes is added storage (D3) in its `peak_shave` mode (`d3_added_storage.peak_shave`): a run of the same spec with that store
listed last, at these sizes, keeps every hour at or under the operating margin within rounding.

A screening figure at one station, not a connection study, a dispatch optimisation or a recommendation.
"""

from __future__ import annotations

import numpy as np

from pddt_scenarios.base_case import BaseCase
from pddt_scenarios.d3_added_storage import AddStorage

EFFICIENCY: float = AddStorage.model_fields["round_trip_efficiency"].default
"""The round-trip efficiency the hint is sized at: added storage's (D3) own default, read from its model."""

ROUNDING: float = 1e-9
""""Within rounding", relative: a run with the hinted store, in peak-shaving dispatch and listed last, at the hinted power and its energy
raised by this share, has no hour above the margin by more than this share of it, an overload energy of at most this share of the frame's
excess energy, and a hint of its own of 0 kW and 0 kWh within this share of the hint's sizes."""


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
    # The backward pass over two years in closed form: with `after[t]` the sum of the steps from hour t to the end (0 past it),
    # `need[t] = after[t] - min(after[t:])`.
    step = np.tile(excess - kept, 2)
    after = np.append(np.cumsum(step[::-1])[::-1], 0.0)
    need = after - np.minimum.accumulate(after[::-1])[::-1]
    return out | {"storage_hint.power_kw": power, "storage_hint.energy_kwh": float(need.max())}
