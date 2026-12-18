#!/usr/bin/env python3
"""pv1: hourly PV output per utility area for FY2024, by the professor's method.

For each of the ten areas:
1. Unit output from the MSM weather at the area's substation points, averaged over the
   area: u = DSWRF * (1 - (cell - 25) * 0.0045) / 1000, with cell = TMP[C] + c/1000 * DSWRF,
   c = 21.5 for rooftop systems (the <10 kW band) and 18.4 for rack-mounted ones.
2. Capacity: AC from FIT table B (fit_regional_capacity_202409.csv), times the DC/AC
   overload ratio of each size band from the FIT device records
   (fit_device_regional_2024.csv). Where a band has no ratio above 1, 1.08 for <10 kW
   and 1.28 otherwise.
3. Monthly k: a grid search over 0.001 to 1.250 that minimises the RMSE over 08:00-15:00
   against the potential output (reported PV output plus curtailment). The model is
   k * sum over bands of DC * u, minus self-consumption min(N * rate, k * DC_lt10 * u1),
   where N is the number of <10 kW systems and rate is 0.4 kW in Jul-Sep and Dec-Feb,
   0.3 kW otherwise.
4. Hourly output of the low- and high-voltage bands: sum over those bands of
   min(k * DC * u, AC). The extra-high-voltage band and self-consumption are kept apart.
5. Accuracy against the potential output, over all hours.

Outputs go to artifacts/fit/out/, which is not committed. The tables of record are
lab_data.pv1_k_monthly and lab_data.pv1_totalgen_regional. The archive's
persist_pv1_inputs.py and pv1_register_regional.py loaded them from the first two
outputs on 2026-07-16. This script reads the database and never writes it.

Provenance: the method and its calibration belong to the PV-estimation researcher; this
platform reproduces them unchanged (project lead's ruling, 2026-09-13, IWA-112).

The potential output comes from public_data.occto_supply_demand in all ten areas, as the
researcher's method fits it. pv1 is not an input to the estimate; the map reads it.

--check (IWA-119 row 7): rebuild into a scratch directory under the temp directory and
compare with the two tables, key by key, as the tables print their values. k and the
three hourly columns must be equal. rmse, a fit diagnostic whose last digit depends on
the order of a floating-point sum, must agree within 1e-12 relative. Writes nothing, and
exits non-zero on any difference.
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import csv
import io
import sys

import numpy as np
import pandas as pd

from dt import db as _db
from dt.training import regen_check as _check

sys.stdout.reconfigure(encoding="utf-8")
CHECK = "--check" in sys.argv
ROOT = _R
K_MONTHLY = ROOT / "artifacts" / "fit" / "out" / "pv1_k_monthly_fy2024.csv"
TOTALGEN = ROOT / "artifacts" / "fit" / "out" / "pv1_totalgen_regional_fy2024.csv"
ACCURACY = ROOT / "artifacts" / "fit" / "out" / "pv1_accuracy_fy2024.csv"
OUT = _check.output_paths(CHECK, "pv1_check_", [K_MONTHLY, TOTALGEN, ACCURACY])
AREA = {
    "HOKKAIDO": 1,
    "TOHOKU": 2,
    "TEPCO": 3,
    "CHUBU": 4,
    "HOKURIKU": 5,
    "KANSAI": 6,
    "CHUGOKU": 7,
    "SHIKOKU": 8,
    "KYUSHU": 9,
    "OKINAWA": 10,
}
TIERS = ["lt10", "t10_50", "t50_2000", "ge2000"]
BCOL = {
    "lt10": "ac_lt10_mw",
    "t10_50": "ac_10_50_mw",
    "t50_2000": "ac_50_2000_mw",
    "ge2000": "ac_ge2000_mw",
}


def q(sql):
    p = _db.psql(["-tAc", sql], capture_output=True)
    if p.returncode:
        sys.exit("pv1: query failed: " + p.stderr.decode("utf-8", "replace")[:400])
    return p.stdout.decode("utf-8", "replace")


# ── Capacity: AC from table B (MW) times the DC/AC overload ratio per band ──
bcap = pd.read_csv(
    ROOT / "artifacts" / "fit" / "fit_regional_capacity_202409.csv", encoding="utf-8-sig"
).set_index("utility")
dev = pd.read_csv(ROOT / "artifacts" / "fit" / "fit_device_regional_2024.csv", encoding="utf-8-sig")
dcac = {
    (r["utility"], r["tier"]): (r["dc_kw"] / r["ac_kw"] if r["ac_kw"] > 0 else np.nan)
    for _, r in dev.iterrows()
}
jika_n = pd.read_csv(
    ROOT / "artifacts" / "fit" / "fit_jika_kensu_2024.csv", encoding="utf-8-sig"
).set_index("utility")["n_lt10"]
CAP = {}
for u in AREA:
    CAP[u] = {}
    for t in TIERS:
        ac = float(bcap.at[u, BCOL[t]])  # MW
        r = dcac.get((u, t), np.nan)
        if not np.isfinite(r) or r <= 1.0:
            r = 1.08 if t == "lt10" else 1.28
        CAP[u][t] = (ac, ac * r)  # (AC, DC) MW
print(
    "[capacity] AC from table B times DC/AC per band (TEPCO total {:.1f} GW AC)".format(
        sum(CAP["TEPCO"][t][0] for t in TIERS) / 1000
    )
)

# ── Unit output per area and hour, aggregated in SQL ──
print("[weather] unit output per area and hour...")
sql = """
SELECT CASE WHEN cite BETWEEN 1 AND 1442 THEN 3 ELSE (cite/10000)::int END area,
       to_char(datetime,'YYYY-MM-DD HH24:00') ts,
       avg(dswrf*(1-((tmp_k-273.15)+21.5/1000.0*dswrf-25)*0.0045)/1000.0) u1,
       avg(dswrf*(1-((tmp_k-273.15)+18.4/1000.0*dswrf-25)*0.0045)/1000.0) u2
