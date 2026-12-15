#!/usr/bin/env python3
"""Hourly potential PV per area, FY2024: the producer of lab_data.pv_regional_gen (IWA-83).

The engine takes its PV profile from this table (engine.py, pv_profile). Until
2026-09-11 the code that built it existed only in the pre-migration archive, as
analysis/pv_zerofit/compute_pv_regional_fy2024.py. This is that logic, unchanged:

  capacity   FIT table B, AC by municipality and size band
             (lab_data.pv1_fit_muni_capacity), times a DC/AC overload ratio per
             band (TEPCO actuals, applied nationally)
  location   each municipality's centroid, ST_Centroid of
             canonical.admin_city_simplified (an unmatched name falls back to its
             prefecture's mean), snapped to the nearest MSM weather point
             (public_data.msm_site)
  output     the zero-fit JIS unit curve (jis_unit below: dispersed azimuth, no
             wind, K' = 0.756), roof parameters under 10 kW and rack above,
             clipped at AC, summed per area; MW to one decimal

The archive read three files from a session scratchpad that no longer exist. The
database holds the same data in the three tables above. Rebuilt from them on
2026-09-11, the output equals the table in all 87,600 values, byte for byte
(sha256 3a9ad4e9...18ce of the canonical CSV). The other centroid sources tried
(ST_PointOnSurface, public_data.isj_city) miss on half the hours, which is how the
centroid method is known.

That last point matters for how this file is read. The archive's centroid source was
lost, and the method here was recovered by matching the table's own output. That is
the right way to reconstruct a lost input to an existing table. It is not evidence
that this centroid method is better than another; changing it would change the
estimate, and that goes through the experiment protocol.

Not carried over: the archive also printed an accuracy table against OCCTO's area
supply-demand figures. It never reached the output, and those figures are an
examiner statistic. Nothing here reads truth or an examiner statistic.

    python dt/foundation/compute_pv_regional_fy2024.py
        check (the default): rebuild, compare with the table, write nothing
    ALLOW_DB_WRITE=1 python dt/foundation/compute_pv_regional_fy2024.py --apply
        replace the table's FY2024 rows in one transaction, then compare again

Exit 0 when the rebuild equals the table.
"""

import argparse
import hashlib
import io
import os
import pathlib
import re
import sys
import time
import unicodedata

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt import db as _db  # noqa: E402

TABLE = "lab_data.pv_regional_gen"
FY = "FY2024"
MONTHS = [(2024, m) for m in range(4, 13)] + [(2025, m) for m in range(1, 4)]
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
def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).replace(" ", "").replace("　", "").strip()


def norm_nogun(s):
    """「福島県西白河郡西郷村」→「福島県西郷村」: drop the county, to match the centroid table."""  # cjk-ok: data
    s = norm(s)
    m = re.match(r"(北海道|東京都|京都府|大阪府|.{2,3}県)(.*)", s)  # cjk-ok: data
    if not m:
        return s
    return m.group(1) + re.sub(r"^.{1,6}?郡", "", m.group(2))  # cjk-ok: data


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
    # cjk-ok-begin: data
    cap["pref"] = cap["muni"].str.extract(r"^(北海道|東京都|京都府|大阪府|.{2,3}県)")[0]
    # cjk-ok-end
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
    rows, skipped = [], []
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


# ── Database side ──
def _frame(sql, names):
    p = _db.psql(["-tAc", f"COPY ({sql}) TO STDOUT WITH CSV"], capture_output=True)
    if p.returncode:
        sys.exit(f"[pv_regional] query failed: {p.stderr.decode('utf-8', 'replace')[-300:]}")
    return pd.read_csv(io.BytesIO(p.stdout), names=names)


def rebuild():
    t0 = time.time()
    cap = _frame(
        "SELECT muni, utility, ac_lt10_kw, ac_10_50_kw, ac_50_2000_kw, ac_ge2000_kw "
        "FROM lab_data.pv1_fit_muni_capacity ORDER BY muni, utility",
        ["muni", "utility"] + list(COLK.values()),
    )
    # The archive read the TEPCO list (zip_haihen) first, then the rest; the order only
    # matters for ties in the nearest-point search, and it is kept.
    pts = _frame(
        "SELECT cite, lat, lon FROM public_data.msm_site "
        "ORDER BY CASE src WHEN 'zip_haihen' THEN 0 ELSE 1 END, cite",
        ["cite", "lat", "lon"],
    )
    cen = _frame(
        "SELECT pref_name||city_name, ST_Y(ST_Centroid(geom)), ST_X(ST_Centroid(geom)) "
        "FROM canonical.admin_city_simplified",
        ["muni", "lat", "lon"],
    )
    gp, n_miss = assign(cap, cen, pts)
    print(
        f"[inputs] {len(cap)} municipalities ({n_miss} on their prefecture's mean), "
        f"{len(pts)} weather points, {len(gp)} (area, point) groups",
        flush=True,
    )
    need = [int(c) for c in sorted(gp["cite"].unique())]
    rows = []
    for y, m in MONTHS:
        nxt = f"{y + 1}-01-01" if m == 12 else f"{y}-{m + 1:02d}-01"
        df = _frame(
            _db.bind(
                "SELECT cite, to_char(datetime,'YYYY-MM-DD HH24:MI:SS'), tmp_k, dswrf FROM public_data.msm_weather "
                "WHERE datetime>=%s AND datetime<%s AND cite = ANY(%s) ORDER BY cite, datetime",
                [f"{y}-{m:02d}-01", nxt, need],
            ),
            ["cite", "dt", "tmp_k", "dswrf"],
        )
        df["tmp_c"] = df["tmp_k"] - 273.15
        t = pd.to_datetime(df["dt"])
        df["doy"] = t.dt.dayofyear.astype(float)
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
        print(
            f"  [{y}{m:02d}] {len(df):,} weather rows"
            + (f"; coverage under 99%, skipped {skipped}" if skipped else ""),
            flush=True,
        )
    print(f"[rebuilt] {len(rows):,} values in {time.time() - t0:.0f}s", flush=True)
    return rows


