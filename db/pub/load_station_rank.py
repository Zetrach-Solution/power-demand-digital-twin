#!/usr/bin/env python3
"""Fill the hourly ranks: pub.station_rank (the member set) and pub_internal.station_rank_strict (the strict set).

    python db/pub/load_station_rank.py --run-id R --export <export folder> --tier-notes tier_notes.json             # dry run: the rule checked, the first and last chunk of each table rehearsed
    ALLOW_DB_WRITE=1 python db/pub/load_station_rank.py ... --apply                                          # one transaction per chunk, each read back against the rule
    ALLOW_DB_WRITE=1 python db/pub/load_station_rank.py --run-id R --rollback                               # removes the run's ranks from both tables

The rule is dt/publish/station_rank.py's (the Validator's note, sections 0 and 1): the value ranked is the stored float16 net flow read as float64, rank 1 is the lowest value
in the station's area, competition ranking, 0 where a value is not finite, no row for a station outside the set, and rows for every area that has a station in the set.
The series come from the export's files (dt/publish/station_series.py reads and checks them); the sets and the area (the utility) come from the roster in the database
(pub.station.rank_eligible_member, pub_internal.station_internal.rank_eligible_strict), which dbt's roster build checked against the facts and the tier file.

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; pub.station does not hold exactly
the tier file's stations; pub.station_series does not hold exactly the planned stations (load the series first); a station of the strict set is not in the member set; a member
station has no series in the export; one of the tables already holds a station of the run that is not in the plan; the ranks the
rule gives differ, at 48 fixed hours, from a direct count (the number of values strictly below the station's own, plus one) made without the rule's sort. Each chunk (250 stations)
is one transaction: a COPY block into a temporary table, an upsert, and a check INSIDE the database that every row equals what was sent (it shows that the upsert ran, nothing more).
The md5 of every stored rank is then read back and compared, in Python, with the md5 of the bytes the rule gives from the files: a difference stops the load. The dry run does
this on the first and the last chunk of each table and rolls both back; in --apply the read-back follows the commit, so a stop there says that the chunks up to it are committed
and that --rollback removes them. It refuses any container not named pgdt_pub*.
Counts are printed for the Validator's check: the member and strict stations per area, and the rows each table gets (4,092 and 3,078 on the recorded data).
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

from dt import db  # noqa: E402
from dt.publish import station_card as sc  # noqa: E402
from dt.publish import station_rank, station_series  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
TABLES = (("member", "pub.station_rank"), ("strict", "pub_internal.station_rank_strict"))
REFERENCE_HOURS = tuple(range(0, 8760, 8760 // 48))[:48]


def hex_field(data):
    """A bytea value in COPY text format: the backslash of the hex prefix doubled."""
    return chr(92) * 2 + "x" + data.hex()


def chunk_script(run_id, table, rows, commit):
    """`rows`: [(station_key, rank bytes)]."""
    tab, nl = chr(9), chr(10)
    block = "".join(key + tab + hex_field(rank) + tab + hashlib.md5(rank).hexdigest() + nl for key, rank in rows)
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE rk_in (station_key text PRIMARY KEY, rank bytea, md5 text) ON COMMIT DROP;\n"
        "COPY rk_in (station_key, rank, md5) FROM STDIN;\n", block, "\\.\n",
        db.bind(f"INSERT INTO {table} (run_id, station_key, rank) SELECT %(run)s, station_key, rank FROM rk_in\n"  # noqa: S608 (TABLES)
                " ON CONFLICT (run_id, station_key) DO UPDATE SET rank = EXCLUDED.rank;\n"
                "DO $check$ DECLARE bad text; BEGIN\n"
                "  SELECT string_agg(i.station_key, ', ') INTO bad FROM rk_in i\n"
                f"   LEFT JOIN {table} t ON t.run_id = %(run)s AND t.station_key = i.station_key\n"
                "   WHERE t.station_key IS NULL OR md5(t.rank) <> i.md5;\n"
                "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %%', left(bad, 400); END IF;\n", {"run": run_id}),
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM rk_in;\n", stored_sql(run_id, table, [k for k, _ in rows]), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def stored_sql(run_id, table, keys):
    """One `stored` line per station: the md5 of the rank the table holds, read after the writes."""
    return db.bind("SELECT 'stored' || chr(9) || station_key || chr(9) || md5(rank) || chr(9) || length(rank)\n"  # noqa: S608 (TABLES)
                   f" FROM {table} WHERE run_id = %s AND station_key = ANY(%s) ORDER BY station_key COLLATE \"C\";\n", [run_id, list(keys)])


def mismatches(rows, output):
    """Stations whose stored rank is not, by md5 and length, the bytes the rule gave from the files; a station the output lacks counts."""
    got = {}
    for line in output.splitlines():
        parts = line.split(chr(9))
        if len(parts) == 4 and parts[0] == "stored":
            got[parts[1]] = parts[2:]
    return [key for key, rank in rows if got.get(key) != [hashlib.md5(rank).hexdigest(), str(len(rank))]]


def reference_problems(stations, member, strict, hours=REFERENCE_HOURS):
    """Where the ranks differ from a direct count made without the rule's sort: rank = 1 + the number of values strictly below the station's own, among the stations of the
    same set and area; 0 where the value is not finite. Checked at `hours` for every row of both tables."""
    problems = []
    for table, ranks, flag in (("member", member, "member"), ("strict", strict, "strict")):
        for area in sorted({s["area"] for s in stations}):
            group = [s for s in stations if s["area"] == area and s[flag] and s["key"] in ranks]
            if not group:
                continue
            values = np.stack([station_rank.values_of(s["net"]) for s in group])
            stored = [np.frombuffer(ranks[s["key"]], dtype="<u2") for s in group]
            for hour in hours:
                column = values[:, hour]
                for i, s in enumerate(group):
                    want = 1 + int(np.count_nonzero(column < column[i])) if np.isfinite(column[i]) else 0
                    got = int(stored[i][hour])
                    if got != want:
                        problems.append(f"{table} {s['key']} hour {hour}: rank {got}, direct count {want}")
                        if len(problems) >= 5:
                            return problems
    return problems


def chunks(rows, size):
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def keys_of(name, sql, params=None):
    return {k for k in apply_pub.psql(name, sql, params=params).splitlines() if k}


def roster_flags(name, run):
    """{key: (utility, member, strict)} from the roster dbt's roster build wrote."""
    out = {}
    text = apply_pub.psql(name, "SELECT s.station_key || chr(9) || s.utility || chr(9) || s.rank_eligible_member::int || chr(9) || i.rank_eligible_strict::int\n"
                          " FROM pub.station s JOIN pub_internal.station_internal i ON i.run_id = s.run_id AND i.station_key = s.station_key WHERE s.run_id = %s", params=[run])
    for line in text.splitlines():
        parts = line.split(chr(9))
        if len(parts) == 4:
            out[parts[0]] = (parts[1], parts[2] == "1", parts[3] == "1")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--export")
    ap.add_argument("--tier-notes")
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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.station_rank WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub_internal.station_rank_strict WHERE run_id = %(run)s;\nCOMMIT;\n", {"run": run}).encode())
        print(f"run {run}: the ranks removed from both tables")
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
    flags = roster_flags(name, run)
    if set(flags) != set(notes["stations"]):
        sys.exit(f"the roster holds {len(flags)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    planned = {r["key"]: r for r in series}
    loaded = keys_of(name, "SELECT station_key FROM pub.station_series WHERE run_id = %s", [run])
    if loaded != set(planned):
        sys.exit(f"pub.station_series holds {len(loaded)} stations of run {run} and the plan {len(planned)}: load the series first, from the same export")
    stations = []
    for key, (utility, member, strict) in sorted(flags.items(), key=lambda kv: kv[0].encode("utf-8")):
        if strict and not member:
            sys.exit(f"stop: {key} is in the strict set but not in the member set")
        if member:
            if key not in planned:
                sys.exit(f"stop: {key} is in the member set and the export has no series for it")
            stations.append({"key": key, "area": utility, "member": member, "strict": strict, "net": planned[key]["net"]})
    member, strict, facts = station_rank.plan(stations)
    problems = reference_problems(stations, member, strict)
    if problems:
        sys.exit("stop: the ranks differ from a direct count: " + "; ".join(problems))
    plan = {"member": sorted(member.items(), key=lambda kv: kv[0].encode("utf-8")), "strict": sorted(strict.items(), key=lambda kv: kv[0].encode("utf-8"))}
    for kind, table in TABLES:
        stray = sorted(keys_of(name, f"SELECT station_key FROM {table} WHERE run_id = %s", [run]) - {k for k, _ in plan[kind]})  # noqa: S608 (TABLES)
        if stray:
            sys.exit(f"{table} already holds {len(stray)} stations of this run that are not in the plan, first {stray[0]!r}; remove them with --rollback first")
    for area, c in facts["areas"].items():
        print(f"  {area}: member {c['member']}, strict {c['strict']}")
    print(f"run {run}: member rows {len(plan['member'])}, strict rows {len(plan['strict'])} (recorded data: 4,092 and 3,078)")
    for kind, table in TABLES:
        parts = chunks(plan[kind], args.chunk)
        for part in ([parts[0]] + ([parts[-1]] if len(parts) > 1 else [])) if parts else []:
            out = apply_pub.psql(name, data=chunk_script(run, table, part, commit=False).encode("utf-8"))
            if f"loaded{chr(9)}{len(part)}" not in out:
                sys.exit(f"the rehearsal of a chunk of {table} did not report its rows loaded")
            bad = mismatches(part, out)
            if bad:
                sys.exit(f"the rehearsal of {table} read back something other than the rule's bytes for {len(bad)} stations, first {bad[0]!r}")
    print("the first and last chunk of each table were loaded and read back against the rule, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    for kind, table in TABLES:
        parts = chunks(plan[kind], args.chunk)
        for number, part in enumerate(parts, 1):
            out = apply_pub.psql(name, data=chunk_script(run, table, part, commit=True).encode("utf-8"))
            if f"loaded{chr(9)}{len(part)}" not in out:
                sys.exit(f"{table} chunk {number} did not report its rows loaded; the earlier chunks are committed: run --rollback and look")
            bad = mismatches(part, out)
            if bad:
                sys.exit(f"{table} chunk {number} COMMITTED, but what the database holds differs from the rule for {len(bad)} stations, first {bad[0]!r}. "
                         f"Chunks up to it are committed: run --rollback and look")
            print(f"  {table} chunk {number} of {len(parts)}: {len(part)} stations committed")
        total = apply_pub.psql(name, f"SELECT count(*) FROM {table} WHERE run_id = %s", params=[run]).strip()  # noqa: S608 (TABLES)
        if total != str(len(plan[kind])):
            sys.exit(f"COMMITTED, but {table} holds {total} rows for {len(plan[kind])} planned: run --rollback and look")
    print(f"run {run}: committed {len(plan['member'])} member rows and {len(plan['strict'])} strict rows, each chunk read back against the rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
