#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified Stage 2 engine (PV-aware): net flow, total demand and PV for every distribution
substation in the country, from one implementation.

This module is the single definition of the estimate. Validation (stage2_monthly_blend.py)
and persist (persist_stage2_fy2024.py) import it from here, so the definition cannot drift.

The model:
  PV_n(t)   = pvcap_n x g_u(t),  g_u = (potential output - curtailment) x visible share / sum(pvcap)
              potential output from lab_data.pv_regional_gen, curtailment from
              public_data.pv_curtailment (see pv_profile)
  R_gross   = R_net + PV_obs(t)        the known PV moved to the left-hand side, so that
                                       PV does not make net flow non-stationary
  f_u(t)    = three-sector NNLS (households, manufacturing, tertiary) on R_gross, over the
              observable stations and the covered hours only (hours in which more than half
              of them carry flow above 0.1 MW): the sector curve
  D_gross   = (level_n + pvcap_n x mean(g)) x shape_n(t)     total demand
  D_net     = D_gross - PV_n(t)        net flow, the same caliber as EGC and ground truth
  src, from q = mean measured flow / level_n at an observable station:
    'z1'  : q inside Z1_GATE          -> D_net := R_n(t), the measured flow
    'z1s' : Z1_GATE's upper bound < q <= 4.0
                                      -> D_net := level_n x R_n(t) / mean(R_n), the measured shape
    'z2'  : otherwise                 -> the model above

Not read by the estimate: EGC, METI, OCCTO, LT ground truth.
  Sources used: published flow (flow_estimation_input, LT ground truth masked), nameplate
  capacity (haihen_roster), census and economic-census 1 km mesh, FIT-derived PV capacity
  per substation, regional PV from weather (lab_data.pv_regional_gen), and curtailment
  records. This engine does not read pv1 (IWA-119 row 10).