def table_csv():
    # The table is TABLE, spelled out as one literal; the fiscal year is bound.
    p = _db.psql(
        [
            "-tAc",
            _db.bind(
                "COPY (SELECT utility, to_char(ts,'YYYY-MM-DD HH24:MI:SS'), "
                "to_char(pv_potential_mw,'FM999999990.0') FROM lab_data.pv_regional_gen WHERE fy=%s "
                "ORDER BY utility, ts) TO STDOUT WITH CSV",
                [FY],
            ),
        ],
        capture_output=True,
    )
    if p.returncode:
        sys.exit(
            f"[pv_regional] could not read {TABLE}: {p.stderr.decode('utf-8', 'replace')[-300:]}"
        )
    return p.stdout.replace(b"\r\n", b"\n")


def compare(rows):
    ours, theirs = canonical_csv(rows), table_csv()
    h1, h2 = hashlib.sha256(ours).hexdigest(), hashlib.sha256(theirs).hexdigest()
    print(
        f"[compare] rebuilt {len(ours):,} bytes sha256 {h1}\n"
        f"          table   {len(theirs):,} bytes sha256 {h2}"
    )
    if ours == theirs:
        print(f"PASS: the rebuild equals {TABLE} ({FY}) byte for byte")
        return 0
    a = dict(((u, ts), v) for u, ts, v in (l.split(",") for l in ours.decode().splitlines()))
    b = dict(((u, ts), v) for u, ts, v in (l.split(",") for l in theirs.decode().splitlines()))
    diff = [k for k in a.keys() | b.keys() if a.get(k) != b.get(k)]
    by = pd.Series([k[0] for k in diff]).value_counts().to_dict() if diff else {}
    print(f"FAIL: {len(diff):,} of {len(a.keys() | b.keys()):,} values differ, by area {by}")
    return 1


def apply(rows):
    """Replace the table's FY2024 rows with `rows`, in one transaction. Needs ALLOW_DB_WRITE=1."""
    if os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit(
            f"[pv_regional] --apply writes {TABLE}; set ALLOW_DB_WRITE=1 to do that on purpose"
        )
    from dt.db import lock as _dblock  # a live write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("compute_pv_regional_fy2024")
    body = "".join(
        f"{u},{ts},{v:.1f},{FY}\n" for u, ts, v in sorted(rows, key=lambda r: (r[0], r[1]))
    )
    # The table is spelled out rather than taken from TABLE, so the write-direction
    # contract (C23) sees what this writes. The values around the COPY data are bound.
    head = _db.bind(
        "BEGIN;\nDELETE FROM lab_data.pv_regional_gen WHERE fy=%s;\n"
        "COPY lab_data.pv_regional_gen(utility, ts, pv_potential_mw, fy) FROM STDIN WITH (FORMAT csv);\n",
        [FY],
    )
    log = _db.bind(
        "INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES "
        "('compute_pv_regional_fy2024.py', %s, %s, "
        "'zero-fit JIS PV from FIT municipal capacity and MSM weather (IWA-83)');\nCOMMIT;\n",
        [TABLE, f"rebuilt {len(rows)} values ({FY})"],
    )
    sql = head + body + "\\.\n" + log
    p = _db.psql(
        ["-v", "ON_ERROR_STOP=1", "-q"], input=sql.encode("utf-8"), strict=True, capture_output=True
    )
    if p.returncode:
        sys.exit(
            f"[pv_regional] write failed, rolled back: {p.stderr.decode('utf-8', 'replace')[-300:]}"
        )
    print(f"[apply] {TABLE}: {len(rows):,} rows written ({FY})")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--apply", action="store_true", help=f"replace {TABLE}'s {FY} rows (needs ALLOW_DB_WRITE=1)"
    )
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit(
            f"[pv_regional] --apply writes {TABLE}; set ALLOW_DB_WRITE=1 to do that on purpose"
        )
    rows = rebuild()
    if a.apply:
        apply(rows)
    else:
        print("[check] nothing written")
    return compare(rows)


if __name__ == "__main__":
    sys.exit(main())
