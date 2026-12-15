#!/usr/bin/env python3
"""Fill the findings: pub.finding (built on the member set) and pub_internal.finding (built on the strict set), three rows each: opening_finding, peak_finder, share_below_zero.

    python db/pub/load_findings.py --run-id R --export <export folder> --tier-notes tier_notes.json             # dry run: the bodies built, both tables loaded and read back, then rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_findings.py ... --apply                                           # commits, then reads the committed rows back and compares them with the rule
    ALLOW_DB_WRITE=1 python db/pub/load_findings.py --run-id R --rollback                                # removes the run's three findings from both tables

The rules are dt/publish/findings.py's (the Validator's note, sections 0 and 2). Nothing is typed here: the station sets, the area (the utility) come from the roster in
the database; the areas' order from pub.area (north to south, then utility in byte order); the series from the export's files (the stored float16 values); and the margin and the
two `agreed` flags from the run's named build definitions (opening_finding_margin_pp, opening_finding_agreed, share_below_zero_rule_agreed), which the build records with the run.
A build that lacks one stops the load. There is no minimum group size and no capacity gate (the project lead, 2026-11-13).

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; the roster is not the tier file's stations;
pub.station_series does not hold exactly the planned stations; a definition is missing or not of its kind; a member body holds a key only the strict side may carry (dt.api.disclose.MEMBER_HIDDEN, the strict-only
`reason`, or any key containing 'strict' or 'tier'). The bodies are written as jsonb in one transaction per table; the committed rows are then read back and parsed, and
compared with the bodies the rule gives from the files (not with what was sent): a difference stops the load, and after a commit the stop says that the rows are committed and that
--rollback removes them. It refuses any container not named pgdt_pub*.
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
from dt.api import disclose  # noqa: E402
from dt.publish import findings, station_series  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEYS = ("opening_finding", "peak_finder", "share_below_zero")
TABLES = (("member", "pub.finding"), ("internal", "pub_internal.finding"))
STRICT_ONLY = frozenset({"reason"})      # keys only the strict (internal) finding carries; decision 0038 widened MEMBER_HIDDEN, not this list
DEFINITIONS = ("opening_finding_margin_pp", "opening_finding_agreed", "share_below_zero_rule_agreed")


def parse_definitions(text):
    """The run's definitions from `name<TAB>value` lines: the margin a number from 0 to 100 and the two flags 0 or 1."""
    got = dict(line.split(chr(9), 1) for line in text.splitlines() if chr(9) in line)
    missing = [n for n in DEFINITIONS if n not in got]
    if missing:
        raise findings.FindingStop(f"stop: the run records no {', '.join(missing)}: a named build definition, load the build record (and the frames) first")
    try:
        out = {"margin_pp": float(got["opening_finding_margin_pp"])}
    except ValueError as e:
        raise findings.FindingStop(f"stop: a build definition is not a number: {e}") from None
    out["margin_pp"] = int(out["margin_pp"]) if out["margin_pp"] == int(out["margin_pp"]) else out["margin_pp"]
    for key, name in (("opening_agreed", "opening_finding_agreed"), ("share_agreed", "share_below_zero_rule_agreed")):
        if got[name] not in ("0", "1"):
            raise findings.FindingStop(f"stop: {name} must be 0 or 1, not {got[name]!r}")
        out[key] = got[name] == "1"
    return out


def leaks(body, path="body"):
    """Where a member body holds a key that only the strict side may carry."""
    found = []
    if isinstance(body, dict):
        for key, value in body.items():
            low = str(key).lower()
            if key in disclose.MEMBER_HIDDEN or key in STRICT_ONLY or "strict" in low or "tier" in low:
                found.append(f"{path}.{key}")
            found += leaks(value, f"{path}.{key}")
    elif isinstance(body, list):
        for i, item in enumerate(body):
            found += leaks(item, f"{path}[{i}]")
    return found


def entries_of(stations, audience):
    """The finding entries of one audience's set: {key, area, values} with the values the stored float16 net as float64."""
    flag = "member" if audience == "member" else "strict"
    return [{"key": s["key"], "area": s["area"], "values": np.frombuffer(s["net"], dtype="<f2").astype(np.float64)} for s in stations if s[flag]]


def build_bodies(stations, area_order, d, register_count, build_id):
    """{audience: {key: body}} for both audiences."""
    out = {}
    for audience, _ in TABLES:
        entries = entries_of(stations, audience)
        out[audience] = {
            "opening_finding": findings.opening_finding(entries, area_order, margin_pp=d["margin_pp"], agreed=d["opening_agreed"], build_id=build_id),
            "peak_finder": findings.peak_finder(entries, build_id=build_id),
            "share_below_zero": findings.share_below_zero(entries, area_order, register_count=register_count, agreed=d["share_agreed"], build_id=build_id)}
    return out


