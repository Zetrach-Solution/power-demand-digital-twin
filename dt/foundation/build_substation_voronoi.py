#!/usr/bin/env python3
"""Draw each distribution substation's estimated service area: a Voronoi cell clipped to land, within its own utility area and reach.

    python dt/foundation/build_substation_voronoi.py --schema exp_estimation                          # read only: report what would be drawn
    ALLOW_DB_WRITE=1 python dt/foundation/build_substation_voronoi.py --schema exp_estimation --write  # a scratch build
    ALLOW_DB_WRITE=1 python dt/foundation/build_substation_voronoi.py --schema canonical --write       # the real build: a release decision

Method (the professor's voronoi.R, 2026-07-11): geometric Voronoi cells of the station points, clipped to canonical.japan_land, so that
neighbouring areas share straight bisectors rather than the mesh grid's staircase. Until 2026-11-10 it drew one national diagram, so
Kikai's cell reached the Daito islands, 300 km away in Okinawa's area, and its label point fell there (#289).

Since Zetrach-Solution/power-grid-dt-history#1240 the diagram is drawn per region and holds the allocation's rule (dt/foundation/area_allocation.py):
  * a region is the land of the allocated meshes that share a land-grid component and a prefecture set (the utilities serving the
    prefecture), so the whole of TEPCO's single-utility land on Honshu is one region, and a split prefecture is another;
  * in each region, the Voronoi diagram of the stations eligible there (a utility of the set, connected through the land grid, holding
    at least one mesh in <schema>.mesh_substation_allocation) is clipped to the region and to land;
  * a station's service area is the union of its clipped cells over the regions it is eligible in.
Inside a region the shapes are straight bisectors, as before. Along a utility-area border the edge follows the 1 km mesh line, which
is approximate. Land whose meshes are unallocated (an island with no station of its own area within reach) belongs to no station.
A mesh centre falls in the cell of the station the allocation gives it, because both use the same planar ranking.

Reads <schema>.mesh_substation_allocation, so run build_mesh_allocation_v2.py into the same schema first.
Writes <schema>.substation_voronoi (utility, station_id, geom), replacing it, only with --write and ALLOW_DB_WRITE=1.
"""

import argparse
import io
import os
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
from dt import db  # noqa: E402
from dt.foundation import area_allocation as aa  # noqa: E402
from dt.foundation import build_mesh_allocation_v2 as bm  # noqa: E402


def pexec(sql, tag=""):
    r = db.psql(["-v", "ON_ERROR_STOP=1"], input=sql.encode("utf-8"), capture_output=True)
    e = r.stderr.decode("utf-8", "replace")
    if r.returncode or "ERROR" in e:
        raise SystemExit(f"[DB ERR {tag}] {e[:800]}")
    return r.stdout.decode("utf-8", "replace")


def regions(schema):
    """(mesh classes, eligible stations): the allocated meshes with their region, and per region the stations that seed its diagram."""
    served = aa.load_served()
    meshes = bm.read_meshes()
    comp = aa.components(meshes.mesh_code)
    alloc = bm.frame(
        db.sql.SQL(
            'SELECT mesh_code, utility, station_id FROM {}.mesh_substation_allocation ORDER BY mesh_code COLLATE "C"'
        ).format(db.sql.Identifier(schema)),
        ["mesh_code", "utility", "station_id"],
    )
    m = meshes[meshes.mesh_code.isin(alloc.mesh_code)].copy()
    m["set"] = [
        ",".join(sorted(served[p])) for p in m.pref
    ]  # an allocated mesh always has a prefecture
    m["component"] = m.mesh_code.map(comp)
    keys = (
        m[["component", "set"]]
        .drop_duplicates()
        .sort_values(["component", "set"])
        .reset_index(drop=True)
    )
    keys["class_id"] = keys.index + 1
    m = m.merge(keys, on=["component", "set"])
    holders = alloc[["utility", "station_id"]].drop_duplicates()
    st = aa.station_components(bm.read_stations(), comp).merge(
        holders, on=["utility", "station_id"]
    )
    rows = []
    for k in keys.itertuples():
        e = st[(st.component == k.component) & st.utility.isin(k.set.split(","))]
        rows += [(k.class_id, u, s) for u, s in zip(e.utility, e.station_id, strict=True)]
    elig = __import__("pandas").DataFrame(rows, columns=["class_id", "utility", "station_id"])
    # The allocated station of every mesh must be eligible in the mesh's region, or the diagram and the allocation disagree.
    chk = m.merge(alloc, on="mesh_code").merge(
        elig, on=["class_id", "utility", "station_id"], how="left", indicator=True
    )
    if (chk._merge != "both").any():
        raise SystemExit(
            f"[STOP] {(chk._merge != 'both').sum()} meshes are allocated to a station not eligible in their region"
        )
    return m[["mesh_code", "class_id"]], elig, keys