"""

import functools, os, pathlib, re, sys
import numpy as np, pandas as pd
from scipy.optimize import nnls

# ★2026-08-01 Phase 4: resolving the database moved to dt/db. The _resolve_db_container that lived here
#   was one of 26 copies, each carrying its own fail-closed rule for the frozen bundle. A safety rule held in
#   26 places is a rule fixed in 25 and leaked in one. A pre-commit hook of the database layer watches for it coming back.


# ★2026-08-01 Phase 4: moved to dt/engine/estimate/v6_5/, which puts the repository root four levels up
#   instead of two. A hard-coded depth breaks at every move, so the root is found by walking up to its
#   marker (pyproject.toml). Every required input _require reads is relative to ROOT, so a wrong root
#   reads as "input missing"; the saving grace is that the design stops at start-up.
def _find_root(start):
    for d in pathlib.Path(start).resolve().parents:
        if (d / "pyproject.toml").exists() and (d / "conf").exists():
            return str(d)
    raise RuntimeError("repository root not found from " + str(start))


ROOT = _find_root(__file__)


def _require(rel, why):
    """An explicit check of a required input. ★The ban on implicit degradation (the port audit of 2026-07-28):
    swallowing a missing input and returning a degraded result is the most dangerous failure, so a missing
    input always stops the run at start-up."""
    p = pathlib.Path(ROOT) / rel
    if not p.exists():
        sys.exit(
            f"[input] a required input is missing: {rel}\n  used for: {why}\n"
            f"  → do not run without restoring it (the result would degrade silently)."
        )
    return str(p)


# ★2026-08-01 Phase 3: the areas, the period, the gates and the PV exponent moved out to conf/. The values
#   did not change, only where they come from (golden guarantees bit-for-bit agreement).
#   The split: conf/model holds the scientific parameters, **change one and the answer changes** (they enter
#   the fingerprint); conf/run is the choice of what to compute. Derived quantities (LF_REAL, PLOAD_SCALE) are
#   never configured: the moment one is, it becomes "a number somebody typed once", the same breeding ground
#   as July's 3.8% incident.
from dt import config as _cfg  # noqa: E402

_M, _R = _cfg.model("v6_5"), _cfg.run("fy2024")
REGIONS = list(_R["regions"])
IDX = pd.date_range(_R["period"]["start"], periods=_R["period"]["hours"], freq="h")
Z1_GATE = tuple(_M["level"]["z1_gate"])
PV_GAMMA = _M["pv"]["gamma"]
# Generators and customers, and tie lines, as they are named in the published line names.
# cjk-ok-begin: data
GEN_PAT = re.compile(r"水力|火力|原子力|地熱|風力|発電|変換所|太陽光|ソーラー|需要家")
TIE_PAT = re.compile(r"連絡|連系")
# cjk-ok-end
UPPER_KV = ("500", "275", "220", "187", "154", "110", "77", "66")
# ★2026-08-01 Phase 2: norm2 and TRT moved to dt/core/naming.py and are re-exported here. The 20 files that
#   import this one use `from stage2_engine import norm2`, so the name stays. Behaviour is identical; only
#   where it is defined changed.
#   Why it moved: stage2_monthly_blend held the same rule, and **its content differed**. A disagreement spread
#   over two places 250 lines apart is now one place with tests. For the detail and its effect on the real
#   data, see norm2_blend in dt/core/naming.py.
from dt.core.naming import norm2  # noqa: E402

# ★2026-08-01 Phase 3: database access is delegated to dt/db. qdf kept its name and arguments, so the 20 files
#   that import this one needed no change; its body went from a hard-coded container command line to the data access
#   layer. Three gains: the same call, spread over 92 files, is now in one place; the fail-closed resolution
#   of the target goes from 26 copies to one; and with DT_DSN set it switches to a driver connection (the
#   database can live on another host, obstacle 1 to a move in docs/ARCHITECTURE.md §5.1). Both paths were
#   measured to return the same result (all 54,925,200 national rows agree).
from dt import db as _db  # noqa: E402


def qdf(sql, names, num=()):
    return _db.frame(sql, names, num)


_v5 = pd.read_csv(
    _require("artifacts/out/national_verdict_v5.csv", "② the area's net-flow load factor lf_adj")
).set_index("u")


# P0: level = cap × LF_real × P(load). Without the file the fallback is cap × lf_adj: the loading probability
# of ② drops out entirely and the area total comes out too high. The MANIFEST declares the file current, so
# it is never dropped silently.
#   The file is read when roster_levels first needs it, not when this module is imported (2026-12-02, the public repository plan,
#   pull request 2): it lives in the private data root, and a clone without that root must still import the engine and test it on
#   a fixture. A missing file still stops the run before it computes anything, through _require.
def station_levels():
    return _read_levels(
        _require(
            "artifacts/out/station_levels_v6.csv",
            "② the net-flow level: level = capacity × load factor × loading probability",
        )
    )


@functools.cache
def _read_levels(path):
    return pd.read_csv(path)


_bc = pd.read_csv(
    _require(
        "artifacts/fit/fit_regional_capacity_202409.csv",
        "③ FIT AC capacity by size class → the visible share VIS (the share of PV the distribution side sees)",
    ),
    encoding="utf-8-sig",
).set_index("utility")
VIS = (
    (_bc["ac_lt10_mw"] + _bc["ac_10_50_mw"] + _bc["ac_50_2000_mw"])
    / (_bc["ac_lt10_mw"] + _bc["ac_10_50_mw"] + _bc["ac_50_2000_mw"] + _bc["ac_ge2000_mw"])
).to_dict()


def covariates(U):
    # Row order (IWA-101, 2026-09-12): the GROUP BY used to come back in a different order
    #   on each call (Kansai), so the float sum over these rows (the denominator of gph in
    #   compute_region) moved in its last bit and two runs of the same code disagreed.
    #   Every aggregation and every de-duplication below now runs on a fixed order. Names
    #   and ids sort in codepoint order (COLLATE "C", which is also Python's string order),
    #   so the order does not depend on the host's collation.
    #   Where several rows share a key (14 same-name station pairs in Kansai, 3 colliding
    #   names elsewhere), one_row_per_key() keeps one of them by the rule the project lead
    #   set for the method freeze (IWA-103).
    c = qdf(
        f"""SELECT coalesce(m.station_name, m.station_id),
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
      WHERE a.utility='{U}' GROUP BY 1
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C" """,
        ["sid", "hh", "manu", "tert"],
        ["hh", "manu", "tert"],
    )
    pv = qdf(
        f"""SELECT coalesce(m.station_name, m.station_id), m.station_id, coalesce(p.pv_total_kw,0)/1000.0,
             coalesce(p.pv_res_kw,0)/1000.0, coalesce(p.pv_com_kw,0)/1000.0
      FROM canonical.substation_pv p JOIN lab_data.substation_master m
        ON m.utility=p.utility AND m.station_id=p.station_id WHERE p.utility='{U}'
      ORDER BY coalesce(m.station_name, m.station_id) COLLATE "C", m.station_id COLLATE "C" """,
        ["sid", "pid", "pv_mw", "pv_res_mw", "pv_com_mw"],
        ["pv_mw", "pv_res_mw", "pv_com_mw"],
    )
    c = c.merge(pv, on="sid", how="left").fillna({"pv_mw": 0.0, "pv_res_mw": 0.0, "pv_com_mw": 0.0})
    return one_row_per_key(c)[["hh", "manu", "tert", "pv_mw", "pv_res_mw", "pv_com_mw"]]


