#!/usr/bin/env python3
"""Fill pub.key_number from docs/key_numbers.json, the one source of published figures.

    python db/pub/load_key_numbers.py --run-id R                      # dry run: the whole load in a transaction that is rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_key_numbers.py --run-id R --apply
    ALLOW_DB_WRITE=1 python db/pub/load_key_numbers.py --run-id R --rollback

The file is flattened the way db/pub/restore_check.py flattens it (dotted keys; keys that start with an underscore are provenance and are left out). Only the keys in
KEY_NUMBERS_PUBLISHED (dt/core/disclosure_rules.py) are loaded, because the member role reads the table; the keys in KEY_NUMBERS_HELD_BACK are not, and a key in neither list stops
the load. Each loaded leaf is stored as its
text, with the sha256 of the file in every row. Nothing is computed or typed here: a published leaf that is not a number or a boolean stops the load, and so does a text leaf. Before it writes, and stopping
on any of it: the run is not in metadata.build_info; a key of the run in pub.key_number that the file does not have. The load is one transaction and ends with the comparison that
restore_check.py makes on a restored copy (every published key is stored, equal by value, and nothing else is), run on what was read back inside the same transaction before it ends: in the dry run and
in the rehearsal that precedes --apply, a difference stops the load with nothing written. After the commit, --apply reads the committed table once more; a difference there stops with a
message to run --rollback (the transaction is already committed). The dry run always rolls back. Free text goes as COPY blocks. It refuses any container not named pgdt_pub*.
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
import restore_check  # noqa: E402

from dt import db  # noqa: E402
from dt.core import disclosure_rules  # noqa: E402
from dt.publish import build_record  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEY_NUMBERS = HERE.parents[1] / "docs" / "key_numbers.json"
TAB = chr(9)


def rows_of(path):
    """([{key, value, unit, file_sha256}], flat) from the file. The value is the leaf's text: an int or a string as it is, a float in the shortest text that reads back, a boolean as Python prints it."""
    raw = pathlib.Path(path).read_bytes()
    everything = restore_check.flatten(json.loads(raw.decode("utf-8")))
    unlisted = sorted(k for k in everything if not disclosure_rules.key_number_listed(k, disclosure_rules.KEY_NUMBERS_PUBLISHED + disclosure_rules.KEY_NUMBERS_HELD_BACK))
    if unlisted:
        sys.exit(f"stop: {len(unlisted)} keys of the file are in neither KEY_NUMBERS_PUBLISHED nor KEY_NUMBERS_HELD_BACK (dt/core/disclosure_rules.py), first {unlisted[0]!r}: rule on them first")
    flat = {k: v for k, v in everything.items() if disclosure_rules.key_number_listed(k, disclosure_rules.KEY_NUMBERS_PUBLISHED)}
    sha = hashlib.sha256(build_record.content_bytes(raw, "lf")).hexdigest()           # CRLF read as LF: the committed blob's digest on any checkout
    rows = []
    for key, v in sorted(flat.items(), key=lambda kv: kv[0].encode("utf-8")):
        if v is None or not isinstance(v, (int, float, str, bool)):
            sys.exit(f"stop: key number {key!r} is {v!r}, which is not a number or a boolean")
        if isinstance(v, str):
            sys.exit(f"stop: key number {key!r} is text; only numbers and booleans are published as key numbers (hold the key back in KEY_NUMBERS_HELD_BACK)")
        text = repr(v) if isinstance(v, float) else str(v)                 # a boolean as Python prints it: restore_check compares booleans that way
        if any(c in key + text for c in (chr(9), chr(10), chr(13))):
            sys.exit(f"stop: key number {key!r} holds a tab or a line break, which the read-back lines cannot carry")
        rows.append({"key": key, "value": text, "unit": None, "file_sha256": sha})
    if not rows:
        sys.exit("stop: docs/key_numbers.json holds no key number")
    return rows, flat


def script(run_id, rows, commit):
    columns = ("key", "value", "unit", "file_sha256")
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
        "CREATE TEMP TABLE kn_in (key text PRIMARY KEY, value text NOT NULL, unit text, file_sha256 text NOT NULL) ON COMMIT DROP;\n"
        "COPY kn_in (key, value, unit, file_sha256) FROM STDIN;\n", roster_loader.copy_block(rows, columns), "\\.\n",
        db.bind("INSERT INTO pub.key_number (run_id, key, value, unit, file_sha256) SELECT %s, key, value, unit, file_sha256 FROM kn_in\n"
                " ON CONFLICT (run_id, key) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit, file_sha256 = EXCLUDED.file_sha256;\n", [run_id]),
        readback_sql(run_id), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def readback_sql(run_id):
    return db.bind("SELECT 'stored' || chr(9) || key || chr(9) || value || chr(9) || file_sha256 FROM pub.key_number WHERE run_id = %s ORDER BY key COLLATE \"C\";\n", [run_id])


def stored_of(output):
    """({key: value}, {sha256 values}) from the `stored` lines."""
    stored, shas = {}, set()
    for line in output.splitlines():
        parts = line.split(TAB)
        if len(parts) == 4 and parts[0] == "stored":
            stored[parts[1]] = parts[2]
            shas.add(parts[3])
    return stored, shas


def problems(flat, rows, stored, shas):
    """Sentences on every way the stored rows differ from the file (empty when the comparison of restore_check.py finds nothing)."""
    missing, differing, extra = restore_check.compare(flat, stored)
    out = [f"stored but not in the file: {k}" for k in extra[:5]] + [f"not stored: {k}" for k in missing[:5]] + [f"differs: {k}" for k in differing[:5]]
    if shas != {rows[0]["file_sha256"]}:
        out.append("the stored file hashes are not the file's")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--key-numbers", default=str(KEY_NUMBERS))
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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.key_number WHERE run_id = %s;\nCOMMIT;\n", [run]).encode())
        print(f"run {run}: the key numbers removed")
        return 0
    rows, flat = rows_of(args.key_numbers)
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run]).strip() != "1":
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    keys = {r["key"] for r in rows}
    stray = sorted({k for k in apply_pub.psql(name, "SELECT key FROM pub.key_number WHERE run_id = %s", params=[run]).splitlines() if k} - keys)
    if stray:
        sys.exit(f"pub.key_number already holds {len(stray)} keys of this run that are not in the file, first {stray[0]!r}; remove them with --rollback first")
    found = problems(flat, rows, *stored_of(apply_pub.psql(name, data=script(run, rows, commit=False).encode("utf-8"))))
    if found:
        sys.exit("the rehearsal read back something other than the file:\n  " + "\n  ".join(found))
    print(f"run {run}: {len(rows)} key numbers from docs/key_numbers.json (sha256 {rows[0]['file_sha256'][:12]}), rehearsed and compared with the file as restore_check does, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=script(run, rows, commit=True).encode("utf-8"))
    found = problems(flat, rows, *stored_of(apply_pub.psql(name, readback_sql(run))))          # a separate read of the committed table
    if found:
        sys.exit("COMMITTED, but what was read back differs from the file: run --rollback and look:\n  " + "\n  ".join(found))
    print(f"run {run}: committed {len(rows)} key numbers, read back equal to the file")
    return 0


if __name__ == "__main__":
    sys.exit(main())
