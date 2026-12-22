#!/usr/bin/env python3
"""MSM-GPV weather ETL: a faithful replication of the laboratory's local extraction program _jisseki.R (2026-07-10).

Purpose: the raw weather behind the PV estimate, identical to the professor's. The source is JMA MSM-GPV
(GRIB2) from the Kyoto University RISH archive. The professor's extracted msm_YYYYMM_real_haihen.csv is the
answer key: this ETL was adopted only after it matched that file value by value.

Extraction rules (settled against the professor's R script and confirmed value by value):
  - Initial times: JST 0, 3, 6, ..., 21 (every 3 hours). dtUTC = dt_jst - 9h. Files are FH00-15.
  - inter = GRIB section 4 forecastTime. picktimes = 0, 1, 2. **No de-averaging: raw values.**
  - Variables: matched on (parameterCategory, parameterNumber) against MSM_cat. PV needs DSWRF (4,7) and TMP (0,0).
  - Grid point: nearest neighbour (cKDTree on the real lat/lon). The raw array starts at the northern edge, so
    mind the orientation. TMP is in K (the same raw value as the professor's CSV).
  - valid datetime = forecast_jst + inter hours.
Validated: 20240101 00UTC, cite=1 (36.95, 139.875), inter=1 -> DSWRF=475.5847 / TMP=274.3208, an exact
match with the professor's values.

Usage:
  python -m dt.ingest.etl_msm_gpv --fiscal-year 2024             # one fiscal year, April to March, ETL into the database
  python etl_msm_gpv.py --validate 202401                        # value-by-value check against the professor's CSV
Output: public_data.msm_weather(cite, datetime, TMP, DSWRF, ...); a validation run prints a comparison report.
"""

from __future__ import annotations

import argparse
import calendar
import sys
import warnings
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
from dt import db as _db

GRIB_DIR = (
    ROOT / "data/msm/grib"
)  # only read (see ARCH_REFUSED), so an import no longer creates it (Zetrach-Solution/power-grid-dt-history#979)
PROF = Path(
    __import__("os").environ.get("DT_PV_REFERENCE")
    or str(__import__("pathlib").Path(__file__).resolve().parents[2] / "data" / "_pv_reference")
)  # the professor's answer key
SITES_DEFAULT = PROF / "zip_haihen.csv"  # cite,lon,lat,trans_name
BASE_URL = "http://database.rish.kyoto-u.ac.jp/arch/jmadata/data/gpv/original"

# MSM_cat: (parameterCategory, parameterNumber) -> variable name. Only what PV needs by default (all 12 are possible).
VARCODE = {(4, 7): "DSWRF", (0, 0): "TMP"}
PICKTIMES = (0, 1, 2)
INIT_HOURS_JST = tuple(range(0, 24, 3))  # 0,3,...,21


def _fname(dt_utc: datetime) -> str:
    return f"Z__C_RJTD_{dt_utc.strftime('%Y%m%d%H')}0000_MSM_GPV_Rjp_Lsurf_FH00-15_grib2.bin"


def _url(dt_utc: datetime) -> str:
    return f"{BASE_URL}/{dt_utc.strftime('%Y/%m/%d')}/{_fname(dt_utc)}"


# RISH's robots.txt disallows /arch (re-read 2026-10-29), and standing order SO-1 (docs/charter/standing_orders.md)
# does not cover a path robots.txt disallows. So this script downloads nothing: it reads the files already held under
# data/msm/grib, and a file that is not held stops the run instead of being fetched (the lead assistant, 2026-10-29).
ARCH_REFUSED = (
    "RISH's robots.txt disallows /arch and standing order SO-1 (docs/charter/standing_orders.md) does not "
    "cover it, so nothing is downloaded; only files already held under data/msm/grib are read"
)


HELD_BYTES = 1_000_000  # a file at or under this size is a partial copy, not a held file


def _held(path: Path) -> bool:
    """True when `path` is a held GRIB2 file: it exists and is over HELD_BYTES."""
    return path.exists() and path.stat().st_size > HELD_BYTES


def _download(dt_utc: datetime) -> Path:
    """The held file for one initial time. Never fetches: see ARCH_REFUSED."""
    fp = GRIB_DIR / _fname(dt_utc)
    if _held(fp):
        return fp
    raise RuntimeError(f"{_fname(dt_utc)} is not held ({_url(dt_utc)}): {ARCH_REFUSED}")


# ── Grid-point index (cKDTree from the real lat/lon, independent of orientation) ──
_SITE_IDX = None
_SITE_CITE = None


