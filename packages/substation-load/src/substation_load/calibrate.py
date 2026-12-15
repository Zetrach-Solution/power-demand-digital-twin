"""Calibration in the Tokyo area: recompute every constant marked "calibration area" that has a
closed-form fit, and compare it with config/constants.toml.

The estimator never calls this module; it reads its constants from the configuration. Running
calibration shows where those constants come from:

  * Lambda_T, the metered total of the calibration area divided by the capacity of all listed
    distribution substations, including those without a metered series;
  * the load-factor model, Eq. (lambda), fitted on the metered substations with positive covariates
    whose annual mean does not exceed their capacity (1,126), on the gross load factor
    (metered mean + phi P_res) / C;
  * the clip ranges, the range of the fitting sample;
  * the area index, Eq. (lambdaarea), fitted on the same substations on the net load factor with
    the manufacturing share, ln(households / capacity) and registered PV capacity per capacity.

Ground truth enters here, inside the calibration area, and nowhere else.
"""
from __future__ import annotations

import json
import pathlib

import numpy as np
import pandas as pd

from . import registry, supply_areas
from .config import CALIBRATION_AREA, Constants
from .inputs import Inputs
from .truth import Truth


def _covariates(I: Inputs, bounded: bool) -> pd.DataFrame:
    loc = I.substation_locations()
    pv_res, pv_com = I.pv_capacity_cells()
    owners = supply_areas.owner_totals(supply_areas.assign_cells(I.grid_cells(), loc),
                                       I.population_census(), I.economic_census(), pv_res, pv_com)
    if bounded:
        owners = owners.merge(loc[["utility", "station_id", "lat", "lon", "opcap_mva"]],
                              on=["utility", "station_id"], how="left").rename(
                                  columns={"opcap_mva": "capacity_mw"})
        owners, _ = supply_areas.bound_pv(owners)
    return supply_areas.substation_totals(owners, registry.located_keys(loc))


def _ols(X, y):
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    r2 = 1.0 - float(((y - X @ b) ** 2).sum()) / float(((y - y.mean()) ** 2).sum())
    return b, r2


def _cv_r2(X, y, seed=20260803, folds=5):
    parts = np.array_split(np.random.default_rng(seed).permutation(len(y)), folds)
    pred = np.full(len(y), np.nan)
    for i in range(folds):
        te = parts[i]
        tr = np.concatenate([parts[g] for g in range(folds) if g != i])
        b, *_ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
        pred[te] = X[te] @ b
    return 1.0 - float(((y - pred) ** 2).sum()) / float(((y - y.mean()) ** 2).sum())


def calibrate(inputs: pathlib.Path, truth: pathlib.Path, cfg: Constants) -> dict:
    I, T = Inputs(inputs), Truth(truth)
    lc = cfg.level
    phi = lc["residential_pv_capacity_factor"]
    d = registry.distribution_substations(I.capacity_tables(), cfg.substation_list)
    d = d[d.utility == CALIBRATION_AREA].copy()
    d["metered_mw"] = d.substation.map(T.annual_mean_by_map())
    loaded = d.metered_mw.notna() & (d.metered_mw > 0.5)
    lam_T = float(d.metered_mw[loaded].sum() / d.capacity_mw.sum())

    out = dict(listed_substations=int(len(d)), metered_substations=int(loaded.sum()),
               metered_total_mw=float(d.metered_mw[loaded].sum()),
               listed_capacity_mw=float(d.capacity_mw.sum()),
               calibration_area_load_factor=lam_T)

    for bounded in (True, False):
        cov = _covariates(I, bounded)
        cov = cov[cov.utility == CALIBRATION_AREA]
        s = d[loaded].merge(cov, on="substation", how="inner")
        s = s[(s.households > 0) & (s.manufacturing_employees > 0) & (s.tertiary_employees > 0)]
        s = s[s.metered_mw / s.capacity_mw <= 1.0].copy()
        emp = s.manufacturing_employees + s.tertiary_employees
        z = np.column_stack([np.log(s.households / s.capacity_mw),
                             np.log(emp / np.maximum(s.establishments, 1.0))])
        X = np.column_stack([np.ones(len(s)), z])
        y = np.log((s.metered_mw + phi * s.pv_res_mw) / s.capacity_mw)
        b, r2 = _ols(X, y.to_numpy())
        tag = "bounded_pv" if bounded else "registry_pv"
        out[f"load_factor_model_{tag}"] = dict(
            fit_substations=int(len(s)), beta0=float(b[0]), beta1=float(b[1]), beta2=float(b[2]),
            r_squared=r2, cross_validated_r_squared=_cv_r2(X, y.to_numpy()),
            ln_households_per_capacity_range=[float(z[:, 0].min()), float(z[:, 0].max())],
            ln_employees_per_establishment_range=[float(z[:, 1].min()), float(z[:, 1].max())])
        Xa = np.column_stack([np.ones(len(s)), s.manufacturing_employees / emp,
                              np.log(s.households / s.capacity_mw), s.pv_mw / s.capacity_mw])
        ba, r2a = _ols(Xa, np.log(s.metered_mw / s.capacity_mw).to_numpy())
        out[f"area_index_{tag}"] = dict(fit_substations=int(len(s)), constant=float(ba[0]),
                                        manufacturing_share=float(ba[1]),
                                        ln_households_per_capacity=float(ba[2]),
                                        pv_per_capacity=float(ba[3]), r_squared=r2a)

    m = out["load_factor_model_bounded_pv"]
    a = out["area_index_registry_pv"]
    compare = {
        "calibration_area_load_factor": (lam_T, lc["calibration_area_load_factor"]),
        "beta0": (m["beta0"], lc["beta0"]), "beta1": (m["beta1"], lc["beta1"]),
        "beta2": (m["beta2"], lc["beta2"]), "fit_substations": (m["fit_substations"],
                                                                 lc["fit_substations"]),
        "r_squared": (m["r_squared"], lc["r_squared"]),
        "ln_households_per_capacity_range": (m["ln_households_per_capacity_range"],
                                             lc["ln_households_per_capacity_range"]),
        "ln_employees_per_establishment_range": (m["ln_employees_per_establishment_range"],
                                                 lc["ln_employees_per_establishment_range"]),
        "area_index_manufacturing_share": (a["manufacturing_share"],
                                           lc["area_index_manufacturing_share"]),
        "area_index_ln_households_per_capacity": (a["ln_households_per_capacity"],
                                                  lc["area_index_ln_households_per_capacity"]),
        "area_index_pv_per_capacity": (a["pv_per_capacity"], lc["area_index_pv_per_capacity"]),
    }
    out["against_configuration"] = {
        k: dict(recomputed=v[0], configured=v[1],
                max_abs_difference=float(np.max(np.abs(np.subtract(v[0], v[1])))))
        for k, v in compare.items()}
    return out


def main(inputs, truth, cfg, out_path=None):
    r = calibrate(pathlib.Path(inputs), pathlib.Path(truth), cfg)
    txt = json.dumps(r, indent=1)
    print(txt)
    if out_path:
        pathlib.Path(out_path).write_text(txt, encoding="utf-8")
    return r
