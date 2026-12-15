#!/usr/bin/env python3
"""Fill the headroom tables: pub.station_headroom (reverse-flow, a row per register station), pub.headroom_load (load headroom of z1 stations with a value) and
pub.headroom_flags (the basis marker and the full reason, both kinds, a row per register station).

    python db/pub/load_headroom.py --run-id R --export <export folder> --tier-notes tier_notes.json --long-feeder station_long_feeder_input.jsonl             # dry run
    ALLOW_DB_WRITE=1 python db/pub/load_headroom.py ... --apply                                                                                             # one transaction per chunk
    ALLOW_DB_WRITE=1 python db/pub/load_headroom.py --run-id R --rollback                                                                                  # removes the run's rows from the three tables

The rule is dt/publish/headroom.py's (the Validator's headroom ruling, 2026-10-22, with the addenda): load = C - net on layer z1, reverse = C + net on every layer, the 90-percent
value floored at zero, the median, the hours below zero, the lowest hour, the sorted-hours duration curve stored as float16. C is the register's operating capacity (opcap_mva read as MW),
which the roster holds as pub.station.capacity_mw. The series come from the export's files; the layer, the capacity and the sets from the roster; the radius from the long-feeder input
(db/pub/station_long_feeder_input.sql, an Operator read); the threshold, the flagged count and the claim id from the run's named build definitions (long_feeder_radius_km, long_feeder_flagged,
headroom_claim_id, headroom_claim). `as_of` is the JST date of metadata.build_info.built_at.

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; a definition is missing; the roster is not the tier
file's stations or a station has no layer; pub.station_series does not hold exactly the planned stations; headroom.eligibility() disagrees with the roster's reverse_eligible or load_eligible for any
station; a station has no value and no member reason (the Validator: it must be zero); the long-feeder input does not hold exactly the roster's stations, was made with a threshold other than the
build's long_feeder_radius_km, or flags a number of stations other than the build's long_feeder_flagged; a table already holds a station of the run that is not in the plan. Each chunk (250
stations) is one transaction across the three tables: COPY blocks into temporary tables, upserts, and a check INSIDE the database that every row equals what was sent (it shows that the upsert ran,
nothing more). What the tables hold is then read back (the md5 of every duration curve and every other column as text) and compared in Python with the rows the rule gives from the files: a
difference stops the load, and after a commit the stop says that the chunks up to it are committed and that --rollback removes them. It refuses any container not named pgdt_pub*.
The first live run prints the counts for the Validator: stations with a reverse value (4,046 on the recorded data after the ruling of 2026-10-23), with a load value (924), the layers of the first
(924 / 569 / 2,553), the flagged stations, the covariate-less fallback stations, the stations without a value and the reasons. The flagged count here is 1,828, not the 1,832 of headroom.counts:
the roster keeps one reason per station, so the 4 fallback stations that also have a negative hour are counted as fallback only. The Validator's acceptance reconciles the two by union.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import apply_pub  # noqa: E402
import load_station_roster as roster_loader  # noqa: E402

from dt import db  # noqa: E402
from dt.publish import headroom, station_series  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
DEFINITIONS = ("long_feeder_radius_km", "long_feeder_flagged", "headroom_claim_id", "headroom_claim")
PUB_COLUMNS = ("station_key", "kind", "capacity_mw", "capacity_source", "reached90", "exceeds_capacity", "long_feeder_likely", "median", "hours_above", "lowest_hour", "lowest_value",
               "duration_curve", "member_reason", "as_of", "claim_id")
LOAD_COLUMNS = tuple(c for c in PUB_COLUMNS if c not in ("kind", "member_reason"))
FLAG_COLUMNS = ("station_key", "kind", "basis", "reason")
TABLES, MAP_NAMES = ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags"), [headroom.MAP_SCALE_NAME, headroom.GRIDLINES_NAME]
TYPES = {"capacity_mw": float, "reached90": float, "median": float, "lowest_value": float, "hours_above": int, "lowest_hour": int, "exceeds_capacity": bool, "long_feeder_likely": bool}
MEMBER_REASONS = {headroom.SERIES_SHARED: "noOwnSeries", headroom.NO_COVARIATES: "noOwnSeries", headroom.NEGATIVE_DEMAND: "negativeDemand"}      # no-covariates: the series is not one the station can stand behind


class HeadroomStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def hex_field(data):
    """A bytea value in COPY text format: the backslash of the hex prefix doubled; \\N for none."""
    return chr(92) + "N" if data is None else chr(92) * 2 + "x" + data.hex()


def parse_long_feeder(text, roster_keys, threshold, flagged):
    """{key: bool} from the input's JSON lines. Stops on a key that is not in the roster or is missing, a threshold other than the build's, or a flagged count other than the build's."""
    out, thresholds = {}, set()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            key, radius, made_with = row["key"], float(row["radius_km"]), float(row["threshold_km"])
        except (ValueError, KeyError, TypeError):
            raise HeadroomStop(f"stop: long-feeder input line {number} is not a JSON object with key, radius_km and threshold_km") from None
        if key in out:
            raise HeadroomStop(f"stop: long-feeder input repeats {key!r}")
        if not np.isfinite(radius) or radius < 0:
            raise HeadroomStop(f"stop: long-feeder input has radius {radius!r} for {key!r}")
        thresholds.add(made_with)
        out[key] = radius
    if set(out) != set(roster_keys):
        raise HeadroomStop(f"stop: the long-feeder input holds {len(out)} stations and the roster {len(roster_keys)}, or they are not the same stations")
    if thresholds != {threshold}:
        raise HeadroomStop(f"stop: the long-feeder input was made with threshold {sorted(thresholds)} km and the build records long_feeder_radius_km = {threshold:g}")
    flags = {k: r >= threshold for k, r in out.items()}
    if sum(flags.values()) != flagged:
        raise HeadroomStop(f"stop: the long-feeder input flags {sum(flags.values())} stations at {threshold:g} km and the build records long_feeder_flagged = {flagged}")
    return flags