def write(schema, mclass, elig):
    if os.environ.get("ALLOW_DB_WRITE") != "1":
        raise SystemExit("[STOP] --write needs ALLOW_DB_WRITE=1")
    from dt.db import lock as _dblock  # a write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("build_substation_voronoi")
    a, b = io.StringIO(), io.StringIO()
    mclass.to_csv(
        a, index=False, header=False, lineterminator="\n"
    )  # one newline style for COPY, whatever the host's os.linesep
    elig.to_csv(b, index=False, header=False, lineterminator="\n")

    def compose(template):
        """`template` with its names as psycopg.sql identifiers: {s}, the schema from the command line, and {master}, the register."""
        return db.bind(db.sql.SQL(template).format(**names(schema)))

    t0 = time.time()
    # The statements are composed; the COPY rows go between them as plain text, so nothing parses their data.
    pexec(
        compose(_CLASSES_SQL)
        + a.getvalue()
        + "\\.\n"
        + compose(_ELIGIBLE_SQL)
        + b.getvalue()
        + "\\.\n"
        + compose(_REGIONS_SQL),
        "regions",
    )
    print(f"    regions and their land {time.time() - t0:.0f}s")
    t0 = time.time()
    pexec(compose(_CELLS_SQL), "cells")
    print(f"    cells and clip {time.time() - t0:.0f}s")


def names(schema):
    """The names write()'s templates take, as psycopg.sql identifiers: {s} the schema, {master} the register the seeds come from
    (build_mesh_allocation_v2.MASTER, the one the allocation read)."""
    return {"s": db.sql.Identifier(schema), "master": db.sql.Identifier(*bm.MASTER.split("."))}


