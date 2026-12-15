#!/usr/bin/env python3
"""Build the mesh-to-substation allocation: each 1 km land mesh goes to one distribution substation of its own utility area, within reach.

    python dt/foundation/build_mesh_allocation_v2.py                                   # read only: compute, check, print the effect
    ALLOW_DB_WRITE=1 python dt/foundation/build_mesh_allocation_v2.py --schema exp_estimation --write   # a scratch build
    ALLOW_DB_WRITE=1 python dt/foundation/build_mesh_allocation_v2.py --schema canonical --write        # the real build: a release decision

The rule is dt/foundation/area_allocation.py's (Zetrach-Solution/power-grid-dt-history#1240; the Validator's ruling of 2026-11-10):
  * a mesh goes only to a station of a utility that serves its prefecture (served_prefectures.csv);
  * it goes only to a station connected to it through the land grid;
  * among those, the nearest wins.
A mesh with no such station is unallocated and written to mesh_allocation_unallocated with its reason. Until 2026-11-10 this builder
gave every mesh to its nearest register station nationally, which put the Daito islands (Okinawa's area) on Kyushu's Kikai, about
300 km away, and Okinoerabu and Yoron (Kyushu's) on an Okinawa station.

HOKURIKU. p4_hokuriku_repair.py rewrote HOKURIKU's rows in place on 2026-07-17: nearest by kilometres, over HOKURIKU stations with
same-name (norm2) duplicates removed. Its effect lived only in the database, so a rebuild from this builder would have lost it. The step is carried here as hokuriku_repair(), now also bound to the reach rule, and
p4_hokuriku_repair.py no longer writes the allocation. Making the de-duplication national is a separate change.

Writes (only with --write and ALLOW_DB_WRITE=1), in one transaction, replacing both tables in the target schema:
  <schema>.mesh_substation_allocation   mesh_code, utility, station_id, weight 1.0, method, version, dist_km (geodesic, from the mesh centroid)
  <schema>.mesh_allocation_unallocated  mesh_code, pref_code, utilities, households, employees, nearest_utility, nearest_station,
                                        nearest_km, reason
and checks after the write that the stored rows still pass area_allocation.check().
"""

import argparse
import io
import os
import pathlib
import re
import sys

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
from dt import db  # noqa: E402
from dt.core.naming import norm2  # noqa: E402
from dt.foundation import area_allocation as aa  # noqa: E402

METHOD = "nearest-within-area"
METHOD_HOKURIKU = "nearest-within-area, hokuriku-repair"
VERSION = "v2-grid1km"  # the table's existing column value, kept so its readers see no change of kind; not a name
MASTER = "lab_data.substation_master"  # the register the seeds come from; an experiment may name a scratch copy of it
NAME = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?")
READ = "SET default_transaction_read_only = on; SET statement_timeout = '600s';\n"


def _table(name):
    """A table name checked by NAME (schema.table or table) as a psycopg.sql identifier, quoted."""
    return db.sql.Identifier(*name.split("."))


def _tables(schema, prefix):
    """The two tables write_sql replaces, as identifiers: (allocation, unallocated)."""
    return (
        db.sql.Identifier(schema, f"{prefix}mesh_substation_allocation"),
        db.sql.Identifier(schema, f"{prefix}mesh_allocation_unallocated"),
    )


def frame(sql, cols):
    """The rows of `sql`, a str or a psycopg.sql composition (rendered by dt.db.bind), as a frame of text."""
    r = db.psql(
        ["-AtF", "\t", "-v", "ON_ERROR_STOP=1"],
        input=(READ + db.bind(sql)).encode("utf-8"),
        capture_output=True,
    )
    if r.returncode:
        raise SystemExit("[DB ERR] " + r.stderr.decode("utf-8", "replace")[:800])
    rows = [ln.split("\t") for ln in r.stdout.decode("utf-8").splitlines() if ln and ln != "SET"]
    return pd.DataFrame(rows, columns=cols)


