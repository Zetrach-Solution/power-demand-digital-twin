#!/usr/bin/env python3
"""National climate normals by 1 km mesh: the base for solar irradiation (PV profile) and air temperature
(heating and cooling load), 2026-07-10.

Source: National Land Numerical Information G02, climate normals mesh, as shapefiles (153 zips, one per
first-order mesh; the real URLs were read from the datalist HTML page).
  The column definitions were checked on the official datalist page, not guessed:
    G02_001 = mesh code / G02_017 = January mean temperature / G02_038 = August mean temperature /
    G02_053 = annual mean temperature (0.1 deg C)
    G02_058 = annual maximum snow depth (cm) / G02_084 = annual mean global irradiation (0.1 MJ/m2)
Check: row 0 (Tokyo, 5339) gives monthly irradiation 9.4 -> 17.2 -> 8.4 MJ/m2, which follows the seasonal curve.
Output: public_data.climate_mesh_1km, for the map modes annual irradiation, August mean temperature and others.
"""

import decimal
import os
import pathlib
import re
import sys
import tempfile
import zipfile

import requests


def _repo_root(_p=__file__):
    _d = pathlib.Path(_p).resolve()
    while not (_d / "pyproject.toml").exists():
        if _d.parent == _d:  # at the filesystem root: fail, do not spin (IWA-66)
            raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
        _d = _d.parent
    return _d


sys.path.insert(0, str(_repo_root()))
import geopandas as gpd

from dt import db as _db

ROOT = _repo_root()


def pexec(sql, tag=""):
    r = _db.psql(
        ["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), strict=True, capture_output=True
    )
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print(f"[DB ERR {tag}]", e[:400])
        sys.exit(1)


def q(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], strict=True, capture_output=True)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


def val(x, div=10.0):
    """The value to bind: two decimals as a Decimal (written as before), or None (NULL)."""
    try:
        if x in (None, "", "0") or (isinstance(x, float) and x != x):
            return None
        return decimal.Decimal(f"{float(x) / div:.2f}")
    except Exception:
        return None


def row_sql(mid, r):
    """One cell's VALUES tuple, bound."""
    return _db.bind(
        "(%s,%s,%s,%s,%s,%s)",
        [
            mid,
            val(r.get("G02_084")),
            val(r.get("G02_053")),
            val(r.get("G02_038")),
            val(r.get("G02_017")),
            val(r.get("G02_058"), 1.0),
        ],
    )


def insert_sql(rows):
    """One INSERT of up to 2,000 cells, each already bound by row_sql."""
    return (
        _db.sql.SQL(
            "INSERT INTO public_data.climate_mesh_1km(mesh_1km,solar_annual_mj,temp_annual_c,temp_aug_c,temp_jan_c,snow_max_cm) VALUES "
            "{rows} ON CONFLICT DO NOTHING;"
        )
        .format(rows=_db.sql.SQL(",").join(_db.sql.SQL(v) for v in rows))
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_climate_mesh_national.py','public_data.climate_mesh_1km',%s,
 'National Land Numerical Information G02: irradiation (PV) and temperature (heating and cooling). Column definitions checked against the official page (2026-07-10)');"""


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    RAW = ROOT / "data/ksj/G02"
    RAW.mkdir(parents=True, exist_ok=True)
    S = requests.Session()
    S.headers["User-Agent"] = "Mozilla/5.0 (research)"
    page = S.get("https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-G02.html", timeout=60).text
    zips = sorted(set(re.findall(r'(/ksj/gml/data/G02/[^"\'<>\s]+?\.zip)', page)))
    print(f"[0] G02 zip files: {len(zips)}")
    # cjk-ok-begin: data
    pexec("""DROP TABLE IF EXISTS public_data.climate_mesh_1km;
CREATE TABLE public_data.climate_mesh_1km(
  mesh_1km text PRIMARY KEY,
  solar_annual_mj numeric,   -- annual mean global irradiation, MJ/m2 per day
  temp_annual_c numeric,     -- annual mean temperature, deg C
  temp_aug_c numeric,        -- August mean temperature, deg C (cooling load)
  temp_jan_c numeric,        -- January mean temperature, deg C (heating load)
  snow_max_cm numeric,       -- annual maximum snow depth, cm
  source text DEFAULT '国土数値情報 G02平年値メッシュ');
COMMENT ON TABLE public_data.climate_mesh_1km IS
 'Climate normals by mesh: annual irradiation (PV profile), temperature (heating and cooling load), snow. Column definitions checked on the official datalist page. ingest_climate_mesh_national.py';""")
    # cjk-ok-end
    tot = 0
    for k, zp in enumerate(zips):
        code = re.search(r"G02-12_(\d+)", zp).group(1)
        fp = RAW / f"{code}.zip"
        if not fp.exists():
            r = S.get("https://nlftp.mlit.go.jp" + zp, timeout=180)
            if r.content[:2] != b"PK":
                print(f"  [{code}] download failed")
                continue
            fp.write_bytes(r.content)
        d = tempfile.mkdtemp()
        try:
            zipfile.ZipFile(fp).extractall(d)
            shp = None
            for root, _, files in os.walk(d):
                for f in files:
                    if f.endswith(".shp"):
                        shp = os.path.join(root, f)
            if not shp:
                continue
            gdf = gpd.read_file(shp)
            vals = []
            for _, r in gdf.iterrows():
                mid = str(r.get("G02_001", "")).strip()
                if len(mid) != 8:
                    continue
                vals.append(row_sql(mid, r))
            for i in range(0, len(vals), 2000):
                pexec(insert_sql(vals[i : i + 2000]), "ins")
            tot += len(vals)
        finally:
            import shutil

            shutil.rmtree(d, ignore_errors=True)
        if (k + 1) % 20 == 0:
            print(f"  progress {k + 1}/{len(zips)}, {tot:,} cells so far")
    r = q("""SELECT count(*), round(avg(solar_annual_mj),2), round(avg(temp_aug_c),1),
  round(min(temp_jan_c),1), round(max(snow_max_cm),0) FROM public_data.climate_mesh_1km""")[0]
    print(
        f"[done] {int(r[0]):,} cells / mean irradiation {r[1]} MJ / mean August temperature {r[2]} deg C / lowest January {r[3]} deg C / deepest snow {r[4]} cm"
    )
    pexec(_db.bind(CORRECTION_SQL, [f"climate normals mesh loaded, {r[0]} cells"]))
    print("OK")


if __name__ == "__main__":
    main()
