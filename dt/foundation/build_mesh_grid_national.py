#!/usr/bin/env python3
"""Build canonical.mesh_grid, the base 1 km mesh grid of all Japan (the professor's request, 2026-07-09).

Idea (the ground for map modes): the JIS standard regional mesh (third level = 1 km) is a deterministic function of latitude
  and longitude, so every cell in the country is computed with no external file, and only the land cells, those that intersect
  the administrative boundaries (N03), are kept.
  From then on population, substation allocation and PV only add columns keyed on mesh_code: map modes in
  the style of Paradox games.
Implementation: 22 bands of one degree of latitude, inserted one after another (idempotent: ON CONFLICT DO NOTHING; a run can
  resume band by band). Land is decided by ST_Intersects against simplified prefecture polygons (0.003 degrees).
Check: the code generation was confirmed against the real polygons of mesh_population (1 km: 3000 of 3000 match).
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import sys
import time

from dt import db as _db


def pexec(sql, quiet=False):
    r = _db.psql(["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if "ERROR" in e:
        print("[DB ERR]", e[:400])
        sys.exit(1)
    return r.stdout.decode("utf-8", "replace")


def q1(sql):
    r = _db.psql(["-tAc", sql], capture_output=True)
    return r.stdout.decode("utf-8", "replace").strip()


# cjk-ok-begin: data   (the table comment is stored in the database catalogue as written)
pexec("""CREATE TABLE IF NOT EXISTS canonical.mesh_grid(
  mesh_1km text PRIMARY KEY,
  geom geometry(Polygon,4326) NOT NULL);
COMMENT ON TABLE canonical.mesh_grid IS
 '全日本1km基礎メッシュ(JIS3次・陸域=N03行政界交差)。純計算生成(build_mesh_grid_national.py)。mapmodeの骨架: 人口/割当/PV/smartmeterはmesh_code鍵で列を足す。';""")
# cjk-ok-end

# simplified prefecture polygons (for a fast intersection test)
if q1("SELECT to_regclass('staging._pref_simpl') IS NULL") == "t":
    print("[prep] building simplified prefecture polygons...")
    t0 = time.time()
    pexec("""CREATE TABLE staging._pref_simpl AS
      SELECT pref_name, ST_SimplifyPreserveTopology(ST_Union(geom),0.003) g
      FROM public_data.admin_boundaries GROUP BY pref_name;
      CREATE INDEX ON staging._pref_simpl USING gist(g);""")
    print(f"[prep] done {time.time() - t0:.0f}s")

# The cells of a band so far; its latitudes bound (dt.db.bind).
BAND_COUNT_SQL = (
    "SELECT count(*) FROM canonical.mesh_grid WHERE geom && ST_MakeEnvelope(122,%s,149,%s,4326)"
)
# The land cells of a band: the ilat rows, then the ilon columns of 122..149E, bound; %% is the modulo operator.
BAND_INSERT_SQL = """INSERT INTO canonical.mesh_grid(mesh_1km, geom)
SELECT lpad((ilat/80)::text,2,'0')||lpad((ilon/80)::text,2,'0')||
       ((ilat%%80)/10)::text||((ilon%%80)/10)::text||(ilat%%10)::text||(ilon%%10)::text,
       env
FROM (
  SELECT ilat, ilon,
    ST_MakeEnvelope(100+ilon/80.0, ilat/120.0, 100+(ilon+1)/80.0, (ilat+1)/120.0, 4326) env
  FROM generate_series(%s,%s) ilat
  CROSS JOIN generate_series(%s,%s) ilon
) c
WHERE EXISTS (SELECT 1 FROM staging._pref_simpl p WHERE p.g && c.env AND ST_Intersects(p.g, c.env))
ON CONFLICT (mesh_1km) DO NOTHING;"""

for lat0 in range(24, 46):  # one-degree latitude bands (24..45N)
    done = q1(_db.bind(BAND_COUNT_SQL, [lat0, lat0 + 1]))
    t0 = time.time()
    pexec(
        _db.bind(
            BAND_INSERT_SQL,
            [lat0 * 120, (lat0 + 1) * 120 - 1, (122 - 100) * 80, (149 - 100) * 80 - 1],
        )
    )
    n = q1(_db.bind(BAND_COUNT_SQL, [lat0, lat0 + 1]))
    print(
        f"[band {lat0}N] +{int(n) - int(done or 0):>6} cells ({time.time() - t0:.0f}s)  in band so far={n}"
    )

pexec("CREATE INDEX IF NOT EXISTS idx_mesh_grid_geom ON canonical.mesh_grid USING gist(geom);")
tot = q1("SELECT count(*) FROM canonical.mesh_grid")
# cjk-ok-begin: data   (the action and reason are stored in canonical.correction_log as written)
pexec(
    _db.bind(
        """INSERT INTO canonical.correction_log(actor,target,action,reason) VALUES
('build_mesh_grid_national.py','canonical.mesh_grid',%s,
 'mapmode骨架: JIS3次メッシュを純計算生成+N03陸域交差。人口/割当/PV/smartmeterはmesh_code鍵の列追加で新mapmode(2026-07-09)');""",
        [f"全日本1km基礎グリッド生成 {tot}セル"],
    )
)
# cjk-ok-end
print(f"[done] canonical.mesh_grid = {tot} land cells")