def _build_site_index(gid, sites: pd.DataFrame):
    from scipy.spatial import cKDTree

    from dt.core import eccodes_import as ec

    lats = ec.codes_get_array(gid, "latitudes")
    lons = ec.codes_get_array(gid, "longitudes")
    tree = cKDTree(np.column_stack([lats, lons]))
    _, idx = tree.query(sites[["lat", "lon"]].values)
    return idx.astype(int)


def _extract_file(fp: Path, dt_utc: datetime, dt_jst: datetime, sites: pd.DataFrame):
    """Extract picktimes x variables for every site from one file, keeping exactly to the professor's rules."""
    from dt.core import eccodes_import as ec

    ec.codes_grib_multi_support_on()
    global _SITE_IDX
    rows = {}  # (cite, inter) -> {var: val}
    f = open(fp, "rb")
    try:
        while True:
            gid = ec.codes_grib_new_from_file(f)
            if gid is None:
                break
            cat = ec.codes_get(gid, "parameterCategory")
            num = ec.codes_get(gid, "parameterNumber")
            var = VARCODE.get((cat, num))
            ft = ec.codes_get(gid, "forecastTime")
            if var is not None and ft in PICKTIMES:
                if _SITE_IDX is None:
                    _SITE_IDX = _build_site_index(gid, sites)
                vals = ec.codes_get_values(gid)[_SITE_IDX]
                for k, cite in enumerate(sites["cite"].values):
                    rows.setdefault((cite, ft), {})[var] = float(vals[k])
            ec.codes_release(gid)
    finally:
        f.close()
    out = []
    for (cite, inter), d in rows.items():
        rec = {
            "cite": cite,
            "forecast_jst": dt_jst,
            "inter": inter,
            "datetime": dt_jst + timedelta(hours=inter),
        }
        rec.update(d)
        out.append(rec)
    return out


def _iter_inits(y, m):
    n = calendar.monthrange(y, m)[1]
    for day in range(1, n + 1):
        for h in INIT_HOURS_JST:
            dt_jst = datetime(y, m, day, h)
            yield dt_jst, dt_jst - timedelta(hours=9)


def run_month(y, m, sites, keep=False):
    global _SITE_IDX
    _SITE_IDX = None
    allrows = []
    inits = list(_iter_inits(y, m))
    for i, (dt_jst, dt_utc) in enumerate(inits):
        fp = _download(dt_utc)
        if fp is None:
            continue
        allrows.extend(_extract_file(fp, dt_utc, dt_jst, sites))
        # held files are pinned in data/MANIFEST.yaml and cannot be fetched again, so none is deleted (`keep` is moot)
        if (i + 1) % 40 == 0:
            print(f"  {y}{m:02d} {i + 1}/{len(inits)} inits done, {len(allrows):,} rows")
    df = pd.DataFrame(allrows).sort_values(["cite", "datetime"]).reset_index(drop=True)
    return df


# ── Validation: value-by-value comparison with the professor's CSV ──
def validate(ym: str, sites: pd.DataFrame):
    prof_fp = PROF / "output" / f"msm_{ym}_real_haihen.csv"
    if not prof_fp.exists():
        print(f"[!] professor's CSV not found: {prof_fp}")
        return
    prof = pd.read_csv(prof_fp, encoding="cp932")
    # validate the first day only (the whole month is too heavy)
    y, m = int(ym[:4]), int(ym[4:6])
    global _SITE_IDX
    _SITE_IDX = None
    ours = []
    for dt_jst, dt_utc in [(dj, du) for dj, du in _iter_inits(y, m) if dj.day == 1]:
        fp = _download(dt_utc)
        if fp is None:
            continue
        ours.extend(_extract_file(fp, dt_utc, dt_jst, sites))
    od = pd.DataFrame(ours)
    od["datetime"] = pd.to_datetime(od["datetime"])
    prof["datetime"] = pd.to_datetime(prof["datetime"])
    prof1 = prof[prof["datetime"].dt.day == 1]
    merged = od.merge(
        prof1[["cite", "datetime", "DSWRF", "TMP"]],
        on=["cite", "datetime"],
        suffixes=("_ours", "_prof"),
    )
    merged["dDSWRF"] = (merged["DSWRF_ours"] - merged["DSWRF_prof"]).abs()
    merged["dTMP"] = (merged["TMP_ours"] - merged["TMP_prof"]).abs()
    print(f"[validate {ym} day 1] {len(merged):,} rows compared (cite x hour)")
    print(
        f"  DSWRF max diff={merged['dDSWRF'].max():.6f} / mean diff={merged['dDSWRF'].mean():.2e}"
    )
    print(f"  TMP   max diff={merged['dTMP'].max():.6f} / mean diff={merged['dTMP'].mean():.2e}")
    exact = ((merged["dDSWRF"] < 1e-3) & (merged["dTMP"] < 1e-3)).mean() * 100
    print(f"  exact-match share (diff<1e-3) = {exact:.2f}%")
    if merged["dDSWRF"].max() < 1e-2 and merged["dTMP"].max() < 1e-2:
        print("  PASS: an exact match with the professor's values. The ETL rules are right.")
    else:
        print("  FAIL: values differ. Re-check the extraction rules.")
        print(
            merged.nlargest(3, "dDSWRF")[
                ["cite", "datetime", "DSWRF_ours", "DSWRF_prof"]
            ].to_string()
        )


