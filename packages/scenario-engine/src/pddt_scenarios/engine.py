"""The scenario engine's composition (decision 0081 point 1): run a whole scenario spec on one station's base case.

Composition rule. The modifications apply in the spec's order, each to the base case as modified by the ones before it:

    frame_0 = base case
    delta_i = apply(frame_i, modification_i)
    frame_{i+1} = frame_i + delta_i

and the scenario's delta is the sum of the modifications' deltas, hour by hour, so the base case plus it is the last frame. An empty list
gives the empty delta, and a list of one gives that modification's delta exactly.

The order matters because D1 curtails last in, first out (`d1_added_pv`): an added PV is curtailed against the frame it is given, which
holds what was added before it and nothing added after it, as a connection's curtailment terms are set against what is already connected.
A load listed before a PV absorbs part of the PV's output, so that PV is curtailed less; the same load listed after it finds the PV's
curtailment already set and changes nothing of it. Two PVs: the later one is curtailed first. A firm load is never curtailed, so a spec of
firm loads alone gives the same scenario in any order. A flexible load (D2's `flexible` connection) is curtailed last in, first out
against forward flow as an added PV is against reverse flow: it is curtailed against the frame it is given, so of two flexible loads the
later one is curtailed first, and a firm load listed after a flexible one finds its curtailment already set.

Storage (D3) leaves PV unchanged, and D1 shapes an added PV by the frame's PV, so the store discharges only in hours where a later added
PV produces nothing. A store listed before a PV charges from the export it finds and discharges after, which lifts that PV's reverse flow
and lowers its curtailment. A store listed after a PV finds the PV's curtailment already set (last in, first out): in `reverse_flow` or
`peak_shave` mode it absorbs only the export left after it.

A store in D3's `capture` mode (curtailment capture) is listed after the PVs and takes the curtailment they leave: the frame carries the
added PV curtailed so far (`BaseCase.pv_curtailed_kw`, summed by `apply_delta`), the store charges only from it and releases it in hours
with room under the reverse margin. The curtailment and `curtailed_energy_kwh` stay the export limit's cut; the store reports what it
recovers of it. `ScenarioSpec` refuses an `add_pv` after a capture store, a capture store with no `add_pv` before it, and a second one.

A store in D3's `schedule` mode follows the developer's storage operating schedule and reads no flow of the frame, so it adds no order
rule: its charge is load and its discharge generation to every part listed after it. `sweep` scales its power, the plan's size; the
duration and efficiency rows move its state of charge, and so the energy the plan has clipped.

A store in D3's `arbitrage` mode trades the developer's price curve and reads the frame's flow only to clip its plan at the margin. It
discharges in a day's dearest hours, PV hours included, so it takes the peak-shaving store's order rule: every `add_pv` is listed before
it. `sweep` scales its power; the duration row moves how many hours a day it trades, and the efficiency row which round trips earn.
Its price curve is its own or the run's one curve (`ScenarioSpec.price_yen_per_kwh`, sent once for every station of an area screening):
`run` puts the spec's curve on each arbitrage store that carries none (`model_copy`) before it applies the parts, so `sweep`,
`one_at_a_time` and `job.station_spec`, which keep the spec's curve, give the same KPIs as a store carrying the curve itself. With
neither, the store trades the frame's area price (`BaseCase.area_price`, the JEPX day-ahead price of the station's area that the job
attaches) the same way; with no area price either (Okinawa, or a build that serves none), it is not dispatched: its delta is empty and its
one KPI is `<position>.add_storage.arbitrage_no_market_price` (`NO_MARKET_PRICE`), in `sweep` and `one_at_a_time` too.

So a store listed after a part cannot lift that part's own firm size. When a spec holds added storage, each added PV and added load also
reports its storage-backed firm size (`sizing.storage_backed_firm_size`) on the frame it is given: the largest size of its shape that a
co-located store of the spec's storage parts' summed power and energy, at their lowest round-trip efficiency, keeps uncurtailed and under
the margin, whatever the stores' order or dispatch mode. It is a screening bound beside the run, not a dispatch: no flow changes for it.
On the PV side a run reproduces it: a PV of that size followed by a `capture` store of the same power, energy and efficiency captures all
of the PV's curtailed energy within rounding.

A peak-shaving store (D3's `peak_shave` mode) recharges from the grid in any hour under the margin, PV hours included, so a PV listed after
it could be curtailed more by a larger store. `ScenarioSpec` refuses an `add_pv` listed after one: every curtailment is then set before
the store acts, the store cannot raise curtailed energy, and decision 0081's storage property holds by construction. A run with the store
listed last, at the storage sizing hint's power and energy, keeps every hour at or under the margin within rounding.

The sensitivities run the spec again with one input changed at a time (decision 0081 point 5, tier 1): `sweep` scales every part's size,
and `one_at_a_time` moves each input of `ONE_AT_A_TIME` alone: every storage part's round-trip efficiency and duration, every added load's
profile and every flexible load's non-firm share. In peak-shaving dispatch a lower efficiency recharges less, so it never lowers the
overload energy; in reverse-flow dispatch the store takes more of the export before it is full. A higher non-firm share curtails more of a
flexible load, so it never raises the overload energy of loads alone.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pydantic import BaseModel, ValidationError

from pddt_scenarios.base_case import BaseCase, Delta, Side, apply_delta, flow_kpis
from pddt_scenarios.contract import DISCRIMINATOR, apply_modification, modification_types
from pddt_scenarios.d1_added_pv import AddPV, pv_shape
from pddt_scenarios.d2_added_load import AddLoad, load_shape
from pddt_scenarios.d3_added_storage import AddStorage
from pddt_scenarios.sizing import storage_backed_firm_size
from pddt_scenarios.spec import ScenarioSpec

CURTAILED = "curtailed_energy_kwh"
"""The KPI a modification type that curtails reports its curtailed energy under, in kWh."""

LOAD_CURTAILED = "load_curtailed_energy_kwh"
"""The KPI a flexible load (D2) reports its curtailed energy under, in kWh: load, kept apart from generation's `CURTAILED`."""

