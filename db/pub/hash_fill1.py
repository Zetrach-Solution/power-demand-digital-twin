#!/usr/bin/env python3
"""A fingerprint of every fill-1 table of a run, and the comparison that proves a change touched only what it was meant to.

    python db/pub/hash_fill1.py snapshot --run-id R --out before.json        # read-only: one row count and one md5 per table, plus every row's md5 for the two row-level tables
    python db/pub/hash_fill1.py compare before.json after.json               # exit 0 only if every other table is identical and the two row-level tables only gained rows

Made for the reopening of a sealed run (the Lead's conditions of 2026-11-03): before the rollback, hash every table of fill 1; after the additive writes, show every table other than
`pub.key_number` and `metadata.build_definition` hashing the same, and those two differing only by rows that were added. The proof goes in the GO request and to the Validator.

A table's hash is the md5 of its rows' md5s in sorted order, over the whole row as text (so a changed byte anywhere shows) for the rows of the run. The table list is
dt/core/seal.FILL_1_TABLES, never a caller's. The seal row itself (`run_sealed`, a build definition) is left out of the comparison: it is what a rollback removes and a reseal
puts back, and `seal_run.py` runs the comparison between the two, with the run unsealed. Reads only (a read-only session), and refuses any container not named pgdt_pub*.
"""
import argparse
import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import apply_pub  # noqa: E402

from dt import db  # noqa: E402
from dt.core import seal  # noqa: E402
from dt.publish import build_record  # noqa: E402

ROW_LEVEL = {"pub.key_number": "key", "metadata.build_definition": "name"}        # the only tables that may gain rows, and the column that names a row
MAY_CHANGE = ("pub.product_copy",)        # the one table a reopening may name as expected to change: the product text is reloaded from the copy files (the Lead, 2026-11-04). Nothing else may be named.
RUN_ID = seal.RUN_ID


BUILD_INFO = "metadata.build_info"
BUILD_INFO_MOVES = "key_numbers_sha256"        # the one column of one table that may change (the Lead's ruling of 2026-11-03): it follows the key-number file, option (c). Nothing else is allowed to.


def table_sql(table, run):
    row = f"(to_jsonb(t) - '{BUILD_INFO_MOVES}')::text" if table == BUILD_INFO else "t::text"
    return db.bind(f"SELECT count(*) || chr(9) || coalesce(md5(string_agg(md5({row}), '' ORDER BY md5({row}))), '') FROM {table} t "  # noqa: S608 (seal.FILL_1_TABLES; row from BUILD_INFO_MOVES)
                   "WHERE t.run_id = %s", [run])


def build_info_sha_sql(run):
    return db.bind(f"SELECT t.{BUILD_INFO_MOVES} FROM {BUILD_INFO} t WHERE t.run_id = %s ORDER BY 1", [run])  # noqa: S608 (BUILD_INFO, BUILD_INFO_MOVES)


def rows_sql(table, run):
    """One line per row: its md5 and its name. A key number's md5 is over (key, value, unit) only: its file_sha256 is provenance (which file the rows came from), moves for every
    row when the file changes, and is proved separately (`key_shas`)."""
    digest = "md5(t.key || chr(9) || t.value || chr(9) || coalesce(t.unit, ''))" if table == "pub.key_number" else "md5(t::text)"
    return db.bind(f"SELECT {digest} || chr(9) || t.{ROW_LEVEL[table]} FROM {table} t WHERE t.run_id = %s ORDER BY 1", [run])  # noqa: S608 (ROW_LEVEL; digest one of two fixed expressions)


def key_shas_sql(run):
    return db.bind("SELECT DISTINCT t.file_sha256 FROM pub.key_number t WHERE t.run_id = %s ORDER BY 1", [run])


def key_file_sha(path):
    """The digest the loader stores in every key-number row: sha256 of the file with CRLF read as LF."""
    return hashlib.sha256(build_record.content_bytes(pathlib.Path(path).read_bytes(), "lf")).hexdigest()


def snapshot(name, run, read=None):
    read = read or (lambda sql: apply_pub.psql(name, sql, read_only=True))
    out = {"run_id": run, "tables": {}, "rows": {}}
    for table in seal.FILL_1_TABLES:
        count, digest = read(table_sql(table, run)).strip().split("\t")
        out["tables"][table] = {"rows": int(count), "md5": digest}
        if table in ROW_LEVEL:
            out["rows"][table] = [x for x in read(rows_sql(table, run)).splitlines() if x]        # "md5<TAB>name"
    out["build_info_shas"] = sorted(x for x in read(build_info_sha_sql(run)).splitlines() if x)
    out["key_shas"] = sorted(x for x in read(key_shas_sql(run)).splitlines() if x)
    return out


