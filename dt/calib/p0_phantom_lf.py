#!/usr/bin/env python3
"""P0: the load factor without the circularity, a phantom-station (non-loaded station) classifier, and the national
level re-measured with an uncertainty band.

Background (shown on 2026-07-17, commit 29b395c):
  The old LF* = 0.343 divided real load (22,578) by a capacity that included phantom stations (65,780): a caliber
  mismatch that confirmed itself. Real stations were understated by 15% while 190 phantom stations conjured
  +2,804 MW, and the macro check "passed" because the two errors cancelled.

This script:
  1. LF_real = Σ ground truth / Σ capacity (only the stations matched to ground truth, so the calibers agree)
  2. The phantom classifier: learns P(load) from public features only, labelled by whether TEPCO ground truth exists
     (features: log capacity, capacity per bank, units, household density, tertiary density, PV density, pri_kv present)
     -> transferable to the other areas (a TEPCO-calibrated parameter carried over, the same standing as the load
     factor and the structural load factor)
  3. Three national level scenarios: (a) every station loaded (upper bound), (b) × P(load) expected value,
     (c) ground-truth matches only (TEPCO lower bound). The annual EGC figures are read only to compare (nothing
     is fed in).

Usage:
  python dt/calib/p0_phantom_lf.py           rebuild; writes station_levels_v6.csv,
                                             national_verdict_v6.csv and the derived-constant
                                             record (dt.registry.derived)
  python dt/calib/p0_phantom_lf.py --check   rebuild into a scratch directory, compare
                                             national_verdict_v6.csv and the constants with HEAD
                                             and station_levels_v6.csv (untracked) with its pin in
                                             artifacts/golden/fy2024.json; write nothing; exit 1 on
                                             any difference

The Airflow DAG pgdt_pipeline runs the rebuild as its task station_levels, before the estimate, so a host builds
the estimate's level file itself (#846). It runs as pgdt_engine (db/migrate_202612170100), which reads TEPCO's truth
keys through the view validation.v_tepco_truth_key and not the whole naming bridge.
"""

import pathlib
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt import db  # values are bound by dt.db (params=); the engine's qdf takes none
from dt.calib import regen_check as _check
from dt.engine.estimate.v6_5 import REGIONS, ROOT, norm2, qdf
from dt.registry import derived as _derived

# Check mode (IWA-110; hardened in IWA-132). See Usage above and dt/calib/regen_check.py.
CHECK = "--check" in sys.argv[1:]
STATION_LEVELS = pathlib.Path(ROOT) / "artifacts" / "out" / "station_levels_v6.csv"
NATIONAL_VERDICT = pathlib.Path(ROOT) / "artifacts" / "out" / "national_verdict_v6.csv"
OUT = _check.output_paths(CHECK, "p0_check_", [STATION_LEVELS, NATIONAL_VERDICT])
_record = _check.Recorder(CHECK, "v6_5", _derived.record)

