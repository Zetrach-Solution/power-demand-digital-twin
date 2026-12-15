#!/usr/bin/env python3
"""Fill pub.station.primary_kv in the publication database from the roster's primary voltage (the loader of station search, Zetrach-Solution/power-grid-dt-history#821).

    python db/pub/load_station_primary_kv.py --run-id R --input station_primary_kv_input.jsonl              # dry run (the default): reads, checks, rehearses, writes nothing
    ALLOW_DB_WRITE=1 python db/pub/load_station_primary_kv.py --run-id R --input ... --apply               # commits, then reads the result back and checks it again
    ALLOW_DB_WRITE=1 python db/pub/load_station_primary_kv.py --run-id R --rollback                         # primary_kv back to NULL for the run, and its two definitions removed

The input is the output of db/pub/station_primary_kv_input.sql (read-only, an Operator read slot): one {"key", "pri_kv"} line per register station, pri_kv the roster's
text. The rule that turns the text into a number or a null is dt/publish/station_search.parse_primary_kv (a single whole NNkV; anything else is null).

What it checks before it writes, and stops on any of it (dt/publish/station_search.primary_kv_problems): every station of the run in pub.station has an input line and no
line is for a station that is not there; every value is a positive integer or null. The dry run then does the whole update inside a transaction that it ROLLBACKs, reads
the table back in that transaction and compares it with what the rule gives; --apply does the same and COMMITs, then reads the committed table back once more.
The run also records two definitions with the build: station_primary_kv_nulls (how many stations carry no primary voltage) and station_primary_kv_source.

Values never become SQL text: the data goes to the database as a COPY block of (key, integer), and the run id must match a strict pattern. It refuses any container that is
not named pgdt_pub* (db/pub/apply_pub.py), so it can never reach the development database. Rollback: the --rollback mode above, or  UPDATE pub.station SET primary_kv = NULL
WHERE run_id = R;  DELETE FROM metadata.build_definition WHERE run_id = R AND name IN ('station_primary_kv_nulls', 'station_primary_kv_source');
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

from dt import db  # noqa: E402
from dt.publish import station_search  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
SOURCE = "canonical.haihen_roster.pri_kv"
DEFINITIONS = ("station_primary_kv_nulls", "station_primary_kv_source")
FORBIDDEN_IN_KEY = ("\t", "\n", "\r", "\\")


def read_input(path):
    """{key: roster text or None} from the input file; stops on a malformed line, a repeated key, or a key the COPY block could not carry."""
    out = {}
    for number, line in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            key, text = row["key"], row["pri_kv"]
        except (ValueError, KeyError, TypeError):
            sys.exit(f"{path}:{number}: not a {{\"key\", \"pri_kv\"}} line")
        if not isinstance(key, str) or not key or any(c in key for c in FORBIDDEN_IN_KEY):
            sys.exit(f"{path}:{number}: key {key!r} is empty or holds a character the COPY block cannot carry")
        if text is not None and not isinstance(text, str):
            sys.exit(f"{path}:{number}: pri_kv must be the roster's text or null")
        if key in out:
            sys.exit(f"{path}:{number}: key {key!r} appears twice")
        out[key] = text
    return out


def copy_block(values):
    """The rows of the COPY text format: the key, a tab, the integer or the null marker, in byte order of the key."""
    null = chr(92) + "N"
    return "".join(key + chr(9) + (null if values[key] is None else str(values[key])) + chr(10) for key in sorted(values, key=lambda k: k.encode("utf-8")))


def update_script(run_id, values, commit):
    """One transaction: stage the values, update the run's stations, record the two definitions, read the table back, then ROLLBACK or COMMIT."""
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
        "CREATE TEMP TABLE kv_in (station_key text PRIMARY KEY, primary_kv integer) ON COMMIT DROP;\n"
        "COPY kv_in (station_key, primary_kv) FROM STDIN;\n", copy_block(values), "\\.\n",
        db.bind("UPDATE pub.station s SET primary_kv = i.primary_kv FROM kv_in i WHERE s.run_id = %(run)s AND s.station_key = i.station_key;\n"
                "INSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES "
                "(%(run)s, 'station_primary_kv_nulls', %(nulls)s, 'stations'), (%(run)s, 'station_primary_kv_source', %(source)s, '') "
                "ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n"
                "SELECT 'readback' || chr(9) || station_key || chr(9) || coalesce(primary_kv::text, 'NULL') FROM pub.station WHERE run_id = %(run)s ORDER BY station_key COLLATE \"C\";\n",
                {"run": run_id, "nulls": str(sum(1 for v in values.values() if v is None)), "source": SOURCE}),
        "COMMIT;\n" if commit else "ROLLBACK;\n"))


