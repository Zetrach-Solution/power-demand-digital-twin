#!/usr/bin/env python3
"""Fill pub.service_area (one geometry per register station, in unit order) and record the build's service-area definitions in metadata.build_definition.

    python db/pub/load_service_areas.py --run-id R --input service_area_input.jsonl                      # dry run: the whole load in a transaction that is rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_service_areas.py --run-id R --input service_area_input.jsonl --apply
    ALLOW_DB_WRITE=1 python db/pub/load_service_areas.py --run-id R --rollback                         # removes the run's service areas and their definitions

Input: the Operator's output of db/pub/service_area_input.sql (read-only, one JSON object per register station). The rules are dt/publish/service_areas.py's: the build
checks the register count, the vertex budget, polygon validity and overlap, makes a Point of a station with no polygon, and returns the rows and the definitions to record.
The tolerance recorded is the grid the query snapped to (TOLERANCE_DEG; a test keeps it equal to the number in the query).

Before it writes, and stopping on any of it: no build record for the run; the run's pub.station not holding exactly the input's stations (load the roster first); a unit left
with no geometry at all is stored as a JSON null (the text `null` into the jsonb column, which is NOT NULL, not an SQL null) with its label left null, so the served body
carries its feature as the build hashed it; the loader stops only when the number of such units differs from the build's own `service_area_unplaced`, and it prints the number.
It also stops on a service-area row of the run that is not in the input. Each geometry is compared INSIDE the database, as jsonb, with the row that was written: a difference raises and rolls the load back. The dry run does
the same and always rolls back; --apply commits, counts the committed rows again, rebuilds the API body from them with service_areas.collection and requires its content hash to equal the recorded service_area_content_hash. Free text goes as COPY blocks. It refuses any container not named pgdt_pub*.
"""
import argparse
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import apply_pub  # noqa: E402
import load_station_roster as roster_loader  # noqa: E402

from dt import db  # noqa: E402
from dt.publish import service_areas  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
TOLERANCE_DEG = 0.003                 # the grid db/pub/service_area_input.sql snaps to
AREA_COLUMNS = ("station_key", "geometry", "label_lon", "label_lat", "frame_col")
LATER = (("pub", "frames"),)          # built on the unit order; remove first


def script(run_id, rows, definitions, commit):
    areas = [{**r, "geometry": json.dumps(r["geometry"], separators=(",", ":"))} for r in rows]
    defs = [{"name": n, "value": v, "unit": u or None} for n, (v, u) in sorted(definitions.items())]
    columns = ", ".join(AREA_COLUMNS)
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE sa_in (station_key text PRIMARY KEY, geometry jsonb NOT NULL, label_lon double precision, label_lat double precision,"
        " frame_col integer NOT NULL) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE sd_in (name text PRIMARY KEY, value text NOT NULL, unit text) ON COMMIT DROP;\n"
        f"COPY sa_in ({columns}) FROM STDIN;\n", roster_loader.copy_block(areas, AREA_COLUMNS), "\\.\n"
        "COPY sd_in (name, value, unit) FROM STDIN;\n", roster_loader.copy_block(defs, ("name", "value", "unit")), "\\.\n",
        db.bind(f"INSERT INTO pub.service_area (run_id, {columns}) SELECT %(run)s, {columns} FROM sa_in\n"  # noqa: S608 (AREA_COLUMNS)
                " ON CONFLICT (run_id, station_key) DO UPDATE SET geometry = EXCLUDED.geometry, label_lon = EXCLUDED.label_lon,"
                " label_lat = EXCLUDED.label_lat, frame_col = EXCLUDED.frame_col;\n"
                "INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT %(run)s, name, value, unit FROM sd_in\n"
                " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
                "DO $check$ DECLARE bad text; n integer; BEGIN\n"
                "  SELECT string_agg(i.station_key, ', ') INTO bad FROM sa_in i\n"
                "   LEFT JOIN pub.service_area s ON s.run_id = %(run)s AND s.station_key = i.station_key\n"
                "   WHERE s.station_key IS NULL OR s.geometry <> i.geometry OR s.frame_col IS DISTINCT FROM i.frame_col\n"
                "      OR s.label_lon IS DISTINCT FROM i.label_lon OR s.label_lat IS DISTINCT FROM i.label_lat;\n"
                "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'read-back differs from the build for: %%', left(bad, 400); END IF;\n"
                "  SELECT count(*) INTO n FROM sd_in i JOIN metadata.build_definition d ON d.run_id = %(run)s AND d.name = i.name AND d.value = i.value"
                " AND d.unit IS NOT DISTINCT FROM i.unit;\n", {"run": run_id}),
        "  IF n <> (SELECT count(*) FROM sd_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || (SELECT count(*) FROM sa_in) || chr(9) || (SELECT count(*) FROM sd_in);\n", "COMMIT;\n" if commit else "ROLLBACK;\n"))


def loaded(output):
    """(areas, definitions) from the script's `loaded` line, or None."""
    for line in output.splitlines():
        parts = line.split(chr(9))
        if len(parts) == 3 and parts[0] == "loaded" and parts[1].isdigit() and parts[2].isdigit():
            return int(parts[1]), int(parts[2])
    return None


