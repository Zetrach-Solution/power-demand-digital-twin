"""Feature building: the deterministic steps from the input files to the frames the estimator takes.

    inputs -> substation list (registry.py)
           -> supply areas on the 1 km grid, census covariates, PV capacity per substation and the
              PV hosting bound (supply_areas.py)
           -> nodal residuals and reference profiles per area (line_flows.py)
           -> measured circuit flows of the calibration area (circuits.py)
           -> the area PV output V_k(t) and visible share (pv.py)

Nothing here is fitted and nothing reads ground truth, except `calibration_target`, which turns the
calibration area's metered flows into the target `fit` takes. Each frame has a schema
(schemas.py). The steps take frames and return frames; reading files is inputs.py's alone, so the
step can move to the warehouse (dbt) without touching the estimator.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import pandas as pd

from . import circuits, line_flows, pv, registry, schemas, supply_areas
from .config import AREAS, CALIBRATION_AREA, Constants
from .inputs import RawInputs, RawTruth

COVARIATES = [
    "households",
    "manufacturing_employees",
    "tertiary_employees",
    "establishments",
    "pv_res_mw",
    "pv_com_mw",
    "pv_mw",
]


@dataclass(frozen=True)
class AreaFeatures:
    """One service area's hourly features.

    residuals: hours x substations, the nodal residuals R_i(t) (MW) that decide Class 1.
    reference_profiles: hours x substations, the measured profiles lent as reference shapes: in the
        calibration area the sums of the lines metered at each substation, elsewhere the residuals.
    pv_profile: V_k(t), MW, the area's visible PV output on the hour grid.
    hours: the hour grid of the inputs' fiscal year (inputs.hours), the index of the three.
    """

    area: str
    residuals: pd.DataFrame
    reference_profiles: pd.DataFrame
    pv_profile: pd.Series
    hours: pd.DatetimeIndex


@dataclass(frozen=True)
class Features:
    """What the estimator's `fit` and `predict` take (schemas.py names each frame's columns).

    substations: every substation of the estimate in all ten areas, with capacity, covariates and
        PV capacity (the area load factors are formed over all areas, whichever are predicted).
    listed_substations: every distribution substation of the capacity tables, located or not.
    areas: per area, the census aggregates and the visible share.
    circuits: the measured circuits of the calibration area; None when it is not among `hourly`.
    hourly: the hourly features of the areas to estimate, in order.
    pv_bound: per area, what the PV hosting bound moved (a record, not an input of the model).
    """

    substations: pd.DataFrame
    listed_substations: pd.DataFrame
    areas: pd.DataFrame
    circuits: pd.DataFrame | None
    hourly: dict[str, AreaFeatures] = field(default_factory=dict)
    pv_bound: pd.DataFrame | None = None


def substation_frames(
    raw: RawInputs, cfg: Constants
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The substations of the estimate, the listed distribution substations, the PV bound record.

    A substation of the estimate is a distribution substation of the capacity tables that appears
    in the substation list with a location. Its covariates are summed over the 1 km cells nearest
    to it; its PV capacity is given after the hosting bound and, as registered, before it.
    """
    loc = raw.substation_locations
    c = cfg.substation_list.model_dump()
    listed = registry.distribution_substations(raw.capacity_tables, c)
    subs = registry.substation_list(raw.capacity_tables, loc, c)
    assignment = supply_areas.assign_cells(raw.grid_cells, loc)
    owners = supply_areas.owner_totals(
        assignment,
        raw.population_census,
        raw.economic_census,
        raw.pv_residential,
        raw.pv_commercial,
    )
    owners = owners.merge(
        loc[["utility", "station_id", "lat", "lon", "opcap_mva"]],
        on=["utility", "station_id"],
        how="left",
    ).rename(columns={"opcap_mva": "capacity_mw"})
    bounded, bound_summary = supply_areas.bound_pv(owners)
    keyed = registry.located_keys(loc)
    totals = supply_areas.substation_totals(bounded, keyed)
    registered = supply_areas.substation_totals(owners, keyed)[
        ["utility", "substation", "pv_mw", "pv_res_mw"]
    ].rename(columns={"pv_mw": "pv_registered_mw", "pv_res_mw": "pv_res_registered_mw"})
    frame = subs.merge(totals, on=["utility", "substation"], how="left").merge(
        registered, on=["utility", "substation"], how="left"
    )
    frame["has_cells"] = frame.households.notna()
    return (
        schemas.SUBSTATION_FEATURES.validate(frame),
        schemas.LISTED_SUBSTATIONS.validate(listed),
        bound_summary,
    )