def parse_definitions(text):
    got = dict(line.split(chr(9), 1) for line in text.splitlines() if chr(9) in line)
    missing = [n for n in DEFINITIONS if n not in got]
    if missing:
        raise HeadroomStop(f"stop: the run records no {', '.join(missing)}: named build definitions, load the build record first")
    try:
        threshold, flagged = float(got["long_feeder_radius_km"]), int(got["long_feeder_flagged"])
    except ValueError as e:
        raise HeadroomStop(f"stop: a build definition is not a number: {e}") from None
    if not got["headroom_claim_id"].strip() or not got["headroom_claim"].strip() or threshold <= 0:
        raise HeadroomStop("stop: headroom_claim_id and headroom_claim must be text and long_feeder_radius_km positive")
    return {"threshold": threshold, "flagged": flagged, "claim_id": got["headroom_claim_id"].strip()}


def series_is_own(row):
    """Whether the station's series is its own. The one place this is decided: today the tier file's state ('own', carried by the roster as series_basis); a rule that also excludes a
    series byte-identical to another station's would be added here and nowhere else (pending the Validator's ruling on the byte-identical series of 2026-10-23)."""
    return row["series_basis"] == "own"


def station_facts(row):
    """The headroom inputs of a roster row: the series is the station's own as `series_is_own` says; the fallback is the roster's reason no-covariates; the negative-demand flag is what
    the member filter dropped from an own series, the fallback aside."""
    own = series_is_own(row)
    fallback = own and row["ineligible_reason"] == "no-covariates"
    # the roster keeps one reason per station, so a fallback station that also has a negative hour shows only as a fallback (4 of the 50 on the recorded data): the reason order
    # of the ruling puts no-covariates first, so what is stored is the same either way; only the loader's own flagged count differs from the build's
    return {"series_own": own, "series_fallback": fallback, "neg_gross": own and not fallback and not row["member"]}


