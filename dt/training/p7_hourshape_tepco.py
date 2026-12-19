#!/usr/bin/env python3
"""P7: an hour-of-day × season shape factor for z2 in the TEPCO calibration area (calibrated on ground truth, the same
family as P2's monthly factors; it corrects the -14% winter-night residual).

Method uniformity: calibrating on ground truth is the one exception allowed, and only in the calibration area, TEPCO
([[feedback-method-uniformity]]).
Model: g(h,s) = the hourly shape of the truth aggregate (within a season, aggregate-weighted) / the hourly shape of the
  z2 estimate aggregate. Applied to z2 only, normalised to a mean of 1 within each season so it is orthogonal to the
  monthly factors (P2); each station's annual mean is kept exactly at the end.
Pre-registered gates (split in halves, fixed before looking at the result):
  apply the fit half's g to the test half's aggregate of z2 stations;
  gate A: the hourly corr (8760 h) of the test aggregate improves;
  gate B: the largest absolute season × hour-band bias of the test aggregate (summer/winter × day/night, 4 cells) shrinks.
  Adopted only if both gates pass; otherwise recorded and stopped.
Output: out/hourshape_factor_tepco.json (24 h × 4 seasons, only when adopted) + out/p7_gate_report.txt
"""

import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt.engine.estimate.v6_5 import IDX, ROOT, norm2, qdf

SEAS = {"spring": [3, 4, 5], "summer": [6, 7, 8], "autumn": [9, 10, 11], "winter": [12, 1, 2]}
mo = IDX.month.values
hr = IDX.hour.values
smask = {s: np.isin(mo, ms) for s, ms in SEAS.items()}

print("=== 1) TEPCO ground truth × estimate (z2 stations) ===", flush=True)
tru = qdf(
    "SELECT station_norm, to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw FROM validation.tepco_bank_fy2024_full",
    ["nm", "ts", "mw"],
    ["mw"],
)
tru["key"] = tru.nm.map(norm2)
tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
tw.index = pd.to_datetime(tw.index)
tw = tw.reindex(IDX)
est = qdf(
    """SELECT station_id, src, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw
FROM lab_data.estimated_demand_fy2024 WHERE utility='TEPCO' AND run_id LIKE 'stage2_pvaware%' AND src='z2'""",
    ["key", "src", "ts", "mw"],
    ["mw"],
)
ew = est.pivot_table(index="ts", columns="key", values="mw", aggfunc="first")
ew.index = pd.to_datetime(ew.index)
ew = ew.reindex(IDX)
common = [k for k in tw.columns if k in ew.columns]
# Usable stations: at least 1000 h in every season and a mean of at least 0.5 MW
keep = []
for k in common:
    t = tw[k].values
    m = np.isfinite(t)
    if m.sum() < 6000 or np.nanmean(t[m]) < 0.5:
        continue
    if any((m & sm).sum() < 1000 for sm in smask.values()):
        continue
    keep.append(k)
print(f"  z2 stations with ground truth: {len(keep)}")