def rollback_script(run_id):
    return db.bind("BEGIN;\n"
                   "UPDATE pub.station SET primary_kv = NULL WHERE run_id = %(run)s;\n"
                   "DELETE FROM metadata.build_definition WHERE run_id = %(run)s AND name = ANY(%(names)s);\n"
                   "COMMIT;\n", {"run": run_id, "names": list(DEFINITIONS)})


def run_keys(name, run_id):
    return [line for line in apply_pub.psql(name, "SELECT station_key FROM pub.station WHERE run_id = %s ORDER BY station_key COLLATE \"C\"", params=[run_id]).splitlines() if line]


def read_back(output):
    """{key: int or None} from the 'readback' lines of a script's output."""
    out = {}
    for line in output.splitlines():
        if line.startswith("readback\t"):
            _, key, value = line.split("\t")
            out[key] = None if value == "NULL" else int(value)
    return out


def committed(name, run_id):
    rows = apply_pub.psql(name, "SELECT station_key || chr(9) || coalesce(primary_kv::text, 'NULL') FROM pub.station WHERE run_id = %s", params=[run_id]).splitlines()
    return {k: (None if v == "NULL" else int(v)) for k, v in (r.split("\t") for r in rows if r)}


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
    writes = args.apply or args.rollback
    if writes and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    if writes:
        apply_pub.refuse_if_sealed(args.run_id)
    name = apply_pub.container()
    if args.rollback:
        apply_pub.psql(name, data=rollback_script(args.run_id).encode("utf-8"))
        left = apply_pub.psql(name, "SELECT count(*) FROM pub.station WHERE run_id = %s AND primary_kv IS NOT NULL", params=[args.run_id]).strip()
        if left != "0":
            sys.exit(f"the rollback ran, but {left} stations of run {args.run_id} still hold a primary voltage: look before anything else is loaded")
        print(f"run {args.run_id}: primary_kv set back to NULL and its two definitions removed")
        return 0
    if not args.input:
        sys.exit("--input is required (the output of db/pub/station_primary_kv_input.sql)")
    raw = read_input(args.input)
    values = {key: station_search.parse_primary_kv(text) for key, text in raw.items()}
    keys = run_keys(name, args.run_id)
    if not keys:
        sys.exit(f"run {args.run_id} has no stations in pub.station: the station table is filled before the primary voltage")
    problems = station_search.primary_kv_problems(values, values, keys)          # values against themselves: this call checks the keys and the shape, it cannot see a value that differs from the rule (the next two calls compare with the database)
    if problems:
        sys.exit("stopped before any write:\n  " + "\n  ".join(problems))
    nulls = sum(1 for v in values.values() if v is None)
    rehearsal = read_back(apply_pub.psql(name, data=update_script(args.run_id, values, commit=False).encode("utf-8")))
    problems = station_search.primary_kv_problems(rehearsal, values, keys)
    if problems:
        sys.exit("the rehearsal read back something other than the rule gives:\n  " + "\n  ".join(problems))
    print(f"run {args.run_id}: {len(keys)} stations, {len(keys) - nulls} with a primary voltage, {nulls} without; the rehearsal (rolled back) read back exactly the rule's values")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=update_script(args.run_id, values, commit=True).encode("utf-8"))
    problems = station_search.primary_kv_problems(committed(name, args.run_id), values, keys)
    if problems:
        sys.exit("COMMITTED, but the committed table differs from the rule: run --rollback and look.\n  " + "\n  ".join(problems))
    print(f"run {args.run_id}: committed; the committed table was read back and equals the rule's values; station_primary_kv_nulls = {nulls}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