FROM public_data.msm_weather GROUP BY 1,2 ORDER BY 1,2"""
U = pd.read_csv(
    io.StringIO(q(f"COPY ({sql}) TO STDOUT WITH CSV")), names=["area", "ts", "u1", "u2"]
)
U["u1"] = U["u1"].clip(lower=0)
U["u2"] = U["u2"].clip(lower=0)
print(f"  {len(U):,} rows (area x hour)")

# ── Potential output: reported PV output plus curtailment, hourly means ──
act = pd.read_csv(
    io.StringIO(
        q(
            "COPY (SELECT area_code, to_char(date_trunc('hour',ts),'YYYY-MM-DD HH24:00'), avg(pv_actual_mw) "
            "FROM public_data.occto_supply_demand WHERE ts>='2024-04-01' AND ts<'2025-04-01' AND pv_actual_mw IS NOT NULL "
            "GROUP BY 1,2) TO STDOUT WITH CSV"
        )
    ),
    names=["area", "ts", "act"],
)
# Self-contained since 2026-07-28: the archive version read curtail_fy2024.csv from a
# session scratchpad that no longer exists. public_data.pv_curtailment_fy2024 holds the
# same values, and the engine reads that table too. Half-hourly values are averaged to
# the hour, as the CSV did.
cth = pd.read_csv(
    io.StringIO(
        q(
            "COPY (SELECT utility, to_char(date_trunc('hour',ts),'YYYY-MM-DD HH24:00'), avg(pv_curtail_mw) "
            "FROM public_data.pv_curtailment_fy2024 WHERE ts>='2024-04-01' AND ts<'2025-04-01' "
            "GROUP BY 1,2) TO STDOUT WITH CSV"
        )
    ),
    names=["utility", "ts", "pv_curtail_mw"],
)
cth["area"] = cth["utility"].map(AREA)
truth = act.merge(cth[["area", "ts", "pv_curtail_mw"]], on=["area", "ts"], how="left")
truth["pv_curtail_mw"] = truth["pv_curtail_mw"].fillna(0.0)
truth["pot"] = truth["act"] + truth["pv_curtail_mw"]  # potential output
print(
    f"[potential output] {len(truth):,} rows; annual curtailment share: "
    + " ".join(
        f"{u}:{100 * truth[truth.area == a]['pv_curtail_mw'].sum() / max(truth[truth.area == a]['pot'].sum(), 1):.1f}%"
        for u, a in [("KYUSHU", 9), ("SHIKOKU", 8)]
    )
)

# ── Per area: monthly k, then hourly output, then accuracy ──
ks = np.round(np.arange(0.001, 1.2501, 0.001), 3)
k_rows, tg_rows, met_rows = [], [], []
for u, a in AREA.items():
    d = (
        U[U["area"] == a]
        .merge(truth[truth["area"] == a][["ts", "act", "pot"]], on="ts", how="inner")
        .dropna()
    )
    d["month"] = d["ts"].str[5:7].astype(int)
    d["ym"] = d["ts"].str[:7]
    d["hh"] = d["ts"].str[11:13].astype(int)
    d["rate"] = np.where(d["month"].isin([7, 8, 9, 12, 1, 2]), 0.4, 0.3)
    jcap = jika_n[u] * d["rate"].values / 1000.0  # MW
    # Output of all bands at k=1, linear: the DC/AC clip does not bind in the 08-15 h
    # fitting window (an approximation checked in the archive's step2).
    g_all = sum(CAP[u][t][1] * (d["u1"].values if t == "lt10" else d["u2"].values) for t in TIERS)
    g_lt10 = CAP[u]["lt10"][1] * d["u1"].values
    fit = (d["hh"] >= 8) & (d["hh"] <= 15)
    kk = {}
    for ym in sorted(d["ym"].unique()):
        m = fit & (d["ym"] == ym).values
        if m.sum() < 50:
            continue
        best, kb = 1e18, np.nan
        for k in ks:
            rev = k * g_all[m] - np.minimum(jcap[m], k * g_lt10[m])
            rmse = ((rev - d.loc[m, "pot"].values) ** 2).mean() ** 0.5
            if rmse < best:
                best, kb = rmse, k
        kk[ym] = kb
        k_rows.append((u, ym, kb, best))
    # Hourly output with the monthly k, clipped at AC per band
    kv = d["ym"].map(kk).values
    tg_lowhi = sum(
        np.minimum(
            kv * CAP[u][t][1] * (d["u1"].values if t == "lt10" else d["u2"].values), CAP[u][t][0]
        )
        for t in ["lt10", "t10_50", "t50_2000"]
    )
    g_tok = np.minimum(kv * CAP[u]["ge2000"][1] * d["u2"].values, CAP[u]["ge2000"][0])
    jika = np.minimum(jcap, kv * g_lt10)
    rev_est = tg_lowhi + g_tok - jika
    for tsv, tgv, gtv, jv in zip(d["ts"], tg_lowhi, g_tok, jika, strict=False):
        tg_rows.append((u, tsv, round(tgv, 1), round(gtv, 1), round(jv, 1)))
    # Accuracy over all hours, against the potential output
    y = d["pot"].values
    x = rev_est
    mo = pd.DataFrame({"ym": d["ym"], "x": x, "y": y}).groupby("ym").mean()
    bias = mo["x"].sum() / mo["y"].sum() - 1
    mape = (mo["x"] / mo["y"] - 1).abs().mean()
    r2 = 1 - ((y - x) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    met_rows.append(
        (u, len(kk), min(kk.values()), max(kk.values()), np.mean(list(kk.values())), bias, mape, r2)
    )
    print(
        f"  [{u}] k={min(kk.values()):.3f}..{max(kk.values()):.3f} (mean {np.mean(list(kk.values())):.3f}) annual bias={bias * 100:+.1f}% monthly MAPE={mape * 100:.1f}% R2={r2:.3f}"
    )

if not CHECK:
    K_MONTHLY.parent.mkdir(parents=True, exist_ok=True)
pd.DataFrame(k_rows, columns=["utility", "ym", "k", "rmse"]).to_csv(
    OUT[K_MONTHLY], index=False, encoding="utf-8-sig"
)
pd.DataFrame(
    tg_rows, columns=["utility", "ts", "totalgen_lowhi_mw", "gen_tokko_mw", "jika_mw"]
).to_csv(OUT[TOTALGEN], index=False, encoding="utf-8-sig")
met = pd.DataFrame(
    met_rows,
    columns=[
        "utility",
        "n_months",
        "k_min",
        "k_max",
        "k_mean",
        "annual_bias",
        "monthly_mape",
        "hourly_r2",
    ],
)
met.to_csv(OUT[ACCURACY], index=False, encoding="utf-8-sig")
print(
    "\n===== pv1 FY2024 accuracy: (output - self-consumption + extra-high voltage) vs potential output ====="
)
print(met.round(3).to_string(index=False))

if not CHECK:
    print(f"\n[outputs] {K_MONTHLY} / {TOTALGEN} / {ACCURACY}")
    sys.exit(0)


# ── Check mode: compare the rebuilt rows with the tables of record ──
K_COLS = ("utility", "ym", "k", "rmse")
TG_COLS = ("utility", "ts", "totalgen_lowhi_mw", "gen_tokko_mw", "jika_mw")


def _rebuilt(path, cols):
    """The rebuilt CSV as text, the form the archive loaded into the tables."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{c: r[c] for c in cols} for r in csv.DictReader(f)]


