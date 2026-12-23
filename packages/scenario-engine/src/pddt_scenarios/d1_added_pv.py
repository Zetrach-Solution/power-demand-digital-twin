"""D1, added PV (decision 0081 point 7): add a PV size at a station and report reverse-flow hours and curtailed energy.

The added PV has the base case's own hourly PV shape: the base case's PV series divided by its peak hour, times the added size. So the size
is in kW, the added PV's highest hourly output in the year, and the added PV produces in hour h `size_kw * pv_kw[h] / max(pv_kw)` kW.

Curtailment follows UK Power Networks' curtailment assessment (*Curtailment Assessment: Methodology and Assumptions*, May 2024): the limit
is the default operating margin, 90 percent of the operating capacity (§3.3); at a single transformer the sensitivity factor is 1 (§2.2);
and the added PV is last in, so it is curtailed first (last in, first out, §2.1). Reverse flow beyond the limit that the base case already
has is not the added PV's to curtail: in an hour where the base case already exports beyond the limit, all of the added PV is curtailed and
the base case's flow stands. In each hour, with `net` the base case's net flow, `added` the added PV and `limit` the margin, all in kW:

    scenario net flow = max(net - added, min(net, -limit))
    curtailed         = min(added, max(0, (added - net) - limit))

The part reports its firm size: the largest size of its shape that the margin never curtails on this frame. Nothing is curtailed while
`size_kw * shape <= net + limit` in every hour the shape produces in, so the firm size is `min((net + limit) / shape)` over those hours:
D2's rule with the sign of the reverse side. An hour that already exports beyond the margin gives 0.

A screening delta against the base case, not a connection study, a hosting capacity or a utility's curtailment estimate. The operating capacity in kVA is
compared with flows in kW at unity power factor.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from pddt_scenarios.base_case import BaseCase, Delta, Series, firm_size
from pddt_scenarios.contract import ModificationType
from pddt_scenarios.limits import SIZE_KW_MAX, STATION_ID_MAX, STATION_ID_PATTERN


class AddPV(BaseModel):
    """Add PV at one station: `size_kw` is the added PV's peak hourly output in kW, shaped by the base case's own PV profile."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["add_pv"] = "add_pv"
    station_id: str = Field(
        min_length=1,
        max_length=STATION_ID_MAX,
        pattern=STATION_ID_PATTERN,
        description="The station the PV is added at.",
    )
    size_kw: float = Field(
        ge=0,
        le=SIZE_KW_MAX,
        allow_inf_nan=False,
        description="The added PV's highest hourly output in the year, in kW; 0 adds nothing.",
    )


def pv_shape(base_case: BaseCase) -> Series:
    """The added PV of 1 kW peak in each hour: the base case's PV over its peak hour, or zero in every hour when it has no PV."""
    peak = float(base_case.pv_kw.max())
    return base_case.pv_kw / peak if peak > 0 else np.zeros_like(base_case.pv_kw)


def apply(base_case: BaseCase, spec: AddPV) -> Delta:
    """The delta of adding `spec.size_kw` kW of PV at the base case's station.

    The delta's series, in kW per hour: net flow falls by the added PV that is not curtailed, PV rises by the same amount, demand is
    unchanged. Its curtailment profile, `pv_curtailed_kw`, is the added PV curtailed in each hour. Its KPIs:

    - `reverse_flow_hours_base`: hours whose base-case net flow is below zero (a count of hours);
    - `reverse_flow_hours`: hours whose scenario net flow, after curtailment, is below zero (a count of hours);
    - `added_energy_kwh`: the added PV's energy before curtailment, in kWh;
    - `curtailed_energy_kwh`: the added PV's energy curtailed against the operating margin, in kWh;
    - `curtailed_hours`: hours in which any of the added PV is curtailed (a count of hours);
    - `curtailed_share`: `curtailed_energy_kwh` over `added_energy_kwh`, the share of the added PV's annual energy curtailed, from 0 to 1;
      0 when nothing is added;
    - `firm_size_kw`: the largest size of this shape that the operating margin never curtails on this frame, in kW, floored at 0 and capped
      at `limits.SIZE_KW_MAX`; absent when the base case has no PV, as there is then no shape to size.

    Raises ValueError when the spec names another station, or adds PV where the base case has no PV to shape it.
    """
    if spec.station_id != base_case.station_id:
        raise ValueError(
            f"the modification is for station {spec.station_id!r}, the base case for {base_case.station_id!r}"
        )
    net = base_case.net_flow_kw
    shape = pv_shape(base_case)
    if spec.size_kw > 0 and not shape.any():
        raise ValueError(
            f"station {base_case.station_id!r}: the base case has no PV, so there is no profile to shape added PV"
        )
    added = spec.size_kw * shape
    limit = base_case.limit_kw

    scenario_net = np.maximum(net - added, np.minimum(net, -limit))
    curtailed = np.minimum(added, np.maximum(0.0, (added - net) - limit))
    net_delta = scenario_net - net
    added_energy = float(added.sum())
    curtailed_energy = float(curtailed.sum())
    kpis = {
        "reverse_flow_hours_base": float(np.count_nonzero(net < 0)),
        "reverse_flow_hours": float(np.count_nonzero(scenario_net < 0)),
        "added_energy_kwh": added_energy,
        "curtailed_energy_kwh": curtailed_energy,
        "curtailed_hours": float(np.count_nonzero(curtailed > 0)),
        "curtailed_share": curtailed_energy / added_energy if added_energy > 0 else 0.0,
    }
    if shape.any():
        kpis["firm_size_kw"] = firm_size(base_case, shape, "pv")

    return Delta(
        station_id=base_case.station_id,
        net_flow_kw=net_delta,
        demand_kw=np.zeros_like(net),
        pv_kw=-net_delta,
        pv_curtailed_kw=curtailed,
        kpis=kpis,
    )


MODIFICATION_TYPE = ModificationType(model=AddPV, apply=apply, size_field="size_kw")
"""The entry point `add_pv` of the group `pddt.scenarios`."""