def plan_rows(roster, nets, long_feeder, as_of, claim_id):
    """{key: {'pub': row, 'load': row or None, 'flags': [two rows]}} for every roster station, and the counts. `nets`: key -> float16 run of bytes."""
    out, none_without_reason = {}, []
    inputs = []
    for r in sorted(roster, key=lambda r: r["key"].encode("utf-8")):
        if r["layer"] not in headroom.LAYERS:
            raise HeadroomStop(f"stop: {r['key']} has layer {r['layer']!r}, not one of {headroom.LAYERS}")
        facts = station_facts(r)
        inputs.append({"capacity": r["capacity_mw"], "layer": r["layer"], **facts})
        e = headroom.eligibility(r["capacity_mw"], r["layer"], facts["series_own"], facts["neg_gross"], facts["series_fallback"])
        if e["reverse"] != r["reverse_eligible"] or e["load"] != r["load_eligible"]:
            raise HeadroomStop(f"stop: headroom.eligibility() says reverse {e['reverse']}, load {e['load']} for {r['key']} and the roster holds reverse {r['reverse_eligible']}, load {r['load_eligible']}")
        base = {"station_key": r["key"], "capacity_mw": r["capacity_mw"], "capacity_source": r["capacity_source"], "long_feeder_likely": long_feeder[r["key"]], "as_of": as_of,
                "claim_id": claim_id}
        rows = {}
        for kind in headroom.KINDS:
            net = np.frombuffer(nets[r["key"]], dtype="<f2").astype(np.float32) if r["key"] in nets and e[kind] else None
            record, reason = headroom.build(r["capacity_mw"], r["layer"], facts["series_own"], facts["neg_gross"], net, kind, facts["series_fallback"])
            rows[kind] = (record, reason)
        record, reason = rows["reverse"]
        member_reason = None if record is not None else (MEMBER_REASONS.get(reason))
        if record is None and member_reason is None:
            none_without_reason.append(r["key"])
        pub = {**base, "kind": "reverse", "member_reason": member_reason, **value_columns(record)}
        load_record = rows["load"][0]
        load = {**base, **value_columns(load_record)} if load_record is not None else None
        flags = [{"station_key": r["key"], "kind": kind, "basis": headroom.BASIS[r["layer"]], "reason": rows[kind][1]} for kind in headroom.KINDS]
        out[r["key"]] = {"pub": pub, "load": load, "flags": flags}
    counts = headroom.counts(inputs)
    return out, counts, none_without_reason


def value_columns(record):
    if record is None:
        return {"reached90": None, "exceeds_capacity": None, "median": None, "hours_above": None, "lowest_hour": None, "lowest_value": None, "duration_curve": None}
    return {"reached90": record["reached90"], "exceeds_capacity": record["exceeds_capacity"], "median": record["median"], "hours_above": record["hours_above"],
            "lowest_hour": record["lowest_hour"], "lowest_value": record["lowest_value"], "duration_curve": np.asarray(record["duration"], dtype="<f2").tobytes()}


def copy_rows(rows, columns):
    tab, nl = chr(9), chr(10)
    out = ""
    for row in rows:
        cells = []
        for c in columns:
            v = row[c]
            if c == "duration_curve":
                cells.append(hex_field(v))
            elif c in ("reached90", "median", "lowest_value", "capacity_mw") and v is not None:
                cells.append(roster_loader.format_real(v))
            else:
                cells.append(roster_loader.copy_field(v))
        out += tab.join(cells) + nl
    return out


