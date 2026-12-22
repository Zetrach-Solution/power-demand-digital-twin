"""Behind-the-meter PV: the area profile and its allocation to substations, Eq. (pv).

    v_i(t) = P_eff_i * V_k(t) / sum_{j in k} P_eff_j,      P_eff_i = P_res_i + w_com_k * P_com_i

V_k(t) is the output of the area's registered PV (published output potential net of the operator's
published curtailment), scaled to the visible share: the share of registered capacity in plants
below 2 MW, since larger plants connect above the distribution substations. Residential capacity is
always connected below a substation; w_com_k admits the part of the commercial capacity that is
below 2 MW, so that the effective capacity of the area matches the registry's capacity in that size
band.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .inputs import hourly


def visible_share(size_bands: pd.DataFrame) -> pd.Series:
    """Share of registered capacity in plants below 2 MW, per area."""
    below = (
        size_bands.below_10kw_mw + size_bands.from_10_to_50kw_mw + size_bands.from_50kw_to_2mw_mw
    )
    return below / (below + size_bands.from_2mw_mw)


def area_profile(
    potential: pd.Series, curtailment: pd.Series, visible: float, grid: pd.DatetimeIndex
) -> np.ndarray:
    """V_k(t), MW, on the hour grid: max(potential - curtailment, 0) times the visible share; 0 where not published."""
    p = hourly(potential, grid)
    c = hourly(curtailment, grid).fillna(0.0)
    v = (p - c).clip(lower=0.0).fillna(0.0)
    return v.to_numpy() * visible


def commercial_weight(res_mw: float, com_mw: float, visible: float, c: dict) -> float:
    """w_com_k: the share of the commercial band admitted so that the area's effective capacity
    equals the visible share of its registered capacity."""
    lo, hi = c["commercial_weight_range"]
    return float(min(hi, max(lo, (visible * (res_mw + com_mw) - res_mw) / max(com_mw, 1e-6))))


def allocate(effective_mw: np.ndarray, profile: np.ndarray) -> np.ndarray:
    """v_i(t) for each substation (rows) and hour (columns)."""
    per_mw = profile / max(float(effective_mw.sum()), 1e-6)
    return np.outer(effective_mw, per_mw)