STORAGE_BACKED = "storage_backed_firm_size_kw"
"""The KPI an added PV or added load reports its storage-backed firm size under, in kW, when the spec holds added storage."""


def _storage_backed(
    frame: BaseCase, modification: object, stores: list[AddStorage]
) -> float | None:
    """The storage-backed firm size of an added PV or added load on the frame it is given (`sizing.storage_backed_firm_size`), at the
    stores' summed power and energy and their lowest round-trip efficiency; None for any other part, with no store, or for a PV where the
    frame has no PV to shape it."""
    if not stores:
        return None
    side: Side
    if isinstance(modification, AddPV):
        shape, side = pv_shape(frame), "pv"
        if not shape.any():
            return None
    elif isinstance(modification, AddLoad):
        shape, side = load_shape(frame, modification), "load"
    else:
        return None
    return storage_backed_firm_size(
        frame,
        shape,
        side,
        sum(s.power_kw for s in stores),
        sum(s.energy_capacity_kwh for s in stores),
        min(s.round_trip_efficiency for s in stores),
    )


NO_MARKET_PRICE = "arbitrage_no_market_price"
"""The one KPI of an arbitrage store with no price curve at all, 1: no curve of its own, none on the spec and no area price on the frame
(a station JEPX does not price, Okinawa, or a build that serves no area price). The store is not dispatched and its delta is empty."""


def _priced(modification: BaseModel, spec: ScenarioSpec, frame: BaseCase) -> BaseModel:
    """The modification, or an arbitrage store that carries no price curve with the run's one curve (`ScenarioSpec.price_yen_per_kwh`),
    or failing that the frame's area price (`BaseCase.area_price`); with none of them, the store as it is (`run` does not dispatch it)."""
    if (
        isinstance(modification, AddStorage)
        and modification.dispatch == "arbitrage"
        and modification.price_yen_per_kwh is None
    ):
        if spec.price_yen_per_kwh is not None:
            curve: list[float] | None = spec.price_yen_per_kwh
        else:
            curve = None if frame.area_price is None else frame.area_price.yen_per_kwh.tolist()
        if curve is not None:
            return modification.model_copy(update={"price_yen_per_kwh": curve})
    return modification


def _unpriced(modification: BaseModel) -> bool:
    """True for an arbitrage store `_priced` found no curve for."""
    return (
        isinstance(modification, AddStorage)
        and modification.dispatch == "arbitrage"
        and modification.price_yen_per_kwh is None
    )