def chunk_script(run_id, rows, commit):
    """`rows`: the plan entries of the chunk's stations."""
    stamp = lambda row: {**row, "run_id": run_id}  # noqa: E731  (the temporary tables copy the NOT NULL of run_id, so it travels in the COPY block)
    pub = [stamp(e["pub"]) for e in rows]
    load = [stamp(e["load"]) for e in rows if e["load"] is not None]
    flags = [stamp(f) for e in rows for f in e["flags"]]
    keys = {"run": run_id, "keys": [e["pub"]["station_key"] for e in rows]}
    cols = lambda cs: ", ".join(("run_id",) + cs)  # noqa: E731
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE hp_in (LIKE pub.station_headroom) ON COMMIT DROP;\nCREATE TEMP TABLE hl_in (LIKE pub.headroom_load) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE hf_in (LIKE pub.headroom_flags) ON COMMIT DROP;\n"
        f"COPY hp_in ({cols(PUB_COLUMNS)}) FROM STDIN;\n", copy_rows(pub, ("run_id",) + PUB_COLUMNS), "\\.\n"
        f"COPY hl_in ({cols(LOAD_COLUMNS)}) FROM STDIN;\n", copy_rows(load, ("run_id",) + LOAD_COLUMNS), "\\.\n"
        f"COPY hf_in ({cols(FLAG_COLUMNS)}) FROM STDIN;\n", copy_rows(flags, ("run_id",) + FLAG_COLUMNS), "\\.\n",
        db.bind("DELETE FROM pub.station_headroom WHERE run_id = %(run)s AND station_key = ANY(%(keys)s);\n"
                "DELETE FROM pub.headroom_load WHERE run_id = %(run)s AND station_key = ANY(%(keys)s);\n"
                "DELETE FROM pub.headroom_flags WHERE run_id = %(run)s AND station_key = ANY(%(keys)s);\n", keys),
        "INSERT INTO pub.station_headroom SELECT * FROM hp_in;\nINSERT INTO pub.headroom_load SELECT * FROM hl_in;\nINSERT INTO pub.headroom_flags SELECT * FROM hf_in;\n"
        "DO $check$ DECLARE bad text; BEGIN\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM hp_in i LEFT JOIN pub.station_headroom t ON t.run_id = i.run_id AND t.station_key = i.station_key AND t.kind = i.kind\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.station_headroom differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "  SELECT string_agg(i.station_key, ', ') INTO bad FROM hl_in i LEFT JOIN pub.headroom_load t ON t.run_id = i.run_id AND t.station_key = i.station_key\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.headroom_load differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "  SELECT string_agg(i.station_key || '/' || i.kind, ', ') INTO bad FROM hf_in i LEFT JOIN pub.headroom_flags t ON t.run_id = i.run_id AND t.station_key = i.station_key AND t.kind = i.kind\n"
        "   WHERE t.station_key IS NULL OR t IS DISTINCT FROM i;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'pub.headroom_flags differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || (SELECT count(*) FROM hp_in) || chr(9) || (SELECT count(*) FROM hl_in) || chr(9) || (SELECT count(*) FROM hf_in);\n",
        stored_sql(run_id, keys["keys"]), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def stored_sql(run_id, keys):
    """`stored` lines: every column as text (the md5 of the duration curve in its place), read after the writes, one line per row of the three tables."""
    def text(c):
        return f"coalesce(md5({c}), '')" if c == "duration_curve" else f"coalesce({c}::text, '')"
    pub = " || chr(9) || ".join(text(c) for c in PUB_COLUMNS)
    load = " || chr(9) || ".join(text(c) for c in LOAD_COLUMNS)
    flags = " || chr(9) || ".join(text(c) for c in FLAG_COLUMNS)
    return db.bind(f"SELECT 'P' || chr(9) || {pub} FROM pub.station_headroom WHERE run_id = %(run)s AND station_key = ANY(%(keys)s) ORDER BY station_key COLLATE \"C\";\n"  # noqa: S608 (PUB_COLUMNS, LOAD_COLUMNS, FLAG_COLUMNS)
                   f"SELECT 'L' || chr(9) || {load} FROM pub.headroom_load WHERE run_id = %(run)s AND station_key = ANY(%(keys)s) ORDER BY station_key COLLATE \"C\";\n"
                   f"SELECT 'F' || chr(9) || {flags} FROM pub.headroom_flags WHERE run_id = %(run)s AND station_key = ANY(%(keys)s) ORDER BY station_key COLLATE \"C\", kind;\n", {"run": run_id, "keys": keys})


