#!/usr/bin/env python3
"""P5: a load factor per station (the structural model applied station by station; the candidate fix for the +33% Q4 late-night bias).

Today: level_n = cap_n × LF_real (one value per area) × P(load). One load factor per area overstates suburban
  stations with much PV (little air conditioning and industry, so a low true load factor) and understates city-centre ones.
This script: refit LF_n = f(manufacturing share_n, log(households/capacity)_n) on TEPCO's loaded stations (nameplate
  caliber, the LF_real family), apply it per station, and keep each area's sum exactly at the macro level already
  validated (only the distribution changes, so the v6 verdict stands).
Verdict: the station-level APE against TEPCO ground truth (before/after), the Q4 late-night bias, and the monthly blind
  validation left unchanged.
"""

import pathlib
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt.engine.estimate.v6_5 import REGIONS, ROOT, covariates, norm2, qdf

# -- 1) LF_true and the covariates of TEPCO's loaded stations --
print(
    "=== 1) Fit of the per-station load factor model (TEPCO loaded stations, nameplate caliber) ===",
    flush=True,
)
tru = qdf(
    """SELECT k.key, avg(x.mw) mw FROM (
    SELECT k2.key, tb.ts, sum(tb.flow_mw) mw FROM validation.tepco_bank_fy2024_full tb
    JOIN validation.station_key_map k2 ON k2.utility='TEPCO' AND k2.kind='truth' AND k2.src_name=tb.station_norm
    GROUP BY 1,2) x(key,ts,mw)
  JOIN validation.station_key_map k ON k.key=x.key AND k.utility='TEPCO' AND k.kind='truth' GROUP BY 1""",
    ["key", "mw"],
    ["mw"],
).set_index("key")["mw"]
ros = qdf(
    """SELECT name, coalesce(equip_mw,opcap_mw) cap, coalesce(sec_kv,'') sec
             FROM canonical.haihen_roster
             WHERE utility='TEPCO' AND coalesce(equip_mw,opcap_mw) BETWEEN 0.1 AND 150""",
    ["nm", "cap", "sec"],
    ["cap"],
)
import re as _re


def bad(x):
    s = str(x.sec)
    for v in ("500", "275", "220", "187", "154", "110", "77", "66"):
        if v in s:
            return True
    if _re.search(r"中間|開閉", str(x.nm)):  # cjk-ok: data
        return True
    has_dist = bool(_re.search(r"6\.6|6kV|3\.3|3kV|低圧|以下", s))  # cjk-ok: data
    if _re.search(r"22|33", s) and not has_dist:
        return True
    return False


ros = ros[~ros.apply(bad, axis=1)].copy()
ros["key"] = ros.nm.map(norm2)
ros = ros.drop_duplicates("key").set_index("key")
cov = covariates("TEPCO")
d = ros.join(cov[["hh", "manu", "tert"]], how="inner")
d["truth"] = tru.reindex(d.index)
d = d[d.truth.notna() & (d.truth > 0.5)]
d["lf"] = (d.truth / d.cap).clip(0.02, 1.0)
d["manu_share"] = d.manu / (d.manu + d.tert + 1.0)
d["log_hh_cap"] = np.log((d.hh + 1) / d.cap)
X = np.column_stack([np.ones(len(d)), d.manu_share, d.log_hh_cap])
y = np.log(d.lf.values)  # log space: multiplicative error, and LF stays above zero
b, *_ = np.linalg.lstsq(X, y, rcond=None)
pred = np.exp(X @ b)
r2 = 1 - np.sum((np.log(pred) - y) ** 2) / np.sum((y - y.mean()) ** 2)
print(
    f"  fit on {len(d)} stations  log-OLS: lnLF = {b[0]:.3f} {b[1]:+.3f}·manu_share {b[2]:+.4f}·ln(households/cap)  R²={r2:.3f}"
)
# Station APE (level only, judged on ground truth): one load factor vs the structural one. Both are scaled so the area
# sum equals the truth sum, so this compares the distribution alone.
lf_flat = d.truth.sum() / d.cap.sum()
lvl_flat = d.cap * lf_flat
lvl_str = d.cap * pred * (d.truth.sum() / np.sum(d.cap * pred))
ape_flat = np.abs(lvl_flat - d.truth) / d.truth * 100
ape_str = np.abs(lvl_str - d.truth) / d.truth * 100
print(
    f"  median level APE (distribution, area sums matched): one LF {ape_flat.median():.1f}% → structural LF {ape_str.median():.1f}%"
)
print(f"  APE≤30%: {(ape_flat <= 30).mean() * 100:.0f}% → {(ape_str <= 30).mean() * 100:.0f}%")

# -- 2) The per-station level table v7, national, each area's sum kept --
print(
    "\n=== 2) station_levels_v7 (area sums kept at v6, distribution from the structural LF) ===",
    flush=True,
)
v6 = pd.read_csv(f"{ROOT}/artifacts/out/station_levels_v6.csv")
rows = []
for U in REGIONS:
    g6 = v6[v6.utility == U].drop_duplicates("key").set_index("key")
    covU = covariates(U) if U != "TEPCO" else cov
    gg = g6.join(covU[["hh", "manu", "tert"]], how="left")
    m = gg.hh.notna()
    ms = (gg.manu / (gg.manu + gg.tert + 1.0)).fillna(0)
    lhc = np.log((gg.hh.fillna(0) + 1) / gg.cap.clip(lower=0.1))
    lf_rel = np.exp(
        b[0] + b[1] * ms + b[2] * lhc
    )  # structural LF (its absolute value is on TEPCO's scale)
    lf_rel[~m] = np.nan
    w = lf_rel * gg.cap
    # Keep the area sum: Σ(new_level) = Σ(v6 level)
    tot6 = g6.level_v6.sum()
    sc = tot6 / np.nansum(w[m]) if np.nansum(w[m]) > 0 else 1.0
    new = (w * sc).where(m, g6.level_v6)  # a station without covariates keeps its v6 level
    for k in g6.index:
        rows.append(
            dict(
                utility=U,
                key=k,
                level_v6=float(new.loc[k]),
                p_load=float(g6.at[k, "p_load"]),
                cap=float(g6.at[k, "cap"]),
            )
        )
out = pd.DataFrame(rows)
out.to_csv(f"{ROOT}/artifacts/out/station_levels_v7.csv", index=False, encoding="utf-8-sig")
chk = out.groupby("utility").level_v6.sum() / v6.groupby("utility").level_v6.sum()
print("  area sum kept (each should be 1.000): " + " ".join(f"{u}:{v:.3f}" for u, v in chk.items()))
print(f"[output] station_levels_v7.csv ({len(out)} stations)")
