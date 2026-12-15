#!/usr/bin/env python3
"""Stage 2 assembly: monthly shape (sector curves) + WLS z1 blend, all ten areas, FY2024; the EGC monthly
figures stay a blind examiner statistic.

Construction (PV-aware; the station-level form of sector curve 3):
  PV_n(t) = pvcap_n × g_u(t),  g_u = (zero-fit generation from lab_data.pv_regional_gen − curtailment) × visibility / Σpvcap
  R_gross = R_net + PV_obs(t)          ← the physically known PV term moves to the left-hand side (otherwise
                                         Kyushu's daytime reverse flow breaks the non-negative regression)
  f_u(t) = three-sector NNLS (households / manufacturing / tertiary) on R_gross
  D_gross(n,t) = (level_n + pvcap_n·mean(g)) × shape3_n(t)
  D_net(n,t) = D_gross − PV_n(t)                              ... z2 (every station; net is the caliber of EGC and the truth)
  D_blend = R_n(t) if 0.6≤mean(R)/level≤1.4 else D_net        ... z1 gated blend
Validation:
  1. Monthly blind check: monthly mean of Σ_n D_prior(n,t) / EGC monthly (high + low voltage) over 12 months
     → flatness (CV). f(t) comes from the flows and the level from capacity and the census, so the EGC
     monthly figures are never used: a truly blind examiner statistic.
  2. Gain of the z1 blend: APE(prior) vs APE(blend) against the TEPCO and KANSAI ground truth.
  An area with fewer than 30 observable stations falls back to f_TEPCO (documented).

Row order and keys (IWA-104). Every read that aggregates or de-duplicates runs in a fixed
order, so two runs give the same bits. Where several rows share a key, this module keeps
the same row the engine keeps (IWA-103: station name first in codepoint order, then the
lowest station_id). The key function is deliberately not shared: the engine keys with
`dt.core.naming.norm2`, and this module with `norm2_blend`, which lacks the voltage and
direct-feed suffix strips and disagrees with it on 46 names. Unifying the two is a methodology question
for the professor (charter section 3), so each keeps its own until that is ruled.

Importing this module runs nothing; `python dt/validate/stage2_monthly_blend.py` runs the
blend and writes artifacts/out/stage2_{monthly_blind,blend_validation}.csv.
"""

import re
import sys

import numpy as np
import pandas as pd
from scipy.optimize import nnls

# The database through dt/db: its target, route and role (pgdt_platform reads every schema this module reads, db/migrate_018).
from dt import db

ROOT = str(
    __import__("pathlib").Path(__file__).resolve().parents[2]
)  # clean room: paths relative to the repository

# The key function (IWA-104): the private copy that stood here is identical to
# dt.core.naming.norm2_blend on all 23,438 names this module reads, so it is imported
# instead. It is not the engine's norm2; see the module docstring (charter section 3).
from dt.core.naming import norm2_blend as norm2  # noqa: E402


def qdf(sql, names, num=(), params=None):
    """dt.db.frame: COPY (sql) TO STDOUT WITH CSV, every column text but the `num` ones, `params` bound; a failed query exits."""
    return db.frame(sql, names, num, params=params)


# cjk-ok-begin: data
GEN_PAT = re.compile(r"水力|火力|原子力|地熱|風力|発電|変換所|太陽光|ソーラー|需要家")
TIE_PAT = re.compile(r"連絡|連系")
# cjk-ok-end
UPPER_KV = ("500", "275", "220", "187", "154", "110", "77", "66")

# The v5 LF adjustment (national_verdict_v5.csv)
v5 = pd.read_csv(f"{ROOT}/artifacts/out/national_verdict_v5.csv").set_index("u")
# Visible share (1 − extra-high-voltage share; capacity ratio from Table B, part 2)
_bc = pd.read_csv(
    f"{ROOT}/artifacts/fit/fit_regional_capacity_202409.csv", encoding="utf-8-sig"
).set_index("utility")
VIS = (
    (_bc["ac_lt10_mw"] + _bc["ac_10_50_mw"] + _bc["ac_50_2000_mw"])
    / (_bc["ac_lt10_mw"] + _bc["ac_10_50_mw"] + _bc["ac_50_2000_mw"] + _bc["ac_ge2000_mw"])
).to_dict()


