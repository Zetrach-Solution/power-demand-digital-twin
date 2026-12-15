#!/usr/bin/env python3
"""Fill pub.frames: the member frame file (all register units, one column each, hour-major float16) and its build definitions.

    python db/pub/load_frames.py --run-id R --export <export folder> --tier-notes tier_notes.json [--variable net|pv|demand]     # dry run: the whole load in a transaction that is rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_frames.py ... --apply
    ALLOW_DB_WRITE=1 python db/pub/load_frames.py --run-id R [--variable pv] --rollback                          # removes that variable's frame and its definitions

One frame per variable (migrate_pub_008): net (the default, as before), pv and demand (the gross demand series). Each is its own transaction, its own rehearsal and its own md5 check. The pv and
demand loads need the net frame loaded first and stop unless, inside the same transaction, they have the net frame's column order and length and the same unit counts (hourly, blank): the
three frames are one rule over three series. The net rollback refuses while another variable is loaded.

The rule is dt/publish/station_frames.py's: column c is the unit whose pub.service_area.frame_col is c; a unit with a series and a geometry holds its stored float16 series at every hour,
whatever its capacity (the capacity floor and the daily grain were removed on 2026-11-13: the public-data estimates are open data behind member login); a unit with no series, or no
geometry at all (a JSON null), holds NaN; a Point unit follows the same rule as a polygon unit. The series come from the export folder (checked against its manifest by
dt/publish/station_series.py) and must equal what pub.station_series holds (the md5 of each station's series of the variable there is compared with the export's). There is no pub_internal.frames.

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; pub.station does not hold exactly the tier
file's stations; pub.service_area does not hold the register's units with frame_col 0..n-1 exactly (load the service areas first); pub.station_series does not hold exactly the
stations that have a series (load the series first). The load is one transaction: the frame (about 105 MB) goes in as a COPY of one row, and INSIDE the database its length, its md5 and
the column order are compared with what was built; a difference raises and rolls back. The dry run does the same and always rolls back. It refuses any container not named pgdt_pub*.
"""
import argparse
import hashlib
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
from dt.publish import service_areas, station_frames, station_series  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
TAB = chr(9)


def array_literal(items):
    """A text[] literal with every element double-quoted, backslash and quote escaped (before the COPY escaping of the whole field)."""
    return "{" + ",".join('"' + s.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"' for s in items) + "}"


def script(run_id, frame, order, definitions, commit, variable="net"):
    row = {"frame": chr(92) * 2 + "x" + frame.hex(), "column_order": array_literal(order)}      # the bytea in COPY text: a doubled backslash, x, then hex (no escaping needed)
    defs = [{"name": n, "value": v, "unit": u or None} for n, (v, u) in sorted(definitions.items())]
    values = {"run": run_id, "variable": variable, "len": len(frame), "md5": hashlib.md5(frame).hexdigest()}
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '15min';\n"
        "CREATE TEMP TABLE fr_in (frame bytea NOT NULL, column_order text[] NOT NULL) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE fd_in (name text PRIMARY KEY, value text NOT NULL, unit text) ON COMMIT DROP;\n"
        "COPY fr_in (frame, column_order) FROM STDIN;\n", row["frame"], TAB, roster_loader.copy_field(row["column_order"]), "\n\\.\n"
        "COPY fd_in (name, value, unit) FROM STDIN;\n", roster_loader.copy_block(defs, ("name", "value", "unit")), "\\.\n",
        db.bind("INSERT INTO pub.frames (run_id, variable, frame, column_order) SELECT %(run)s, %(variable)s, frame, column_order FROM fr_in\n"
                " ON CONFLICT (run_id, variable) DO UPDATE SET frame = EXCLUDED.frame, column_order = EXCLUDED.column_order;\n"
                "INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT %(run)s, name, value, unit FROM fd_in\n"
                " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
                "DO $check$ DECLARE f record; n integer; BEGIN\n"
                "  SELECT length(p.frame) AS len, md5(p.frame) AS md5, p.column_order = i.column_order AS same_order INTO f FROM pub.frames p, fr_in i WHERE p.run_id = %(run)s AND p.variable = %(variable)s;\n"
                "  IF f.len IS DISTINCT FROM %(len)s OR f.md5 IS DISTINCT FROM %(md5)s OR f.same_order IS NOT TRUE THEN RAISE EXCEPTION 'the frame read back differs from the build'; END IF;\n"
                "  SELECT count(*) INTO n FROM fd_in i JOIN metadata.build_definition d ON d.run_id = %(run)s AND d.name = i.name AND d.value = i.value AND d.unit IS NOT DISTINCT FROM i.unit;\n"
                "  IF n <> (SELECT count(*) FROM fd_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
                "END $check$;\n", values), parity(run_id, variable),
        db.bind("SELECT 'loaded' || chr(9) || %(len)s || chr(9) || cardinality(column_order) FROM pub.frames WHERE run_id = %(run)s AND variable = %(variable)s;\n", values), "COMMIT;\n" if commit else "ROLLBACK;\n"))

