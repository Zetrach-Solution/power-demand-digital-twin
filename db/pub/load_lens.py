#!/usr/bin/env python3
"""Fill pub.lens_unit and pub.lens_frame: the municipality and prefecture lenses, three variables each (net, pv, demand), hourly, and their build definitions.

    python db/pub/load_lens.py --run-id R --export <export folder> --tier-notes tier_notes.json --inputs lens_inputs.json --geometry lens_geometry.json     # dry run: rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_lens.py ... --apply
    ALLOW_DB_WRITE=1 python db/pub/load_lens.py --run-id R --rollback                                    # removes the run's lens rows and definitions

The rule is dt/publish/lens.py's: a lens value is an ALLOCATION of the estimated station values by public weights (households plus employees for demand, public PV capacity for PV; net is
demand minus PV), never a measurement and never a municipal statistic. Every unit with a contributing station is hourly (the project lead decided on 2026-11-13 that the lens has no
disclosure rule); a unit with no contributing station is blank. The inputs file (dt/publish/lens_inputs.py) holds the station-to-unit allocation, the weights and the names; the geometry
file (--geometry-out of the same tool) holds the polygons, which dt/publish/lens_geometry.py repairs and simplifies in one topology-preserving pass. The station series come from the export
folder (checked against its manifest by dt/publish/station_series.py) and must equal what pub.station_series holds (the md5 of each stored series is compared with the export's).

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; pub.station does not hold exactly the tier file's
stations; pub.station_series does not hold exactly the stations that have a series; an allocated station is not in the register; the inputs name no prefecture for a municipality. The load is
one transaction: the units, the frames (the municipality frames are about 31 MB each) and the definitions go in as COPY, and INSIDE the database the length and md5 of every frame and the
unit rows are compared with what was built; a difference raises and rolls back. The dry run does the same and always rolls back. It refuses any container not named pgdt_pub*.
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
from dt.publish import lens, lens_geometry, station_series  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
TAB = chr(9)
BACKSLASH = chr(92)
UNIT_COLUMNS = ("lens", "unit_index", "unit_key", "name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry")


def prepare(inputs, geometry, series_rows, register):
    """The whole load as data, without a database: {"units": [row], "frames": {(lens, variable): bytes}, "definitions": {name: (value, unit)}, "report": {...}}.
    `inputs` and `geometry` are the parsed files, `series_rows` plan()'s rows, `register` the set of register station keys."""
    keys = {r["key"] for r in series_rows}
    series = {r["key"]: {"net": r["net"], "gross": r["gross"], "pv": r["pv"]} for r in series_rows}
    # An allocated station whose key is not a register key (the allocation is on the grid crosswalk's basis, not the published one) is not a reason to stop: it carries no series, its weight lowers
    # the coverage of its units and counts in the unserved weight share, and lens.build records it apart (lens_unregistered_*, internal, read by no route). The Lead's ruling, 2026-11-14.
    pairs = {}
    for station, unit, n, w_demand, w_pv in inputs["pairs"]:
        pairs.setdefault(station, {})[unit] = (n, w_demand, w_pv)
    municipalities = [u["key"] for u in inputs["units"]]
    prefecture_of = {u["key"]: u["pref_code"] for u in inputs["units"]}
    built = lens.build(sorted(keys), series, pairs, municipalities, prefecture_of, register=register)
    shapes, report = lens_geometry.build(geometry["municipality"], municipalities)
    pref_codes = built["prefecture"]["units"]
    pref_names = {p["code"]: p["name_ja"] for p in inputs["prefectures"]}
    if set(pref_codes) - set(pref_names):
        lens.stop("a prefecture code has no name in the inputs")
    pref_shapes, pref_report = lens_geometry.build({k: v for k, v in geometry["prefecture"].items() if k in pref_codes}, pref_codes)
    rows = []
    name_of = {u["key"]: u["name_ja"] for u in inputs["units"]}
    for i, u in enumerate(municipalities):
        rows.append({"lens": "municipality", "unit_index": i, "unit_key": u, "name_ja": name_of[u], "parent": prefecture_of[u], "grain": built["municipality"]["grain"][i],
                     "coverage_demand": built["municipality"]["coverage"]["demand"][i], "coverage_pv": built["municipality"]["coverage"]["pv"][i],
                     "centre_lon": (shapes[u]["centre"] or [None, None])[0], "centre_lat": (shapes[u]["centre"] or [None, None])[1],
                     "geometry": json.dumps(shapes[u]["geometry"], separators=(",", ":")) if shapes[u]["geometry"] else None})
    for i, p in enumerate(pref_codes):
        rows.append({"lens": "prefecture", "unit_index": i, "unit_key": p, "name_ja": pref_names[p], "parent": None, "grain": built["prefecture"]["grain"][i],
                     "coverage_demand": built["prefecture"]["coverage"]["demand"][i], "coverage_pv": built["prefecture"]["coverage"]["pv"][i],
                     "centre_lon": (pref_shapes[p]["centre"] or [None, None])[0], "centre_lat": (pref_shapes[p]["centre"] or [None, None])[1],
                     "geometry": json.dumps(pref_shapes[p]["geometry"], separators=(",", ":")) if pref_shapes[p]["geometry"] else None})
    frames = {(name, v): built[name]["frames"][v] for name in lens.LENSES for v in lens.VARIABLES}
    definitions = dict(built["definitions"])
    definitions["lens_municipality_polygons"] = (str(report["with_polygon"]), "units")
    definitions["lens_municipality_polygon_vertices"] = (str(report["vertices_total"]), "vertices")
    definitions["lens_prefecture_polygons"] = (str(pref_report["with_polygon"]), "units")
    if set(definitions) | {"lens_inputs_sha256"} != set(definition_names()):
        lens.stop("the build's definitions are not the names the loader removes on rollback")
    return {"units": rows, "frames": frames, "definitions": definitions, "report": {"stats": built["stats"], "municipality_geometry": report, "prefecture_geometry": pref_report,
                                                                                      "residual": built["residual"], "unserved": built["unserved"], "unregistered": built["unregistered"]}}