def pv_profile(U, idx):
    """The area's PV generation time series (net, the part downstream of distribution substations) [MW]"""
    g = qdf(
        """SELECT to_char(p.ts,'YYYY-MM-DD HH24:00'),
                       greatest(p.pv_potential_mw - coalesce(c.pv_curtail_mw,0), 0)
                FROM lab_data.pv_regional_gen p
                LEFT JOIN public_data.pv_curtailment_fy2024 c ON c.utility=p.utility AND c.ts=p.ts
                WHERE p.utility=%s AND p.ts>='2024-04-01' AND p.ts<'2025-04-01'""",
        ["ts", "mw"],
        ["mw"],
        params=[U],
    )
    s = g.set_index(pd.to_datetime(g["ts"]))["mw"].reindex(idx).fillna(0.0)
    return s * VIS.get(U, 1.0)


def covariates(U):
    # Row order (IWA-104): the sums and the rows are read in a fixed order, the engine's
    #   (IWA-101). Where several rows share a key, the row kept is the station name first in
    #   codepoint order, then the lowest station_id within it: the engine's IWA-103 rule
    #   (engine.one_row_per_key), applied here to this module's own key function. Before
    #   this the rows came back in plan order, which moved the float sum pv_tot in its last
    #   bit; the values kept per key were already the engine's, bit for bit, in all areas.
    c = qdf(
        """SELECT coalesce(m.station_name, m.station_id),
           sum(a.weight*coalesce(c.households,0)
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) hh,
           sum(a.weight*coalesce(e.emp_manu,0)
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) manu,
           sum(a.weight*(coalesce(e.emp_total,0)-coalesce(e.emp_manu,0))
               ORDER BY a.station_id::text COLLATE "C", a.mesh_code::text COLLATE "C", a.weight) tert
      FROM canonical.mesh_substation_allocation a
      JOIN lab_data.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
      LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km=a.mesh_code
      LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
      WHERE a.utility=%s GROUP BY 1
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C" """,
        ["sid", "hh", "manu", "tert"],
        ["hh", "manu", "tert"],
        params=[U],
    )
    pv = qdf(
        """SELECT coalesce(m.station_name, m.station_id), m.station_id, coalesce(p.pv_total_kw,0)/1000.0
      FROM canonical.substation_pv p JOIN lab_data.substation_master m
        ON m.utility=p.utility AND m.station_id=p.station_id WHERE p.utility=%s
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C", m.station_id COLLATE "C" """,
        ["sid", "pid", "pv_mw"],
        ["pv_mw"],
        params=[U],
    )
    c = c.merge(pv, on="sid", how="left").fillna({"pv_mw": 0.0})
    c = one_row_per_key(c)
    return c[["hh", "manu", "tert", "pv_mw"]]


def one_row_per_key(c):
    """One covariate row per key: station name (`sid`) first in codepoint order, then the
    lowest station_id (`pid`); a name with no PV row comes after one that has it. The
    engine's IWA-103 rule, keyed with norm2_blend. Empty keys are dropped."""
    c = c.sort_values(["sid", "pid"], kind="mergesort", na_position="last").copy()
    c["key"] = c["sid"].map(norm2)
    return c[c.key != ""].drop_duplicates("key").set_index("key")


def roster_levels(U):
    # Row order (IWA-104): register order (national_id, then name), in the query and again
    #   here. Where several roster rows share a key, the first in register order is kept.
    #   That reproduces the row kept before this change in all 26 duplicate keys. It is not
    #   the engine's "largest capacity" rule: here capacity x lf_adj *is* the level, and that
    #   rule would move 9 Kansai levels (e.g. Konan, 2 -> 55 MW). Which row should represent a
    #   shared key is a separate question; this change only makes today's choice explicit.
    r = qdf(
        """SELECT name, national_id, coalesce(equip_mw,0) emw, coalesce(opcap_mw,0) omw,
                       coalesce(sec_kv,'') sec FROM canonical.haihen_roster
                WHERE utility=%s AND (coalesce(equip_mw,0)>0 OR coalesce(opcap_mw,0)>0)
                ORDER BY national_id, name COLLATE "C" """,
        ["nm", "nid", "emw", "omw", "sec"],
        ["nid", "emw", "omw"],
        params=[U],
    )
    r = r.sort_values(["nid", "nm"], kind="mergesort", na_position="last").reset_index(drop=True)
    r["cap"] = r["emw"].where(r["emw"] > 0, r["omw"])

    def bad(x):
        s = str(x.sec)
        for v in UPPER_KV:
            if v in s:
                return True
        if x.cap > 150:
            return True
        if re.search(r"中間|開閉", str(x.nm)):  # cjk-ok: data
            return True
        has_dist = bool(re.search(r"6\.6|6kV|3\.3|3kV|低圧|以下", s))  # cjk-ok: data
        if re.search(r"22|33", s) and not has_dist:
            return True
        return False

    r = r[~r.apply(bad, axis=1)].copy()
    r["key"] = r["nm"].map(norm2)
    r = r[r.key != ""].drop_duplicates("key").set_index("key")
    lf = float(v5.at[U, "lf_adj"])
    return (r["cap"] * lf).rename("level")


