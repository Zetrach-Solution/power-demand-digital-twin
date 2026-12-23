"""Hourly potential PV per area for one fiscal year: the producer of the estimates schema's pv_regional_gen (IWA-83, #1522).

The engine takes its PV profile from this table (engine.py, pv_profile). The steps came from the pre-migration
archive's zero-fit PV script (analysis/pv_zerofit/) and are unchanged:

  capacity   FIT table B, AC by municipality and size band (the estimates schema's pv1_fit_muni_capacity),
             times a DC/AC overload ratio per band (TEPCO actuals, applied nationally)
  location   each municipality's centroid, ST_Centroid of canonical.admin_city_simplified (an unmatched
             name falls back to its prefecture's mean), snapped to the nearest MSM weather point
             (public_data.msm_site)
  output     the zero-fit JIS unit curve (jis_unit below: dispersed azimuth, no wind, K' = 0.756), roof
             parameters under 10 kW and rack above, clipped at AC, summed per area; MW to one decimal

Rebuilt from the database on 2026-09-11, FY2024 equalled the table in all 87,600 values, byte for byte (sha256
3a9ad4e9...18ce of the canonical CSV). The other centroid sources tried (ST_PointOnSurface, public_data.isj_city)
miss on half the hours, which is how the centroid method is known. That method was recovered by matching the
table's own output: the right way to reconstruct a lost input, and no evidence that it is better than another.
Changing it changes the estimate, and that goes through the experiment protocol. tests/fixtures/pv_potential_fy2024
holds the parity fixture recorded before the year became a parameter.

Nothing here reads truth or an examiner statistic.

**One fiscal year per run** (#1418, #1522): a partition of the table, `fy = 'FY<N>'`, rebuilt from its months'
MSM weather. Airflow runs it as the msm family's `pv_potential` task after `msm_weather` (orchestration/pgdt_loaders.py),
with the year the run names; no year is defaulted.

    main(["--fiscal-year", "N"])            check (the default): rebuild, compare with the stored year, write nothing
    main(["--fiscal-year", "N", "--apply"])  (ALLOW_DB_WRITE=1) write the year when none is stored

A year with a month that has no weather is refused, naming the months. With --apply, a stored year that equals the
rebuild is left as it is; one that differs fails, naming its areas, and nothing is written: replacing a stored year
is a decision for a person, and no task makes it. Exit 0 when the rebuild equals the stored year.
"""

import argparse
import hashlib
import io
import os
import re
import sys
import tempfile
import time
import unicodedata

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from dt import db as _db
from dt.db.client import ESTIMATES_SCHEMA

TABLE = f"{ESTIMATES_SCHEMA}.pv_regional_gen"
COLUMNS = ("utility", "ts", "pv_potential_mw", "fy")
# DC/AC overload ratio per size band: capacity-weighted DC over AC of TEPCO-area
# nameplate capacity, summed over the substations of the PV-estimation pipeline's
# capacity_summary_wide.csv (verified 2026-09-11; per-substation medians do not match).
# Nameplate, not metered: neither truth nor an examiner statistic. Applied to every
# area as a stated assumption. The source file is in the pre-migration archive only,
# outside this repository.
OVERLOAD = {"lt10": 1.080, "t10_50": 1.285, "t50_2000": 1.196, "ge2000": 1.281}
TIERS = ["lt10", "t10_50", "t50_2000", "ge2000"]
COLK = {
    "lt10": "ac_lt10_kw",
    "t10_50": "ac_10_50_kw",
    "t50_2000": "ac_50_2000_kw",
    "ge2000": "ac_ge2000_kw",
}
CURVES = {"roof": (21.8, 21.5), "rack": (20.0, 18.4)}  # (tilt deg, cell-temperature coefficient)

# ── The JIS unit curve. A verbatim copy of the pre-migration pv_etl_pvunit.py's jis_unit and its
#    constants (that file is in git history only); tests/unit/test_compute_pv_regional.py
#    pins the values it returned on fixed hours. ──
PVCOF2 = 0.0045
K_JIS = (
    0.97 * 0.95 * 0.97 * 0.94 * 0.90
)  # JIS C 8907 table 5, K' (grid-connected, no battery) = irradiance year-to-year x ageing x circuit x load matching x inverter = 0.756
ALBEDO = 0.2  # ground reflectance (standard value)
AZ_GRID = np.radians(
    np.arange(-90.0, 90.1, 15.0)
)  # dispersed azimuth: uniform over due south ±90° (house roofs follow the street grid and do not all face south)
JIS_A3 = {
    "roof": (50.0, 0.38, 6.0),
    "rack": (46.0, 0.41, 1.5),
}  # annex 3, table 1 (A, B, assumed array height in m)
WIND_ALPHA = 0.25  # wind height-correction exponent (MSM 10 m wind to array height; suburban roughness, standard wind profile)