def run(base_case: BaseCase, spec: ScenarioSpec) -> Delta:
    """The scenario delta of `spec` at the base case's station: its modifications composed in order (the module's composition rule).

    The caller resolves the spec's base case reference to `base_case`; this function reads only its modifications. Each modification
    must be for the base case's station: a modification type refuses another station with ValueError.

    The delta's curtailment profiles, `pv_curtailed_kw` and `load_curtailed_kw`, are the modifications' own summed hour by hour, so each
    sums over the hours to its KPI below. Its storage operating profile, `storage_kw` and `storage_soc_kwh`, is the storage parts' own
    summed hour by hour: several stores at one station give their total flow and the total energy they hold.

    The delta's KPIs, at scenario level:

    - `reverse_flow_hours_base`, `reverse_flow_hours`, `overload_hours_base`, `overload_hours`, `overload_energy_kwh_base`,
      `overload_energy_kwh`: the flow KPIs (`base_case.flow_kpis`) of the base case and of the scenario's last frame;
    - `curtailed_energy_kwh`: the modifications' curtailed energy summed, in kWh (0 when none curtails);
    - `load_curtailed_energy_kwh`: the flexible loads' curtailed energy summed, in kWh; only when a modification reports one, so a spec
      without a flexible load keeps the KPIs it had before the connection existed;

    and each modification's own KPIs, named `<position>.<type>.<kpi>`, the position counted from 0: `0.add_pv.curtailed_energy_kwh`.
    When the spec holds added storage, each added PV and added load also reports `<position>.<type>.storage_backed_firm_size_kw` (the
    module's storage-backed firm size); a spec without storage has no such KPI.
    """
    frame = base_case
    total = Delta.empty(base_case)
    kpis: dict[str, float] = {}
    curtailed = 0.0
    load_curtailed: float | None = None
    modifications = [_priced(m, spec, base_case) for m in spec.modifications]
    stores = [m for m in modifications if isinstance(m, AddStorage) and not _unpriced(m)]
    for position, modification in enumerate(modifications):
        given = frame
        if _unpriced(modification):  # no curve to trade: not dispatched, and said so
            delta = replace(Delta.empty(frame), kpis={NO_MARKET_PRICE: 1.0})
        else:
            delta = apply_modification(frame, modification)
        frame = apply_delta(frame, delta)
        total = Delta(
            base_case.station_id,
            total.net_flow_kw + delta.net_flow_kw,
            total.demand_kw + delta.demand_kw,
            total.pv_kw + delta.pv_kw,
            pv_curtailed_kw=total.pv_curtailed_kw + delta.pv_curtailed_kw,
            load_curtailed_kw=total.load_curtailed_kw + delta.load_curtailed_kw,
            storage_kw=total.storage_kw + delta.storage_kw,
            storage_soc_kwh=total.storage_soc_kwh + delta.storage_soc_kwh,
        )
        name = getattr(modification, DISCRIMINATOR)
        kpis |= {f"{position}.{name}.{k}": v for k, v in delta.kpis.items()}
        backed = _storage_backed(given, modification, stores)
        if backed is not None:
            kpis[f"{position}.{name}.{STORAGE_BACKED}"] = backed
        curtailed += delta.kpis.get(CURTAILED, 0.0)
        if LOAD_CURTAILED in delta.kpis:
            load_curtailed = (load_curtailed or 0.0) + delta.kpis[LOAD_CURTAILED]

    before, after = flow_kpis(base_case), flow_kpis(frame)
    scenario = {f"{k}_base": v for k, v in before.items()} | after | {CURTAILED: curtailed}
    if load_curtailed is not None:
        scenario[LOAD_CURTAILED] = load_curtailed
    return replace(total, kpis=scenario | kpis)


SWEEP_PERCENT = (25, 50, 75, 150, 200, 300, 400)
"""The sizes of the sensitivity curve, in percent of the size entered. The 100 point is the run's own scenario KPIs and the 0 point their
`_base` KPIs, so neither is run again."""

SWEEP_KPIS = (
    "reverse_flow_hours",
    "overload_hours",
    "overload_energy_kwh",
    CURTAILED,
    LOAD_CURTAILED,
)
"""The scenario-level KPIs the sensitivity curve keeps at each size, those the run has: `LOAD_CURTAILED` only with a flexible load."""


def sweep(base_case: BaseCase, spec: ScenarioSpec) -> dict[str, float]:
    """The sensitivity curve of `spec` at the base case's station (decision 0081 point 5, tier 1): for each percent of `SWEEP_PERCENT`, the
    spec with every modification's size field (`ModificationType.size_field`) scaled by it, the parts in their order, run again by `run`;
    of each, the scenario-level `SWEEP_KPIS`, named `sweep.<percent>.<kpi>`.

    A percent whose scaled size any modification's model refuses (its bound, `limits.SIZE_KW_MAX`) is left out, never clipped. A spec with
    no modification, or with one of a type that has no size field, has no curve: the empty dict.
    """
    types = modification_types()
    fields = [types[getattr(m, DISCRIMINATOR)].size_field for m in spec.modifications]
    if not fields or any(f is None for f in fields):
        return {}
    curve: dict[str, float] = {}
    for percent in SWEEP_PERCENT:
        try:
            scaled = [
                type(m).model_validate(m.model_dump() | {f: getattr(m, f) * percent / 100})
                for m, f in zip(spec.modifications, fields, strict=True)
                if f is not None
            ]
        except ValidationError:
            continue
        kpis = run(base_case, spec.model_copy(update={"modifications": scaled})).kpis
        curve |= {f"sweep.{percent}.{k}": kpis[k] for k in SWEEP_KPIS if k in kpis}
    return curve