def read_meshes():
    """Every land mesh of canonical.mesh_grid, with the prefecture of its majority municipality (None where none covers it)."""
    m = frame(
        """SELECT g.mesh_1km, p.pref FROM canonical.mesh_grid g
      LEFT JOIN (SELECT DISTINCT ON (mesh_1km) mesh_1km, left(municipality_code, 2) AS pref
                   FROM (SELECT left(mesh_code, 8) AS mesh_1km, municipality_code, sum(overlap_area_m2) AS a
                           FROM grid.crosswalk_municipality GROUP BY 1, 2) s
                  ORDER BY mesh_1km, a DESC, municipality_code) p ON p.mesh_1km = g.mesh_1km
      ORDER BY g.mesh_1km COLLATE "C" """,
        ["mesh_code", "pref"],
    )
    m["pref"] = m.pref.replace("", None)
    return m


def read_stations(master=MASTER):
    """Every distribution station of the register that has a point, with its name (for HOKURIKU's de-duplication)."""
    if not NAME.fullmatch(master):
        raise SystemExit(f"[STOP] not a table name: {master!r}")
    s = frame(
        db.sql.SQL(
            """SELECT utility, station_id, coalesce(station_name, ''), ST_Y(geom), ST_X(geom) FROM {}
      WHERE node_type = 'haihen' AND geom IS NOT NULL ORDER BY utility COLLATE "C", station_id COLLATE "C" """
        ).format(_table(master)),
        ["utility", "station_id", "station_name", "lat", "lon"],
    )
    s[["lat", "lon"]] = s[["lat", "lon"]].astype(float)
    return s


def read_census():
    c = frame(
        """SELECT g.mesh_1km, coalesce(c.households, 0), coalesce(e.emp_total, 0) FROM canonical.mesh_grid g
      LEFT JOIN public_data.census_mesh_1km c ON c.mesh_1km = g.mesh_1km
      LEFT JOIN public_data.econ_census_mesh_1km e ON e.mesh_1km = g.mesh_1km
      ORDER BY g.mesh_1km COLLATE "C" """,
        ["mesh_code", "households", "employees"],
    )
    c[["households", "employees"]] = c[["households", "employees"]].astype(float)
    return c


def hokuriku_repair(allocated, stations, comp):
    """p4_hokuriku_repair.py's step 2 (2026-07-17), bound to the reach rule.

    Every mesh the rule gives to HOKURIKU is re-ranked over HOKURIKU's stations with same-name duplicates removed (norm2, the
    station with the first station_id in sorted order kept). The distance is p4's: kilometres on a sphere of 6,371 km with the
    longitude scaled by the cosine of the mesh's latitude, from the mesh centre, first station on a tie. Only stations
    connected to the mesh through the land grid are candidates. Returns the allocation with HOKURIKU's rows replaced, and a method
    column."""
    out = allocated.copy()
    out["method"] = METHOD
    h = stations[stations.utility == "HOKURIKU"].copy()
    h["key"] = h.station_name.map(norm2)
    h = h.sort_values("station_id").drop_duplicates("key")
    h = aa.station_components(h, comp)
    rows = out.index[out.utility == "HOKURIKU"]
    codes = out.loc[rows, "mesh_code"]
    lat, lon = aa.mesh_center(codes)
    mcomp = codes.map(comp).to_numpy()
    sla, slo, scomp = (
        np.radians(h.lat.to_numpy()),
        np.radians(h.lon.to_numpy()),
        h.component.to_numpy(),
    )
    new = np.empty(len(rows), dtype=object)
    for c0 in range(0, len(rows), 4000):
        sl = slice(c0, c0 + 4000)
        la = np.radians(lat[sl])[:, None]
        km = 6371.0 * np.sqrt(
            (la - sla[None, :]) ** 2
            + ((np.radians(lon[sl])[:, None] - slo[None, :]) * np.cos(la)) ** 2
        )
        km = np.where(mcomp[sl][:, None] == scomp[None, :], km, np.inf)
        j = km.argmin(axis=1)
        if not np.isfinite(km[np.arange(len(j)), j]).all():
            raise SystemExit(
                "[STOP] a HOKURIKU mesh has no de-duplicated HOKURIKU station connected to it, though the rule gave it one"
            )
        new[sl] = h.station_id.to_numpy()[j]
    out.loc[rows, "station_id"] = new
    out.loc[rows, "method"] = METHOD_HOKURIKU
    return out