def _stored(sql, cols):
    return [
        dict(zip(cols, r, strict=False))
        for r in csv.reader(io.StringIO(q(f"COPY ({sql}) TO STDOUT WITH CSV")))
    ]


problems = _check.compare_rows(
    "lab_data.pv1_k_monthly",
    _rebuilt(OUT[K_MONTHLY], K_COLS),
    _stored(
        "SELECT utility, ym, k::text, rmse::text FROM lab_data.pv1_k_monthly WHERE fy = 2024 "
        'ORDER BY utility COLLATE "C", ym',
        K_COLS,
    ),
    keys=("utility", "ym"),
    exact=("k",),
    rel_tol={"rmse": 1e-12},
)
problems += _check.compare_rows(
    "lab_data.pv1_totalgen_regional",
    _rebuilt(OUT[TOTALGEN], TG_COLS),
    _stored(
        "SELECT utility, to_char(ts,'YYYY-MM-DD HH24:00'), totalgen_lowhi_mw::text, gen_tokko_mw::text, "
        "jika_mw::text FROM lab_data.pv1_totalgen_regional WHERE fy = 'FY2024' "
        'ORDER BY utility COLLATE "C", ts',
        TG_COLS,
    ),
    keys=("utility", "ts"),
    exact=("totalgen_lowhi_mw", "gen_tokko_mw", "jika_mw"),
)
sys.exit(
    _check.report(
        problems,
        "pv1 monthly k and hourly output",
        against="lab_data.pv1_k_monthly and lab_data.pv1_totalgen_regional",
    )
)