def definition_names():
    return tuple(lens.definition_names()) + ("lens_municipality_polygons", "lens_municipality_polygon_vertices", "lens_prefecture_polygons", "lens_inputs_sha256")


def script(run_id, prepared, commit):
    """One transaction: units, frames and definitions through COPY into temp tables, then inserted, then compared inside the database with what was built."""
    frames, units, defs = prepared["frames"], prepared["units"], prepared["definitions"]
    out = ["BEGIN;\nSET LOCAL statement_timeout = '15min';\n",
           "CREATE TEMP TABLE lu_in (lens text, unit_index integer, unit_key text, name_ja text, parent text, grain text, coverage_demand real, coverage_pv real,"
           " centre_lon double precision, centre_lat double precision, geometry jsonb) ON COMMIT DROP;\n",
           "CREATE TEMP TABLE lf_in (lens text, variable text, frame bytea NOT NULL) ON COMMIT DROP;\n",
           "CREATE TEMP TABLE ld_in (name text PRIMARY KEY, value text NOT NULL, unit text) ON COMMIT DROP;\n",
           "COPY lu_in (" + ", ".join(UNIT_COLUMNS) + ") FROM STDIN;\n" + roster_loader.copy_block(units, UNIT_COLUMNS) + BACKSLASH + ".\n",
           "COPY lf_in (lens, variable, frame) FROM STDIN;\n"]
    for (name, variable), frame in sorted(frames.items()):
        out.append(name + TAB + variable + TAB + BACKSLASH * 2 + "x" + frame.hex() + "\n")
    out.append(BACKSLASH + ".\n")
    rows = [{"name": n, "value": v, "unit": u or None} for n, (v, u) in sorted(defs.items())]
    out.append("COPY ld_in (name, value, unit) FROM STDIN;\n" + roster_loader.copy_block(rows, ("name", "value", "unit")) + BACKSLASH + ".\n")
    out.append(db.bind(f"INSERT INTO pub.lens_unit (run_id, {', '.join(UNIT_COLUMNS)}) SELECT %(run)s, {', '.join(UNIT_COLUMNS)} FROM lu_in;\n"  # noqa: S608 (UNIT_COLUMNS)
                       "INSERT INTO pub.lens_frame (run_id, lens, variable, frame) SELECT %(run)s, lens, variable, frame FROM lf_in;\n"
                       "INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT %(run)s, name, value, unit FROM ld_in\n"
                       " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n", {"run": run_id}))
    expected = db.sql.SQL(", ").join(db.sql.SQL("({}, {}, {}, {})").format(n, v, len(f), hashlib.md5(f).hexdigest()) for (n, v), f in sorted(frames.items()))
    out.append(db.bind(db.sql.SQL(
        "DO $check$ DECLARE n integer; BEGIN\n"
        "  SELECT count(*) INTO n FROM (VALUES {expected}) e(lens, variable, len, md5) JOIN pub.lens_frame p ON p.run_id = {run} AND p.lens = e.lens AND p.variable = e.variable\n"
        "   WHERE length(p.frame) = e.len AND md5(p.frame) = e.md5;\n"
        "  IF n <> {frames} THEN RAISE EXCEPTION 'a lens frame read back differs from the build'; END IF;\n"
        "  SELECT count(*) INTO n FROM lu_in i JOIN pub.lens_unit u ON u.run_id = {run} AND u.lens = i.lens AND u.unit_index = i.unit_index AND u.unit_key = i.unit_key\n"
        "   AND u.grain IS NOT DISTINCT FROM i.grain AND u.coverage_demand IS NOT DISTINCT FROM i.coverage_demand AND u.coverage_pv IS NOT DISTINCT FROM i.coverage_pv\n"
        "   AND u.geometry IS NOT DISTINCT FROM i.geometry;\n"
        "  IF n <> {units} OR (SELECT count(*) FROM pub.lens_unit WHERE run_id = {run}) <> {units} THEN RAISE EXCEPTION 'the lens units read back differ from the build'; END IF;\n"
        "  SELECT count(*) INTO n FROM ld_in i JOIN metadata.build_definition d ON d.run_id = {run} AND d.name = i.name AND d.value = i.value AND d.unit IS NOT DISTINCT FROM i.unit;\n"
        "  IF n <> (SELECT count(*) FROM ld_in) THEN RAISE EXCEPTION 'the build definitions read back differ'; END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || (SELECT count(*) FROM pub.lens_unit WHERE run_id = {run}) || chr(9) || (SELECT count(*) FROM pub.lens_frame WHERE run_id = {run});\n"
    ).format(expected=expected, run=run_id, frames=len(frames), units=len(units))))
    return "".join(out) + ("COMMIT;\n" if commit else "ROLLBACK;\n")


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
    ap.add_argument("--inputs")
    ap.add_argument("--geometry")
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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.lens_frame WHERE run_id = %(run)s;\nDELETE FROM pub.lens_unit WHERE run_id = %(run)s;\n"
                                          "DELETE FROM metadata.build_definition WHERE run_id = %(run)s AND name = ANY(%(names)s);\nCOMMIT;\n", {"run": run, "names": list(definition_names())}).encode())
        print(f"run {run}: the lens units, frames and definitions removed")
        return 0
    if not (args.export and args.tier_notes and args.inputs and args.geometry):
        sys.exit("--export, --tier-notes, --inputs and --geometry are required")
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
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    stored = {}
    for line in apply_pub.psql(name, "SELECT station_key || chr(9) || md5(gross) || chr(9) || md5(pv) || chr(9) || md5(net) FROM pub.station_series WHERE run_id = %s", params=[run]).splitlines():
        if line:
            k, *m = line.split(TAB)
            stored[k] = m
    if set(stored) != {r["key"] for r in series}:
        sys.exit(f"pub.station_series holds {len(stored)} stations of run {run} and the plan {len(series)}: load the series first, from the same export")
    differ = sorted(r["key"] for r in series if stored[r["key"]] != [hashlib.md5(r[f]).hexdigest() for f in ("gross", "pv", "net")])
    if differ:
        sys.exit(f"pub.station_series holds other series than this export for {len(differ)} stations, first {differ[0]!r}: load the series from this export")
    inputs_bytes = pathlib.Path(args.inputs).read_bytes()
    inputs = json.loads(inputs_bytes.decode("utf-8"))
    geometry = json.loads(pathlib.Path(args.geometry).read_bytes().decode("utf-8"))
    prepared = prepare(inputs, geometry, series, roster)
    prepared["definitions"]["lens_inputs_sha256"] = (hashlib.sha256(inputs_bytes).hexdigest(), "sha256")
    rep = prepared["report"]
    print(f"run {run}: {len(prepared['units'])} units, {len(prepared['frames'])} frames ({sum(len(f) for f in prepared['frames'].values()):,} bytes); residual {rep['residual']['stations']} stations, "
          f"{rep['unserved']['stations'] and len(rep['unserved']['stations'])} allocated stations without a series, {len(rep['unregistered']['stations'])} allocated stations not in the register (allocation basis, internal); without polygon: {len(rep['municipality_geometry']['without_polygon'])} municipalities; inputs sha256 {hashlib.sha256(inputs_bytes).hexdigest()[:12]}")
    d = prepared["definitions"]
    print(f"coverage level {d['lens_coverage_min_share'][0]} touches {d['lens_municipality_under_coverage_min'][0]} of {d['lens_municipality_units'][0]} municipalities and "
          f"{d['lens_prefecture_under_coverage_min'][0]} of {d['lens_prefecture_units'][0]} prefectures (a recorded choice, not a filter: the values are served whole)")
    want = (len(prepared["units"]), len(prepared["frames"]))
    if loaded(apply_pub.psql(name, data=script(run, prepared, commit=False).encode("utf-8"))) != want:
        sys.exit("the rehearsal did not report the units and frames loaded")
    print("the lens was loaded and compared inside the database (length and md5 of every frame, the unit rows, the definitions), then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    if loaded(apply_pub.psql(name, data=script(run, prepared, commit=True).encode("utf-8"))) != want:
        sys.exit("COMMITTED, but the load did not report the units and frames loaded: run --rollback and look")
    print(f"run {run}: committed {want[0]} units, {want[1]} frames and {len(prepared['definitions'])} definitions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