def count(name, sql, params=None):
    return apply_pub.psql(name, sql, params=params).strip()


def rebuilt_hash(name, run):
    """(the content hash of the body the API would serve from the COMMITTED rows, the hash the run recorded, the number of rows). The geometry comes back from the table as text, the
    definitions as the table holds them, and the body is built by the API's own function (service_areas.collection), so a stored value that differs from the build's changes the hash."""
    text = apply_pub.psql(name, "SELECT station_key || chr(9) || frame_col || chr(9) || geometry::text FROM pub.service_area WHERE run_id = %s ORDER BY frame_col", params=[run])
    rows = []
    for line in text.splitlines():
        parts = line.split(chr(9), 2)
        if len(parts) == 3:
            rows.append({"frame_col": int(parts[1]), "geometry": json.loads(parts[2])})
    held = apply_pub.psql(name, "SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = %s AND name LIKE 'service\\_area\\_%%'", params=[run])
    defs = dict(line.split(chr(9), 1) for line in held.splitlines() if chr(9) in line)
    return service_areas.content_hash(service_areas.collection(rows, defs)), defs.get("service_area_content_hash"), len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--input")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = ap.parse_args(argv)
    if not RUN_ID.fullmatch(args.run_id):
        sys.exit(f"refusing run id {args.run_id!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
    if (args.apply or args.rollback) and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    if args.apply or args.rollback:
        apply_pub.refuse_if_sealed(args.run_id)
    name, run = apply_pub.container(), args.run_id
    if args.rollback:
        busy = [f"{s}.{t}" for s, t in LATER if count(name, f"SELECT count(*) FROM {s}.{t} WHERE run_id = %s", [run]) != "0"]  # noqa: S608 (LATER)
        if busy:
            sys.exit("refusing the rollback: later tables hold rows for this run (" + ", ".join(busy) + "). Remove those first, in the reverse of the load order.")
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.service_area WHERE run_id = %(run)s;\n"
                                          "DELETE FROM metadata.build_definition WHERE run_id = %(run)s AND name LIKE 'service\\_area\\_%%';\nCOMMIT;\n", {"run": run}).encode())
        print(f"run {run}: the service areas and their build definitions removed")
        return 0
    if not args.input:
        sys.exit("--input is required")
    geo, units = service_areas.parse_input(pathlib.Path(args.input).read_text(encoding="utf-8").splitlines())
    keys = {u["key"] for u in units}
    if count(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", [run]) != "1":
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    roster = {k for k in apply_pub.psql(name, "SELECT station_key FROM pub.station WHERE run_id = %s", params=[run]).splitlines() if k}
    if roster != keys:
        sys.exit(f"pub.station holds {len(roster)} stations of run {run} and the input {len(keys)}: load the roster first, from the same register")
    rows, definitions = service_areas.build(geo, units, TOLERANCE_DEG)
    unplaced = sum(1 for r in rows if r["geometry"] is None)
    if unplaced != int(definitions["service_area_unplaced"][0]):
        sys.exit(f"stop: {unplaced} units have no geometry, but the build records service_area_unplaced = {definitions['service_area_unplaced'][0]}")
    stray = sorted({k for k in apply_pub.psql(name, "SELECT station_key FROM pub.service_area WHERE run_id = %s", params=[run]).splitlines() if k} - keys)
    if stray:
        sys.exit(f"pub.service_area already holds {len(stray)} stations of this run that are not in the input, first {stray[0]!r}; remove them with --rollback first")
    want = (len(rows), len(definitions))
    got = loaded(apply_pub.psql(name, data=script(run, rows, definitions, commit=False).encode("utf-8")))
    if got != want:
        sys.exit(f"the rehearsal loaded {got}, expected {want} (areas, definitions)")
    print(f"run {run}: {len(rows)} service areas ({definitions['service_area_polygons'][0]} polygons, {definitions['service_area_points'][0]} points),"
          f" {unplaced} stored as JSON null (no polygon and no coordinates), {len(definitions)} definitions, content hash {definitions['service_area_content_hash'][0]}; each geometry compared inside the database, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    got = loaded(apply_pub.psql(name, data=script(run, rows, definitions, commit=True).encode("utf-8")))
    total = count(name, "SELECT count(*) FROM pub.service_area WHERE run_id = %s", [run])
    defs = count(name, "SELECT count(*) FROM metadata.build_definition WHERE run_id = %s AND name LIKE 'service\\_area\\_%%'", [run])
    if got != want or total != str(len(rows)) or defs != str(len(definitions)):
        sys.exit(f"COMMITTED, but the run holds {total} service areas and {defs} definitions for {want}: run --rollback and look")
    rebuilt, recorded, stored = rebuilt_hash(name, run)
    if rebuilt != recorded:                                     # the row count was compared above; a missing or extra row changes the hash too
        sys.exit(f"COMMITTED, but the {stored} stored geometries hash to {rebuilt} and the run records service_area_content_hash {recorded}: run --rollback and look")
    print(f"run {run}: committed {total} service areas and {defs} definitions; the body rebuilt from the stored rows hashes to the recorded {recorded}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