COUNTS = ("units", "hourly_units", "blank_units", "bytes")


def parity(run_id, variable):
    """The statements that make a pv or demand frame prove, inside the load's own transaction, that it is the net frame's twin: the same column order and length, and the same counts of
    units, hourly units and blank units. Nothing for net, which is what the others are compared with."""
    if variable == "net":
        return ""
    return db.bind(
        "DO $parity$ DECLARE n integer; BEGIN\n"
        "  IF NOT EXISTS (SELECT 1 FROM pub.frames a JOIN pub.frames b ON b.run_id = a.run_id AND b.variable = 'net' WHERE a.run_id = %(run)s AND a.variable = %(variable)s\n"
        "                  AND a.column_order = b.column_order AND length(a.frame) = length(b.frame)) THEN\n"
        "    RAISE EXCEPTION %(twin)s; END IF;\n"
        "  SELECT count(*) INTO n FROM metadata.build_definition v JOIN metadata.build_definition b ON b.run_id = v.run_id AND b.name = replace(v.name, %(prefix)s, 'frames_') AND b.value = v.value\n"
        "   WHERE v.run_id = %(run)s AND v.name = ANY(%(names)s);\n"
        "  IF n <> %(counts)s THEN RAISE EXCEPTION %(other)s; END IF;\n"
        "END $parity$;\n", {"run": run_id, "variable": variable, "prefix": f"frames_{variable}_", "names": [f"frames_{variable}_{c}" for c in COUNTS], "counts": len(COUNTS),
                            "twin": f"the {variable} frame is not the twin of the net frame in column order and length, or the net frame is not loaded",
                            "other": f"the {variable} frame has other counts of units, hourly or blank units than the net frame"})


def loaded(output):
    for line in output.splitlines():
        parts = line.split(TAB)
        if len(parts) == 3 and parts[0] == "loaded" and parts[1].isdigit() and parts[2].isdigit():
            return int(parts[1]), int(parts[2])
    return None