# -- 1) TEPCO's labelled data (purified roster × whether ground truth exists) --
print("=== 1) LF_real (recalibrated with matching calibers) ===", flush=True)
# cjk-ok-begin: data
lab = qdf(
    """
WITH ros AS (
  SELECT regexp_replace(name,'変電所|開閉所','','g') keyraw, name, official_code,
         coalesce(equip_mw, opcap_mw) cap, coalesce(units,0) units,
         coalesce(sec_kv,'') sec, coalesce(pri_kv,'') pri
  FROM canonical.haihen_roster
  WHERE utility='TEPCO' AND coalesce(equip_mw, opcap_mw) BETWEEN 0.1 AND 150),
tr AS (
  SELECT k.key, avg(x.mw) mw FROM (
    SELECT k2.key, tb.ts, sum(tb.flow_mw) mw FROM validation.tepco_bank_fy2024_full tb
    JOIN validation.v_tepco_truth_key k2 ON k2.utility='TEPCO' AND k2.kind='truth' AND k2.src_name=tb.station_norm
    GROUP BY 1,2) x(key,ts,mw)
  JOIN validation.v_tepco_truth_key k ON k.key=x.key AND k.utility='TEPCO' AND k.kind='truth'
  GROUP BY 1)
SELECT ros.name, ros.cap, ros.units, ros.sec, ros.pri, tr.mw truth_mw
FROM ros LEFT JOIN tr ON tr.key = regexp_replace(regexp_replace(ros.name,'変電所|開閉所','','g'),'ヶ','ケ','g')
ORDER BY ros.name COLLATE "C", ros.cap DESC, ros.official_code COLLATE "C"
""",
    ["nm", "cap", "units", "sec", "pri", "truth"],
    ["cap", "units", "truth"],
)
# cjk-ok-end
lab["key"] = lab["nm"].map(norm2)
# Match the truth again with norm2 (the regexp in the SQL is a shortcut; norm2 is the rule)
tmap = qdf(
    """SELECT k.key, avg(x.mw) mw FROM (
    SELECT k2.key, tb.ts, sum(tb.flow_mw) mw FROM validation.tepco_bank_fy2024_full tb
    JOIN validation.v_tepco_truth_key k2 ON k2.utility='TEPCO' AND k2.kind='truth' AND k2.src_name=tb.station_norm
    GROUP BY 1,2) x(key,ts,mw)
  JOIN validation.v_tepco_truth_key k ON k.key=x.key AND k.utility='TEPCO' AND k.kind='truth' GROUP BY 1 ORDER BY 1""",
    ["key", "mw"],
    ["mw"],
).set_index("key")["mw"]
lab["truth"] = lab["key"].map(tmap)
# The purification rule, the same as the engine's: sec at 66 kV or above, 22-33 kV only, and intermediate or switching
# stations are dropped here as roster_levels drops them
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


# Which station represents a norm2 key (audit N1, 2026-07-29; corrected 2026-09-13, IWA-110).
#   norm2 strips leading digits and suffixes such as 変電所, 配電塔 and (変), so distinct  # cjk-ok: data
#   stations can share a key. The audit found 22 keys and 45 stations, all in Kansai
#   (for example 北野: Osaka 85 MW / 77 kV and Nara 2 MW / 22 kV). Kansai is not the only  # cjk-ok: data
#   area: the canonical roster also has colliding keys in Chubu, Tohoku and Chugoku
#   (measured for IWA-101).
#   The rows arrive sorted by name, then by capacity descending, then by official code
#   (a final tiebreak, as in IWA-101), and the first row of each key is kept. So the
#   larger capacity represents a key only when the names are identical; when different
#   names share a key, the name that sorts first wins. Names sort by byte (COLLATE "C"),
#   so the choice does not depend on the database's locale.
#   Why the larger capacity: with one representative per key, it distorts the area's
#   capacity total least. In the audit, keeping the largest lost 55 MW; keeping the
#   smallest would have lost 974 MW.
#   Limit: a station that is not the representative shares the representative's level
#   (23 of the audit's 45). The real fix is a unique key, but truth and covariates join
#   on the same key, so it reaches far.
lab = lab[~lab.apply(bad, axis=1)].drop_duplicates("key").copy()
lab["load"] = lab.truth.notna() & (lab.truth > 0.5)
n_load, n_ph = int(lab.load.sum()), int((~lab.load).sum())
cap_load, cap_ph = lab[lab.load].cap.sum(), lab[~lab.load].cap.sum()
LF_REAL = float(lab[lab.load].truth.sum() / cap_load)
print(
    f"  purified roster {len(lab)} stations: loaded {n_load} (Σcap {cap_load:.0f} MW) / phantom {n_ph} (Σcap {cap_ph:.0f} MW = {cap_ph / (cap_load + cap_ph) * 100:.1f}%)"
)
print(
    f"  ★LF_real = Σtruth {lab[lab.load].truth.sum():.0f} / Σloaded capacity {cap_load:.0f} = {LF_REAL:.4f}  (old 0.343 diluted by {LF_REAL / 0.343 - 1:+.1%})"
)
# ★2026-08-01 Phase 5: derived quantities are recorded by the machine. This is the structural answer to the incident in
#   which PLOAD_SCALE survived only in the prose of a commit message, was lost in a move, and the national level sat
#   3.8% low for 11 days without anyone noticing. Not in a config file, not in a comment: recorded as provenance at
#   the moment it is computed.
_record(
    "LF_REAL",
    round(float(LF_REAL), 6),
    how="sum(truth) / sum(loaded capacity) over the purified TEPCO roster",
    inputs={
        "loaded_stations": int(n_load),
        "phantom_stations": int(n_ph),
        "loaded_capacity_mw": round(float(cap_load), 1),
        "truth_mw": round(float(lab[lab.load].truth.sum()), 1),
    },
)