def build(master=MASTER):
    """Compute the allocation and the residual from the database, read only. Returns (allocated, unallocated, meshes, stations, census, comp).
    `master` is the register the seeds come from (default lab_data.substation_master)."""
    served, status = aa.served_label()
    print(
        f"[label] {aa.LABEL_STATEMENT}; status {status}; split prefectures {sorted(p for p, u in served.items() if len(u) > 1)}"
    )
    meshes, stations, census = read_meshes(), read_stations(master), read_census()
    comp = aa.components(meshes.mesh_code)
    off_land = aa.station_components(stations, comp)
    off_land = off_land[off_land.component.isna()]
    # A station whose own mesh is not a land mesh reaches no mesh (Addendum 5, 1b). It is listed, never left as a silent zero.
    print(
        f"[reach] stations whose own mesh is not a land mesh, so they reach none: {len(off_land)}"
        + (
            "".join(
                f"\n    {r.utility} {r.station_id} ({r.lat:.4f}, {r.lon:.4f}) mesh {r.own_mesh}"
                for r in off_land.itertuples()
            )
        )
    )
    allocated, un = aa.allocate(meshes, stations, served, comp=comp)
    allocated = hokuriku_repair(allocated, stations, comp)
    un = un.merge(census, on="mesh_code", how="left")
    problems = aa.check(allocated, un, meshes, stations, served, comp=comp, census=census)
    if problems:
        raise SystemExit("[STOP] the allocation breaks its own invariants: " + "; ".join(problems))
    return allocated, un, meshes, stations, census, comp


def summary(allocated, un, meshes, census):
    t = meshes.merge(census, on="mesh_code").assign(
        unallocated=lambda d: d.mesh_code.isin(un.mesh_code)
    )
    hh, emp = t.households.sum(), t.employees.sum()
    uh, ue = t.households[t.unallocated].sum(), t.employees[t.unallocated].sum()
    print(
        f"meshes {len(t)}: allocated {len(allocated)}, unallocated {len(un)}; households {hh:.0f}, unallocated {uh:.0f} ({uh / hh:.4%}); "
        f"employees {emp:.0f}, unallocated {ue:.0f} ({ue / emp:.4%}); stations holding meshes {allocated[['utility', 'station_id']].drop_duplicates().shape[0]}"
    )
    print(un.reason.value_counts().to_string())


# write_sql's script in three parts around its two COPY blocks. {alloc}, {un} and {master} are identifiers (psycopg.sql), %s a bound value.
_ALLOCATION_SQL = """\\set ON_ERROR_STOP on
BEGIN;
DROP TABLE IF EXISTS {alloc};
CREATE TABLE {alloc}(
  mesh_code text PRIMARY KEY, utility text NOT NULL, station_id text NOT NULL,
  weight double precision DEFAULT 1.0, method text NOT NULL, version text DEFAULT %s, dist_km numeric);
COPY {alloc}(mesh_code, utility, station_id, method) FROM STDIN WITH (FORMAT csv);
"""
_UNALLOCATED_SQL = """UPDATE {alloc} a
   SET dist_km = round((ST_Distance(ST_Centroid(g.geom)::geography, m.geom::geography) / 1000.0)::numeric, 2)
  FROM canonical.mesh_grid g, {master} m
 WHERE g.mesh_1km = a.mesh_code AND m.utility = a.utility AND m.station_id = a.station_id;
CREATE INDEX ON {alloc}(utility, station_id);
COMMENT ON TABLE {alloc} IS
 '1 km land mesh to distribution substation: nearest station of a utility serving the mesh''s prefecture and connected to it through the land grid (dt/foundation/area_allocation.py, #1240). Meshes with none are in mesh_allocation_unallocated.';
DROP TABLE IF EXISTS {un};
CREATE TABLE {un}(
  mesh_code text PRIMARY KEY, pref_code text, utilities text, households numeric NOT NULL, employees numeric NOT NULL,
  nearest_utility text, nearest_station text, nearest_km numeric, reason text NOT NULL);
COPY {un}(mesh_code, pref_code, utilities, households, employees, nearest_utility, nearest_station, reason) FROM STDIN WITH (FORMAT csv);
"""
_UNALLOCATED_END_SQL = """UPDATE {un} a
   SET nearest_km = round((ST_Distance(ST_Centroid(g.geom)::geography, m.geom::geography) / 1000.0)::numeric, 2)
  FROM canonical.mesh_grid g, {master} m
 WHERE g.mesh_1km = a.mesh_code AND m.utility = a.nearest_utility AND m.station_id = a.nearest_station;
COMMENT ON TABLE {un} IS
 'Land meshes with no station of their own utility area connected through the land grid, or with no municipality (#1240). With mesh_substation_allocation they cover every mesh of canonical.mesh_grid.';
COMMENT ON COLUMN {un}.utilities IS
 %s;
"""
_UTILITIES_COMMENT = (
    "The utilities serving the mesh's prefecture, comma-separated. Null exactly when no municipality covers the mesh "
    f"(reason '{aa.REASON_NO_PREFECTURE}'), as pref_code is: there is no prefecture to serve, which is not an empty list."
)
_LOG_SQL = (
    "INSERT INTO canonical.correction_log(actor, target, action, reason) VALUES ('build_mesh_allocation_v2.py', "
    "'canonical.mesh_substation_allocation', %s, "
    "'#1240: a mesh goes only to a station of its own area connected through the land grid');\n"
)


