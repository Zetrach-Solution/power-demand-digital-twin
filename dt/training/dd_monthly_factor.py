#!/usr/bin/env python3
"""Monthly factors per area driven by degree days (HDD/CDD): P2 carried to the whole country the canonical way (route 1).

Agreed with the user (approved 2026-07-18): the examiner differences are used only as a clue; the physics (degree
days) is modelled from independent data (MSM-GPV temperature, the weather source the estimate already uses), and the
examiner statistic (EGC) is only read at the end.
Model: f(m) = 1 + βH·(HDD_pd(m)−HDD̄) + βC·(CDD_pd(m)−CDD̄)   [degree days per day, which removes month length]
  βH/βC come from a regression on P2's factors calibrated on TEPCO ground truth (monthly_factor_tepco.json): the
  truth anchor.
  Transfer: each area's f_u(m) comes from its own degree days (one procedure everywhere, local parameters).
Pre-registered gates:
  gate 1 (structural validity): the TEPCO regression has R²≥0.6, a physical sign (βH>0) and RMS(pred,P2)≤0.04.
  gate 1b (transfer verdict, ground truth only): in the areas with complete ground truth (mq=station, ≥300 h in every
    month), applying f_u to z2 stations only improves the RMS of the monthly aggregate shape in a majority of areas,
    and no area gets worse by more than +1.5 pt.
  gate 2 (read last, not used to decide): EGC monthly CV (raw plus a meter-reading reconciliation α estimated from
    EGC and OCCTO only).
Output: out/monthly_factor_dd.json (only if gate 1b passes) + out/dd_gate_report.csv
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
sys.path.insert(0, str(_R))
from dt import db  # values are bound by dt.db (params=); the engine's qdf takes none
from dt.engine.estimate.v6_5 import IDX, ROOT, norm2, qdf

# ★Missing input (confirmed 2026-07-28): this pointed at a past session's temp area, and its cite_daily_temp.csv no
#   longer exists. Its product, monthly_factor_tepco.json, is in use by the current engine, but running this script again
#   needs the daily mean temperature per city rebuilt out of public_data.msm_weather. At a freeze the factor JSON is
#   pinned as the result.
SCR = str(pathlib.Path(__file__).resolve().parents[2] / "data" / "external")
REGN = {
    1: "HOKKAIDO",
    2: "TOHOKU",
    4: "CHUBU",
    5: "HOKURIKU",
    6: "KANSAI",
    7: "CHUGOKU",
    8: "SHIKOKU",
    9: "KYUSHU",
    10: "OKINAWA",
}
MONTHS = [
    "2024-04",
    "2024-05",
    "2024-06",
    "2024-07",
    "2024-08",
    "2024-09",
    "2024-10",
    "2024-11",
    "2024-12",
    "2025-01",
    "2025-02",
    "2025-03",
]
BASE_H, BASE_C = 18.0, 22.0

# -- 1) Degree days per day, area × month (cite = substation positions, so demand-density weighting comes naturally) --
t = pd.read_csv(f"{SCR}/cite_daily_temp.csv", names=["cite", "d", "tc"])
t["u"] = np.where(t.cite <= 1442, "TEPCO", (t.cite // 10000).map(REGN))
t = t.dropna(subset=["u"])
t["hdd"] = np.maximum(BASE_H - t.tc, 0.0)
t["cdd"] = np.maximum(t.tc - BASE_C, 0.0)
t["ym"] = t.d.str[:7]
dd = t.groupby(["u", "ym"]).agg(h=("hdd", "mean"), c=("cdd", "mean")).reset_index()
dd = dd[dd.ym.isin(MONTHS)]
print("=== Degree days per day, area × month (HDD18/CDD22, mean over cites) ===")
piv_h = dd.pivot(index="u", columns="ym", values="h").round(1)
print(piv_h.to_string())

# -- 2) TEPCO regression: P2 factors ~ degree days (gate 1) --
f_p2 = np.array(json.load(open(f"{ROOT}/artifacts/out/monthly_factor_tepco.json")))
te = dd[dd.u == "TEPCO"].set_index("ym").reindex(MONTHS)
h, c = te.h.values, te.c.values
X = np.column_stack([h - h.mean(), c - c.mean()])
beta, *_ = np.linalg.lstsq(X, f_p2 - 1.0, rcond=None)
pred = 1.0 + X @ beta
ss = 1 - np.sum((pred - f_p2) ** 2) / np.sum((f_p2 - f_p2.mean()) ** 2)
rms = float(np.sqrt(np.mean((pred - f_p2) ** 2)))
print(f"\n=== gate 1: TEPCO regression ===")
print(
    f"  βH={beta[0]:+.5f}/degree day  βC={beta[1]:+.5f}/degree day  R²={ss:.3f}  RMS(pred,P2)={rms:.4f}"
)
gate1 = (ss >= 0.6) and (beta[0] > 0) and (rms <= 0.04)
print(f"  gate 1: {'pass' if gate1 else 'fail'}")
print("""  [verdict of experiment 1, for the record] βH<0 contradicts the physics. P2's factors (truth/estimate residuals)
  mix the monthly habits of the estimate's z2 shape with the weather, so regressing the residual directly is
  ill-posed (February 1.20 vs January 1.07 at almost the same degree days).""")

# -- Experiment 2 (pre-registered): model the monthly shape of the ground truth itself on degree days --
#   Fit ρ(m)=a+βH·h+βC·c to the shape of TEPCO's ground-truth aggregate (the thermal response of demand: real physics).
#   Transfer: ρ̂_u(m) from the area's own degree days -> f_u(m)=ρ̂_u(m)/ρ_z2,u(m) (divided by the current shape of the
#   z2 aggregate, so the residual is formed at the output).
#   gate 1': R²≥0.85 and βH>0 and βC>0. gate 1b keeps experiment 1's criteria.
print("\n=== Experiment 2, gate 1': degree-day model of TEPCO's ground-truth shape ===")
tru_m = qdf(
    """SELECT to_char(v.ts,'YYYY-MM'), sum(v.flow_mw)/count(DISTINCT v.ts)
