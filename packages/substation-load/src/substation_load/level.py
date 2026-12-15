"""The level: annual mean of the load of each substation, Eqs. (level) to (lambdaarea).

    L_i = C_i lambda_i
    ln lambda_g_i = b0 + b1 ln(h_i / C_i) + b2 ln(e_i / n_i)                       (gross)
    lambda_i = a_k lambda_g_i - phi P_res_i / C_i                                 (net)

a_k is solved so that the summed level of area k equals Lambda_k sum_{i in k} C_i, where the area
load factor is transferred from the calibration area,

    Lambda_k = Lambda_T I_k / I_T,   ln I_k = c_m m_k + c_h ln(h_k / C_k) + c_p p_k.

Covariates are clipped to the range of the fitting sample; a substation without usable covariates
keeps the area load factor. Where a measured circuit level exists (circuits.py) it replaces the
model, and the area total is not rescaled.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def area_load_factors(
    frame: pd.DataFrame, aggregates: pd.DataFrame, c: dict, calibration_area: str
) -> pd.Series:
    """Lambda_k for every area.

    frame: utility, capacity_mw, pv_mw for the substations of the estimate (p_k is their PV capacity
    over their capacity). aggregates: manufacturing_share and households_per_mw per area.
    """
    cap = frame.groupby("utility").capacity_mw.sum()
    pv = frame.groupby("utility").pv_mw.sum()
    ln_i = (
        c["area_index_manufacturing_share"] * aggregates.manufacturing_share
        + c["area_index_ln_households_per_capacity"] * np.log(aggregates.households_per_mw)
        + c["area_index_pv_per_capacity"] * (pv / cap)
    )
    index = np.exp(ln_i)
    return c["calibration_area_load_factor"] * index / index[calibration_area]


def gross_index(frame: pd.DataFrame, c: dict) -> np.ndarray:
    """exp(b1 ln(h/C) + b2 ln(e/n)) with clipped covariates; NaN where covariates are not usable.

    The intercept b0 cancels in the area scaling and is not applied.
    """
    cap = np.maximum(frame.capacity_mw.to_numpy(float), 1e-9)
    hh = frame.households.to_numpy(float)
    emp = (frame.manufacturing_employees + frame.tertiary_employees).to_numpy(float)
    est = frame.establishments.to_numpy(float)
    z1 = np.log(np.maximum(hh / cap, 1e-12))
    z2 = np.log(np.maximum(emp / np.maximum(est, 1.0), 1e-12))
    z1 = np.clip(z1, *c["ln_households_per_capacity_range"])
    z2 = np.clip(z2, *c["ln_employees_per_establishment_range"])
    usable = (
        (hh >= 0)
        & np.isfinite(emp)
        & (hh + emp > 0)
        & (cap > 0)
        & np.isfinite(z1)
        & np.isfinite(z2)
        & (est > 0)
    )
    return np.where(usable, np.exp(c["beta1"] * z1 + c["beta2"] * z2), np.nan)


def modelled_levels(frame: pd.DataFrame, area_lf: pd.Series, c: dict) -> pd.DataFrame:
    """lambda_i and L_i = C_i lambda_i from the load-factor model, scaled to each area's total.

    frame: utility, substation, capacity_mw, households, manufacturing_employees,
           tertiary_employees, establishments, pv_res_mw.
    """
    out = frame[["utility", "substation", "capacity_mw"]].copy()
    out["area_load_factor"] = out.utility.map(area_lf)
    idx = gross_index(frame, c)
    lam = out.area_load_factor.to_numpy(float).copy()
    phi = c["residential_pv_capacity_factor"]
    for u in out.utility.unique():
        m = np.where((out.utility.to_numpy() == u) & np.isfinite(idx))[0]
        if len(m) == 0:
            continue
        cap = out.capacity_mw.to_numpy(float)[m]
        sub = phi * frame.pv_res_mw.to_numpy(float)[m]
        total = float(np.sum(cap * out.area_load_factor.to_numpy(float)[m]))
        a = (total + float(np.sum(sub))) / float(np.sum(cap * idx[m]))
        lam[m] = a * idx[m] - sub / np.maximum(cap, 1e-9)
        assert abs(float(np.sum(cap * lam[m])) / total - 1.0) < 1e-9, f"{u}: area total moved"
    out["has_covariates"] = np.isfinite(idx)
    out["load_factor"] = lam
    out["level_mw"] = out.capacity_mw * out.load_factor
    return out


def apply_circuit_levels(levels: pd.DataFrame, measured: pd.Series) -> pd.DataFrame:
    """Replace the modelled level by the measured circuit level where one was accepted.

    measured: level in MW indexed by (utility, substation). The area total is not rescaled.
    """
    out = levels.copy()
    key = pd.MultiIndex.from_frame(out[["utility", "substation"]])
    hit = key.isin(measured.index)
    out["modelled_level_mw"] = out.level_mw
    out.loc[hit, "level_mw"] = measured.reindex(key[hit]).to_numpy()
    out.loc[hit, "load_factor"] = out.level_mw[hit] / np.maximum(out.capacity_mw[hit], 1e-9)
    out["level_source"] = np.where(hit, "circuit", "model")
    return out


# ---- estimation of the coefficients in the calibration area (the estimator's `fit`) -------------


def ols(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """Least squares coefficients and R^2."""
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    r2 = 1.0 - float(((y - X @ b) ** 2).sum()) / float(((y - y.mean()) ** 2).sum())
    return b, r2


def cross_validated_r2(X: np.ndarray, y: np.ndarray, seed: int = 20260803, folds: int = 5) -> float:
    parts = np.array_split(np.random.default_rng(seed).permutation(len(y)), folds)
    pred = np.full(len(y), np.nan)
    for i in range(folds):
        te = parts[i]
        tr = np.concatenate([parts[g] for g in range(folds) if g != i])
        b, *_ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
        pred[te] = X[te] @ b
    return 1.0 - float(((y - pred) ** 2).sum()) / float(((y - y.mean()) ** 2).sum())


def calibration_area_load_factor(listed: pd.DataFrame, metered: pd.Series, area: str) -> dict:
    """Lambda_T: the metered total of the calibration area over the capacity of all its listed
    distribution substations, including those without a metered series.

    listed: utility, substation, capacity_mw (features.Features.listed_substations).
    metered: metered annual mean per substation key, MW (features.calibration_target). A substation
    counts as metered when its annual mean exceeds 0.5 MW.
    """
    d = listed[listed.utility == area].copy()
    d["metered_mw"] = d.substation.map(metered)
    loaded = d.metered_mw.notna() & (d.metered_mw > 0.5)
    total, capacity = float(d.metered_mw[loaded].sum()), float(d.capacity_mw.sum())
    return dict(
        listed_substations=int(len(d)),
        metered_substations=int(loaded.sum()),
        metered_total_mw=total,
        listed_capacity_mw=capacity,
        recomputed=float(d.metered_mw[loaded].sum() / d.capacity_mw.sum()),
        metered=d[loaded][["substation", "capacity_mw", "metered_mw"]],
    )


def fitting_sample(metered: pd.DataFrame, covariates: pd.DataFrame) -> pd.DataFrame:
    """The metered substations the coefficients are fitted on.

    metered: substation, capacity_mw, metered_mw (the loaded, listed substations of the area).
    covariates: substation, households, manufacturing_employees, tertiary_employees,
        establishments, pv_res_mw, pv_mw.
    Kept: positive households, manufacturing and tertiary employment, and an annual mean that does
    not exceed the capacity.
    """
    s = metered.merge(covariates, on="substation", how="inner")
    s = s[(s.households > 0) & (s.manufacturing_employees > 0) & (s.tertiary_employees > 0)]
    return s[s.metered_mw / s.capacity_mw <= 1.0].copy()


def fit_load_factor_model(s: pd.DataFrame, phi: float) -> dict:
    """Eq. (lambda) on the gross load factor (metered mean + phi P_res) / C, and the clip ranges."""
    emp = s.manufacturing_employees + s.tertiary_employees
    z = np.column_stack(
        [np.log(s.households / s.capacity_mw), np.log(emp / np.maximum(s.establishments, 1.0))]
    )
    X = np.column_stack([np.ones(len(s)), z])
    y = np.log((s.metered_mw + phi * s.pv_res_mw) / s.capacity_mw)
    b, r2 = ols(X, y.to_numpy())
    return dict(
        fit_substations=int(len(s)),
        beta0=float(b[0]),
        beta1=float(b[1]),
        beta2=float(b[2]),
        r_squared=r2,
        cross_validated_r_squared=cross_validated_r2(X, y.to_numpy()),
        ln_households_per_capacity_range=[float(z[:, 0].min()), float(z[:, 0].max())],
        ln_employees_per_establishment_range=[float(z[:, 1].min()), float(z[:, 1].max())],
    )


def fit_area_index(s: pd.DataFrame) -> dict:
    """Eq. (lambdaarea) on the net load factor: manufacturing share, ln(h/C), PV per capacity."""
    emp = s.manufacturing_employees + s.tertiary_employees
    Xa = np.column_stack(
        [
            np.ones(len(s)),
            s.manufacturing_employees / emp,
            np.log(s.households / s.capacity_mw),
            s.pv_mw / s.capacity_mw,
        ]
    )
    ba, r2a = ols(Xa, np.log(s.metered_mw / s.capacity_mw).to_numpy())
    return dict(
        fit_substations=int(len(s)),
        constant=float(ba[0]),
        manufacturing_share=float(ba[1]),
        ln_households_per_capacity=float(ba[2]),
        pv_per_capacity=float(ba[3]),
        r_squared=r2a,
    )