def write_sql(schema, allocated, un, prefix="", master=MASTER):
    """The one transaction that replaces {schema}.{prefix}mesh_substation_allocation and {schema}.{prefix}mesh_allocation_unallocated."""
    if (
        not re.fullmatch(r"[a-z_][a-z0-9_]*", schema)
        or not re.fullmatch(r"[a-z0-9_]*", prefix)
        or not NAME.fullmatch(master)
    ):
        raise SystemExit(
            f"[STOP] not a schema, prefix or table name: {schema!r} {prefix!r} {master!r}"
        )
    if schema == "canonical" and (prefix or master != MASTER):
        raise SystemExit("[STOP] canonical takes the real table names and the real register only")
    alloc_t, un_t = _tables(schema, prefix)
    names = {"alloc": alloc_t, "un": un_t, "master": _table(master)}
    a = io.StringIO()
    # COPY ... FORMAT csv takes one newline style throughout; pandas writes os.linesep (CR LF on Windows) unless told (2026-11-10, a failed scratch build).
    allocated[["mesh_code", "utility", "station_id", "method"]].to_csv(
        a, index=False, header=False, lineterminator="\n"
    )
    u = io.StringIO()
    un[
        [
            "mesh_code",
            "pref",
            "utilities",
            "households",
            "employees",
            "nearest_utility",
            "nearest_station",
            "reason",
        ]
    ].to_csv(u, index=False, header=False, lineterminator="\n")
    log = (
        db.bind(
            _LOG_SQL,
            [f"rebuilt within utility areas: {len(allocated)} allocated, {len(un)} unallocated"],
        )
        if schema == "canonical"
        else ""
    )

    def part(template, params=None):
        return db.bind(db.sql.SQL(template).format(**names), params)

    # The statements are composed and bound; the COPY rows go between them as plain text, so nothing parses their data.
    sql = (
        part(_ALLOCATION_SQL, [VERSION])
        + a.getvalue()
        + "\\.\n"
        + part(_UNALLOCATED_SQL)
        + u.getvalue()
        + "\\.\n"
        + part(_UNALLOCATED_END_SQL, [_UTILITIES_COMMENT])
        + log
        + "COMMIT;\n"
    )
    problems = copy_problems(sql)
    if problems:
        raise SystemExit(
            "[STOP] the rows do not fit the tables they are copied into: " + "; ".join(problems)
        )
    return sql


_TABLE = re.compile(r"CREATE TABLE (\S+)\((.*?)\);\n", re.S)
_COPY = re.compile(
    r"COPY (\S+)\(([^)]*)\) FROM STDIN WITH \(FORMAT csv\);\n(.*?)^\\\.$", re.S | re.M
)