def insert_sql(rows):
    """One INSERT of up to 2,000 rows, each already bound by dt.db.bind; a str join, so no value is parsed again."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.msm_weather(cite,datetime,tmp_k,dswrf) VALUES {rows} ON CONFLICT DO NOTHING;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


def load_db(df):
    def pexec(sql):
        r = _db.psql(
            ["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), strict=True, capture_output=True
        )
        e = r.stderr.decode("utf-8", "replace")
        if "ERROR" in e:
            print("[DB ERR]", e[:300])
            sys.exit(1)

    pexec("""CREATE TABLE IF NOT EXISTS public_data.msm_weather(
      cite int, datetime timestamp, tmp_k numeric, dswrf numeric,
      PRIMARY KEY(cite,datetime));
    COMMENT ON TABLE public_data.msm_weather IS
     'MSM-GPV weather (TMP[K], DSWRF[W/m2]) at the distribution substations; a faithful replication of the laboratory R script, checked value by value. etl_msm_gpv.py';""")
    vals = [
        _db.bind("(%s,%s,%s,%s)", [int(r.cite), str(r.datetime), r.TMP, r.DSWRF])
        for r in df.itertuples()
        if not pd.isna(r.TMP)
    ]
    for i in range(0, len(vals), 2000):
        pexec(insert_sql(vals[i : i + 2000]))
    print(f"[DB] {len(vals):,} rows inserted")


def fiscal_months(fy):
    """The (year, month) pairs of fiscal year `fy`, April to March."""
    return [(fy + (m < 4), m) for m in (*range(4, 13), *range(1, 4))]


def _listing(folder: Path):
    """The files of `folder`; none when it is not there."""
    return list(folder.iterdir()) if folder.is_dir() else []


def held_years(folder: Path = GRIB_DIR, listing=None) -> list[int]:
    """The fiscal years N, ascending, for which every initial time of April N to March N+1 (INIT_HOURS_JST, every day) has a held
    file in `folder` (_fname, _held): the release watcher's `held` rule for MSM (dt/ingest/release_check.py). `listing(folder)` lists
    the folder's files (the tests pass their own); nothing is fetched (ARCH_REFUSED)."""
    names = {Path(f).name for f in (listing or _listing)(folder)}
    years = set()
    for name in names:
        if name.startswith("Z__C_RJTD_") and name[10:20].isdigit():
            jst = datetime.strptime(name[10:20], "%Y%m%d%H") + timedelta(hours=9)
            years.add(jst.year - (jst.month < 4))
    return [
        fy
        for fy in sorted(years)
        if all(
            _fname(utc) in names and _held(folder / _fname(utc))
            for y, m in fiscal_months(fy)
            for _, utc in _iter_inits(y, m)
        )
    ]


def parse_args(argv=None):
    """The arguments: `--fiscal-year N` for a load, with no default (#1418), or `--validate YYYYMM`."""
    p = argparse.ArgumentParser()
    p.add_argument("--fiscal-year", type=int, help="the fiscal year to load, April to March")
    p.add_argument("--sites", default=str(SITES_DEFAULT))
    p.add_argument("--validate", default=None, help="YYYYMM: only compare with the professor's CSV")
    p.add_argument("--keep", action="store_true")
    args = p.parse_args(argv)
    if args.fiscal_year is None and not args.validate:
        p.error("--fiscal-year N is required: no loader defaults a year")
    return args


def main(argv=None):
    args = parse_args(argv)
    sites = pd.read_csv(args.sites, encoding="cp932")
    sites.columns = sites.columns.str.strip()
    print(f"[sites] {len(sites)} substation points read")
    if args.validate:
        validate(args.validate, sites)
        return
    for y, m in fiscal_months(args.fiscal_year):
        print(f"[month] {y}{m:02d} ...")
        df = run_month(y, m, sites, keep=args.keep)
        load_db(df)
    print("DONE.")


if __name__ == "__main__":
    main()
