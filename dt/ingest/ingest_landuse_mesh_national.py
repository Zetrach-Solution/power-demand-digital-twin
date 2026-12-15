#!/usr/bin/env python3
"""Load the national land-use mesh (L03-b-16, 2016) as a typological proxy for demand density (2026-07-10).

Evidence: National Land Numerical Information L03-b; the latest edition is L03-b-16 (2016), 350 zip files, one per
  first-order mesh (download URLs checked).
  Shapefile columns (checked, Shift-JIS): [0] mesh (100 m, 10 digits), [1] land-use class, [2] date photographed.
  The 100 m meshes are rolled up to 1 km (the first 8 digits), counting the 100 m cells of each land use (at most 100).
  Land-use codes (official): 0100 paddy, 0200 other farmland, 0500 forest, 0600 wasteland, 0700 building land,
    0901 road, 0902 railway, 1000 other land, 1100 rivers and lakes, 1400 beach, 1500 sea, 1600 golf course.
Output: public_data.landuse_mesh_1km (the building-land share is the demand-density proxy).

★SUPERSEDED (D28, IWA-154, 2026-10-08): this ingest doubled every count (n100 = 200 on all rows). The table is rebuilt from the
  raw files by dt/grid/rebuild_mesh_1km.py. Do not run this script again: it would DROP the table and recreate it doubled.
"""

import os
import re
import shutil
import sys
import tempfile
import zipfile
from collections import defaultdict

import geopandas as gpd
import requests

from dt import db as _db
from dt.core.repo import repo_root as _repo_root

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


COLS = [
    "paddy",
    "agri",
    "forest",
    "waste",
    "building",
    "road",
    "rail",
    "other",
    "water",
    "beach",
    "sea",
    "golf",
]


def row_sql(mesh, counts):
    """One cell's VALUES tuple, bound: the mesh code, its 100 m cell count, and the count of each class in COLS order."""
    return _db.bind(
        "(" + ",".join(["%s"] * (len(COLS) + 2)) + ")",
        [mesh, sum(counts.values()), *(counts.get(c, 0) for c in COLS)],
    )


def insert_sql(rows):
    """One INSERT of up to 2,000 cells, each already bound by row_sql; the column names come from COLS."""
    sql = _db.sql
    return (
        sql.SQL(
            "INSERT INTO public_data.landuse_mesh_1km({cols}) VALUES {rows} ON CONFLICT DO NOTHING;"
        )
        .format(
            cols=sql.SQL(",").join(sql.SQL(c) for c in ("mesh_1km", "n100", *COLS)),
            rows=sql.SQL(",").join(sql.SQL(v) for v in rows),
        )
        .as_string()
    )


CORRECTION_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('ingest_landuse_mesh_national.py','public_data.landuse_mesh_1km',%s,
 'National Land Numerical Information L03-b-16. The building-land share is the demand-density proxy (2026-07-10)');"""


def main():
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    RAW = ROOT / "data/ksj/L03b"
    RAW.mkdir(parents=True, exist_ok=True)
    CODE2COL = {
        "0100": "paddy",
        "0200": "agri",
        "0500": "forest",
        "0600": "waste",
        "0700": "building",
        "0901": "road",
        "0902": "rail",
        "1000": "other",
        "1100": "water",
        "1400": "beach",
        "1500": "sea",
        "1600": "golf",
    }
    S = requests.Session()
    S.headers["User-Agent"] = "Mozilla/5.0 (research)"
    page = S.get("https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-L03-b.html", timeout=60).text
    urls = sorted(set(re.findall(r'/ksj/gml/data/L03-b/L03-b-16/[^"\'<>\s]+?\.zip', page)))
    print(f"[0] L03-b-16: {len(urls)} zip files")
    # roll up to 1 km (the whole country, in memory)
    agg = defaultdict(lambda: defaultdict(int))  # mesh1km -> {col: count}
    for k, u in enumerate(urls):
        code = re.search(r"L03-b-16_(\d+)", u).group(1)
        fp = RAW / f"{code}.zip"
        if not fp.exists() or fp.stat().st_size < 1000:
            r = S.get("https://nlftp.mlit.go.jp" + u, timeout=180)
            if r.content[:2] != b"PK":
                print(f"  [{code}] download failed")
                continue
            fp.write_bytes(r.content)
        d = tempfile.mkdtemp()
        try:
            zipfile.ZipFile(fp).extractall(d)
            shp = [
                os.path.join(rt, f) for rt, _, fs in os.walk(d) for f in fs if f.endswith(".shp")
            ]
            if not shp:
                continue
            g = gpd.read_file(shp[0], ignore_geometry=True)  # attributes only (fast)
            # by position (avoids the Shift-JIS column names)
            mcol, lcol = g.columns[0], g.columns[1]
            for m, lu in zip(g[mcol].astype(str), g[lcol].astype(str), strict=True):
                if len(m) < 8:
                    continue
                col = CODE2COL.get(lu.zfill(4))
                if col:
                    agg[m[:8]][col] += 1
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if (k + 1) % 40 == 0:
            print(f"  progress {k + 1}/{len(urls)} 1 km cells {len(agg):,}")
    print(f"[1] rolled up: 1 km cells {len(agg):,}")
    colsql = ", ".join(f"{c} int default 0" for c in COLS)
    # cjk-ok-begin: data
    pexec(f"""DROP TABLE IF EXISTS public_data.landuse_mesh_1km;
CREATE TABLE public_data.landuse_mesh_1km(mesh_1km text PRIMARY KEY, n100 int, {colsql},
  source text DEFAULT '国土数値情報 L03-b-16 土地利用細分メッシュ(2016)');
COMMENT ON TABLE public_data.landuse_mesh_1km IS
 'The 2016 land-use mesh rolled up to 1 km (counts of 100 m cells). building = building land, the demand-density proxy. ingest_landuse_mesh_national.py';""")
    # cjk-ok-end
    vals = [row_sql(m, d) for m, d in agg.items()]
    for i in range(0, len(vals), 2000):
        pexec(insert_sql(vals[i : i + 2000]), "ins")
    r = q("""SELECT count(*), round(avg(100.0*building/nullif(n100,0)),1),
  (SELECT count(*) FROM public_data.landuse_mesh_1km WHERE building>0) FROM public_data.landuse_mesh_1km""")[
        0
    ]
    print(
        f"[done] cells={int(r[0]):,} / mean building-land share={r[1]}% / cells with buildings={r[2]}"
    )
    pexec(_db.bind(CORRECTION_SQL, [f"land-use mesh loaded, cells: {r[0]}"]))
    print("OK")


if __name__ == "__main__":
    main()