# write()'s two scripts; {s} and {master} are identifiers (psycopg.sql, names()). The first takes the two COPY blocks after _CLASSES_SQL and
# _ELIGIBLE_SQL.
_CLASSES_SQL = """SET max_parallel_workers_per_gather=0;
DROP TABLE IF EXISTS {s}._vclass, {s}._velig, {s}._vregion, {s}._vland, {s}._vcells;
CREATE TABLE {s}._vclass(mesh_code text PRIMARY KEY, class_id int NOT NULL);
COPY {s}._vclass FROM STDIN WITH (FORMAT csv);
"""
_ELIGIBLE_SQL = """CREATE TABLE {s}._velig(class_id int NOT NULL, utility text NOT NULL, station_id text NOT NULL);
COPY {s}._velig FROM STDIN WITH (FORMAT csv);
"""
_REGIONS_SQL = """CREATE TABLE {s}._vregion AS
  SELECT c.class_id, ST_UnaryUnion(ST_Collect(g.geom)) AS geom
    FROM {s}._vclass c JOIN canonical.mesh_grid g ON g.mesh_1km = c.mesh_code GROUP BY c.class_id;
CREATE TABLE {s}._vland AS
  SELECT r.class_id, ST_Subdivide(ST_CollectionExtract(ST_MakeValid(ST_Intersection(r.geom, l.geom)), 3), 128) AS geom
    FROM {s}._vregion r JOIN (SELECT ST_Subdivide(ST_MakeValid(geom), 128) AS geom FROM canonical.japan_land) l ON ST_Intersects(r.geom, l.geom);
CREATE INDEX ON {s}._vland USING gist(geom);
CREATE INDEX ON {s}._vland(class_id);"""
_CELLS_SQL = """SET max_parallel_workers_per_gather=0;
CREATE TABLE {s}._vcells AS
  WITH pts AS (
    SELECT e.class_id, e.utility, e.station_id, m.geom FROM {s}._velig e
      JOIN {master} m ON m.utility = e.utility AND m.station_id = e.station_id),
  one AS (SELECT class_id FROM pts GROUP BY class_id HAVING count(*) = 1),
  many AS (
    SELECT p.class_id, (ST_Dump(ST_VoronoiPolygons(ST_Collect(p.geom), 0.0,
             ST_Expand(ST_Envelope(ST_Collect(ST_Envelope(r.geom), ST_Envelope(ST_Collect(p.geom)))), 1.0)))).geom AS cell
      FROM pts p JOIN {s}._vregion r ON r.class_id = p.class_id
     WHERE p.class_id NOT IN (SELECT class_id FROM one) GROUP BY p.class_id, r.geom)
  SELECT p.class_id, p.utility, p.station_id, c.cell FROM many c JOIN pts p ON p.class_id = c.class_id AND ST_Contains(c.cell, p.geom)
  UNION ALL
  SELECT p.class_id, p.utility, p.station_id, ST_Expand(ST_Envelope(r.geom), 1.0) FROM pts p JOIN one USING (class_id) JOIN {s}._vregion r USING (class_id);
CREATE INDEX ON {s}._vcells USING gist(cell);
DROP TABLE IF EXISTS {s}.substation_voronoi;
CREATE TABLE {s}.substation_voronoi AS
  SELECT c.utility, c.station_id,
         ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(ST_Intersection(c.cell, l.geom))), 3)) AS geom
    FROM {s}._vcells c JOIN {s}._vland l ON l.class_id = c.class_id AND ST_Intersects(c.cell, l.geom)
   GROUP BY c.utility, c.station_id;
CREATE INDEX ON {s}.substation_voronoi USING gist(geom);
DROP TABLE {s}._vclass, {s}._velig, {s}._vregion, {s}._vland, {s}._vcells;
COMMENT ON TABLE {s}.substation_voronoi IS
 'Estimated service areas: Voronoi cells of the station points per region (land-grid component x prefecture set), clipped to the region and to canonical.japan_land, so no cell crosses a utility area or the sea beyond reach (#1240). build_substation_voronoi.py';"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--schema", default="canonical")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", args.schema):
        raise SystemExit(f"[STOP] not a schema name: {args.schema!r}")
    if bm.frame("SELECT count(*) FROM canonical.japan_land", ["n"]).n[0] in ("", "0"):
        raise SystemExit(
            "[STOP] canonical.japan_land is empty; it is the clip, built once from public_data.admin_boundaries"
        )
    mclass, elig, keys = regions(args.schema)
    print(
        f"[regions] {len(keys)} (land-grid component x prefecture set); allocated meshes {len(mclass)}; eligible (region, station) pairs {len(elig)}; "
        f"stations {elig[['utility', 'station_id']].drop_duplicates().shape[0]}"
    )
    if not args.write:
        print("[read only] nothing written; pass --write with ALLOW_DB_WRITE=1")
        return 0
    write(args.schema, mclass, elig)
    r = bm.frame(
        db.sql.SQL(
            """SELECT count(*), count(*) FILTER (WHERE NOT ST_IsEmpty(geom)), round(sum(ST_Area(geom::geography)) / 1e6)
                     FROM {}.substation_voronoi"""
        ).format(db.sql.Identifier(args.schema)),
        ["n", "nonempty", "km2"],
    )
    print(f"[done] service areas {r.n[0]}, non-empty {r.nonempty[0]}, land {r.km2[0]} km2")
    return 0


if __name__ == "__main__":
    sys.exit(main())
