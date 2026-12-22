#!/usr/bin/env python3
"""Seal a run of the publication database, or unseal it (grid-0.5.2 fill; dt/core/seal.py says what a seal is).

    python db/pub/seal_run.py --run-id R --acceptance acceptance_R.json                    # dry run: checks the file and the database, writes nothing
    ALLOW_DB_WRITE=1 python db/pub/seal_run.py --run-id R --acceptance acceptance_R.json --apply    # writes the seal, then reads it back and checks the API would now resolve the run
    ALLOW_DB_WRITE=1 python db/pub/seal_run.py --run-id R --rollback --reason "why, with the PRs"   # removes the seal: the run is out of service again (the only way to unseal)
    ALLOW_DB_WRITE=1 python db/pub/seal_run.py --run-id R --acceptance acceptance_R.json --apply --reason "why, with the PRs"   # sealing again: the reason is required

The seal history: a rollback needs `--reason`, and writes, in the same transaction as the removal, a build definition `seal_history_<n>` that says when (UTC) and why; sealing a run
that has a history needs `--reason` too and records it the same way. So a run that was reopened shows it for good, with its reasons and the pull requests, in the run's own record.

Who runs it: the Operator, in a slot, after the Validator's first-fill acceptance has passed for the whole of fill 1 and the Lead has given the GO. No loader calls it.

The acceptance file is the Validator's record, not something a loader makes:
    {"run_id": "R", "stage": "C", "result": "pass", "tables": [every table accepted], "go": "where the Lead's GO is recorded"}
It is refused unless it is for this run, says pass, names a stage, and lists every table of fill 1 (dt/core/seal.FILL_1_TABLES, a list in code: this script takes no list of
tables from its caller, so a seal cannot be written early or for part of the run). Before it writes, the database must hold rows of this run in every table of that list, and the
run must not already be sealed. A sealed run is the one the API serves and does not change: every loader refuses to write into it (apply_pub.refuse_if_sealed).
It refuses any container not named pgdt_pub*.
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
import hash_fill1  # noqa: E402

from dt import db  # noqa: E402  (db.bind: a statement of a script sent on stdin is bound as apply_pub.psql binds a -c statement)
from dt.core import seal  # noqa: E402


def sealed(name, run):
    return apply_pub.psql(name, "SELECT count(*) FROM metadata.build_definition WHERE run_id = %s AND name = %s AND value = %s", params=[run, seal.SEAL_NAME, run]).strip() != "0"


def resolves(name, run):
    """Whether the API's own query (dt/api/store.KNOWN_RUN) finds the run: the check that the seal does what the store reads."""
    from dt.api import store
    return apply_pub.psql(name, store.KNOWN_RUN, params=[run]).strip() == run


HISTORY_PREFIX = "seal_history_"
REASON = re.compile(r"[A-Za-z0-9 .,;:()#/_+-]{10,300}")            # plain text with the pull requests (#290) in it; no quote, no backslash, no line break


def history_count(name, run):        # the LIKE pattern is HISTORY_PREFIX with its underscores escaped, here and below (tests/unit/test_seal_run.py holds it); %% is a percent sign
    return int(apply_pub.psql(name, "SELECT count(*) FROM metadata.build_definition WHERE run_id = %s AND name LIKE 'seal\\_history\\_%%'", params=[run]).strip() or 0)


def history_insert(run, event, reason):
    """The statement that adds the next `seal_history_<n>` row: 'rollback' or 'seal', the UTC minute, and the reason. n counts the run's earlier rows, in the same statement."""
    if event not in ("rollback", "seal") or not REASON.fullmatch(reason or ""):
        sys.exit(f"stop: the reason must be 10 to 300 characters of letters, digits, spaces and . , ; : ( ) # / _ + - (the pull requests in it), not {reason!r}")
    return db.bind("INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT %s, %s || (count(*) + 1), "
                   "%s || to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI\"Z\"') || %s, NULL "
                   "FROM metadata.build_definition WHERE run_id = %s AND name LIKE 'seal\\_history\\_%%'", [run, HISTORY_PREFIX, f"{event} ", f": {reason}", run])


def rows_missing(name, run):
    missing = []
    for table in seal.FILL_1_TABLES:
        if apply_pub.psql(name, f"SELECT count(*) FROM {table} WHERE run_id = %s", params=[run]).strip() in ("", "0"):  # noqa: S608 (seal.FILL_1_TABLES)
            missing.append(table)
    return missing


# What the API reads from a run and refuses to answer without (dt/api/store.py raises "records no ..."): a build with stations and without these is incomplete, so it is not sealed.
REQUIRED_DEFINITIONS = ("headroom_map_scale_mw", "headroom_gridlines_mw", "legend_scale_mw", "service_area_content_hash")