def area_frame(raw: RawInputs) -> pd.DataFrame:
    """Per area: the census aggregates of Eq. (lambdaarea) and the visible share of PV capacity."""
    out = raw.area_aggregates.set_index("utility")[["manufacturing_share", "households_per_mw"]]
    vis = pv.visible_share(raw.pv_registry_size_bands.set_index("utility"))
    return schemas.AREA_FEATURES.validate(out.assign(visible_share=vis.reindex(out.index)))


def area_hourly(
    area: str, lines: pd.DataFrame, raw: RawInputs, areas: pd.DataFrame, cfg: Constants
) -> AreaFeatures:
    """The nodal residuals, reference profiles and PV output of one area."""
    c = {**cfg.balance.model_dump(), **cfg.implementation.model_dump()}
    grid = raw.hours
    if area == CALIBRATION_AREA:
        # Tokyo's reference profiles are the sums of the lines metered at each substation; its
        # nodal residuals decide Class 1.
        R, reference = line_flows.residuals_from_endpoint_table(
            lines, raw.tokyo_line_endpoints, c, grid
        )
    else:
        R = line_flows.residuals_from_direction_labels(lines, c, grid)
        reference = R
    potential = raw.area_pv_potential[raw.area_pv_potential.utility == area]
    curtailment = raw.area_pv_curtailment[raw.area_pv_curtailment.utility == area]
    profile = pv.area_profile(
        potential.set_index("hour")["pv_potential_mw"].sort_index(),
        curtailment.set_index("hour")["pv_curtail_mw"].sort_index(),
        float(areas.at[area, "visible_share"]),
        grid,
    )
    return AreaFeatures(
        area=area,
        residuals=schemas.HOURLY_BY_SUBSTATION.validate(R),
        reference_profiles=schemas.HOURLY_BY_SUBSTATION.validate(reference),
        pv_profile=pd.Series(profile, index=R.index, name="pv_mw"),
        hours=grid,
    )


def circuit_frame(lines: pd.DataFrame, raw: RawInputs, cfg: Constants) -> pd.DataFrame:
    """The calibration area's 66 kV circuits: annual mean flow and whether the records allow use."""
    return circuits.circuit_values(
        lines,
        raw.tokyo_circuit_members,
        raw.tokyo_circuit_grades,
        raw.tokyo_circuit_connections,
        set(raw.tokyo_duplicate_line_series.equipment_id),
        {**cfg.level.model_dump(), **cfg.implementation.model_dump()},
        raw.hours,
    )


def base_features(raw: RawInputs, cfg: Constants) -> Features:
    """The features of every area that do not depend on hourly data; no area to estimate yet."""
    subs, listed, bound = substation_frames(raw, cfg)
    return Features(subs, listed, area_frame(raw), None, {}, bound)


def with_areas(base: Features, raw: RawInputs, cfg: Constants, areas: tuple[str, ...]) -> Features:
    """`base` with the hourly features of `areas` (and the measured circuits, with Tokyo)."""
    unknown = [a for a in areas if a not in AREAS]
    if unknown:
        raise ValueError(f"unknown areas {unknown}; the areas are {list(AREAS)}")
    hourly, circuit_table = {}, None
    for area in areas:
        lines = raw.line_flows[area]
        if area == CALIBRATION_AREA:
            circuit_table = circuit_frame(lines, raw, cfg)
        hourly[area] = area_hourly(area, lines, raw, base.areas, cfg)
        del lines
    return replace(base, circuits=circuit_table, hourly=hourly)


def build_features(raw: RawInputs, cfg: Constants, areas: tuple[str, ...] = AREAS) -> Features:
    """Every feature the estimator needs to estimate `areas`."""
    return with_areas(base_features(raw, cfg), raw, cfg, areas)


def calibration_target(truth: RawTruth) -> pd.Series:
    """Metered annual mean load per calibration-area substation, MW: `fit`'s target.

    The transformer series of each substation are summed hour by hour (through the published name
    map) and averaged over the hours with a published value.
    """
    t = truth.tokyo_transformer_flows.merge(
        truth.tokyo_truth_name_map, on="station_name", how="inner"
    )
    y = t.groupby(["substation", "hour"], observed=True)["flow_mw"].sum().groupby(level=0).mean()
    return schemas.CALIBRATION_TARGET.validate(y.rename("metered_mw"))