def jis_unit(
    tmp_c, ghi, lat, lon, doy, hour_jst, beta_deg, c, ws10=None, mount="roof", az="dispersed"
):
    """Unit generation [kWh/kW], zero-fit. Horizontal GHI -> tilted plane (Erbs diffuse split + isotropic Liu-Jordan +
    azimuth) -> K_PT -> K'_JIS."""
    B = 2 * np.pi * (doy - 1) / 365.0
    delta = (
        0.006918
        - 0.399912 * np.cos(B)
        + 0.070257 * np.sin(B)
        - 0.006758 * np.cos(2 * B)
        + 0.000907 * np.sin(2 * B)
        - 0.002697 * np.cos(3 * B)
        + 0.00148 * np.sin(3 * B)
    )  # declination (Spencer)
    et = 229.18 * (
        0.000075
        + 0.001868 * np.cos(B)
        - 0.032077 * np.sin(B)
        - 0.014615 * np.cos(2 * B)
        - 0.04089 * np.sin(2 * B)
    )  # equation of time [min]
    w = np.radians(
        15.0 * ((hour_jst - 0.5) + (lon - 135.0) / 15.0 + et / 60.0 - 12.0)
    )  # hour angle
    phi, beta = np.radians(lat), np.radians(beta_deg)
    cosz = np.sin(phi) * np.sin(delta) + np.cos(phi) * np.cos(delta) * np.cos(w)
    i0h = (
        1367.0 * (1 + 0.033 * np.cos(2 * np.pi * doy / 365.0)) * np.maximum(cosz, 0.0)
    )  # extraterrestrial horizontal irradiance
    kt = np.clip(ghi / np.maximum(i0h, 1.0), 0.0, 1.0)  # clearness index
    fd = np.where(
        kt <= 0.22,
        1 - 0.09 * kt,  # Erbs diffuse fraction
        np.where(
            kt <= 0.80,
            0.9511 - 0.1604 * kt + 4.388 * kt**2 - 16.638 * kt**3 + 12.336 * kt**4,
            0.165,
        ),
    )
    fd = np.where(i0h < 10.0, 1.0, fd)  # twilight = all diffuse
    dhi = fd * ghi
    bhi = ghi - dhi
    sd, cd, sw, cw = np.sin(delta), np.cos(delta), np.sin(w), np.cos(w)
    sp, cp, sb, cb = np.sin(phi), np.cos(phi), np.sin(beta), np.cos(beta)
    if az == "south":
        cosi = np.maximum(sd * (sp * cb - cp * sb) + cd * cw * (cp * cb + sp * sb), 0.0)
    else:
        cosi = np.zeros_like(np.asarray(cosz, dtype=float))
        for g in AZ_GRID:
            ci = (
                sd * (sp * cb - cp * sb * np.cos(g))
                + cd * cw * (cp * cb + sp * sb * np.cos(g))
                + cd * sb * np.sin(g) * sw
            )
            cosi = cosi + np.maximum(ci, 0.0)
        cosi = cosi / len(AZ_GRID)
    rb = np.clip(cosi / np.maximum(cosz, 0.0872), 0.0, 8.0)  # beam tilt ratio (85° floor)
    g_tilt = bhi * rb + dhi * (1 + np.cos(beta)) / 2 + ALBEDO * ghi * (1 - np.cos(beta)) / 2
    if ws10 is None:
        cell = tmp_c + c / 1000.0 * g_tilt  # the standard's simple method (fixed ΔT coefficient)
    else:
        A, B, h = JIS_A3[mount]  # annex 3 wind-speed method
        va = np.maximum(ws10, 0.0) * (h / 10.0) ** WIND_ALPHA
        cell = tmp_c + (A / (B * va**0.8 + 1.0) + 2.0) * g_tilt / 1000.0 - 2.0
    return np.maximum(K_JIS * g_tilt * (1 - (cell - 25.0) * PVCOF2) / 1000.0, 0.0)


