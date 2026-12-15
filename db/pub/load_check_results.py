#!/usr/bin/env python3
"""Append check results to the check-result table of the publication database: metadata.check_result (migrate_pub_011).

    python db/pub/load_check_results.py results.jsonl [more.jsonl ...]                       # dry run: the whole load inside a transaction that is rolled back, then the counts
    ALLOW_DB_WRITE=1 python db/pub/load_check_results.py results.jsonl --apply               # commits, then reads the committed rows back

The input is JSON lines made by dt/publish/check_result.py (a producer writes them: dt/publish/freshness_rows.py through `check_result.freshness_results`, db/pub/restore_check.py with
--results-jsonl). Every line is checked before anything is sent (the same rules as the table's constraints: a check that reads the validation schema carries a status only;
and one the table cannot see: a member row whose check family dt/core/disclosure_rules.py holds back from members, such as `freshness`, stops the load).
The table is append-only: this loader inserts and nothing else. Each row has its own result_id, so loading the same file twice adds nothing (ON CONFLICT DO NOTHING); the output says
how many rows were added and how many of the file are present. A check-result row belongs to no run, so a sealed run does not stop it. It refuses any container not named pgdt_pub*.
Its normal route is the production account's own timer pgdt-prd-check-results (conf/deploy/systemd/prd): the restore check's rows,
then every file of the landing folder, where pgdt-svc's DAGs leave theirs. Only the account that owns the database runs it.
"""

import argparse
import os
import pathlib
import sys

from psycopg import sql

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import apply_pub  # noqa: E402

from dt.publish import check_result as cr  # noqa: E402

TAB = chr(9)
COLS = sql.SQL(", ").join(map(sql.Identifier, cr.COLUMNS))             # the column names composed as identifiers (psycopg.sql), never formatted into the text
BEFORE_ROWS = sql.SQL(
    "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
    "CREATE TEMP TABLE cr_in (LIKE metadata.check_result INCLUDING DEFAULTS) ON COMMIT DROP;\n"
    "COPY cr_in ({cols}) FROM STDIN;\n").format(cols=COLS).as_string()
AFTER_ROWS = sql.SQL(
    "WITH ins AS (INSERT INTO metadata.check_result ({cols}) SELECT {cols} FROM cr_in ON CONFLICT (result_id) DO NOTHING RETURNING 1)\n"
    "SELECT 'added' || chr(9) || count(*) FROM ins;\n"
    "SELECT 'present' || chr(9) || count(*) FROM metadata.check_result WHERE result_id IN (SELECT result_id FROM cr_in);\n").format(cols=COLS).as_string()
END_OF_DATA = chr(92) + ".\n"                                                   # the line that ends COPY's inline rows


def sql_text(rows, commit):
    """The load as one transaction: the rows COPY'd into a temporary table, inserted with ON CONFLICT DO NOTHING, then counted. The rows go in as COPY data
    (dt/publish/check_result.py escapes each field), not as SQL."""
    return BEFORE_ROWS + cr.copy_block(rows) + END_OF_DATA + AFTER_ROWS + ("COMMIT;\n" if commit else "ROLLBACK;\n")


def counts(output):
    """{'added': n, 'present': n} from the loader's own output lines."""
    got = {}
    for line in output.splitlines():
        parts = line.split(TAB)
        if len(parts) == 2 and parts[0] in ("added", "present") and parts[1].isdigit():
            got[parts[0]] = int(parts[1])
    return got


def committed_present(name, rows):
    """How many of the rows the table holds after the commit. The result ids go in as one bound array value (apply_pub.psql's params, bound by dt.db)."""
    out = apply_pub.psql(name, "SELECT count(*) FROM metadata.check_result WHERE result_id = ANY(%s::uuid[])", params=[[r["result_id"] for r in rows]], read_only=True)
    return int(out.strip())


def read_rows(paths):
    rows = []
    for p in paths:
        try:
            rows += cr.loads(pathlib.Path(p).read_text(encoding="utf-8"))
        except ValueError as e:
            sys.exit(f"{p}: {e}")
    ids = [r["result_id"] for r in rows]
    if len(ids) != len(set(ids)):
        sys.exit("the same result_id appears twice in the input")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="+", help="JSON lines files of check results")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    if args.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in; the unit pgdt-prd-check-results sets it on this command alone.")
    rows = read_rows(args.inputs)
    if not rows:
        sys.exit("no rows in the input")
    name = apply_pub.container()
    out = apply_pub.psql(name, data=sql_text(rows, commit=args.apply).encode("utf-8"))
    got = counts(out)
    if got.get("present") != len(rows):
        sys.exit(f"the load did not read back {len(rows)} rows (counts {got})")
    print(f"{'applied' if args.apply else 'dry run, rolled back'}: {len(rows)} rows in the input, {got['added']} added, {got['present']} present in the table")
    if args.apply:
        n = committed_present(name, rows)
        if n != len(rows):
            sys.exit(f"after the commit {n} of {len(rows)} rows are in the table")
        print(f"read back after the commit: {n} of {len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