EFFICIENCY_PERCENT = (80, 85, 90, 95, 100)
"""The round-trip efficiencies of the efficiency sensitivity, in percent. The point every storage part was entered at is the run's own
scenario KPIs, so it is not run again."""

DURATION_PERCENT = (50, 150)
"""The storage durations of the duration sensitivity, in percent of each storage part's own."""

NON_FIRM_PERCENT = (50, 100)
"""The non-firm shares of the non-firm sensitivity, in percent. The point every flexible load was entered at is not run again."""

Point = int | str
"""A point of one input: a percent, or a name (`other`, the other load profile)."""


@dataclass(frozen=True)
class Input:
    """One input of the one-at-a-time sensitivity: its row prefix, its points, and `vary`, the fields a part takes at a point, or None
    for a part the input does not move."""

    prefix: str
    points: tuple[Point, ...]
    vary: Callable[[BaseModel, Point], dict[str, object] | None]


def _efficiency(part: BaseModel, point: Point) -> dict[str, object] | None:
    return {"round_trip_efficiency": int(point) / 100} if isinstance(part, AddStorage) else None


def _duration(part: BaseModel, point: Point) -> dict[str, object] | None:
    return (
        {"duration_h": part.duration_h * int(point) / 100} if isinstance(part, AddStorage) else None
    )


def _profile(part: BaseModel, point: Point) -> dict[str, object] | None:
    if not isinstance(part, AddLoad) or part.profile == "custom":
        return None  # a custom profile is the developer's own load: it has no other profile
    return {"profile": "demand" if part.profile == "flat" else "flat"}


def _non_firm(part: BaseModel, point: Point) -> dict[str, object] | None:
    flexible = isinstance(part, AddLoad) and part.connection == "flexible"
    return {"non_firm_share": int(point) / 100} if flexible else None


ONE_AT_A_TIME = (
    Input("efficiency", EFFICIENCY_PERCENT, _efficiency),
    Input("duration", DURATION_PERCENT, _duration),
    Input("profile", ("other",), _profile),
    Input("non_firm", NON_FIRM_PERCENT, _non_firm),
)
"""The inputs of the one-at-a-time sensitivity, each moved alone with the rest as entered:

- `efficiency`: every storage part's (D3's) round-trip efficiency set to each percent of `EFFICIENCY_PERCENT`;
- `duration`: every storage part's duration at each percent of `DURATION_PERCENT` of its own;
- `profile`: every added load (D2) with the other profile, `flat` for `demand` and `demand` for `flat`, the one point `other`; a load
  with a `custom` profile has no other, so it gives no row;
- `non_firm`: every flexible load's non-firm share set to each percent of `NON_FIRM_PERCENT`.

The size, the fifth input, is the sensitivity curve's (`sweep`)."""


def one_at_a_time(base_case: BaseCase, spec: ScenarioSpec) -> dict[str, float]:
    """The one-at-a-time sensitivity of `spec` at the base case's station (decision 0081 point 5, tier 1): for each input of
    `ONE_AT_A_TIME` and each of its points, the spec with the parts that input moves changed, the other parts unchanged and every part in
    its order, run again by `run`; of each, the scenario-level `SWEEP_KPIS` the run has, named `<prefix>.<point>.<kpi>`.

    An input the spec has no part for gives no rows, and a point that changes no part (the point entered) is the run's own KPIs, so it is
    not run again. A point a part's model refuses (ValidationError), or whose run cannot shape a load (ValueError, `load_shape`), is left
    out, never clipped.
    """
    entered = list(spec.modifications)
    rows: dict[str, float] = {}
    for one in ONE_AT_A_TIME:
        for point in one.points:
            try:  # a ValidationError is a ValueError
                parts = [
                    m
                    if (u := one.vary(m, point)) is None
                    else type(m).model_validate(m.model_dump() | u)
                    for m in entered
                ]
                if parts == entered:
                    continue
                kpis = run(base_case, spec.model_copy(update={"modifications": parts})).kpis
            except ValueError:
                continue
            rows |= {f"{one.prefix}.{point}.{k}": kpis[k] for k in SWEEP_KPIS if k in kpis}
    return rows
