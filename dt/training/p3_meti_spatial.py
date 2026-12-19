#!/usr/bin/env python3
"""P3: spatial validation against METI table 6-1, electricity demand by municipality (the last panel of the validation
ladder; a blind check, since the estimate never uses it).

Caliber first:
  6-1 (FY2024) has the columns "extra-high and high voltage (combined), low voltage, total", so extra-high voltage
  cannot be separated out. Our estimate is distribution-substation demand, which excludes extra-high voltage, so the
  municipal ratio est/total is systematically below 1, and its spread mixes (a) our spatial allocation error with
  (b) how the extra-high-voltage share differs between municipalities.
  -> The figure reported is an UPPER BOUND on the spatial allocation error (the true error is at most this).

Metrics:
  1. spatial log-log correlation (across municipalities, median over months) = the main KPI of the spatial allocation
  2. the distribution of est/total (median = non-extra-high share × losses; IQR = allocation error + extra-high spread)
  3. by size tier (large, medium, small municipalities)
Method: the estimate (station × month) × a station-to-municipality allocation matrix (mesh_city_map × census + economic
census) vs the 6-1 monthly figures.

Mapping v2 (2026-07-18, the outcome of the land-use diagnosis): allocation weight = households + 8 × employees (the
  same conversion as the engine's residential index; one pre-registered run, no sweep of k, so nothing is fitted to the
  examiner statistic). Against v1 (households only): corr no worse in any area, TEPCO +0.010, HOKURIKU +0.032.
  The diagnosis concluded (out/landuse_residual_diag.csv):
  (a) an L03 land-use dasymetric correction does not hold (the partial correlation changes sign between areas and
      saturates under census 1 km weighting);
  (b) the TEPCO urban deviation (a named residual): in the low-voltage-dominated subset the partial r against household
      density is -0.58 (still -0.58 after v2), i.e. demand at city-centre commercial stations is understated. The root
      is the level model (one load factor), not the allocation. A demographic load factor was rejected in P5, so the
      only cure is more measured layers (the A-matrix trunk lines, the 66 kV flow zip).
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import pathlib
import sys

import numpy as np
import pandas as pd

from dt import db as _db

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import io as _io

import openpyxl

from dt.engine.estimate.v6_5 import ROOT


def qdf(sql, names, num=()):
    """Run with parallel workers off: /dev/shm is 64 MB."""
    p = _db.psql(
        ["-tAc", f"COPY ({sql}) TO STDOUT WITH CSV"],
        options="-c max_parallel_workers_per_gather=0",
        capture_output=True,
    )
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    df = pd.read_csv(_io.StringIO(p.stdout.decode("utf-8", "replace")), names=names, dtype=str)
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


# -- 1) Parse 6-1 FY2024 raw values (voltage columns included, source values kept as they are) --
print("=== 1) Parse METI 6-1 FY2024 ===", flush=True)
wb = openpyxl.load_workbook(f"{ROOT}/data/meti_demand/6-1-2024.xlsx", read_only=True)
recs = []
MONTHS = {
    "2024.4": "2024-04",
    "2024.5": "2024-05",
    "2024.6": "2024-06",
    "2024.7": "2024-07",
    "2024.8": "2024-08",
    "2024.9": "2024-09",
    "2024.10": "2024-10",
    "2024.11": "2024-11",
    "2024.12": "2024-12",
    "2025.1": "2025-01",
    "2025.2": "2025-02",
    "2025.3": "2025-03",
}
for sh, ym in MONTHS.items():
    ws = wb[sh]
    for row in ws.iter_rows(min_row=6, max_col=6, values_only=True):
        _, pref, city, thv_hv, lv, total = row
        if not pref or not city:
            continue
        try:
            thv_hv, lv, total = float(thv_hv or 0), float(lv or 0), float(total or 0)
        except (TypeError, ValueError):
            continue
        if total <= 0:
            continue
        recs.append((str(pref).strip(), str(city).strip(), ym, thv_hv, lv, total))
meti = pd.DataFrame(recs, columns=["pref", "city", "ym", "thv_hv_mwh", "lv_mwh", "total_mwh"])
meti["muni"] = meti.pref + meti.city
print(
    f"  {meti.muni.nunique()} municipalities × {meti.ym.nunique()} months = {len(meti)} rows (unit 1,000 kWh = MWh)"
)

# -- 2) Station-to-municipality allocation matrix (household-weighted) --
print("=== 2) Station-to-municipality allocation matrix ===", flush=True)
w = qdf(
    """SELECT a.utility, coalesce(m.station_name,m.station_id) sid, c.city_key,
                  sum(a.weight*(coalesce(p.households,0) + 8.0*coalesce(e.emp_total,0))) hh
  FROM canonical.mesh_substation_allocation a
  JOIN lab_data.substation_master m ON m.utility=a.utility AND m.station_id=a.station_id
  JOIN canonical.mesh_city_map c ON c.mesh_1km=a.mesh_code
  LEFT JOIN public_data.census_mesh_1km p ON p.mesh_1km=a.mesh_code
  LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km=a.mesh_code
  WHERE c.city_key IS NOT NULL
  GROUP BY 1,2,3""",
    ["u", "sid", "city", "hh"],
    ["hh"],
)
from dt.engine.estimate.v6_5 import norm2

w["key"] = w["sid"].map(norm2)
w = w[w.hh > 0]
tot = w.groupby(["u", "key"])["hh"].transform("sum")
w["share"] = w.hh / tot
print(f"  {w.key.nunique()} stations → {w.city.nunique()} municipalities ({len(w)} pairs)")

# -- 3) The estimate, station × month -> municipality × month --
print("=== 3) The monthly estimate summed by municipality ===", flush=True)
est = qdf(
    """SELECT utility, station_id, to_char(date_trunc('month',ts),'YYYY-MM') ym,
                    avg(demand_net_mw) mw
             FROM lab_data.estimated_demand_fy2024
             WHERE run_id LIKE 'stage2_pvaware%' GROUP BY 1,2,3""",
    ["u", "key", "ym", "mw"],
    ["mw"],
)
m = est.merge(w[["u", "key", "city", "share"]], on=["u", "key"])
city_est = (
    m.groupby(["u", "city", "ym"])
    .apply(lambda g: (g.mw * g.share).sum(), include_groups=False)
    .rename("est_mw")
    .reset_index()
)
print(f"  estimate side: {city_est.city.nunique()} municipalities")

# -- 4) Matching and metrics --
HRS = {
    "2024-04": 720,
    "2024-05": 744,
    "2024-06": 720,
    "2024-07": 744,
    "2024-08": 744,
    "2024-09": 720,
    "2024-10": 744,
    "2024-11": 720,
    "2024-12": 744,
    "2025-01": 744,
    "2025-02": 672,
    "2025-03": 744,
}
meti["mw"] = meti.total_mwh / meti.ym.map(HRS)
meti["lv_share"] = meti.lv_mwh / meti.total_mwh
# Leave out border municipalities: each municipality goes to the utility with the largest household share, and only
#   pairs where that share is at least 80% are compared. (Meshes allocated across a border otherwise compare a slice of
#   a service territory with a whole city: Hida and Matsumoto turn up under HOKURIKU, for example.)
city_share = w.groupby(["u", "city"])["hh"].sum().reset_index()
city_tot = city_share.groupby("city")["hh"].transform("sum")
city_share["share_u"] = city_share.hh / city_tot
dominant = city_share[city_share.share_u >= 0.8][["u", "city"]]
city_est = city_est.merge(dominant, on=["u", "city"])
j = city_est.merge(
    meti[["muni", "ym", "mw", "lv_share"]], left_on=["city", "ym"], right_on=["muni", "ym"]
)
print(
    f"  matched {j.city.nunique()} municipalities × months = {len(j)} rows (unmatched: {city_est.city.nunique() - j.city.nunique()} municipalities)"
)
j["ratio"] = j.est_mw / j.mw
rows = []
print(f"\n{'area':9}{'munis':>6}{'sp corr(log)':>13}{'ratio md':>8}{'IQR':>12}{'LV-dom corr':>12}")
for u, g in j.groupby("u"):
    cs = []
    for _ym, gg in g.groupby("ym"):
        gg = gg[(gg.est_mw > 0.1) & (gg.mw > 0.1)]
        if len(gg) < 10:
            continue
        cs.append(float(np.corrcoef(np.log(gg.est_mw), np.log(gg.mw))[0, 1]))
    aug = g[(g.ym == "2024-08") & (g.est_mw > 0.1) & (g.mw > 0.1)].copy()
    # How uniform the ratio is in municipalities with a high low-voltage share (little extra-high-voltage contamination)
    lvh = aug[aug.lv_share >= aug.lv_share.median()]
    c_lv = (
        float(np.corrcoef(np.log(lvh.est_mw), np.log(lvh.mw))[0, 1]) if len(lvh) >= 10 else np.nan
    )
    rows.append(
        dict(
            u=u,
            n_muni=g.city.nunique(),
            sp_corr_med=round(float(np.median(cs)), 3),
            ratio_med=round(float(aug.ratio.median()), 3),
            iqr_lo=round(float(aug.ratio.quantile(0.25)), 2),
            iqr_hi=round(float(aug.ratio.quantile(0.75)), 2),
            corr_lvhigh=round(c_lv, 3),
        )
    )
    print(
        f"{u:9}{g.city.nunique():>6}{np.median(cs):>13.3f}{aug.ratio.median():>8.3f}"
        f"   [{aug.ratio.quantile(0.25):.2f},{aug.ratio.quantile(0.75):.2f}]{c_lv:>12.3f}"
    )
r = pd.DataFrame(rows)
r.to_csv(f"{ROOT}/artifacts/out/p3_meti_spatial.csv", index=False, encoding="utf-8-sig")
j.to_csv(f"{ROOT}/artifacts/out/p3_meti_spatial_muni.csv", index=False, encoding="utf-8-sig")
print(
    f"\n  reading: sp corr = the allocation KPI (closer to 1 is better); ratio md ≈ non-extra-high share × 1.035 (it is normal for it to differ by area)"
)
print(
    f"  IQR width = allocation error mixed with the extra-high-voltage spread (an upper bound). LV-dom corr is a reference value with that contamination held down."
)
print("[output] p3_meti_spatial{,_muni}.csv")