# ── The archive's steps, unchanged ──
# A prefecture: Hokkaido, Tokyo-to, Kyoto-fu, Osaka-fu, or two or three characters and "ken"; a county is "gun".
PREFECTURE = "(\\u5317\\u6d77\\u9053|\\u6771\\u4eac\\u90fd|\\u4eac\\u90fd\\u5e9c|\\u5927\\u962a\\u5e9c|.{2,3}\\u770c)"
COUNTY = "^.{1,6}?\\u90e1"
IDEOGRAPHIC_SPACE = chr(0x3000)


def norm(s):
    """NFKC, with every half- and full-width space dropped."""
    return (
        unicodedata.normalize("NFKC", str(s or ""))
        .replace(" ", "")
        .replace(IDEOGRAPHIC_SPACE, "")
        .strip()
    )


def norm_nogun(s):
    """A municipality's name without its county, to match the centroid table (prefecture, county, village -> prefecture, village)."""
    s = norm(s)
    m = re.match(PREFECTURE + "(.*)", s)
    if not m:
        return s
    return m.group(1) + re.sub(COUNTY, "", m.group(2))


def assign(cap, cen, pts):
    """Capacity by (utility, weather point): centroid, prefecture fallback, nearest point.

    Returns (DataFrame of utility, cite and the four AC columns; municipalities that
    fell back to their prefecture's mean).
    """
    cap = cap.copy()
    cap["muni_n"] = cap["muni"].map(norm_nogun)
    cen = cen.copy()
    cen["muni_n"] = cen["muni"].map(norm_nogun)
    cen = cen.drop_duplicates("muni_n")
    cap = cap.merge(cen[["muni_n", "lat", "lon"]], on="muni_n", how="left")
    n_miss = int(cap["lat"].isna().sum())
    cap["pref"] = cap["muni"].str.extract("^" + PREFECTURE)[0]
    pref_mean = cap.dropna(subset=["lat"]).groupby("pref")[["lat", "lon"]].mean()
    for i in cap.index[cap["lat"].isna()]:
        p = cap.at[i, "pref"]
        if p in pref_mean.index:
            cap.at[i, "lat"], cap.at[i, "lon"] = pref_mean.at[p, "lat"], pref_mean.at[p, "lon"]
    _, idx = cKDTree(pts[["lat", "lon"]].values).query(cap[["lat", "lon"]].values)
    cap["cite"] = pts["cite"].values[idx]
    return cap.groupby(["utility", "cite"])[list(COLK.values())].sum().reset_index(), n_miss


def area_series(gp, piv):
    """One month of area series from unit curves per weather point.

    `piv` maps "roof" and "rack" to a DataFrame indexed by timestamp, one column per
    weather point. An area whose weather covers under 99% of its capacity is
    skipped rather than underestimated. Returns ([(utility, ts, MW)], skipped areas).
    """
    ts_idx = piv["roof"].index
    have = set(piv["roof"].columns)
    rows: list[tuple] = []
    skipped: list = []
    for u, sub in gp.groupby("utility"):
        w_all = sub[list(COLK.values())].sum().sum()
        w_have = sub[sub["cite"].isin(have)][list(COLK.values())].sum().sum()
        if w_all <= 0 or w_have / w_all < 0.99:
            skipped.append(u)
            continue
        g = np.zeros(len(ts_idx))
        for _, r in sub.iterrows():
            cite = r["cite"]
            if cite not in have:
                continue
            for tier in TIERS:
                ac = r[COLK[tier]]
                if ac <= 0:
                    continue
                dc = ac * OVERLOAD[tier]
                u_curve = piv["roof" if tier == "lt10" else "rack"][cite].values
                g += np.minimum(dc * np.nan_to_num(u_curve), ac) / 1000.0  # MW
        rows.extend((u, tsv, round(v, 1)) for tsv, v in zip(ts_idx, g, strict=False))
    return rows, skipped


def canonical_csv(rows):
    """utility,ts,MW with one decimal, ordered by area and hour: the form both sides are hashed in."""
    return "".join(
        f"{u},{ts},{v:.1f}\n" for u, ts, v in sorted(rows, key=lambda r: (r[0], r[1]))
    ).encode()