def same(column, text, value):
    """Whether the stored text of a column is the planned value (floats as float32, booleans as t/f)."""
    if value is None:
        return text == ""
    if column == "duration_curve":
        return text == hashlib.md5(value).hexdigest()
    kind = TYPES.get(column)
    if kind is float:
        return text != "" and np.float32(text) == np.float32(value)
    if kind is int:
        return text == str(int(value))
    if kind is bool:
        return text == ("true" if value else "false")
    return text == str(value)


def mismatches(entries, output):
    """Rows (station, table, kind) whose stored columns are not the planned ones; a row the output lacks counts."""
    got = {"P": {}, "L": {}, "F": {}}
    for line in output.splitlines():
        parts = line.split(chr(9))
        if parts and parts[0] in got:
            cols = {"P": PUB_COLUMNS, "L": LOAD_COLUMNS, "F": FLAG_COLUMNS}[parts[0]]
            if len(parts) == len(cols) + 1:
                key = (parts[1], parts[2]) if parts[0] == "F" else parts[1]
                got[parts[0]][key] = dict(zip(cols, parts[1:], strict=False))
    bad = []
    for e in entries:
        key = e["pub"]["station_key"]
        for tag, row, k in (("P", e["pub"], key), ("L", e["load"], key)) + tuple(("F", f, (key, f["kind"])) for f in e["flags"]):
            cols = {"P": PUB_COLUMNS, "L": LOAD_COLUMNS, "F": FLAG_COLUMNS}[tag]
            have = got[tag].get(k)
            if row is None:
                if have is not None:
                    bad.append(f"{key} {tag} (a row that should not exist)")
            elif have is None or not all(same(c, have[c], row[c]) for c in cols):
                bad.append(f"{key} {tag}")
    return bad


def chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


def keys_of(name, sql, params=None):
    return {k for k in apply_pub.psql(name, sql, params=params).splitlines() if k}


def read_roster(name, run):
    text = apply_pub.psql(name, "SELECT s.station_key || chr(9) || s.utility || chr(9) || coalesce(s.capacity_mw::text, '') || chr(9) || coalesce(s.capacity_source, '') || chr(9) || s.rank_eligible_member::int\n"
                          " || chr(9) || s.reverse_eligible::int || chr(9) || i.load_eligible::int || chr(9) || coalesce(i.layer, '') || chr(9) || coalesce(i.series_basis, '') || chr(9) || coalesce(i.ineligible_reason, '')\n"
                          " FROM pub.station s JOIN pub_internal.station_internal i ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = %s", params=[run])
    out = []
    for line in text.splitlines():
        p = line.split(chr(9))
        if len(p) == 10:
            out.append({"key": p[0], "area": p[1], "capacity_mw": float(p[2]) if p[2] else None, "capacity_source": p[3] or None, "member": p[4] == "1", "reverse_eligible": p[5] == "1",
                        "load_eligible": p[6] == "1", "layer": p[7] or None, "series_basis": p[8] or None, "ineligible_reason": p[9] or None})
    return out


def delete_map_definitions(run):
    return db.bind("DELETE FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s);\n", [run, MAP_NAMES])


def map_values(plan):
    """(reverse, load): the reached90 of every station of the plan, by kind. The scale comes from the first; the second is checked against it (headroom.map_definitions)."""
    return [e["pub"]["reached90"] for e in plan.values()], [e["load"]["reached90"] for e in plan.values() if e["load"] is not None]


def stored_map_definitions(name, run):
    """{name: (name, value, unit)} of the map's two definitions as the run records them."""
    out = apply_pub.psql(name, "SELECT name || chr(9) || value || chr(9) || coalesce(unit, '') FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s) "
                               'ORDER BY name COLLATE "C"', params=[run, MAP_NAMES])
    return {line.split(chr(9))[0]: tuple(line.split(chr(9))) for line in out.splitlines() if line}