def residuals(U):
    """Residual R(n,t) of the observable stations, keyed in the norm2 namespace"""
    ln = qdf(
        """SELECT equipment_id, equipment_name, flow_positive_dir,
                        to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                 FROM public_data.flow_estimation_input
                 WHERE utility=%s AND fiscal_year=2024 AND equipment_type='line'""",
        ["eid", "nm", "dir", "ts", "mw"],
        num=["mw"],
        params=[U],
    )
    if ln.empty:
        return pd.DataFrame()
    meta = ln[["eid", "nm", "dir"]].drop_duplicates("eid").set_index("eid")
    wide = ln.pivot_table(index="ts", columns="eid", values="mw", aggfunc="first").fillna(0.0)
    wide.index = pd.to_datetime(wide.index)
    wide = wide.sort_index()
    din, dout = {}, {}
    if U == "TEPCO":
        for e in wide.columns:
            nm = str(meta.at[e, "nm"]) if pd.notna(meta.at[e, "nm"]) else ""
            if GEN_PAT.search(nm) or TIE_PAT.search(nm):
                continue
            k = norm2(nm)
            if k:
                din.setdefault(k, []).append(e)
    else:
        for e in wide.columns:
            dr = meta.at[e, "dir"]
            if pd.isna(dr) or "→" not in str(dr) or TIE_PAT.search(str(dr)):
                continue
            a, b = str(dr).split("→")[0], str(dr).split("→")[-1]
            # A target that is a line name is not a station.
            if re.search(r"線(No\.?\d*)?$", b.strip()):  # cjk-ok: data
                continue
            ka, kb = norm2(a), norm2(b)
            if ka and not GEN_PAT.search(a):
                dout.setdefault(ka, []).append(e)
            if kb and not GEN_PAT.search(b):
                din.setdefault(kb, []).append(e)
    nodes = sorted(set(din) | set(dout))
    R = pd.DataFrame(0.0, index=wide.index, columns=nodes)
    for n in nodes:
        for e in din.get(n, []):
            R[n] += wide[e]
        for e in dout.get(n, []):
            R[n] -= wide[e]
    mu = R.mean()
    flip = mu < -0.5  # always negative: the meter's direction is reversed (physics)
    R.loc[:, flip] = -R.loc[:, flip]
    return R.loc[:, R.mean() > 0.5]


def fit_f(X, Y):
    sc = np.maximum(Y.mean(axis=0), 1e-6)
    Xn, Yn = X / sc[:, None], Y / sc
    F = np.empty((X.shape[1], Yn.shape[0]))
    for t in range(Yn.shape[0]):
        F[:, t], _ = nnls(Xn, Yn[t])
    return F


REGIONS = [
    "TEPCO",
    "KANSAI",
    "CHUBU",
    "TOHOKU",
    "KYUSHU",
    "CHUGOKU",
    "HOKKAIDO",
    "HOKURIKU",
    "SHIKOKU",
    "OKINAWA",
]
IDX = pd.date_range("2024-04-01", periods=8760, freq="h")
f_bank, shape_bank = {}, {}
monthly_rows, blend_rows = [], []