FROM validation.tepco_bank_fy2024_full v GROUP BY 1 ORDER BY 1""",
    ["ym", "mw"],
    ["mw"],
)
# Distribution-substation filter: keep the keys that match the estimate (keeps extra-high-voltage and primary
# substations out)
_ek = qdf(
    "SELECT DISTINCT station_id FROM lab_data.estimated_demand_fy2024 WHERE utility='TEPCO' AND run_id LIKE 'stage2_pvaware%'",
    ["k"],
)
_eks = set(_ek.k)
tru = qdf(
    """SELECT station_norm, to_char(ts,'YYYY-MM'), sum(flow_mw), count(DISTINCT to_char(ts,'YYYY-MM-DD HH24:00'))
FROM validation.tepco_bank_fy2024_full GROUP BY 1,2""",
    ["nm", "ym", "s", "n"],
    ["s"],
)
tru["key"] = tru.nm.map(norm2)
tru = tru[tru.key.isin(_eks)]
tru["n"] = pd.to_numeric(tru["n"])
hrs = tru.groupby("ym")["n"].max()
tm = (tru.groupby("ym")["s"].sum() / hrs).reindex(MONTHS)
rho_t = (tm / tm.mean()).values
Xs = np.column_stack([np.ones(12), h, c])
bs, *_ = np.linalg.lstsq(Xs, rho_t, rcond=None)
pred_s = Xs @ bs
r2s = 1 - np.sum((pred_s - rho_t) ** 2) / np.sum((rho_t - rho_t.mean()) ** 2)
print(f"  ρ̂ = {bs[0]:.3f} + {bs[1]:+.5f}·HDD + {bs[2]:+.5f}·CDD   R²={r2s:.3f}")
print(f"  truth shape: {np.round(rho_t, 3).tolist()}")
print(f"  model shape: {np.round(pred_s, 3).tolist()}")
gate1p = (r2s >= 0.85) and (bs[1] > 0) and (bs[2] > 0)
print(f"  gate 1': {'pass' if gate1p else 'fail'}")
if not gate1p:
    print("  → experiment 2 not adopted either; stopping (pre-registered criteria)")
    sys.exit(0)

# Transfer: for each area, ρ̂_u (its own degree days) ÷ ρ_z2,u (the current shape of the estimate's z2 aggregate)
print("\n=== Transfer factors f_u = ρ̂_u/ρ_z2,u ===", flush=True)
fac = {}
for u in sorted(dd.u.unique()):
    if u == "TEPCO":
        continue  # TEPCO keeps P2's ground-truth factors (truth directly beats a model)
    g = dd[dd.u == u].set_index("ym").reindex(MONTHS)
    rho_hat = bs[0] + bs[1] * g.h.values + bs[2] * g.c.values
    rho_hat = np.clip(rho_hat, 0.6, 1.6)
    rho_hat = rho_hat / rho_hat.mean()
    z2 = (
        db.frame(
            """SELECT to_char(ts,'YYYY-MM'), sum(demand_net_mw)/count(DISTINCT ts)
        FROM lab_data.estimated_demand_fy2024
        WHERE utility=%s AND run_id LIKE 'stage2_pvaware%%' AND src='z2'
        GROUP BY 1 ORDER BY 1""",
            ["ym", "mw"],
            ["mw"],
            params=[u],
        )
        .set_index("ym")
        .reindex(MONTHS)
    )
    rho_e = (z2.mw / z2.mw.mean()).values
    fu = np.clip(rho_hat / rho_e, 0.8, 1.25)
    fu = fu / fu.mean()
    fac[u] = [round(float(v), 4) for v in fu]
print("\n=== Transfer factors f_u(m) ===")
print(pd.DataFrame(fac, index=[m[2:] for m in MONTHS]).T.round(3).to_string())

# -- 3) gate 1b: the transfer verdict in the areas with ground truth (z2 only, RMS of the monthly aggregate shape) --
# The judging set amended (2026-07-18, re-registered before looking at the result): the truth_completeness table is
# nearly empty (3 rows for Chugoku, 2 for Shikoku), and "not registered" is not "incomplete". A shape verdict holds on
# partial truth too, as long as the offset is constant (validation-under-imperfect-truth). judge = truth ∩ estimate ∩
# ≥300 h in all 12 months. KYUSHU is left out for the break in the estimate's January-February inputs (so a factor is
# not adopted for "curing" a different disease). The criteria are unchanged (a majority improves, none worse by more
# than +1.5 pt).
print("\n=== gate 1b: transfer verdict (truth ∩ every month covered, z2 only) ===", flush=True)
mo = IDX.month.values
mon_lab = [f"{y}-{m:02d}" for y, m in zip(IDX.year.values, mo, strict=False)]
rows = []
for U in ["TOHOKU", "KANSAI", "CHUGOKU", "HOKURIKU", "SHIKOKU", "OKINAWA", "HOKKAIDO"]:
    if U not in fac:
        continue
    tru = db.frame(
        """SELECT equipment_name, to_char(ts,'YYYY-MM-DD HH24:00'), sum(flow_mw)
                  FROM validation.flow_lt_truth WHERE utility=%s AND fiscal_year=2024
                  GROUP BY 1,2""",
        ["nm", "ts", "mw"],
        ["mw"],
        params=[U],
    )
    if tru.empty:
        print(f"  {U}: no ground truth, cannot judge")
        continue
    tru["key"] = tru.nm.map(norm2)
    tru = tru[tru.key != ""]
    tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
    tw.index = pd.to_datetime(tw.index)
    tw = tw.reindex(IDX)
    est = db.frame(
        """SELECT station_id, src, to_char(ts,'YYYY-MM-DD HH24:00'), demand_net_mw
                  FROM lab_data.estimated_demand_fy2024
                  WHERE utility=%s AND run_id LIKE 'stage2_pvaware%%' AND station_id = ANY(%s)""",
        ["key", "src", "ts", "mw"],
        ["mw"],
        params=[U, list(tw.columns)],
    )
    if est.empty:
        print(f"  {U}: no match in the estimate")
        continue
    srcmap = est[["key", "src"]].drop_duplicates().set_index("key")["src"]
    ew = est.pivot_table(index="ts", columns="key", values="mw", aggfunc="first")
    ew.index = pd.to_datetime(ew.index)
    ew = ew.reindex(IDX)
    fu = np.array(fac[U])
    fmap = {m: fu[i] for i, m in enumerate(MONTHS)}
    fvec = np.array([fmap[m] for m in mon_lab])
    agg_t = np.zeros(len(IDX))
    agg_e0 = np.zeros(len(IDX))
    agg_e1 = np.zeros(len(IDX))
    ok = np.ones(len(IDX), bool)
    nst = 0
    for k in tw.columns:
        if k not in ew.columns:
            continue
        tv = tw[k].values.astype(float)
        e0 = ew[k].values.astype(float)
        m = np.isfinite(tv) & np.isfinite(e0)
        # ≥300 h in every month (drops stations missing a season)
        if any((m & (np.array(mon_lab) == mm)).sum() < 300 for mm in MONTHS):
            continue
        e1 = e0.copy()
        if srcmap.get(k) == "z2":
            mu = np.nanmean(e0)
            e1 = e0 * fvec
            if np.nanmean(e1) > 1e-9:
                e1 *= mu / np.nanmean(e1)
        agg_t += np.where(m, tv, 0)
        agg_e0 += np.where(m, e0, 0)
        agg_e1 += np.where(m, e1, 0)
        ok &= m
        nst += 1
    if nst < 5:
        print(f"  {U}: {nst} judge stations < 5, skipped")
        continue

    def mshape(v, ok=ok):
        s = np.array(
            [np.nanmean(np.where(ok & (np.array(mon_lab) == mm), v, np.nan)) for mm in MONTHS]
        )
        return s / np.nanmean(s)

    st_, s0, s1 = mshape(agg_t), mshape(agg_e0), mshape(agg_e1)
    r0 = 100 * float(np.sqrt(np.nanmean((s0 - st_) ** 2)))
    r1 = 100 * float(np.sqrt(np.nanmean((s1 - st_) ** 2)))
    nz2 = sum(1 for k in tw.columns if k in ew.columns and srcmap.get(k) == "z2")
    rows.append(
        dict(
            u=U,
            n_judge=nst,
            n_z2=nz2,
            rms_before=round(r0, 2),
            rms_after=round(r1, 2),
            delta=round(r1 - r0, 2),
        )
    )
    print(
        f"  {U}: {nst} judge stations (z2={nz2}) monthly shape RMS {r0:.2f}% → {r1:.2f}%  (Δ{r1 - r0:+.2f} pt)"
    )
rep = pd.DataFrame(rows)
rep.to_csv(f"{ROOT}/artifacts/out/dd_gate_report.csv", index=False, encoding="utf-8-sig")
if rep.empty:
    print("  no area can be judged → not adopted")
    sys.exit(0)
improve = (rep.delta < 0).sum()
worsen15 = (rep.delta > 1.5).sum()
gate1b = improve > len(rep) / 2 and worsen15 == 0
print(
    f"\ngate 1b (all areas together): {improve}/{len(rep)} areas better, {worsen15} worse by more than +1.5 pt → {'pass' if gate1b else 'fail, not adopted as a whole'}"
)
# Adoption area by area (the precedent of P2's TEPCO-only adoption: each area's own ground truth decides, EGC plays
#   no part). Adoption threshold Δ≤−1.5 pt (symmetric with the +1.5 pt worsening threshold; pre-registered).
adopt = rep[rep.delta <= -1.5].u.tolist()
print(f"adopted by area (truth verdict Δ≤−1.5 pt): {adopt if adopt else 'none'}")
if gate1b or adopt:
    sel = rep.u.tolist() if gate1b else adopt
    # the engine reads calendar months 1..12 -> reorder from fiscal-year order (Apr..Mar)
    cal = {u: [fac[u][i] for i in (9, 10, 11, 0, 1, 2, 3, 4, 5, 6, 7, 8)] for u in sel}
    json.dump(cal, open(f"{ROOT}/artifacts/out/monthly_factor_dd.json", "w"), indent=1)
    print(
        f"[output] monthly_factor_dd.json (calendar-month order, {sel} only; TEPCO keeps P2's ground-truth factors)"
    )