def keys_of(name, sql, params=None):
    return {k for k in apply_pub.psql(name, sql, params=params).splitlines() if k}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--export")
    ap.add_argument("--tier-notes")
    ap.add_argument("--variable", choices=station_frames.VARIABLES, default="net")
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
        if args.variable == "net" and apply_pub.psql(name, "SELECT count(*) FROM pub.frames WHERE run_id = %s AND variable <> 'net'", params=[run]).strip() != "0":
            sys.exit("refusing to remove the net frame while a pv or demand frame of the run is loaded: roll those back first")
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.frames WHERE run_id = %(run)s AND variable = %(variable)s;\n"
                                          "DELETE FROM metadata.build_definition WHERE run_id = %(run)s AND name = ANY(%(names)s);\nCOMMIT;\n", {"run": run, "variable": args.variable, "names": list(station_frames.definition_names(args.variable))}).encode())
        print(f"run {run}: the {args.variable} frame and its definitions removed")
        return 0
    if not (args.export and args.tier_notes):
        sys.exit("--export and --tier-notes are required")
    export = pathlib.Path(args.export)
    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    notes_path = pathlib.Path(args.tier_notes)
    if hashlib.sha256(notes_path.read_bytes()).hexdigest() != manifest.get("tier_notes_sha256"):
        sys.exit("stop: these tier notes are not the ones the export was built with (sha256 differs)")
    notes = sc.load_notes(notes_path)
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run]).strip() != "1":
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    roster = keys_of(name, "SELECT station_key FROM pub.station WHERE run_id = %s", [run])
    if roster != set(notes["stations"]):
        sys.exit(f"pub.station holds {len(roster)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    units = []
    for line in apply_pub.psql(name, "SELECT station_key || chr(9) || frame_col || chr(9) || coalesce(geometry->>'type', '') FROM pub.service_area WHERE run_id = %s ORDER BY frame_col", params=[run]).splitlines():
        if line:
            units.append(line.split(TAB))
    order = [u[0] for u in units]
    if [int(u[1]) for u in units] != list(range(len(units))) or set(order) != roster or len(units) != service_areas.register_count():
        sys.exit(f"pub.service_area holds {len(units)} units whose frame_col is not 0..n-1 over the register's stations: load the service areas first")
    placed = {u[0]: u[2] != "" for u in units}                        # the geometry type is empty only for a JSON null
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    field = station_frames.SERIES_FIELD[args.variable]                  # the series this frame holds: pub.station_series.net, .pv or .gross
    column = field
    have = dict(line.split(TAB) for line in apply_pub.psql(name, f"SELECT station_key || chr(9) || md5({column}) FROM pub.station_series WHERE run_id = %s", params=[run]).splitlines() if line)  # noqa: S608 (station_frames.SERIES_FIELD)
    if set(have) != {r["key"] for r in series}:
        sys.exit(f"pub.station_series holds {len(have)} stations of run {run} and the plan {len(series)}: load the series first, from the same export")
    differ = sorted(r["key"] for r in series if have[r["key"]] != hashlib.md5(r[field]).hexdigest())
    if differ:
        sys.exit(f"pub.station_series holds a different {column} series than this export for {len(differ)} stations, first {differ[0]!r}: the frame would disagree with the stored series; load the series from this export")
    frame, stats, definitions = station_frames.build(order, {r["key"]: r[field] for r in series}, placed, variable=args.variable)
    if args.variable != "net":                                         # the twin check, in memory first: the net frame from the same inputs has the same blanks in every column
        net_frame, net_stats, net_defs = station_frames.build(order, {r["key"]: r["net"] for r in series}, placed)
        if net_stats != stats or station_frames.blank_columns(net_frame, len(order)) != station_frames.blank_columns(frame, len(order)):
            sys.exit(f"stop: the {args.variable} frame and the net frame differ in their blank units, which one rule over the same units cannot produce")
        recorded = apply_pub.psql(name, "SELECT value FROM metadata.build_definition WHERE run_id = %s AND name = 'frames_sha256'", params=[run]).strip()
        if recorded != net_defs["frames_sha256"][0]:
            sys.exit("stop: the net frame loaded for this run is not the one these inputs build (frames_sha256 differs): load the pv and demand frames from the export the net frame came from")
    sha_name = "frames_sha256" if args.variable == "net" else f"frames_{args.variable}_sha256"
    print(f"run {run}: the {args.variable} frame, {len(order)} columns x 8,760 hours = {len(frame):,} bytes; {stats['hourly']} hourly units,"
          f" {stats['blank']} blank (NaN) units; sha256 {definitions[sha_name][0][:12]}")
    want = (len(frame), len(order))
    if loaded(apply_pub.psql(name, data=script(run, frame, order, definitions, commit=False, variable=args.variable).encode("utf-8"))) != want:
        sys.exit("the rehearsal did not report the frame and the column order loaded")
    print("the frame was loaded and compared inside the database (length, md5, column order), then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    if loaded(apply_pub.psql(name, data=script(run, frame, order, definitions, commit=True, variable=args.variable).encode("utf-8"))) != want:
        sys.exit("COMMITTED, but the load did not report the frame loaded: run --rollback and look")
    size = apply_pub.psql(name, "SELECT length(frame) FROM pub.frames WHERE run_id = %s AND variable = %s", params=[run, args.variable]).strip()
    if size != str(len(frame)):
        sys.exit(f"COMMITTED, but the stored frame is {size} bytes, not {len(frame)}: run --rollback and look")
    print(f"run {run}: committed the {args.variable} frame ({size} bytes) and {len(definitions)} definitions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