# ── One fiscal year ──
def months(fiscal_year):
    """The (year, month) of fiscal year N: April of N to March of N + 1."""
    return [(fiscal_year, m) for m in range(4, 13)] + [(fiscal_year + 1, m) for m in range(1, 4)]


def fy_label(fiscal_year):
    return f"FY{fiscal_year}"


def _est(name):
    """A relation of the estimates schema, composed as an identifier (the schema is named once, in dt/db)."""
    return _db.sql.Identifier(ESTIMATES_SCHEMA, name)


def typed(df):
    """`df`, every column text as dt.db gives it, typed by pandas' CSV parser: the way the archive's reader typed
    psql's CSV. The rebuild is compared byte for byte, so the floats are parsed the same way, not another."""
    if df.empty:
        return df
    return pd.read_csv(io.StringIO(df.to_csv(index=False, header=False)), names=list(df.columns))


def capacity_facts(cap):
    """(rows, sha256) of the capacity table as read: what the correction log records of the input."""
    return len(cap), hashlib.sha256(cap.to_csv(index=False).encode("utf-8")).hexdigest()


def build(fiscal_year, read=None, log=print):
    """The year's rows [(utility, ts, MW)] and the capacity table's (rows, sha256).

    `read(sql, names, params=...)` gives a frame of text columns (dt.db.frame by default; a test injects its own). A
    year with a month that has no weather row for the points it needs is refused, naming the months, before anything
    is written.
    """
    read = read or _db.frame
    t0 = time.time()
    raw_cap = read(
        _db.sql.SQL(
            "SELECT muni, utility, ac_lt10_kw, ac_10_50_kw, ac_50_2000_kw, ac_ge2000_kw "
            "FROM {} ORDER BY muni, utility"
        ).format(_est("pv1_fit_muni_capacity")),
        ["muni", "utility"] + list(COLK.values()),
    )
    cap = typed(raw_cap)
    # The archive read the TEPCO list (zip_haihen) first, then the rest; the order only
    # matters for ties in the nearest-point search, and it is kept.
    pts = typed(
        read(
            "SELECT cite, lat, lon FROM public_data.msm_site "
            "ORDER BY CASE src WHEN 'zip_haihen' THEN 0 ELSE 1 END, cite",
            ["cite", "lat", "lon"],
        )
    )
    cen = typed(
        read(
            "SELECT pref_name||city_name, ST_Y(ST_Centroid(geom)), ST_X(ST_Centroid(geom)) "
            "FROM canonical.admin_city_simplified",
            ["muni", "lat", "lon"],
        )
    )
    gp, n_miss = assign(cap, cen, pts)
    log(
        f"[inputs] {len(cap)} municipalities ({n_miss} on their prefecture's mean), "
        f"{len(pts)} weather points, {len(gp)} (area, point) groups"
    )
    need = [int(c) for c in sorted(gp["cite"].unique())]
    rows, missing = [], []
    for y, m in months(fiscal_year):
        nxt = f"{y + 1}-01-01" if m == 12 else f"{y}-{m + 1:02d}-01"
        df = typed(
            read(
                "SELECT cite, to_char(datetime,'YYYY-MM-DD HH24:MI:SS'), tmp_k, dswrf FROM public_data.msm_weather "
                "WHERE datetime>=%s AND datetime<%s AND cite = ANY(%s) ORDER BY cite, datetime",
                ["cite", "dt", "tmp_k", "dswrf"],
                params=[f"{y}-{m:02d}-01", nxt, need],
            )
        )
        if df.empty:
            missing.append(f"{y}-{m:02d}")
            continue
        if missing:
            continue  # the year is refused below; the rest is only read, to name every missing month
        df["tmp_c"] = df["tmp_k"] - 273.15
        t = pd.to_datetime(df["dt"])
        df["doy"] = t.dt.day_of_year.astype(float)
        df["hh"] = t.dt.hour.astype(float)
        df = df.merge(pts, on="cite", how="inner")
        for tag, (beta, cc) in CURVES.items():
            df[tag] = jis_unit(
                df["tmp_c"].values,
                df["dswrf"].values,
                df["lat"].values,
                df["lon"].values,
                df["doy"].values,
                df["hh"].values,
                beta,
                cc,
            )
        piv = {
            tag: df.pivot_table(index="dt", columns="cite", values=tag, aggfunc="first")
            for tag in CURVES
        }
        got, skipped = area_series(gp, piv)
        rows.extend(got)
        log(
            f"  [{y}{m:02d}] {len(df):,} weather rows"
            + (f"; coverage under 99%, skipped {skipped}" if skipped else "")
        )
    if missing:
        sys.exit(
            f"[pv_potential] {fy_label(fiscal_year)} refused: no MSM weather in {', '.join(missing)}"
        )
    log(f"[rebuilt] {len(rows):,} values in {time.time() - t0:.0f}s")
    return rows, capacity_facts(raw_cap)