def one_row_per_key(c):
    """One covariate row per norm2 key, by the rule the project lead set for the method
    freeze (IWA-103, option 3, 2026-09-15). Where several rows share a key, the row kept is
    - the station name (`sid`) first in codepoint order, and
    - within that name, the lowest station_id (`pid`), in codepoint order. A name with no
      PV row, and so no station_id, comes after one that has it.
    Rows whose key is empty are dropped.

    This is the order the engine has kept since IWA-101, so writing it as a rule changes
    no output. It is not "the lowest station_id across names". At Chugoku's 大和 that  # cjk-ok: data
    would keep 大和配電塔 (0847) instead of 大和(変) (CO_山-大和), and move a value. After  # cjk-ok: data
    the freeze, a station-identity ticket replaces the name keys."""
    c = c.sort_values(["sid", "pid"], kind="mergesort", na_position="last").copy()
    c["key"] = c["sid"].map(norm2)
    return c[c.key != ""].drop_duplicates("key").set_index("key")


def roster_levels(U):
    """Distribution substation levels [MW], purified by the loading-purity rule (from the TEPCO budget-closure study)."""
    # Row order (IWA-101, 2026-09-12): ordered by the register's own integer id, then by
    #   name (national_id may be null), in the query and again here, so the station order
    #   holds whatever order the rows arrive in. A key that several roster rows share is
    #   represented by the largest capacity (CLAUDE.md, norm2 collisions); ties keep
    #   register order. Before this, 9 of Kansai's 22 colliding keys kept the smaller row.
    #   It did not move any output: all 26 duplicate keys take their level from
    #   station_levels_v6.csv, and the roster's capacity is used only for the fallback.
    r = qdf(
        f"""SELECT name, national_id, coalesce(equip_mw,0) emw, coalesce(opcap_mw,0) omw,
                       coalesce(sec_kv,'') sec FROM canonical.haihen_roster
                WHERE utility='{U}' AND (coalesce(equip_mw,0)>0 OR coalesce(opcap_mw,0)>0)
                ORDER BY national_id, name COLLATE "C" """,
        ["nm", "nid", "emw", "omw", "sec"],
        ["nid", "emw", "omw"],
    )
    r = r.sort_values(["nid", "nm"], kind="mergesort", na_position="last").reset_index(drop=True)
    r["cap"] = r["emw"].where(r["emw"] > 0, r["omw"])

    def bad(x):
        s = str(x.sec)
        for v in UPPER_KV:
            if v in s:
                return True  # ① upstream (secondary side ≥ 66 kV)
        if x.cap > 150:
            return True  # ① upstream (TEPCO's largest measured distribution substation is 137 MW)
        # Intermediate and switching stations by name; low voltage and "or below" in the secondary voltage text.
        # cjk-ok-begin: data
        if re.search(r"中間|開閉", str(x.nm)):
            return True  # ③ switching or intermediate station
        has_dist = bool(re.search(r"6\.6|6kV|3\.3|3kV|低圧|以下", s))
        # cjk-ok-end
        if re.search(r"22|33", s) and not has_dist:
            return True  # ② extra-high-voltage spot (outside EGC's high-plus-low caliber)
        return False

    r = r[~r.apply(bad, axis=1)].copy()
    r["key"] = r["nm"].map(norm2)
    r = r[r.key != ""]
    keep = r.sort_values("cap", ascending=False, kind="mergesort").drop_duplicates("key").index
    r = r[r.index.isin(keep)].set_index("key")
    levels = station_levels()  # P0, the circularity removed: level=cap×lf_u(LF_real)×P(load)
    lv = levels[levels.utility == U].drop_duplicates("key").set_index("key")
    s = lv["level_v6"].reindex(r.index)
    s = s.fillna(r["cap"] * float(_v5.at[U, "lf_adj"]))
    return s.rename("level")