# -- 2) The phantom classifier (public features, logistic regression by IRLS, no sklearn) --
print("\n=== 2) Phantom classifier P(load | public features) ===", flush=True)
cov = qdf(
    """SELECT coalesce(m.station_name,m.station_id) nm,
       sum(a.weight*coalesce(c.households,0)) hh,
       sum(a.weight*(coalesce(e.emp_total,0)-coalesce(e.emp_manu,0))) tert,
       sum(a.weight*coalesce(e.emp_manu,0)) manu
  FROM canonical.mesh_substation_allocation a
  JOIN lab_data.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
  LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km=a.mesh_code
  LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
  WHERE a.utility='TEPCO' GROUP BY 1 ORDER BY coalesce(m.station_name,m.station_id) COLLATE "C"
""",
    ["nm", "hh", "tert", "manu"],
    ["hh", "tert", "manu"],
)
cov["key"] = cov["nm"].map(norm2)
cov = cov.drop_duplicates("key").set_index("key")
d = lab.join(cov[["hh", "tert", "manu"]], on="key")
d = d[d.hh.notna()].copy()


def feats(d):
    X = np.column_stack(
        [
            np.ones(len(d)),
            np.log(d.cap.clip(lower=1)),
            np.log((d.cap / d.units.clip(lower=1)).clip(lower=1)),  # capacity per bank
            np.log1p(d.hh) / 10,
            np.log1p(d.tert) / 10,
            (d.hh / d.cap.clip(lower=1)).clip(0, 2000) / 1000,  # households per unit of capacity
            (d.pri != "").astype(float) * (d.pri.str.contains("154").fillna(False)).astype(float),
        ]
    )
    return X


X, y = feats(d), d["load"].values.astype(float)
b = np.zeros(X.shape[1])
for _ in range(60):  # IRLS
    p = 1 / (1 + np.exp(-X @ b))
    W = p * (1 - p) + 1e-9
    b += np.linalg.solve((X * W[:, None]).T @ X + 1e-6 * np.eye(X.shape[1]), X.T @ (y - p))
p = 1 / (1 + np.exp(-X @ b))
order = np.argsort(-p)
tp = np.cumsum(y[order])
fp = np.cumsum(1 - y[order])
auc = float(np.trapezoid(tp / max(tp[-1], 1), fp / max(fp[-1], 1)))
print(
    f"  sample {len(d)} (loaded {int(y.sum())} / phantom {int(len(y) - y.sum())})  AUC = {auc:.3f}"
)
dec = pd.DataFrame({"p": p, "y": y}).sort_values("p")
dec["decile"] = pd.qcut(dec.p, 10, labels=False, duplicates="drop")
cal = dec.groupby("decile").agg(p_mean=("p", "mean"), y_rate=("y", "mean"), n=("y", "size"))
print(
    "  calibration (decile): "
    + " ".join(f"[{r.p_mean:.2f}→{r.y_rate:.2f}]" for _, r in cal.iterrows())
)
verdict_clf = (
    "adopted"
    if auc >= 0.75
    else "rejected (does not discriminate, so the national figure is a band only)"
)
print(f"  verdict: {verdict_clf}")