def copy_problems(sql):
    """Check every COPY block of `sql` against the CREATE TABLE in the same SQL, as the server would: the same number of fields
    as the COPY column list on every row, no empty field (NULL in CSV) in a NOT NULL or PRIMARY KEY column, the primary key
    unique, one newline style. Read from the SQL itself, so it cannot drift from the DDL. Returns the problems, empty when none."""
    import csv

    tables = {}
    for name, body in _TABLE.findall(sql):
        cols = [c.strip() for c in body.split(",") if c.strip()]
        defs = {c.split()[0]: c for c in cols if not c.split()[0].isdigit()}
        tables[name] = {
            "not_null": {k for k, v in defs.items() if "NOT NULL" in v or "PRIMARY KEY" in v},
            "key": [k for k, v in defs.items() if "PRIMARY KEY" in v],
        }
    p, copies = [], _COPY.findall(sql)
    if "\r" in sql:
        p.append("a carriage return in the SQL (COPY takes one newline style)")
    if not copies:
        p.append("no COPY block found")
    for name, collist, data in copies:
        cols = [c.strip() for c in collist.split(",")]
        t = tables.get(name)
        if t is None:
            p.append(f"{name}: COPY into a table this SQL does not create")
            continue
        rows = list(csv.reader(io.StringIO(data)))
        bad_width = sum(1 for r in rows if len(r) != len(cols))
        if bad_width:
            p.append(f"{name}: {bad_width} row(s) without {len(cols)} fields")
        for c in sorted(t["not_null"] & set(cols)):
            i = cols.index(c)
            n = sum(1 for r in rows if len(r) == len(cols) and r[i] == "")
            if n:
                p.append(f"{name}.{c}: {n} null(s) in a NOT NULL column")
        for k in t["key"]:
            if k in cols:
                i = cols.index(k)
                vals = [r[i] for r in rows if len(r) == len(cols)]
                if len(vals) != len(set(vals)):
                    p.append(f"{name}.{k}: {len(vals) - len(set(vals))} duplicate key(s)")
    return p


def write(schema, allocated, un, prefix="", master=MASTER):
    if os.environ.get("ALLOW_DB_WRITE") != "1":
        raise SystemExit("[STOP] --write needs ALLOW_DB_WRITE=1")
    from dt.db import lock as _dblock  # a write excludes the gate and other writers (IWA-150)

    _dblock.acquire_for_process("build_mesh_allocation_v2")
    run_sql(write_sql(schema, allocated, un, prefix, master))
    print(
        f"[write] {schema}.{prefix}mesh_substation_allocation {len(allocated)} rows; {schema}.{prefix}mesh_allocation_unallocated {len(un)} rows"
    )


def run_sql(sql):
    r = db.psql([], input=sql.encode("utf-8"), capture_output=True)
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode or "ERROR" in err:
        raise SystemExit("[DB ERR] " + err[:800])


def read_back(schema, prefix=""):
    alloc_t, un_t = _tables(schema, prefix)
    a = frame(
        db.sql.SQL(
            'SELECT mesh_code, utility, station_id FROM {} ORDER BY mesh_code COLLATE "C"'
        ).format(alloc_t),
        ["mesh_code", "utility", "station_id"],
    )
    u = frame(
        db.sql.SQL(
            'SELECT mesh_code, reason, households, employees FROM {} ORDER BY mesh_code COLLATE "C"'
        ).format(un_t),
        ["mesh_code", "reason", "households", "employees"],
    )
    u[["households", "employees"]] = u[["households", "employees"]].astype(float)
    return a, u


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--schema", default="canonical", help="target schema of the two tables (default canonical)"
    )
    ap.add_argument(
        "--write",
        action="store_true",
        help="replace the two tables in --schema (needs ALLOW_DB_WRITE=1)",
    )
    args = ap.parse_args()
    allocated, un, meshes, stations, census, comp = build()
    summary(allocated, un, meshes, census)
    if not args.write:
        print(
            "[read only] nothing written; pass --write with ALLOW_DB_WRITE=1 to replace the tables"
        )
        return 0
    write(args.schema, allocated, un)
    a, u = read_back(args.schema)
    problems = aa.check(a, u, meshes, stations, aa.load_served(), comp=comp, census=census)
    if problems:
        print("[FAIL] the stored rows break the invariants: " + "; ".join(problems))
        return 1
    print("[check] the stored rows pass area_allocation.check()")
    return 0


if __name__ == "__main__":
    sys.exit(main())