def compare(before, after, added_keys=None, key_sha=None, expect_changed=()):
    """[problem, ...]: empty when the change is the additive one the Lead allowed. A table other than the two row-level ones must have the same rows and the same md5; those two must
    hold every row they held before (nothing removed or changed), and the rows they gained are counted.

    The key numbers are compared on (key, value, unit): `file_sha256` moves for every row when the file changes (the Lead's ruling of 2026-11-03, option c). Given `added_keys`, the
    rows gained must be exactly those keys; given `key_sha`, `file_sha256` must be one value after, and that one. Both are given by seal_run.py, so they cannot be left out.

    `expect_changed` names tables whose content is expected to differ (only those in MAY_CHANGE; any other name is refused): they are left out of the identical-table check and
    reported by `changed_tables`. Every table not named, and not one of the two row-level ones, must still hash the same."""
    unknown = sorted(set(expect_changed) - set(MAY_CHANGE))
    if unknown:
        raise ValueError(f"only {MAY_CHANGE} may be expected to change, not {unknown}")
    problems = []
    if before.get("run_id") != after.get("run_id"):
        problems.append(f"the snapshots are of different runs: {before.get('run_id')!r} and {after.get('run_id')!r}")
    for table in seal.FILL_1_TABLES:
        b, a = before["tables"].get(table), after["tables"].get(table)
        if b is None or a is None:
            problems.append(f"{table}: missing from a snapshot")
        elif table not in ROW_LEVEL and table not in expect_changed and b != a:
            problems.append(f"{table}: changed ({b['rows']} rows md5 {b['md5'][:8]} before, {a['rows']} rows md5 {a['md5'][:8]} after)")
    for table in ROW_LEVEL:
        gone = {r for r in set(before["rows"].get(table, [])) - set(after["rows"].get(table, [])) if r.split(chr(9), 1)[1] != seal.SEAL_NAME}             # a row is its md5 and its name; a changed row is a removed one and an added one
        if gone:
            problems.append(f"{table}: {len(gone)} row(s) of the first snapshot are not in the second (removed or changed)")
    if added_keys is not None:
        got = set(added(before, after)["pub.key_number"])
        if got != set(added_keys):
            problems.append(f"pub.key_number: the added keys are {sorted(got)}, not the {sorted(set(added_keys))} that were named")
    if key_sha is not None:
        old, new = before.get("build_info_shas"), after.get("build_info_shas")
        if not old or len(old) != 1:
            problems.append(f"{BUILD_INFO}.{BUILD_INFO_MOVES}: the first snapshot holds {old}, not the one digest the sealed run recorded")
        if new != [key_sha]:
            problems.append(f"{BUILD_INFO}.{BUILD_INFO_MOVES} is {new} after, not the one value {key_sha} (the committed docs/key_numbers.json, as every pub.key_number row carries); "
                            "it is the only column of build_info allowed to move, and only to that value")
    if key_sha is not None and after.get("key_shas") != [key_sha]:
        problems.append(f"pub.key_number: file_sha256 is {after.get('key_shas')} after, not the one value {key_sha} (the committed docs/key_numbers.json)")
    return problems


def changed_tables(before, after, expect_changed=()):
    """The tables named as expected to change that did change, as 'table: n rows before, m after'."""
    return [f"{t}: {before['tables'][t]['rows']} rows before, {after['tables'][t]['rows']} after" for t in expect_changed if before["tables"][t] != after["tables"][t]]


def added(before, after):
    """{table: sorted names of the rows the second snapshot has and the first does not}."""
    return {t: sorted(n for n in (r.split(chr(9), 1)[1] for r in set(after["rows"][t]) - set(before["rows"][t])) if n != seal.SEAL_NAME) for t in ROW_LEVEL}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--run-id", required=True)
    s.add_argument("--out", required=True)
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--added-keys", help="comma-separated: the key numbers the change adds ('none' for no key number); required")
    c.add_argument("--key-file", help="docs/key_numbers.json: file_sha256 must be one value, the digest of this file; required")
    c.add_argument("--expect-changed", default="", help=f"comma-separated tables expected to differ; only {', '.join(MAY_CHANGE)} may be named")
    args = ap.parse_args(argv)
    if args.command == "snapshot":
        if not RUN_ID.fullmatch(args.run_id):
            sys.exit(f"refusing run id {args.run_id!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
        snap = snapshot(apply_pub.container(), args.run_id)
        pathlib.Path(args.out).write_text(json.dumps(snap, indent=1, sort_keys=True), encoding="utf-8")
        print(f"wrote {args.out}: {len(snap['tables'])} tables of run {args.run_id}, " + ", ".join(f"{t} {snap['tables'][t]['rows']} rows" for t in ROW_LEVEL))
        return 0
    before, after = (json.loads(pathlib.Path(p).read_text(encoding="utf-8")) for p in (args.before, args.after))
    if not args.added_keys or not args.key_file:
        sys.exit("compare needs --added-keys and --key-file: the key numbers are proved by name and by the file's digest")
    expect = [t for t in args.expect_changed.split(",") if t]
    if set(expect) - set(MAY_CHANGE):
        sys.exit(f"only {MAY_CHANGE} may be expected to change, not {sorted(set(expect) - set(MAY_CHANGE))}")
    problems = compare(before, after, [] if args.added_keys == "none" else args.added_keys.split(","), key_file_sha(args.key_file), expect)
    if problems:
        print("NOT THE ADDITIVE CHANGE:\n  " + "\n  ".join(problems))
        return 1
    gained = added(before, after)
    print(f"OK: {len(seal.FILL_1_TABLES) - len(ROW_LEVEL)} tables identical; " + "; ".join(f"{t} gained {len(n)}: {', '.join(n) or 'none'}" for t, n in gained.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