def main():
    """Run the blend for all areas and write its two CSVs (see the module docstring)."""
    sys.stdout.reconfigure(encoding="utf-8")
    for U in REGIONS:
        cov = covariates(U)
        lev = roster_levels(U)
        R = residuals(U).reindex(IDX).fillna(0.0)
        obs = [c for c in R.columns if c in cov.index and c in lev.index]
        covered = (
            ((R[obs].abs() > 0.1).mean(axis=1) > 0.5).values if obs else np.zeros(len(IDX), bool)
        )
        # PV-aware: move the physically known PV to the left-hand side and calibrate in gross space
        pvts = pv_profile(U, IDX)  # the area's PV generation (visible share, MW)
        pv_tot = float(cov["pv_mw"].sum())
        gph = (pvts / max(pv_tot, 1e-6)).values  # g(t) per MW of capacity
        # calibrate f(t)
        if len(obs) >= 30 and covered.sum() >= 4000:
            X = cov.loc[obs, ["hh", "manu", "tert"]].values.astype(float)
            pvc_obs = cov.loc[obs, "pv_mw"].values
            Yg = R[obs].values + np.outer(gph, pvc_obs)  # R_gross = R_net + PV
            Y = Yg[covered]
            F = np.zeros((3, len(IDX)))
            Fc = fit_f(X, Y)
            rel = np.abs((X @ Fc).T - Y).mean(axis=0) / np.maximum(Y.mean(axis=0), 1e-6)
            mad = np.median(np.abs(rel - np.median(rel)))
            kp = rel <= np.median(rel) + 3 * 1.4826 * mad
            Fc = fit_f(X[kp], Y[:, kp])
            F[:, covered] = Fc
            # f_src is a value of the written CSV (and of the run registry), so it stays as it is.
            src = f"自区域({int(kp.sum())}局·覆蓋{covered.mean() * 100:.0f}%)"  # cjk-ok: data
        else:
            F = None
            src = "TEPCO fallback"
        f_bank[U] = (F, covered)
        tindex = IDX
        # every station: D_prior = level × shape
        common = [k for k in lev.index if k in cov.index]
        Xa = cov.loc[common, ["hh", "manu", "tert"]].values.astype(float)
        pvc = cov.loc[common, "pv_mw"].values
        Ft, cov_t = f_bank["TEPCO"]
        prof_t = Xa @ Ft
        if F is not None:
            prof = Xa @ F
            if (~covered).any() and covered.any():
                s_own = prof[:, covered].mean(axis=1, keepdims=True)
                s_tep = prof_t[:, covered].mean(axis=1, keepdims=True).clip(min=1e-9)
                prof[:, ~covered] = (prof_t[:, ~covered]) * (s_own / s_tep)
        else:
            prof = prof_t
        pm = prof.mean(axis=1, keepdims=True)
        ok = pm[:, 0] > 1e-6
        shape = np.ones_like(prof)
        shape[ok] = prof[ok] / pm[ok]
        # gross level = net level (capacity × LF; the truth is net caliber) + annual mean PV → net = gross − PV
        lev_gross = lev.loc[common].values + pvc * gph.mean()
        PVmat = np.outer(pvc, gph)  # (n, T)
        D = shape * lev_gross[:, None] - PVmat  # D_net (n, T)
        tot = pd.Series(D.sum(axis=0), index=tindex)
        # monthly blind check
        egc = qdf(
            """SELECT year_month::text, sum(demand_gwh) FROM public_data.area_demand_by_voltage
                      WHERE utility=%s AND voltage_class IN ('high','low')
                        AND year_month>='2024-04-01' AND year_month<'2025-04-01' GROUP BY 1 ORDER BY 1""",
            ["ym", "gwh"],
            ["gwh"],
            params=[U],
        )
        ratios = {}
        for _, r0 in egc.iterrows():
            m0 = pd.Timestamp(r0.ym)
            m1 = m0 + pd.offsets.MonthBegin(1)
            a = tot[(tot.index >= m0) & (tot.index < m1)]
            if len(a) < 24 * 20:
                continue
            ratios[m0.strftime("%m")] = float(a.mean() / (r0.gwh * 1000 / len(a)))
        rs = pd.Series(ratios)
        monthly_rows.append(
            dict(
                utility=U,
                f_src=src,
                n_stations=len(common),
                ratio_med=round(rs.median(), 3),
                ratio_min=round(rs.min(), 3),
                ratio_max=round(rs.max(), 3),
                month_cv=round(rs.std() / rs.mean(), 3),
                n_months=len(rs),
                **{f"m{k}": round(v, 3) for k, v in ratios.items()},
            )
        )
        print(
            f"{U:9} f={src:16} monthly ratio median {rs.median():.3f} [{rs.min():.3f},{rs.max():.3f}] CV={rs.std() / rs.mean():.3f}",
            flush=True,
        )
        # validation of the z1 blend (areas with ground truth: TEPCO, KANSAI)
        if U in ("TEPCO", "KANSAI"):
            if U == "TEPCO":
                tru = qdf(
                    """SELECT station_norm, to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                             FROM validation.tepco_bank_fy2024_full
                             ORDER BY station_norm COLLATE "C", ts, flow_mw""",
                    ["nm", "ts", "mw"],
                    ["mw"],
                )
            else:
                # stations with complete truth only (banks ≥ units; avoids the partial-truth trap)
                tru = qdf(
                    """WITH b AS (SELECT equipment_name, count(DISTINCT equipment_id) nb
                                FROM validation.flow_lt_truth WHERE utility=%s AND fiscal_year=2024 GROUP BY 1)
                              SELECT f.equipment_name, to_char(f.ts,'YYYY-MM-DD HH24:00'), sum(f.flow_mw)
                              FROM validation.flow_lt_truth f JOIN b ON b.equipment_name=f.equipment_name
                              WHERE f.utility=%s AND f.fiscal_year=2024
                              GROUP BY 1,2 ORDER BY f.equipment_name COLLATE "C", 2""",
                    ["nm", "ts", "mw"],
                    ["mw"],
                    params=[U, U],
                )
                # units are matched in the roster (norm2 key)
                # Register order (IWA-104): reproduces the units kept in all 22 Kansai duplicate keys.
                ru = qdf(
                    """SELECT name, coalesce(units,0) FROM canonical.haihen_roster WHERE utility=%s
                             ORDER BY national_id, name COLLATE "C" """,
                    ["nm", "units"],
                    ["units"],
                    params=[U],
                )
                ru["key"] = ru["nm"].map(norm2)
                umap = ru.drop_duplicates("key").set_index("key")["units"]
                bn = qdf(
                    """SELECT equipment_name, count(DISTINCT equipment_id) FROM validation.flow_lt_truth
                             WHERE utility=%s AND fiscal_year=2024 GROUP BY 1 ORDER BY equipment_name COLLATE "C" """,
                    ["nm", "nb"],
                    ["nb"],
                    params=[U],
                )
                bn["key"] = bn["nm"].map(norm2)
                nbmap = bn.groupby("key")["nb"].sum()
                complete_keys = {
                    k for k in nbmap.index if k in umap.index and nbmap[k] >= umap[k] > 0
                }
                tru = tru[tru["nm"].map(norm2).isin(complete_keys)]
            tru["key"] = tru["nm"].map(norm2)
            tw = tru.pivot_table(index="ts", columns="key", values="mw", aggfunc="sum")
            tw.index = pd.to_datetime(tw.index)
            idx = tindex.intersection(tw.index)
            Dp = pd.DataFrame(D.T, index=tindex, columns=common)
            res = []
            for k in common:
                if k not in tw.columns:
                    continue
                t = tw[k].reindex(idx).values
                m = np.isfinite(t)
                if m.sum() < 4000 or abs(np.nanmean(t)) < 0.5:
                    continue
                prior = Dp[k].reindex(idx).values
                est = prior
                used = "prior"
                if k in R.columns:
                    r_mean = float(R[k].mean())
                    l = float(lev.loc[k])
                    if l > 0 and 0.6 <= r_mean / l <= 1.4:  # excludes k≥2 bundled lines
                        est = R[k].reindex(idx).values
                        used = "z1"
                mt = float(np.mean(t[m]))
                res.append(
                    dict(
                        station=k,
                        used=used,
                        ape_prior=abs(np.mean(prior[m]) - mt) / abs(mt) * 100,
                        ape_final=abs(np.mean(est[m]) - mt) / abs(mt) * 100,
                        r_final=float(np.corrcoef(est[m], t[m])[0, 1])
                        if np.std(est[m]) > 1e-9
                        else np.nan,
                    )
                )
            rd = pd.DataFrame(res)
            z1 = rd[rd.used == "z1"]
            blend_rows.append(
                dict(
                    utility=U,
                    n_valid=len(rd),
                    n_z1=len(z1),
                    ape_prior_med=round(rd.ape_prior.median(), 1),
                    ape_blend_med=round(rd.ape_final.median(), 1),
                    ape_z1sub_prior=round(z1.ape_prior.median(), 1) if len(z1) else None,
                    ape_z1sub_final=round(z1.ape_final.median(), 1) if len(z1) else None,
                    corr_med=round(rd.r_final.median(), 3),
                )
            )
            print(
                f"  └ z1 blend [{U}]: {len(rd)} stations validated ({len(z1)} take z1) APE median prior {rd.ape_prior.median():.1f}%"
                f"→blend {rd.ape_final.median():.1f}%"
                + (
                    f" (stations taking z1: {z1.ape_prior.median():.1f}%→{z1.ape_final.median():.1f}%)"
                    if len(z1)
                    else ""
                ),
                flush=True,
            )

    # lineterminator="\n": both files are tracked in LF; pandas would end rows in CRLF on Windows.
    pd.DataFrame(monthly_rows).to_csv(
        f"{ROOT}/artifacts/out/stage2_monthly_blind.csv",
        index=False,
        encoding="utf-8-sig",
        lineterminator="\n",
    )
    pd.DataFrame(blend_rows).to_csv(
        f"{ROOT}/artifacts/out/stage2_blend_validation.csv",
        index=False,
        encoding="utf-8-sig",
        lineterminator="\n",
    )
    print("\n[output] artifacts/out/stage2_{monthly_blind,blend_validation}.csv")


if __name__ == "__main__":
    main()