def pv_profile(U, idx=IDX):
    """The area's PV output downstream of the distribution substations (the visible part) [MW]."""
    g = qdf(
        f"""SELECT to_char(p.ts,'YYYY-MM-DD HH24:00'),
                       greatest(p.pv_potential_mw - coalesce(c.pv_curtail_mw,0), 0)
                FROM lab_data.pv_regional_gen p
                LEFT JOIN public_data.pv_curtailment c ON c.utility=p.utility AND c.ts=p.ts
                WHERE p.utility='{U}' AND p.ts>='2024-04-01' AND p.ts<'2025-04-01'""",
        ["ts", "mw"],
        ["mw"],
    )
    if g["ts"].duplicated().any():  # IWA-101: one row per hour, or stop
        raise RuntimeError(
            f"[input] {U}: more than one regional PV row in an hour "
            "(pv_regional_gen or pv_curtailment has a duplicate)"
        )
    s = g.set_index(pd.to_datetime(g["ts"]))["mw"].reindex(idx).fillna(0.0)
    return s * VIS.get(U, 1.0)


def residuals(U):
    """KCL residuals R_net(n,t) of the observable stations [MW], keyed by norm2, from the view that masks LT ground truth."""
    ln = qdf(
        f"""SELECT equipment_id, equipment_name, flow_positive_dir,
                        to_char(ts,'YYYY-MM-DD HH24:00'), flow_mw
                 FROM public_data.flow_estimation_input
                 WHERE utility='{U}' AND fiscal_year=2024 AND equipment_type='line'""",
        ["eid", "nm", "dir", "ts", "mw"],
        num=["mw"],
    )
    if ln.empty:
        return pd.DataFrame()
    # Row order (IWA-101): taking the first row per line, as the next two statements do,
    #   would depend on row order if a line id carried two names or directions, or had two
    #   rows in one hour. Neither happens in the data today (checked 2026-09-12); stop
    #   rather than silently pick one if it ever does.
    meta = ln[["eid", "nm", "dir"]].drop_duplicates()
    if not meta["eid"].is_unique:
        raise RuntimeError(f"[input] {U}: a line id carries more than one name or direction")
    if ln.duplicated(["ts", "eid"]).any():
        raise RuntimeError(f"[input] {U}: a line has more than one flow row in an hour")
    meta = meta.set_index("eid")
    wide = ln.pivot_table(index="ts", columns="eid", values="mw", aggfunc="first").fillna(0.0)
    wide.index = pd.to_datetime(wide.index)
    wide = wide.sort_index()
    din, dout = {}, {}
    if U == "TEPCO":
        # ★A matrix v1 (2026-07-18): KCL over the full topology, from the edge table that decodes the raw column
        #   header "<measuring station> - <line name>", where the line name gives the far-end station.
        #   R(S) = Σ lines measured at S (inflow positive) − Σ lines measured elsewhere whose far end is S.
        #   A/B ruling on the same stations: old z2 → new z1 took APE 26.5 → 17.8% and corr 0.516 → 0.640.
        #   own_all is the fallback.
        # ★The ban on implicit degradation (the port audit of 2026-07-28): the old version fell back to own_all
        #   silently when this CSV was missing. As shown above, own_all is clearly worse (APE 17.8 → 26.5%,
        #   corr 0.640 → 0.516), and TEPCO is the reference area that calibrates the national load factor, so the
        #   damage spreads to all ten areas. By default the run stops. Set DT_ALLOW_TEPCO_OWNALL=1 explicitly,
        #   and only for an experiment that means to run on own_all.
        _edges = pathlib.Path(f"{ROOT}/artifacts/out/tepco_edges_raw.csv")
        if not _edges.exists() and os.environ.get("DT_ALLOW_TEPCO_OWNALL") != "1":
            sys.exit(
                "[input] a required input is missing: artifacts/out/tepco_edges_raw.csv\n"
                "  used for: TEPCO's full-topology KCL (A matrix v1). The own_all fallback is worse (APE 17.8→26.5%, corr 0.640→0.516),\n"
                "        and TEPCO is the reference area of the national calibration, so the damage spreads to all ten areas.\n"
                "  → set DT_ALLOW_TEPCO_OWNALL=1 explicitly, and only for an experiment meant to run on own_all."
            )
        try:
            ed = pd.read_csv(_edges)
            ed = ed[ed.is_line.astype(str) == "True"].copy()
            ed["eid"] = ed.dirn + "/" + ed.stem + "_line#" + ed.colidx.astype(str)
            ed["meas_key"] = ed.meas.map(norm2)
            for _, r0 in ed.iterrows():
                if r0.eid not in wide.columns:
                    continue
                if GEN_PAT.search(str(r0.raw)) or TIE_PAT.search(str(r0.raw)):
                    continue
                if r0.meas_key:
                    din.setdefault(r0.meas_key, []).append(r0.eid)
                if (
                    str(r0.far_hit) == "True"
                    and isinstance(r0.far, str)
                    and r0.far
                    and r0.far != r0.meas_key
                ):
                    dout.setdefault(r0.far, []).append(r0.eid)  # far end: −flow = inflow
        except FileNotFoundError:
            sys.stderr.write(
                "[warn] tepco_edges_raw.csv missing → own_all fallback (allowed explicitly by DT_ALLOW_TEPCO_OWNALL=1; accuracy degrades)\n"
            )
            for e in wide.columns:  # fallback: own_all
                nm = str(meta.at[e, "nm"]) if pd.notna(meta.at[e, "nm"]) else ""
                if GEN_PAT.search(nm) or TIE_PAT.search(nm):
                    continue
                k = norm2(nm)
                if k:
                    din.setdefault(k, []).append(e)
        # R_own (own_all, lines measured at the station itself only) = a clean residual used only for the KNN donors
        din_own = {}
        for e in wide.columns:
            nm = str(meta.at[e, "nm"]) if pd.notna(meta.at[e, "nm"]) else ""
            if GEN_PAT.search(nm) or TIE_PAT.search(nm):
                continue
            k = norm2(nm)
            if k:
                din_own.setdefault(k, []).append(e)
        R_own = pd.DataFrame({n: sum(wide[e] for e in es) for n, es in din_own.items()})
        R_own = R_own.loc[:, R_own.mean() > 0.5]
    else:
        for e in wide.columns:
            dr = meta.at[e, "dir"]
            if pd.isna(dr) or "→" not in str(dr) or TIE_PAT.search(str(dr)):
                continue
            a, b = str(dr).split("→")[0], str(dr).split("→")[-1]
            # the far end is a line, not a station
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
    flip = mu < -0.5  # always negative = the meter faces the other way (physics)
    R.loc[:, flip] = -R.loc[:, flip]
    R = R.loc[:, R.mean() > 0.5]
    R.attrs["far_keys"] = set(dout)
    if U == "TEPCO":
        R.attrs["own_R"] = R_own  # the clean residual for the donors only (own_all)
    return R


