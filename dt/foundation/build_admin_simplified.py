#!/usr/bin/env python3
"""Topology-preserving simplification (mapshaper) of the administrative boundaries (municipalities and prefectures)
-> canonical.admin_*_simplified (2026-07-13).

Problem:  ST_Simplify on each polygon alone simplifies a shared border twice, differently, and leaves gaps (slivers).
          ST_SnapToGrid leaves no gaps, but quantising to a grid turns diagonal edges into staircases.
Solution: mapshaper finds the shared arcs and simplifies each once for both sides: no seams, and the diagonals keep their shape.
Output:   canonical.admin_city_simplified(pref_name,city_name,geom) / admin_pref_simplified(pref_name,geom).
          Readers: dt/publish/lens_inputs.py and dt/foundation/compute_pv_regional_fy2024.py.
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import json
import subprocess
import sys

from dt import db as _db
from dt.core.repo import repo_root as _repo_root

ROOT = _repo_root()
TMP = ROOT / "data/admin_simplified"
TMP.mkdir(parents=True, exist_ok=True)


def psql(sql):
    r = _db.psql(["-AF", "\t", "-tc", sql], capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERR]", e[:300])
        sys.exit(1)
    return [ln.split("\t") for ln in r.stdout.decode("utf-8").strip().split("\n") if ln]


def pexec(sql, tag=""):
    r = _db.psql(["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print(f"[DB ERR {tag}]", e[:400])
        sys.exit(1)


def simplify(name, sql, keys, pct):
    raw = TMP / f"{name}_raw.geojson"
    if not (
        raw.exists() and raw.stat().st_size > 1e6
    ):  # cache the raw export (avoids re-exporting 273 MB)
        rows = psql(sql)
        feats = []
        for r in rows:
            gj = r[-1]
            attrs = r[:-1]
            if not gj:
                continue
            feats.append(
                {
                    "type": "Feature",
                    "properties": dict(zip(keys, attrs, strict=False)),
                    "geometry": json.loads(gj),
                }
            )
        raw.write_text(
            json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8"
        )
    out = TMP / f"{name}_simp.geojson"
    # ★mapshaper builds the topology itself and simplifies each shared arc once. keep-shapes keeps small islands;
    # -clean removes slivers and overlaps.
    # On Windows subprocess cannot call the .cmd shim directly, so node runs the bin JS itself
    NODE = __import__("os").environ.get("DT_NODE") or __import__("shutil").which("node") or "node"
    MS = __import__("os").environ.get("DT_MAPSHAPER") or str(
        __import__("pathlib").Path.home()
        / "AppData/Roaming/npm/node_modules/mapshaper/bin/mapshaper"
    )
    cmd = [
        NODE,
        MS,
        str(raw),
        "-simplify",
        pct,
        "keep-shapes",
        "-clean",
        "-o",
        "format=geojson",
        "precision=0.0001",
        "force",
        str(out),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("[mapshaper ERR]", r.stderr[:500])
        sys.exit(1)
    fc = json.loads(out.read_text(encoding="utf-8"))
    print(
        f"[{name}] simplified {len(fc['features'])} features / raw {raw.stat().st_size / 1e6:.1f}MB → simp {out.stat().st_size / 1e6:.1f}MB"
    )
    return fc


# The two tables written, with their key columns: the only names the statements below take.
SIMPLIFIED = {
    "canonical.admin_city_simplified": ("pref_name", "city_name"),
    "canonical.admin_pref_simplified": ("pref_name",),
}
# One row of the INSERT: the key columns, then the GeoJSON made a valid MultiPolygon. Every value is bound (dt.db.bind).
GEOM_ROW = (
    ", ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)),3)))"
)


def load(table, fc):
    keycols = SIMPLIFIED[table]
    coldef = ",".join(f"{c} text" for c in keycols) + ", geom geometry(MultiPolygon,4326)"
    pexec(f"DROP TABLE IF EXISTS {table}; CREATE TABLE {table}({coldef});")
    vals = [
        [str(f["properties"].get(k, "")) for k in keycols]
        + [json.dumps(f["geometry"], separators=(",", ":"))]
        for f in fc["features"]
    ]
    insert = f"INSERT INTO {table}({','.join(keycols)},geom) VALUES {{}};"  # noqa: S608 (SIMPLIFIED)
    row = _db.sql.SQL("(" + ",".join(["%s"] * len(keycols)) + GEOM_ROW)
    for i in range(0, len(vals), 300):
        batch = vals[i : i + 300]
        rows = _db.sql.SQL(",").join([row] * len(batch))
        pexec(
            _db.bind(_db.sql.SQL(insert).format(rows), [v for r in batch for v in r]),
            "load",
        )
    pexec(f"CREATE INDEX ON {table} USING gist(geom);")
    n = psql(f"SELECT count(*), round(avg(ST_NPoints(geom))) FROM {table}")[0]  # noqa: S608 (SIMPLIFIED)
    print(f"[{table}] {n[0]} rows / mean vertices {n[1]}")


# Municipalities (islands filtered per part; exported with every N03 vertex, then mapshaper simplifies)
city_fc = simplify(
    "city",
    """
 WITH d AS (SELECT pref_name, city_name, (ST_Dump(ST_Union(geom))).geom g
   FROM public_data.admin_boundaries WHERE city_name IS NOT NULL GROUP BY pref_name, city_name)
 SELECT pref_name, city_name, ST_AsGeoJSON(ST_Collect(g),5)
 FROM d WHERE ST_Area(g) > 8e-6 GROUP BY pref_name, city_name""",
    ["pref_name", "city_name"],
    "2%",
)
load("canonical.admin_city_simplified", city_fc)

# Prefectures
pref_fc = simplify(
    "pref",
    """
 WITH d AS (SELECT pref_name, (ST_Dump(ST_Union(geom))).geom g FROM public_data.admin_boundaries GROUP BY pref_name)
 SELECT pref_name, ST_AsGeoJSON(ST_Collect(g),5)
 FROM d WHERE ST_Area(g) > 8e-6 GROUP BY pref_name""",
    ["pref_name"],
    "1%",
)
load("canonical.admin_pref_simplified", pref_fc)
print("OK")