def definitions_missing(name, run):
    marks = ", ".join(["%s"] * len(REQUIRED_DEFINITIONS))
    have = set(apply_pub.psql(name, f"SELECT name FROM metadata.build_definition WHERE run_id = %s AND name IN ({marks})", params=[run, *REQUIRED_DEFINITIONS]).split())  # noqa: S608 (placeholders only)
    return [n for n in REQUIRED_DEFINITIONS if n not in have]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--acceptance", help="the Validator's acceptance file for this run")
    ap.add_argument("--snapshot", help="the hash proof (db/pub/hash_fill1.py): with --rollback, where the snapshot of the sealed run is written first (the path must not exist); with --apply on a run "
                    "that has been unsealed before, the snapshot to compare the run against, which must pass before the seal is written")
    ap.add_argument("--added-keys", help="with --apply on a run that has been unsealed before: the key numbers the change adds, comma-separated ('none' for none); the proof refuses any other")
    ap.add_argument("--expect-changed", default="", help=f"with --apply on a reopened run: tables expected to differ (only {', '.join(hash_fill1.MAY_CHANGE)} may be named: the product text, reloaded)")
    ap.add_argument("--key-file", default=str(HERE.parents[1] / "docs" / "key_numbers.json"), help="the committed key-number file whose digest every key-number row must carry (default docs/key_numbers.json)")
    ap.add_argument("--reason", help="why the run is unsealed, or sealed again (required for --rollback, and for --apply on a run that has been unsealed before)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = ap.parse_args(argv)
    run = args.run_id
    if not seal.RUN_ID.fullmatch(run):
        sys.exit(f"refusing run id {run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
    if (args.apply or args.rollback) and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    name = apply_pub.container()
    if args.rollback:
        if not sealed(name, run):
            sys.exit(f"run {run} is not sealed: nothing to remove")
        if not args.reason:
            sys.exit("--reason is required to unseal a run: it is written into the run's own record, with the pull requests it concerns")
        if not args.snapshot:
            sys.exit("--snapshot is required to unseal a run: the hash proof is taken here, before the seal is removed, so it cannot be skipped")
        out = pathlib.Path(args.snapshot)
        if out.exists():
            sys.exit(f"{out} exists: a snapshot is never overwritten; name a new file")
        delete = db.bind("DELETE FROM metadata.build_definition WHERE run_id = %s AND name = %s AND value = %s", [run, seal.SEAL_NAME, run])
        script = f"BEGIN;\n{delete};\n{history_insert(run, 'rollback', args.reason)};\nCOMMIT;\n"        # validates the reason before anything is written
        out.write_text(json.dumps(hash_fill1.snapshot(name, run), indent=1, sort_keys=True), encoding="utf-8")
        print(f"run {run}: snapshot of the sealed run written to {out}")
        apply_pub.psql(name, data=script.encode("utf-8"))
        if sealed(name, run) or resolves(name, run):
            sys.exit(f"the seal of run {run} was deleted, but the run still resolves: look before anything else is done")
        print(f"run {run}: unsealed; the API no longer serves it")
        return 0
    if not args.acceptance:
        sys.exit("--acceptance is required: the Validator's record that first_fill_acceptance passed")
    path = pathlib.Path(args.acceptance)
    if not path.is_file():
        sys.exit(f"the acceptance file {path} is missing; a run is not sealed without it")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        sys.exit(f"the acceptance file cannot be read as JSON: {e}")
    problems = seal.check_acceptance(doc, run)
    if problems:
        sys.exit("not sealed. The acceptance file is refused:\n  " + "\n  ".join(problems))
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run]).strip() != "1":
        sys.exit(f"run {run} is not in metadata.build_info: there is nothing to seal")
    if sealed(name, run):
        sys.exit(f"run {run} is already sealed")
    missing = rows_missing(name, run)
    if missing:
        sys.exit(f"not sealed: the database holds no rows of run {run} in {missing}")
    absent = definitions_missing(name, run)
    if absent:
        sys.exit(f"not sealed: run {run} has stations and records no {', '.join(absent)}; the API would answer 500 on the headroom map. Build the headroom (dbt's step 6, tag pub_after_headroom) or record them first.")
    if history_count(name, run):
        if not args.snapshot or not pathlib.Path(args.snapshot).is_file():
            sys.exit(f"run {run} has been unsealed before: --snapshot with the file written at the rollback is required, and it must exist")
        before = json.loads(pathlib.Path(args.snapshot).read_text(encoding="utf-8"))
        after = hash_fill1.snapshot(name, run)
        if not args.added_keys:
            sys.exit("--added-keys is required to seal a reopened run: name the key numbers the change adds ('none' for none)")
        expect = [t for t in args.expect_changed.split(",") if t]
        if set(expect) - set(hash_fill1.MAY_CHANGE):
            sys.exit(f"--expect-changed may name only {hash_fill1.MAY_CHANGE}, not {sorted(set(expect) - set(hash_fill1.MAY_CHANGE))}")
        problems = hash_fill1.compare(before, after, [] if args.added_keys == "none" else args.added_keys.split(","), hash_fill1.key_file_sha(args.key_file),
                                       expect)
        if problems:
            sys.exit("not sealed. The run is not the additive change the snapshot allows:\n  " + "\n  ".join(problems))
        print("hash proof: " + "; ".join(f"{t} gained {len(n)}: {', '.join(n) or 'none'}" for t, n in hash_fill1.added(before, after).items())
              + "".join(f"; expected to change, {c}" for c in hash_fill1.changed_tables(before, after, expect)))
    if not args.apply:
        print(f"dry run: run {run} would be sealed (stage {doc['stage']}, GO recorded at {doc['go']!r}); nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to seal it.")
        return 0
    insert, seal_row = "INSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES (%s, %s, %s, NULL)", [run, seal.SEAL_NAME, run]
    if history_count(name, run) or args.reason:
        if not args.reason:
            sys.exit(f"run {run} has been unsealed before: --reason is required to say why it is sealed again")
        apply_pub.psql(name, data=f"BEGIN;\n{db.bind(insert, seal_row)};\n{history_insert(run, 'seal', args.reason)};\nCOMMIT;\n".encode())
    else:
        apply_pub.psql(name, insert, params=seal_row)
    if not sealed(name, run) or not resolves(name, run):
        sys.exit(f"COMMITTED, but run {run} does not read back as sealed and resolvable: run --rollback and look")
    print(f"run {run}: sealed (stage {doc['stage']}); the API now serves it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
