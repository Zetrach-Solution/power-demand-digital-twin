"""The estimator, end to end (Algorithm 1 of the manuscript).

    inputs -> substation list -> supply areas, covariates, bounded PV capacity
           -> level (load-factor model, area load factor, measured circuit levels)
           -> per area: nodal residuals, classes, reference shapes, behind-the-meter PV
           -> hourly net load d_i, gross demand g_i, PV v_i and the class of every substation

Class 1 (nodal balance): a residual exists at i, its mean exceeds 0.5 MW, q_i = mean residual / L_i
lies in [0.6, 1.4], and it is negative in no more than 1 % of the hours in which the area's
balances are measured. Then d_i(t) = R_i(t) and g_i = d_i + v_i.
Class 2 (transferred shape): g_i(t) = (L_i + mean v_i) s_i(t) and d_i = g_i - v_i.
"""
from __future__ import annotations

import json
import pathlib
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import circuits, level, line_flows, pv, registry, shape, supply_areas
from .config import AREAS, CALIBRATION_AREA, Constants
from .inputs import HOURS, Inputs

COVARIATES = ["households", "manufacturing_employees", "tertiary_employees", "establishments",
              "pv_res_mw", "pv_com_mw", "pv_mw"]


def substation_inputs(I: Inputs, cfg: Constants) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The substations of the estimate with capacity, covariates and bounded PV capacity."""
    loc = I.substation_locations()
    subs = registry.substation_list(I.capacity_tables(), loc, cfg.substation_list)
    assignment = supply_areas.assign_cells(I.grid_cells(), loc)
    pv_res, pv_com = I.pv_capacity_cells()
    owners = supply_areas.owner_totals(assignment, I.population_census(), I.economic_census(),
                                       pv_res, pv_com)
    owners = owners.merge(loc[["utility", "station_id", "lat", "lon", "opcap_mva"]],
                          on=["utility", "station_id"], how="left").rename(
                              columns={"opcap_mva": "capacity_mw"})
    bounded, bound_summary = supply_areas.bound_pv(owners)
    keyed = registry.located_keys(loc)
    totals = supply_areas.substation_totals(bounded, keyed)
    registered = supply_areas.substation_totals(owners, keyed)[["utility", "substation", "pv_mw"]]
    frame = subs.merge(totals, on=["utility", "substation"], how="left").merge(
        registered.rename(columns={"pv_mw": "pv_registered_mw"}), on=["utility", "substation"],
        how="left")
    frame["has_cells"] = frame.households.notna()
    return frame, bound_summary


def levels(I: Inputs, frame: pd.DataFrame, cfg: Constants) -> tuple[pd.DataFrame, pd.Series,
                                                                    pd.DataFrame, pd.DataFrame]:
    # The area index reads the registered PV capacity of the area, before the hosting bound.
    lf_frame = frame.assign(pv_mw=frame.pv_registered_mw.fillna(0.0))
    area_lf = level.area_load_factors(lf_frame, I.area_aggregates(), cfg.level, CALIBRATION_AREA)
    lev = level.modelled_levels(frame.assign(pv_res_mw=frame.pv_res_mw.fillna(0.0)), area_lf,
                                cfg.level)
    c = {**cfg.level, **cfg.implementation}
    table = circuits.circuit_values(I.line_flows(CALIBRATION_AREA), I.tokyo_circuit_members(),
                                    I.tokyo_circuit_grades(), I.tokyo_circuit_connections(),
                                    I.tokyo_duplicate_line_series(), c)
    meas = circuits.measured_levels(table, lev[lev.utility == CALIBRATION_AREA], c)
    measured = pd.Series(meas.level_mw.to_numpy(),
                         index=pd.MultiIndex.from_arrays([[CALIBRATION_AREA] * len(meas),
                                                          meas.substation]))
    return level.apply_circuit_levels(lev, measured), area_lf, table, meas


def estimate_area(area: str, I: Inputs, frame: pd.DataFrame, lev: pd.DataFrame,
                  cfg: Constants) -> dict:
    s, b, impl = cfg.shape, cfg.balance, cfg.implementation
    f = frame[frame.utility == area].set_index("substation")
    L = lev[lev.utility == area].set_index("substation").level_mw
    keys = list(f.index)

    # nodal residuals and the hours in which the area's balances are measured
    lines = I.line_flows(area)
    if area == CALIBRATION_AREA:
        # Tokyo's reference profiles are the sums of the lines metered at each substation; its
        # nodal residuals decide Class 1 (see docs/REPORT.md).
        R, own = line_flows.residuals_from_endpoint_table(lines, I.tokyo_line_endpoints(),
                                                          {**b, **impl})
        reference_source = own
    else:
        R = line_flows.residuals_from_direction_labels(lines, {**b, **impl})
        reference_source = R
    with_cells = set(f.index[f.has_cells])
    balance = [k for k in R.columns if k in with_cells and k in L.index]
    covered = line_flows.covered_hours(R, balance, impl)

    # covariates: a substation without cells takes the area median and no PV
    cov = f[COVARIATES].copy()
    med = cov.loc[f.has_cells, ["households", "manufacturing_employees",
                                "tertiary_employees"]].median()
    nocells = ~f.has_cells.to_numpy()
    for col in ("households", "manufacturing_employees", "tertiary_employees"):
        cov.loc[nocells, col] = med[col]
    for col in ("establishments", "pv_res_mw", "pv_com_mw", "pv_mw"):
        cov.loc[nocells, col] = 0.0

    # behind-the-meter PV
    vis = float(pv.visible_share(I.pv_registry_size_bands())[area])
    w_com = pv.commercial_weight(float(cov.pv_res_mw.sum()), float(cov.pv_com_mw.sum()), vis,
                                 cfg.pv)
    p_eff = (cov.pv_res_mw + w_com * cov.pv_com_mw).to_numpy(float)
    profile = pv.area_profile(I.area_pv_potential(area), I.area_pv_curtailment(area), vis)
    per_mw = profile / max(float(p_eff.sum()), 1e-6)
    PV = pv.allocate(p_eff, profile)

    # shapes from the reference pool
    refs, ref_shapes = shape.reference_pool(reference_source, L, dict(zip(keys, p_eff)), per_mw,
                                            covered, s)
    if len(refs) < impl["min_reference_pool"]:
        raise ValueError(f"{area}: only {len(refs)} admissible references")
    shapes, chosen = shape.transferred_shapes(keys, refs, ref_shapes, cov, L, s, impl)

    Lv = L.reindex(keys).to_numpy(float)
    gross = shapes * (Lv + p_eff * per_mw.mean())[:, None]
    net = gross - PV

    # Class 1: the nodal balance closes
    lo, hi = b["class1_ratio"]
    basis = covered if covered.any() else np.ones(len(HOURS), dtype=bool)
    klass = np.full(len(keys), 2, dtype=np.int8)
    rbar = np.full(len(keys), np.nan)
    neg = np.full(len(keys), np.nan)
    for i, k in enumerate(keys):
        if k not in R.columns:
            continue
        r = R[k].to_numpy()
        rbar[i] = r.mean()
        neg[i] = float((r[basis] < 0).mean())
        if not (Lv[i] > 0 and rbar[i] > b["min_mean_residual_mw"]):
            continue
        if lo <= rbar[i] / Lv[i] <= hi and neg[i] <= s["max_negative_share"]:
            net[i] = r
            gross[i] = r + PV[i]
            klass[i] = 1

    table = pd.DataFrame(dict(
        utility=area, substation=keys, capacity_mw=f.capacity_mw.to_numpy(),
        level_mw=Lv, level_source=lev[lev.utility == area].set_index("substation")
        .level_source.reindex(keys).to_numpy(),
        load_factor=lev[lev.utility == area].set_index("substation").load_factor
        .reindex(keys).to_numpy(),
        has_cells=f.has_cells.to_numpy(), pv_capacity_mw=cov.pv_mw.to_numpy(),
        pv_effective_mw=p_eff, mean_residual_mw=rbar,
        residual_to_level=rbar / np.where(Lv > 0, Lv, np.nan),
        negative_hour_share=neg, reference=[k in set(refs) for k in keys], klass=klass,
        mean_net_mw=net.mean(1), mean_gross_mw=gross.mean(1), mean_pv_mw=PV.mean(1)))
    info = dict(area=area, substations=len(keys), class1=int((klass == 1).sum()),
                references=len(refs), balance_substations=len(balance),
                covered_share=float(covered.mean()), visible_share=vis, commercial_weight=w_com,
                effective_pv_mw=float(p_eff.sum()), area_pv_mean_mw=float(profile.mean()))
    return dict(keys=keys, net=net, gross=gross, pv=PV, table=table, chosen=chosen, info=info)


def write_hourly(path: pathlib.Path, area: str, r: dict) -> None:
    keys = r["keys"]
    order = np.argsort(np.array(keys, dtype=object), kind="mergesort")
    n, H = len(keys), len(HOURS)
    klass = r["table"].klass.to_numpy()[order]
    tbl = pa.table({
        "substation": pa.array(np.repeat(np.array(keys, dtype=object)[order], H), pa.string()),
        "hour": pa.array(np.tile(HOURS.to_numpy(), n), pa.timestamp("s")),
        "net_load_mw": pa.array(np.round(r["net"][order], 3).ravel(), pa.float64()),
        "gross_demand_mw": pa.array(np.round(r["gross"][order], 3).ravel(), pa.float64()),
        "pv_mw": pa.array(np.round(r["pv"][order], 3).ravel(), pa.float64()),
        "class": pa.array(np.repeat(klass, H), pa.int8()),
    })
    pq.write_table(tbl, path / f"hourly_{area}.parquet", compression="zstd")


def run(inputs: pathlib.Path, out: pathlib.Path, cfg: Constants, areas=AREAS) -> None:
    out.mkdir(parents=True, exist_ok=True)
    I = Inputs(inputs)
    t0 = time.time()
    frame, bound = substation_inputs(I, cfg)
    lev, area_lf, circuit_table, meas = levels(I, frame, cfg)
    print(f"[level] {len(lev):,} substations; {len(meas)} measured circuit levels; "
          f"area load factors {area_lf.min():.4f} to {area_lf.max():.4f} ({time.time()-t0:.0f} s)",
          flush=True)
    tables, infos, chosen = [], [], []
    for area in areas:
        t1 = time.time()
        r = estimate_area(area, I, frame, lev, cfg)
        write_hourly(out, area, r)
        tables.append(r["table"])
        infos.append(r["info"])
        chosen += [(area, *c) for c in r["chosen"]]
        i = r["info"]
        print(f"  {area:9} {i['substations']:5} substations, Class 1 {i['class1']:4}, "
              f"references {i['references']:4}, covered {100*i['covered_share']:.1f} % "
              f"({time.time()-t1:.0f} s)", flush=True)
    sub = pd.concat(tables, ignore_index=True)
    sub = sub.merge(frame[["utility", "substation"] + COVARIATES[:4]], on=["utility", "substation"],
                    how="left")
    sub.to_csv(out / "substations.csv", index=False, encoding="utf-8")
    pd.DataFrame(chosen, columns=["utility", "substation", "rank", "reference", "distance",
                                  "weight"]).to_csv(out / "references.csv", index=False,
                                                    encoding="utf-8")
    circuit_table.to_csv(out / "tokyo_circuits.csv", index=False, encoding="utf-8")
    meas.to_csv(out / "tokyo_circuit_levels.csv", index=False, encoding="utf-8")
    bound.to_csv(out / "pv_bound.csv", index=False, encoding="utf-8")
    summary = dict(area_load_factors=area_lf.round(6).to_dict(), areas=infos,
                   substations=int(len(sub)), class1=int((sub.klass == 1).sum()))
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"[done] {len(sub):,} substations, Class 1 {summary['class1']:,} "
          f"({time.time()-t0:.0f} s) -> {out}")