def fit_f(X, Y):
    """Cross-sectional NNLS for each hour (in relative-error space, so collinearity cannot blow up)."""
    sc = np.maximum(Y.mean(axis=0), 1e-6)
    Xn, Yn = X / sc[:, None], Y / sc
    F = np.empty((X.shape[1], Yn.shape[0]))
    for t in range(Yn.shape[0]):
        F[:, t], _ = nnls(Xn, Yn[t])
    return F


_f_cache = {}


def compute_region(U, blend=True):
    """The area's net flow, gross demand and PV.
    returns dict(stations, net(n,T), gross(n,T), pv(n,T), src(n,), R, cov, lev, f_src, covered)"""
    cov = covariates(U)
    lev = roster_levels(U)
    R = residuals(U).reindex(IDX).fillna(0.0)
    obs = [c for c in R.columns if c in cov.index and c in lev.index]
    covered = ((R[obs].abs() > 0.1).mean(axis=1) > 0.5).values if obs else np.zeros(len(IDX), bool)
    # Correction for the spatial concentration of extra-high-voltage PV in the allocation: rooftop res is always
    #   visible; com, which includes mega solar, is damped by w_com.
    #   w_com is solved from agreement with the area's total visible PV (leak-free: table B's visible share and
    #   FIT's res/com structure only).
    res_t, com_t = float(cov["pv_res_mw"].sum()), float(cov["pv_com_mw"].sum())
    #   Target visible capacity = table B's visible share × the total. res (rooftop, < 50 kW) is always visible,
    #   so the visible part of com is w_com = (VIS×(res+com) − res)/com. This takes out the spatial concentration
    #   of extra-high-voltage mega solar (stations with a large com share) by construction.
    vis_target = VIS.get(U, 1.0) * (res_t + com_t)
    w_com = min(1.0, max(0.0, (vis_target - res_t) / max(com_t, 1e-6)))
    cov = cov.copy()
    cov["pv_eff_mw"] = cov["pv_res_mw"] + w_com * cov["pv_com_mw"]
    # Concentration damping (calibrated on TEPCO's ground truth, then transferred): mega solar concentrated in
    #   a mesh overstates what the feeders actually carry. x=pv/level is compressed to x^γ (γ<1) and the sum is
    #   renormalised to the visible total.
    lv_al = lev.reindex(cov.index).fillna(0.0)
    x = (cov["pv_eff_mw"] / lv_al.clip(lower=1e-6)).clip(0, 50)
    damp = lv_al * np.power(x, PV_GAMMA)
    damp[lv_al <= 0] = cov.loc[lv_al <= 0, "pv_eff_mw"]
    cov["pv_eff_mw"] = damp
    gph = (pv_profile(U) / max(float(cov["pv_eff_mw"].sum()), 1e-6)).values  # g(t) per effective MW
    # Note: pv_profile already applies the visible share, so Σ_n pv_eff×g = the area's visible PV (the total is
    # kept; only the allocation weights change).
    # ── f(t) calibration (gross space, three sectors) ──
    # ★The capacity column removed (2026-07-28, the professor's ruling): the old version put the equipment capacity
    #   in a fourth column to carry a "base load", but (1) VIF was 1.07-1.23, so there was no classical
    #   collinearity; (2) under the non-negativity constraint capacity took the households' explanatory power,
    #   and the household coefficient sat at zero in 81% of hours (0.009 kW per household, 1/30 of reality);
    #   (3) removing it changes the output by 0.00% in every area (TEPCO ground truth: level APE 20.8% and
    #   waveform correlation 0.7741, both unchanged). It was removed because it only improves interpretability.
    #   After removal: 0.097 kW per household, zero in 0.6% of hours, contributions households 12% /
    #   manufacturing 58% / tertiary 30%.
    if len(obs) >= 30 and covered.sum() >= 4000:
        X = cov.loc[obs, ["hh", "manu", "tert"]].values.astype(float)
        Yg = R[obs].values + np.outer(gph, cov.loc[obs, "pv_eff_mw"].values)  # R_gross
        Y = Yg[covered]
        F = np.zeros((3, len(IDX)))
        Fc = fit_f(X, Y)
        rel = np.abs((X @ Fc).T - Y).mean(axis=0) / np.maximum(Y.mean(axis=0), 1e-6)
        mad = np.median(np.abs(rel - np.median(rel)))
        kp = rel <= np.median(rel) + 3 * 1.4826 * mad  # robust outlier removal
        Fc = fit_f(X[kp], Y[:, kp])
        F[:, covered] = Fc
        # persisted as the sector curve's source, so the text stays as written
        f_src = f"自区域({int(kp.sum())}局·覆蓋{covered.mean() * 100:.0f}%)"  # cjk-ok: data
    else:
        F, f_src = None, "TEPCO fallback"
    _f_cache[U] = (F, covered)
    # ── transfer to every station ──
    # ★The coverage bug fixed (2026-07-18): stations without coordinates (no lat in the master → no mesh
    #   allocation → no covariates) silently dropped 406 stations / 2.2 GW nationally (620 MW of central Tokyo,
    #   Marunouchi and Ginza class: part of the real cause of the city-centre deviation of -0.58).
    #   The roster (de-duplicated, the gold standard) is taken as right, and a station without covariates falls
    #   back on the area's median covariates (pv is 0, since its mesh is unknown: the conservative choice).
    _fb = [k for k in lev.index if k not in cov.index]
    if _fb:
        _med = cov[["hh", "manu", "tert"]].median()
        _fbdf = pd.DataFrame(
            {
                "hh": _med.hh,
                "manu": _med.manu,
                "tert": _med.tert,
                "pv_mw": 0.0,
                "pv_res_mw": 0.0,
                "pv_com_mw": 0.0,
            },
            index=_fb,
        )
        for _c in cov.columns:
            if _c not in _fbdf.columns:
                _fbdf[_c] = 0.0
        cov = pd.concat([cov, _fbdf[cov.columns]])
    common = [k for k in lev.index if k in cov.index]
    Xa = cov.loc[common, ["hh", "manu", "tert"]].values.astype(float)
    pvc = cov.loc[common, "pv_eff_mw"].values
    Ft, cov_t = _f_cache.get("TEPCO", (None, None))
    if Ft is None:
        raise RuntimeError("run compute_region for TEPCO first (it is the fallback basis)")
    prof_t = Xa @ Ft
    if F is not None:
        prof = Xa @ F
        if (~covered).any() and covered.any():  # uncovered hours are joined with TEPCO's shape
            s_own = prof[:, covered].mean(axis=1, keepdims=True)
            s_tep = prof_t[:, covered].mean(axis=1, keepdims=True).clip(min=1e-9)
            prof[:, ~covered] = prof_t[:, ~covered] * (s_own / s_tep)
    else:
        prof = prof_t
    pm = prof.mean(axis=1, keepdims=True)
    ok = pm[:, 0] > 1e-6
    shape = np.ones_like(prof)
    shape[ok] = prof[ok] / pm[ok]
    # ── KNN shape transfer (adopted on the ruling against TEPCO's ground truth: z2 corr 0.538→0.745, corr≥0.8 6%→39%) ──
    #    donors = the measured gross shapes of healthy observable stations (R/level in [0.5, 2]); features = the
    #    sector mix plus PV density; k=5, distance-weighted
    dk, dsh = [], []
    hrs_ = IDX.hour.values
    mid_m = np.isin(hrs_, [11, 12, 13, 14]) & covered
    sho_m = np.isin(hrs_, [9, 10, 15, 16]) & covered
    Rd = R.attrs.get("own_R", R)  # donor source: TEPCO = the clean own_all version, the others = R
    for k in Rd.columns:
        if k not in cov.index or k not in lev.index:
            continue
        l0 = float(lev.loc[k])
        rm = float(Rd[k].mean())
        if l0 > 0 and 0.5 <= rm / l0 <= 2.0:
            g0 = Rd[k].values + float(cov.at[k, "pv_eff_mw"]) * gph
            mg = g0[covered].mean() if covered.any() else g0.mean()
            if mg <= 0.5:
                continue
            # midday check on gross: gross demand has no deep noon dip (a dip means a donor whose PV was not fully removed)
            if (
                sho_m.any()
                and g0[sho_m].mean() > 1e-6
                and 1 - g0[mid_m].mean() / g0[sho_m].mean() > 0.15
            ):
                continue  # drop only donors heavily contaminated by PV
            dsh.append(g0 / mg)
            dk.append(k)
    if len(dk) >= 10:
        DS = np.vstack(dsh)

        def _fm(keys):
            c0 = cov.loc[keys]
            return np.column_stack(
                [
                    np.log1p(c0.hh),
                    np.log1p(c0.manu),
                    np.log1p(c0.tert),
                    (c0.pv_mw / np.maximum(lev.loc[keys].values / 0.4, 1e-6)).clip(0, 3),
                ]
            )

        FD = _fm(dk)
        mu_, sd_ = FD.mean(0), FD.std(0) + 1e-9
        FDn = (FD - mu_) / sd_
        FT = (_fm(common) - mu_) / sd_
        for i in range(len(common)):
            d2 = ((FDn - FT[i]) ** 2).sum(1)
            nn = np.argpartition(d2, min(5, len(dk) - 1))[:5]
            w = 1 / (np.sqrt(d2[nn]) + 0.1)
            w /= w.sum()
            ks = (DS[nn] * w[:, None]).sum(0)
            if (~covered).any() and covered.any():
                # in uncovered hours the donor shape is missing, so join with the sector-curve shape (matching the mean ratio)
                s_prev = shape[i]
                sc = ks[covered].mean() / max(s_prev[covered].mean(), 1e-9)
                ks = ks.copy()
                ks[~covered] = s_prev[~covered] * sc
            m_ = ks.mean()
            if m_ > 1e-9:
                shape[i] = ks / m_
    lev_gross = lev.loc[common].values + pvc * gph.mean()
    PVmat = np.outer(pvc, gph)
    gross = shape * lev_gross[:, None]
    net = gross - PVmat
    # ★Seasonal allocation correction (2026-07-18, P2): monthly factors for TEPCO only and z2 only (12 points
    #   calibrated on ground truth, ruled out of sample on a fit/test split: monthly shape |bias| 5.2%→1.7%,
    #   February -19→-2). Transfer to other areas made HOKURIKU, OKINAWA and TOHOKU worse at gate 2 (a different
    #   weather year), so it was not adopted: the discipline of not choosing by EGC. The annual mean is kept.
    #   Degree-day model (experiment 2 in dd_monthly_factor.py, 2026-07-18): the true monthly shape follows
    #   HDD/CDD (TEPCO R² 0.968). Transferred to all areas at once it improved 1 of 6 and failed. Adopting it for
    #   HOKURIKU alone (−5.5 pt) was withdrawn too, under the one-method principle (the project lead's ruling of
    #   2026-07-18: only an improvement that applies in most areas counts as general; a single-area exception is
    #   the slope to patchwork).
    #   monthly_factor_dd.json does not exist now: no factors for the transfer areas is the canonical state. The
    #   model is kept as a diagnostic.
    _MF = None
    import json as _json

    if U == "TEPCO":
        # ★The ban on implicit degradation: the MANIFEST declares these factors current. Without them correction ⑧ is lost (monthly shape |bias| 1.7→5.2%).
        _MF = np.array(
            _json.load(
                open(
                    _require(
                        "artifacts/out/monthly_factor_tepco.json",
                        "⑧ the monthly allocation correction (TEPCO, z2 only)",
                    )
                )
            )
        )
    else:
        try:
            _MF_all = _json.load(open(f"{ROOT}/artifacts/out/monthly_factor_dd.json"))
            _MF = np.array(_MF_all[U]) if U in _MF_all else None
        except FileNotFoundError:
            _MF = None
    if _MF is not None:
        _fm = _MF[IDX.month.values - 1]
    #   P7 hour-band × season factors (p7_hourshape_tepco.py, 2026-07-18): TEPCO, the calibration area, only; z2
    #   only; passed gates A and B on the split (test corr 0.806→0.821, max|bias| 25→22, winter nights -25→-22).
    #   They average 1 within each season, so they are orthogonal to the monthly factors.
    _HS = None
    if U == "TEPCO":
        # ★The ban on implicit degradation: as above. Without the file the P7 hour-band correction is lost (test corr 0.821→0.806).
        _hs_raw = _json.load(
            open(
                _require(
                    "artifacts/out/hourshape_factor_tepco.json",
                    "⑧ the hour-band × season correction (TEPCO, z2 only)",
                )
            )
        )
        _s4 = {
            3: "spring",
            4: "spring",
            5: "spring",
            6: "summer",
            7: "summer",
            8: "summer",
            9: "autumn",
            10: "autumn",
            11: "autumn",
            12: "winter",
            1: "winter",
            2: "winter",
        }
        _sea = [_s4[m] for m in IDX.month.values]
        _HS = np.array([_hs_raw[s][h] for s, h in zip(_sea, IDX.hour.values)])
    src = np.array(["z2"] * len(common), dtype=object)
    if blend:
        for i, k in enumerate(common):
            if k in R.columns:
                l = float(lev.loc[k])
                rm = float(R[k].mean())
                if l <= 0 or rm <= 0.5:
                    continue
                q = rm / l
                if Z1_GATE[0] <= q <= Z1_GATE[1]:
                    net[i] = R[k].values
                    gross[i] = net[i] + PVmat[i]
                    src[i] = "z1"
                elif Z1_GATE[1] < q <= 4.0:
                    # z1s: even with pass-through the time series is measured (TEPCO ruling: corr 0.871 > 0.706) → R shape × the capacity level
                    net[i] = l * (R[k].values / rm)
                    gross[i] = net[i] + PVmat[i]
                    src[i] = "z1s"
    if _MF is not None or _HS is not None:
        _corr = np.ones(len(IDX))
        if _MF is not None:
            _corr = _corr * _fm
        if _HS is not None:
            _corr = _corr * _HS
        for i in range(len(common)):
            if src[i] != "z2":
                continue
            mu0 = net[i].mean()
            net[i] = net[i] * _corr
            if net[i].mean() > 1e-9:
                net[i] *= mu0 / net[i].mean()  # keep the annual mean
            gross[i] = net[i] + PVmat[i]
    return dict(
        stations=common,
        net=net,
        gross=gross,
        pv=PVmat,
        src=src,
        R=R,
        cov=cov,
        lev=lev,
        f_src=f_src,
        covered=covered,
    )