rng = np.random.default_rng(7)
perm = rng.permutation(len(keep))
fit_set = [keep[i] for i in perm[: len(keep) // 2]]
test_set = [keep[i] for i in perm[len(keep) // 2 :]]


def agg(cols, w):
    T = np.zeros(len(IDX))
    E = np.zeros(len(IDX))
    M = np.ones(len(IDX), bool)
    for k in cols:
        t = w[0][k].values
        e = w[1][k].values
        m = np.isfinite(t) & np.isfinite(e)
        T += np.where(m, t, 0)
        E += np.where(m, e, 0)
        M &= m
    return T, E, M


Tf, Ef, Mf = agg(fit_set, (tw, ew))

# -- 2) g(h,s) built on the fit half --
g = {}
for s, sm in smask.items():
    gs = np.ones(24)
    for h in range(24):
        mm = Mf & sm & (hr == h)
        if mm.sum() < 60:
            continue
        rt = Tf[mm].sum() / max(Tf[Mf & sm].sum(), 1e-9)
        re = Ef[mm].sum() / max(Ef[Mf & sm].sum(), 1e-9)
        gs[h] = rt / max(re, 1e-9)
    gs = np.clip(gs, 0.7, 1.4)
    gs = gs / gs.mean()
    g[s] = gs
print("\n=== g(h,s), fit half ===")
for s in SEAS:
    print(f"  {s:7}", np.round(g[s], 3).tolist())


# -- 3) The gates: apply to the test half --
def apply_g(e):
    e2 = e.copy()
    for s, sm in smask.items():
        e2[sm] = e2[sm] * g[s][hr[sm]]
    return e2


Tt, Et, Mt = agg(test_set, (tw, ew))
Et2 = apply_g(Et)
Et2 = Et2 * (Et[Mt].mean() / max(Et2[Mt].mean(), 1e-9))
c0 = float(np.corrcoef(Et[Mt], Tt[Mt])[0, 1])
c1 = float(np.corrcoef(Et2[Mt], Tt[Mt])[0, 1])


def bias_cells(E_, T_, M_):
    out = {}
    day = (hr >= 9) & (hr <= 17)
    night = (hr >= 22) | (hr <= 4)
    for s in ("summer", "winter"):
        for nm_, msk in (("day", day), ("night", night)):
            mm = M_ & smask[s] & msk
            out[f"{s[:3]}_{nm_}"] = 100 * (E_[mm].sum() / max(T_[mm].sum(), 1e-9) - 1)
    return out


b0 = bias_cells(Et, Tt, Mt)
b1 = bias_cells(Et2, Tt, Mt)
print("\n=== The gates (test half) ===")
print(f"  gate A hourly corr: {c0:.4f} → {c1:.4f}  ({'better' if c1 > c0 else 'worse'})")
print(f"  gate B season × hour-band bias%: ", {k: f"{b0[k]:+.1f}→{b1[k]:+.1f}" for k in b0})
mx0 = max(abs(v) for v in b0.values())
mx1 = max(abs(v) for v in b1.values())
gateA = c1 > c0
gateB = mx1 < mx0
print(f"  gate B largest |bias|: {mx0:.1f} → {mx1:.1f}  ({'smaller' if gateB else 'larger'})")
verdict = gateA and gateB
rep = [
    f"z2真値局={len(keep)} fit={len(fit_set)} test={len(test_set)}",  # cjk-ok: data (the text of p7_gate_report.txt)
    f"gateA corr {c0:.4f}->{c1:.4f} {'PASS' if gateA else 'FAIL'}",
    f"gateB max|bias| {mx0:.1f}->{mx1:.1f} {'PASS' if gateB else 'FAIL'}",
    f"verdict: {'ADOPT' if verdict else 'REJECT'}",
]
open(f"{ROOT}/artifacts/out/p7_gate_report.txt", "w").write("\n".join(rep))
print(f"\nverdict: {'adopted' if verdict else 'not adopted (pre-registered criteria)'}")
if verdict:
    # Rebuild the final factors on every station (fit + test) and write them: once adopted, recalibrate on the whole
    # sample, as P2 does
    Ta, Ea, Ma = agg(keep, (tw, ew))
    gfin = {}
    for s, sm in smask.items():
        gs = np.ones(24)
        for h in range(24):
            mm = Ma & sm & (hr == h)
            if mm.sum() < 60:
                continue
            rt = Ta[mm].sum() / max(Ta[Ma & sm].sum(), 1e-9)
            re = Ea[mm].sum() / max(Ea[Ma & sm].sum(), 1e-9)
            gs[h] = rt / max(re, 1e-9)
        gs = np.clip(gs, 0.7, 1.4)
        gs = gs / gs.mean()
        gfin[s] = [round(float(v), 4) for v in gs]
    json.dump(gfin, open(f"{ROOT}/artifacts/out/hourshape_factor_tepco.json", "w"), indent=1)
    print("[output] hourshape_factor_tepco.json (24 h × 4 seasons, TEPCO z2 only)")