def map_definitions_script(run, rows):
    """One transaction that records the map's definitions of the run. A value is a number or a comma-separated list of numbers (checked) and the unit is MW."""
    for n, v, u in rows:
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?(,[0-9]+(\.[0-9]+)?)*", v) or u != "MW":
            sys.exit(f"stop: the build definition {n} would be {v!r} {u}: not a number list in MW")
    values = db.sql.SQL(", ").join(db.sql.SQL("({}, {}, {}, {})").format(run, n, v, u) for n, v, u in rows)
    return db.bind(db.sql.SQL("BEGIN;\nINSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES {};\nCOMMIT;\n").format(values))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--export")
    ap.add_argument("--tier-notes")
    ap.add_argument("--long-feeder")
    ap.add_argument("--chunk", type=int, default=250)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = ap.parse_args(argv)
    if not RUN_ID.fullmatch(args.run_id):
        sys.exit(f"refusing run id {args.run_id!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
    if not 1 <= args.chunk <= 1000:
        sys.exit("refusing --chunk outside 1 to 1000")
    if (args.apply or args.rollback) and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    if args.apply or args.rollback:
        apply_pub.refuse_if_sealed(args.run_id)
    name, run = apply_pub.container(), args.run_id
    if args.rollback:
        apply_pub.psql(name, data="".join((db.bind("BEGIN;\nDELETE FROM pub.station_headroom WHERE run_id = %(run)s;\nDELETE FROM pub.headroom_load WHERE run_id = %(run)s;\n"
                                                   "DELETE FROM pub.headroom_flags WHERE run_id = %(run)s;\n", {"run": run}), delete_map_definitions(run), "COMMIT;\n")).encode())
        print(f"run {run}: the headroom removed from the three tables, and the map's scale and gridlines from the build definitions")
        return 0
    if not (args.export and args.tier_notes and args.long_feeder):
        sys.exit("--export, --tier-notes and --long-feeder are required")
    export = pathlib.Path(args.export)
    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    notes_path = pathlib.Path(args.tier_notes)
    if hashlib.sha256(notes_path.read_bytes()).hexdigest() != manifest.get("tier_notes_sha256"):
        sys.exit("stop: these tier notes are not the ones the export was built with (sha256 differs)")
    notes = sc.load_notes(notes_path)
    built = apply_pub.psql(name, "SELECT to_char(built_at AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD') FROM metadata.build_info WHERE run_id = %s", params=[run]).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", built):
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    d = parse_definitions(apply_pub.psql(name, "SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s)", params=[run, list(DEFINITIONS)]))
    roster = read_roster(name, run)
    if {r["key"] for r in roster} != set(notes["stations"]):
        sys.exit(f"the roster holds {len(roster)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    long_feeder = parse_long_feeder(pathlib.Path(args.long_feeder).read_text(encoding="utf-8"), [r["key"] for r in roster], d["threshold"], d["flagged"])
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    nets = {r["key"]: r["net"] for r in series}
    if keys_of(name, "SELECT station_key FROM pub.station_series WHERE run_id = %s", [run]) != set(nets):
        sys.exit(f"pub.station_series does not hold exactly the planned stations of run {run}: load the series first, from the same export")
    for r in roster:
        if r["member"] and r["reverse_eligible"] and r["key"] not in nets:
            sys.exit(f"stop: {r['key']} is reverse-eligible and the export has no series for it")
    plan, counts, none_without_reason = plan_rows(roster, nets, long_feeder, built, d["claim_id"])
    if none_without_reason:
        sys.exit(f"stop: {len(none_without_reason)} stations have no value and no member reason, first {none_without_reason[0]!r}: the Validator's ruling is that there are none")
    for table in TABLES:
        stray = sorted(keys_of(name, f"SELECT station_key FROM {table} WHERE run_id = %s", [run]) - set(plan))  # noqa: S608 (TABLES)
        if stray:
            sys.exit(f"{table} already holds {len(stray)} stations of this run that are not in the plan, first {stray[0]!r}; remove them with --rollback first")
    try:
        map_rows = headroom.map_definitions(*map_values(plan))
    except ValueError as e:
        sys.exit(f"stop: {e}")
    held = stored_map_definitions(name, run)
    for n, v, u in map_rows:
        if n in held and held[n][1:] != (v, u):
            sys.exit(f"stop: run {run} already records {n} = {held[n][1]} {held[n][2]}, and the rows to load give {v} {u}: remove it with --rollback first (a run id names one build)")
    without = sum(1 for e in plan.values() if e["pub"]["reached90"] is None)
    reasons = {}
    for e in plan.values():
        for f in e["flags"]:
            if f["reason"]:
                reasons[(f["kind"], f["reason"])] = reasons.get((f["kind"], f["reason"]), 0) + 1
    print(f"run {run}: {len(plan)} stations; with a reverse value {counts['reverse']}, with a load value {counts['load']}, reverse by layer {counts['by_layer']}, flagged {counts['flagged']}, "
          f"without a reverse value {without}; reasons {dict(sorted(reasons.items()))}; long feeder likely {sum(long_feeder.values())} at {d['threshold']:g} km; as_of {built}, claim {d['claim_id']}")
    entries = list(plan.values())
    parts = chunks(entries, args.chunk)
    for part in ([parts[0]] + ([parts[-1]] if len(parts) > 1 else [])):
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=False).encode("utf-8"))
        want = f"loaded{chr(9)}{len(part)}{chr(9)}{sum(1 for e in part if e['load'] is not None)}{chr(9)}{2 * len(part)}"
        if want not in out:
            sys.exit(f"the rehearsal of a chunk did not report its rows loaded (expected {want!r})")
        bad = mismatches(part, out)
        if bad:
            sys.exit(f"the rehearsal read back something other than the rule's rows for {len(bad)} rows, first {bad[0]!r}")
    print("the first and last chunk were loaded and read back against the rule, then rolled back")
    if not args.apply:
        print("  would record " + "; ".join(f"{n} = {v} {u}" for n, v, u in map_rows) + (" (the run already records them, equal)" if held else ""))
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    for number, part in enumerate(parts, 1):
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=True).encode("utf-8"))
        want = f"loaded{chr(9)}{len(part)}{chr(9)}{sum(1 for e in part if e['load'] is not None)}{chr(9)}{2 * len(part)}"
        if want not in out:
            sys.exit(f"chunk {number} did not report its rows loaded; the earlier chunks are committed: run --rollback and look")
        bad = mismatches(part, out)
        if bad:
            sys.exit(f"chunk {number} COMMITTED, but what the database holds differs from the rule's rows for {len(bad)} rows, first {bad[0]!r}. Chunks 1 to {number} are committed: run --rollback and look")
        print(f"  chunk {number} of {len(parts)}: {len(part)} stations committed")
    totals = [apply_pub.psql(name, f"SELECT count(*) FROM {t} WHERE run_id = %s", params=[run]).strip() for t in TABLES]  # noqa: S608 (TABLES)
    if totals != [str(len(plan)), str(counts["load"]), str(2 * len(plan))]:
        sys.exit(f"COMMITTED, but the tables hold {totals} rows for {[len(plan), counts['load'], 2 * len(plan)]} planned: run --rollback and look")
    print(f"run {run}: committed {totals[0]} station rows, {totals[1]} load rows and {totals[2]} flag rows, each chunk read back against the rule")
    missing = [r for r in map_rows if r[0] not in held]
    if missing:
        apply_pub.psql(name, data=map_definitions_script(run, missing).encode("utf-8"))
    if stored_map_definitions(name, run) != {n: (n, v, u) for n, v, u in map_rows}:
        sys.exit(f"COMMITTED, but the map's build definitions read back as something other than {map_rows}: run --rollback and look")
    print("  " + "; ".join(f"{n} = {v} {u}" for n, v, u in map_rows) + " (derived from the rows just loaded)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