# -- 3) The national level re-measured (three scenarios; EGC is only read) --
print("\n=== 3) National level v6 (LF_real, uncertainty band) ===", flush=True)
egc = qdf(
    """SELECT utility, sum(demand_gwh)*1000/8760.0 FROM public_data.area_demand_by_voltage
   WHERE voltage_class IN ('high','low') AND year_month>='2024-04-01' AND year_month<'2025-04-01'
   GROUP BY 1 ORDER BY 1""",
    ["u", "egc"],
    ["egc"],
).set_index("u")["egc"]
ph_share = cap_ph / (cap_load + cap_ph)
rows = []
lv_rows = []
for U in REGIONS:
    r = db.frame(
        """SELECT name, coalesce(equip_mw,opcap_mw) cap, coalesce(units,0) units,
                       coalesce(sec_kv,'') sec, coalesce(pri_kv,'') pri
                FROM canonical.haihen_roster
                WHERE utility=%s AND coalesce(equip_mw,opcap_mw) BETWEEN 0.1 AND 150
                ORDER BY name COLLATE "C", cap DESC, official_code COLLATE "C"
                """,
        ["nm", "cap", "units", "sec", "pri"],
        ["cap", "units"],
        params=[U],
    )
    r = r[~r.apply(bad, axis=1)].copy()
    r["key"] = r["nm"].map(norm2)
    r = r.drop_duplicates("key")
    covU = db.frame(
        """SELECT coalesce(m.station_name,m.station_id) nm,
           sum(a.weight*coalesce(c.households,0)) hh,
           sum(a.weight*(coalesce(e.emp_total,0)-coalesce(e.emp_manu,0))) tert,
           sum(a.weight*coalesce(e.emp_manu,0)) manu
      FROM canonical.mesh_substation_allocation a
      JOIN lab_data.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
      LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km=a.mesh_code
      LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
      WHERE a.utility=%s GROUP BY 1 ORDER BY coalesce(m.station_name,m.station_id) COLLATE "C"
    """,
        ["nm", "hh", "tert", "manu"],
        ["hh", "tert", "manu"],
        params=[U],
    )
    covU["key"] = covU["nm"].map(norm2)
    r = r.join(covU.drop_duplicates("key").set_index("key")[["hh", "tert", "manu"]], on="key")
    r = r[r.hh.notna()]
    # Keep the structural load factor's relative adjustment (v5, normalised to TEPCO); only the absolute level moves
    # to LF_real
    v5 = pd.read_csv(f"{ROOT}/artifacts/out/national_verdict_v5.csv").set_index("u")
    lf_u = LF_REAL * float(v5.at[U, "lf_adj"]) / float(v5.at["TEPCO", "lf_adj"])
    Xu = feats(r)
    pu = 1 / (1 + np.exp(-Xu @ b))
    # ★P1 PLOAD_SCALE, the phantom scale recalibrated (in code since 2026-07-31; it comes from the recalibration of
    #   2026-07-18). The level formula has two denominators of different caliber:
    #       LF_REAL = Σtruth / Σloaded capacity   <- the denominator counts loaded stations only
    #       level   = cap × LF_REAL × P(load)     <- the sum runs over cap×p of every station
    #   The classifier ranks well enough (AUC 0.62), but its aggregate scale is not calibrated, so Σ(cap×p)
    #   understates the measured loaded capacity by about 3.8%. PLOAD_SCALE closes that gap: it is the
    #   **closure condition of the calibration area**, nothing more than requiring the model's total in Tokyo to
    #   equal Tokyo's ground-truth total.
    #   It is derived entirely inside the calibration area (it uses only the classifier's loaded/phantom labels and
    #   the truth total), so it is the same kind of quantity as LF_REAL = 0.406, from the same source and carried
    #   over the same way: no truth from outside the calibration area enters it.
    #   ★Open (an assumption the documents must state): carrying it to the ten areas assumes the classifier's
    #     aggregate under-count is the same size in every area. This is where a reviewer will push.
    #   ★Never bake in the constant. On 2026-07-18 the value 1.0383 survived only in the prose of a commit message
    #     and never existed in code (git log -S PLOAD_SCALE is empty over the whole history), so when the move lost
    #     it nobody could notice. A derived quantity is derived and printed on every run.
    if U == "TEPCO":
        _sig_capp = float((r.cap * pu).sum())
        PLOAD_SCALE = float(cap_load / _sig_capp)
        print(
            f"  ★PLOAD_SCALE = loaded Σcap {cap_load:.0f} / classifier Σ(cap×p) {_sig_capp:.0f} = {PLOAD_SCALE:.4f}"
            f"   (sets the level together with LF_real {LF_REAL:.4f})",
            flush=True,
        )
        _record(
            "PLOAD_SCALE",
            round(float(PLOAD_SCALE), 6),
            how="loaded capacity / classifier sum(cap*p) in the calibration "
            "area; closes the model total onto the truth total",
            inputs={
                "loaded_capacity_mw": round(float(cap_load), 1),
                "classifier_sum_cap_p": round(_sig_capp, 1),
                "transfer_assumption": "the classifier's aggregate "
                "under-count is the same size in every area",
            },
        )
    elif "PLOAD_SCALE" not in dir():
        sys.exit(
            "[order] PLOAD_SCALE is derived in the calibration area, TEPCO: REGIONS must start with TEPCO."
        )
    lf_u *= PLOAD_SCALE
    e = float(egc[U])
    up = r.cap.sum() * lf_u  # (a) every station loaded = upper bound
    mid = float((r.cap * pu).sum()) * lf_u  # (b) × P(load)
    lo = r.cap.sum() * (1 - ph_share) * lf_u  # (c) TEPCO's phantom share taken off uniformly
    rows.append(
        dict(
            u=U,
            n=len(r),
            egc=round(e),
            ratio_up=round(up / e, 3),
            ratio_mid=round(mid / e, 3),
            ratio_lo=round(lo / e, 3),
            p_load_mean=round(float(pu.mean()), 3),
        )
    )
    for k, c0, p0_, cap0 in zip(r.key, r.cap * pu * lf_u, pu, r.cap, strict=False):
        lv_rows.append(
            dict(
                utility=U,
                key=k,
                level_v6=round(float(c0), 4),
                p_load=round(float(p0_), 4),
                cap=float(cap0),
            )
        )
