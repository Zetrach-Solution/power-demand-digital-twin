"""The shape: hourly profile of the load, Eq. (knn).

A measured residual is lent to other substations as a reference profile only if it is physically
admissible as the load of one distribution substation:

  * its mean over the level lies in [0.5, 2] (rejects balances dominated by through-flow);
  * its mean gross demand exceeds 0.5 MW;
  * its midday mean (11-14 h) is no more than 15 % below the shoulders (9, 10, 15, 16 h), which
    rejects profiles that still contain PV output;
  * its gross residual is negative in no more than 1 % of the hours in which the area's balances
    are measured (the sign condition).

Gross means before the PV offset: g_j(t) = R_j(t) + v_j(t). Each substation is matched to the five
nearest references of its own area in a standardized space of four supply-area covariates
(logarithms of households, manufacturing and tertiary employment, and PV capacity relative to the
level), and its shape is the similarity-weighted mean of their normalized gross profiles,

    s_i(t) = sum_j w_ij g_j(t)/gbar_j / sum_j w_ij,   w_ij = 1 / (delta_ij + 0.1),

rescaled to unit annual mean.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .inputs import HOURS


def reference_pool(
    R: pd.DataFrame, level: pd.Series, pv: dict, per_mw: np.ndarray, covered: np.ndarray, s: dict
) -> tuple[list[str], np.ndarray]:
    """The admissible references and their normalized gross profiles.

    R: residual (hours x substations); level: L_j; pv: effective PV capacity P_eff_j;
    per_mw: area PV output per MW of effective capacity; covered: balance-measured hours.
    """
    hour = HOURS.hour.to_numpy()
    mid = np.isin(hour, s["midday_hours"]) & covered
    sho = np.isin(hour, s["shoulder_hours"]) & covered
    basis = covered if covered.any() else np.ones(len(HOURS), dtype=bool)
    lo, hi = s["reference_ratio"]
    keys, shapes = [], []
    for k in sorted(R.columns):
        if k not in level.index or k not in pv:
            continue
        L = float(level[k])
        r = R[k].to_numpy()
        if not (L > 0 and lo <= r.mean() / L <= hi):
            continue
        g = r + pv[k] * per_mw
        gbar = g[basis].mean()
        if gbar <= s["reference_min_mean_gross_mw"]:
            continue
        if (
            sho.any()
            and g[sho].mean() > 1e-6
            and 1.0 - g[mid].mean() / g[sho].mean() > s["reference_max_midday_dip"]
        ):
            continue
        if float((g[basis] < 0).mean()) > s["max_negative_share"]:
            continue
        keys.append(k)
        shapes.append(g / gbar)
    return keys, (np.vstack(shapes) if shapes else np.empty((0, len(HOURS))))


def features(cov: pd.DataFrame, level: pd.Series, impl: dict) -> np.ndarray:
    """The four similarity covariates of each substation (rows of cov, in order)."""
    notional = np.maximum(
        level.reindex(cov.index).to_numpy(float) / impl["reference_pv_feature_level_to_capacity"],
        1e-6,
    )
    return np.column_stack(
        [
            np.log1p(cov.households.to_numpy(float)),
            np.log1p(cov.manufacturing_employees.to_numpy(float)),
            np.log1p(cov.tertiary_employees.to_numpy(float)),
            np.clip(cov.pv_mw.to_numpy(float) / notional, 0.0, impl["reference_pv_feature_max"]),
        ]
    )


def transferred_shapes(
    targets: list[str],
    refs: list[str],
    ref_shapes: np.ndarray,
    cov: pd.DataFrame,
    level: pd.Series,
    s: dict,
    impl: dict,
) -> tuple[np.ndarray, list]:
    """Shape of every target substation from its five nearest references.

    Returns the shapes (targets x hours) and the chosen references (target, rank, reference,
    distance, weight).
    """
    F_ref = features(cov.loc[refs], level, impl)
    mu, sd = F_ref.mean(0), F_ref.std(0) + 1e-9
    Zr = (F_ref - mu) / sd
    Zt = (features(cov.loc[targets], level, impl) - mu) / sd
    k = s["references"]
    out = np.empty((len(targets), ref_shapes.shape[1]))
    chosen = []
    pos = np.arange(len(refs))
    for i in range(len(targets)):
        d2 = ((Zr - Zt[i]) ** 2).sum(1)
        nn = np.lexsort((pos, d2))[:k]  # by distance, ties by reference order
        dist = np.sqrt(d2[nn])
        w = 1.0 / (dist + s["weight_offset"])
        w /= w.sum()
        shape = (ref_shapes[nn] * w[:, None]).sum(0)
        m = shape.mean()
        if not m > 1e-9:
            raise ValueError(f"{targets[i]}: the blended reference shape has no positive mean")
        out[i] = shape / m
        chosen += [
            (targets[i], r + 1, refs[int(j)], float(dist[r]), float(w[r])) for r, j in enumerate(nn)
        ]
    return out, chosen