def as_json(body):
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def table_script(run_id, table, bodies, commit):
    rows = [{"key": k, "body": as_json(bodies[k])} for k in KEYS]
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE fd_in (key text PRIMARY KEY, body jsonb) ON COMMIT DROP;\n"
        "COPY fd_in (key, body) FROM STDIN;\n", roster_loader.copy_block(rows, ("key", "body")), "\\.\n",
        db.bind(f"INSERT INTO {table} (run_id, key, body) SELECT %(run)s, key, body FROM fd_in ON CONFLICT (run_id, key) DO UPDATE SET body = EXCLUDED.body;\n"  # noqa: S608 (TABLES)
                "DO $check$ DECLARE bad text; BEGIN\n"
                f"  SELECT string_agg(i.key, ', ') INTO bad FROM fd_in i LEFT JOIN {table} t ON t.run_id = %(run)s AND t.key = i.key WHERE t.key IS NULL OR t.body <> i.body;\n"
                "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %%', bad; END IF;\n"
                "END $check$;\n", {"run": run_id}),
        "SELECT 'loaded' || chr(9) || count(*) FROM fd_in;\n", stored_sql(run_id, table), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def stored_sql(run_id, table):
    return db.bind(f"SELECT 'stored' || chr(9) || key || chr(9) || body::text FROM {table} WHERE run_id = %s AND key = ANY(%s) ORDER BY key COLLATE \"C\";\n",  # noqa: S608 (TABLES)
                   [run_id, list(KEYS)])


def mismatches(bodies, output):
    """The keys whose stored body, parsed, is not the body the rule gives from the files (a key the output lacks counts)."""
    got = {}
    for line in output.splitlines():
        parts = line.split(chr(9), 2)
        if len(parts) == 3 and parts[0] == "stored":
            got[parts[1]] = parts[2]
    bad = []
    for k in KEYS:
        if k not in got or json.loads(got[k]) != json.loads(json.dumps(bodies[k], allow_nan=False)):                 # not as_json: the sent text is not its own reference
            bad.append(k)
    return bad


def keys_of(name, sql, params=None):
    return {k for k in apply_pub.psql(name, sql, params=params).splitlines() if k}


def read_roster(name, run):
    """[{key, area, member, strict}] from the roster the roster loader wrote."""
    text = apply_pub.psql(name, "SELECT s.station_key || chr(9) || s.utility || chr(9) || s.rank_eligible_member::int || chr(9) || i.rank_eligible_strict::int\n"
                          " FROM pub.station s JOIN pub_internal.station_internal i ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = %s", params=[run])
    out = []
    for line in text.splitlines():
        p = line.split(chr(9))
        if len(p) == 4:
            out.append({"key": p[0], "area": p[1], "member": p[2] == "1", "strict": p[3] == "1"})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--export")
    ap.add_argument("--tier-notes")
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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.finding WHERE run_id = %(run)s AND key = ANY(%(keys)s);\n"
                                          "DELETE FROM pub_internal.finding WHERE run_id = %(run)s AND key = ANY(%(keys)s);\nCOMMIT;\n", {"run": run, "keys": list(KEYS)}).encode())
        print(f"run {run}: the findings removed from both tables")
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
    roster = read_roster(name, run)
    if {r["key"] for r in roster} != set(notes["stations"]):
        sys.exit(f"the roster holds {len(roster)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    d = parse_definitions(apply_pub.psql(name, "SELECT name || chr(9) || value FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s)", params=[run, list(DEFINITIONS)]))
    area_order = [a for a in apply_pub.psql(name, "SELECT utility FROM pub.area WHERE run_id = %s ORDER BY north_south, utility COLLATE \"C\"", params=[run]).splitlines() if a]
    if not area_order:
        sys.exit(f"pub.area holds no area for run {run}: load the areas first")
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    planned = {r["key"]: r for r in series}
    if keys_of(name, "SELECT station_key FROM pub.station_series WHERE run_id = %s", [run]) != set(planned):
        sys.exit(f"pub.station_series does not hold exactly the planned stations of run {run}: load the series first, from the same export")
    stations = []
    for r in sorted(roster, key=lambda r: r["key"].encode("utf-8")):
        if r["strict"] and not r["member"]:
            sys.exit(f"stop: {r['key']} is in the strict set but not in the member set")
        if r["member"]:
            if r["key"] not in planned:
                sys.exit(f"stop: {r['key']} is in the member set and the export has no series for it")
            stations.append({**r, "net": planned[r["key"]]["net"]})
    bodies = build_bodies(stations, area_order, d, len(roster), run)
    found = leaks(bodies["member"])
    if found:
        sys.exit(f"stop: a member body holds a key only the strict side may carry: {', '.join(found[:5])}")
    for audience, table in TABLES:
        out = apply_pub.psql(name, data=table_script(run, table, bodies[audience], commit=False).encode("utf-8"))
        if f"loaded{chr(9)}{len(KEYS)}" not in out:
            sys.exit(f"the rehearsal of {table} did not report its {len(KEYS)} rows loaded")
        bad = mismatches(bodies[audience], out)
        if bad:
            sys.exit(f"the rehearsal of {table} read back something other than the rule's bodies for {', '.join(bad)}")
    opening = bodies["member"]["opening_finding"]
    print(f"run {run}: member set {opening['eligible']} stations, strict set {bodies['internal']['opening_finding']['eligible']}; opening hour {opening['hour']}, areas "
          f"{[a['area'] for a in opening['areas']]}, station {opening['station']}")
    print("both tables were loaded and read back against the rule, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    for audience, table in TABLES:
        out = apply_pub.psql(name, data=table_script(run, table, bodies[audience], commit=True).encode("utf-8"))
        if f"loaded{chr(9)}{len(KEYS)}" not in out:
            sys.exit(f"{table} did not report its {len(KEYS)} rows loaded; an earlier table may be committed: run --rollback and look")
        bad = mismatches(bodies[audience], out)
        if bad:
            sys.exit(f"{table} COMMITTED, but what the database holds differs from the rule's bodies for {', '.join(bad)}. The rows are committed: run --rollback and look")
        print(f"  {table}: {len(KEYS)} findings committed")
    print(f"run {run}: committed the findings of both tables, each read back against the rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