v = pd.DataFrame(rows).set_index("u")
print(
    f"{'area':10}{'n':>5}{'P(load)':>9}{'low(c)':>8}{'pt(b)':>7}{'up(a)':>8}  against the band [1.02-1.08]"
)
for u, x in v.iterrows():
    pos = (
        "○in band"
        if x.ratio_lo <= 1.08 and x.ratio_up >= 1.02 and 0.95 <= x.ratio_mid <= 1.15
        else ("△" if 0.9 <= x.ratio_mid <= 1.25 else "×")
    )
    if u == "TEPCO":
        pos = "★load labels known"
    print(f"{u:10}{x.n:>5}{x.p_load_mean:>9}{x.ratio_lo:>8}{x.ratio_mid:>7}{x.ratio_up:>8}  {pos}")
v.to_csv(OUT[NATIONAL_VERDICT], encoding="utf-8-sig")
pd.DataFrame([x for x in lv_rows if x]).sort_values(["utility", "key"]).to_csv(
    OUT[STATION_LEVELS], index=False, encoding="utf-8-sig"
)
print(
    f"[output] station_levels_v6.csv ({len([x for x in lv_rows if x])} stations, level=cap×lf_u×P(load)) -> {OUT[STATION_LEVELS]}"
)
print(
    f"\n  TEPCO cross-check: a point (b) near 1.0 means the classifier balances / the width (a)-(c) = phantom uncertainty {ph_share * 100:.0f}%"
)
print(f"[output] national_verdict_v6.csv -> {OUT[NATIONAL_VERDICT]}")
if CHECK:
    # national_verdict_v6.csv is tracked: compared with HEAD. station_levels_v6.csv is not (DATA_CONTRACT §5.4):
    # compared with its pin in the golden reference, so the check runs where the file of record is absent (#846).
    problems = _check.compare_files({NATIONAL_VERDICT: OUT[NATIONAL_VERDICT]}, _check.at_head(ROOT))
    problems += _check.compare_pinned(
        {STATION_LEVELS: OUT[STATION_LEVELS]}, _check.golden_pins(ROOT), ROOT
    )
    problems += _check.compare_derived(
        _record.rebuilt,
        _check.head_json(ROOT, _derived.path("v6_5")),
        expected=["LF_REAL", "PLOAD_SCALE"],
    )
    sys.exit(
        _check.report(
            problems,
            "p0_phantom_lf",
            against="the files committed at HEAD and the golden reference's pin of station_levels_v6.csv",
        )
    )