def stored_csv(fiscal_year, read=None):
    """The stored year in the canonical form (canonical_csv's), empty when the year has no rows."""
    df = (read or _db.frame)(
        _db.sql.SQL(
            "SELECT utility, to_char(ts,'YYYY-MM-DD HH24:MI:SS'), "
            "to_char(pv_potential_mw,'FM999999990.0') FROM {} WHERE fy=%s ORDER BY utility, ts"
        ).format(_est("pv_regional_gen")),
        ["utility", "ts", "mw"],
        params=[fy_label(fiscal_year)],
    )
    return "".join(f"{u},{ts},{v}\n" for u, ts, v in df.itertuples(index=False)).encode()


def differing_areas(ours, theirs):
    """The areas whose values differ between two canonical CSVs, in order."""

    def values(b):
        return {(u, ts): v for u, ts, v in (line.split(",") for line in b.decode().splitlines())}

    a, b = values(ours), values(theirs)
    return sorted({k[0] for k in a.keys() | b.keys() if a.get(k) != b.get(k)})


def write(fiscal_year, rows, facts):
    """Add the year's rows and its correction-log row. Only for a year with no rows (main checks that)."""
    from dt.db import lock as _dblock  # a live write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("pv_potential")
    fy = fy_label(fiscal_year)
    body = "".join(
        f"{u},{ts},{v:.1f},{fy}\n" for u, ts, v in sorted(rows, key=lambda r: (r[0], r[1]))
    )
    target = _db.sql.SQL("{} ({})").format(
        _est("pv_regional_gen"), _db.sql.SQL(", ").join(map(_db.sql.Identifier, COLUMNS))
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "pv_regional_gen.csv")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(body)
        _db.copy_from_csv(target, path)
    n_cap, h_cap = facts
    _db.execute(
        "INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES (%s, %s, %s, %s)",
        params=[
            "dt.foundation.pv_potential",
            TABLE,
            f"built {len(rows)} values ({fy})",
            "zero-fit JIS PV from FIT municipal capacity and MSM weather (IWA-83); "
            f"capacity table {n_cap} rows, sha256 {h_cap}",
        ],
    )
    print(f"[apply] {TABLE}: {len(rows):,} rows written ({fy})")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--fiscal-year",
        type=int,
        required=True,
        help="the fiscal year N to build (April N to March N+1)",
    )
    ap.add_argument(
        "--apply",
        action="store_true",
        help=f"write the year to {TABLE} when it has no rows (needs ALLOW_DB_WRITE=1)",
    )
    a = ap.parse_args(argv)
    if a.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit(
            f"[pv_potential] --apply writes {TABLE}; set ALLOW_DB_WRITE=1 to do that on purpose"
        )
    fy = fy_label(a.fiscal_year)
    rows, facts = build(a.fiscal_year, log=lambda s: print(s, flush=True))
    ours, theirs = canonical_csv(rows), stored_csv(a.fiscal_year)
    print(f"[compare] rebuilt {len(ours):,} bytes sha256 {hashlib.sha256(ours).hexdigest()}")
    if ours == theirs:
        print(f"PASS: the rebuild equals {TABLE} ({fy}) byte for byte; nothing written")
        return 0
    if theirs:
        areas = differing_areas(ours, theirs)
        sys.exit(
            f"FAIL: {TABLE} holds {fy} and it differs from the rebuild in {', '.join(areas)}; nothing written"
        )
    if not a.apply:
        print(f"[check] {TABLE} holds no {fy} rows; nothing written")
        return 1
    write(a.fiscal_year, rows, facts)
    return 0 if canonical_csv(rows) == stored_csv(a.fiscal_year) else 1
