#!/usr/bin/env python3
"""Fill pub.product_copy from the product manager's copy files (docs/product/copy/*.md), read by dt/publish/product_text.py.

    python db/pub/load_product_text.py --run-id R                      # dry run: the whole load in a transaction that is rolled back
    ALLOW_DB_WRITE=1 python db/pub/load_product_text.py --run-id R --apply
    ALLOW_DB_WRITE=1 python db/pub/load_product_text.py --run-id R --rollback

A row is stored under the key `<file stem>.<row name>` with its language and its text exactly as the file has it: the placeholders ({kn:path}, {run} ...) are left unresolved, each page
fills its own. The member role reads the table and /v1/copy serves it to both audiences, so only the rows that dt/core/disclosure_rules.py lets out are loaded (COPY_PUBLISHED_STEMS,
COPY_HELD_BACK_STEMS, COPY_HELD_BACK_KEYS; the lists are proposed by Platform and ruled by the Validator).

Before it writes, and stopping on any of it: a copy file whose stem is in neither list; a held-back or confirmed row name that no file has (a renamed row must not publish itself under its
new name); a row of a published file whose name holds a risk word (load, basis, internal, tier, layer, reason) and is not confirmed as member-safe; an empty text; the run is not in
metadata.build_info; a row of the run in pub.product_copy that the files do not have. The load is one transaction; what it wrote is read back inside it and compared in Python with the
rows the files give (every row stored with the same text, and nothing else is); after the commit, --apply reads the committed table once more, and a difference there stops with a message to
run --rollback. The dry run always rolls back. Free text goes as COPY blocks. It refuses any container not named pgdt_pub*.
"""
import argparse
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
from dt.core import disclosure_rules as rules  # noqa: E402
from dt.publish import product_text  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
COPY_DIR = HERE.parents[1] / "docs" / "product" / "copy"
TAB = chr(9)
COLUMNS = ("key", "lang", "text")


INTERNAL_PREVIEW = re.compile("internal preview|\u5185\u90e8\u30d7\u30ec\u30d3\u30e5\u30fc", re.I)       # a published text may not tell a member the site is an internal preview (the name-only risk check misses it)


def rows_of(copy_dir):
    """([{key, lang, text}] in byte order of key then language, the number of rows held back). Stops on the cases in the module docstring."""
    nested = product_text.nested_all(copy_dir)
    for stem in nested:
        if rules.copy_class(stem, "") is None:
            sys.exit(f"stop: the copy file {stem}.md is in neither COPY_PUBLISHED_STEMS nor COPY_HELD_BACK_STEMS (dt/core/disclosure_rules.py): rule on it first")
    for full in rules.COPY_HELD_BACK_KEYS + rules.COPY_CONFIRMED_KEYS:
        stem, key = full.split(".", 1)
        if stem not in nested or not any(key in nested[stem][lang] for lang in ("en", "ja")):
            sys.exit(f"stop: {full!r} is listed in dt/core/disclosure_rules.py but no copy file has that row (renamed or removed?); a renamed row would publish itself under its new name")
    rows, held = [], 0
    for stem in sorted(nested, key=lambda s: s.encode("utf-8")):
        for lang in ("en", "ja"):
            for key, text in nested[stem][lang].items():
                kind = rules.copy_class(stem, key)
                if kind == "held":
                    held += 1
                    continue
                if rules.copy_unconfirmed_risk(stem, key):
                    sys.exit(f"stop: {stem}.md row {key!r} holds a risk word and is not confirmed as member-safe: hold it back or confirm it in dt/core/disclosure_rules.py")
                if INTERNAL_PREVIEW.search(text):
                    sys.exit(f"stop: {stem}.md row {key!r} ({lang}) calls the site an internal preview, which is false for a member: hold it back in dt/core/disclosure_rules.py")
                if not text.strip():
                    sys.exit(f"stop: {stem}.md has an empty {lang} text for {key!r}")
                if any(c in key + text for c in (TAB, chr(10), chr(13))):
                    sys.exit(f"stop: {stem}.md row {key!r} holds a tab or a line break, which the read-back lines cannot carry")
                rows.append({"key": f"{stem}.{key}", "lang": lang, "text": text})
    rows.sort(key=lambda r: (r["key"].encode("utf-8"), r["lang"]))
    if not rows:
        sys.exit("stop: the copy files give no row to publish")
    return rows, held


def meta_rows(order, commit):
    """The four reserved rows (two keys, two languages) that record which copy commit is loaded. The order must be a positive integer and the commit 40 hex; both come from
    product_text.copy_order, which reads git. Nothing here is typed."""
    if not (isinstance(order, int) and not isinstance(order, bool) and order >= 1) or not re.fullmatch("[0-9a-f]{40}", str(commit)):
        sys.exit(f"stop: the copy order {order!r} and commit {commit!r} are not a positive integer and 40 hex characters")
    texts = {"order": str(order), "commit": commit}
    assert set(texts) == set(rules.COPY_META_ROWS)
    return [{"key": f"{rules.COPY_META_STEM}.{row}", "lang": lang, "text": texts[row]} for row in rules.COPY_META_ROWS for lang in ("en", "ja")]


def expected_rows(copy_dir):
    """(every row a run must hold, the files' own rows, the number held back, the copy order, its commit). Every row is the files' rows and exactly the four reserved ones, in byte order of key then language
    (the order the stored read uses), so a check of a stored table takes its expected set from here and needs no second copy of the rule: any fifth extra row, or a missing one of the four, is a difference."""
    rows_of_files, held = rows_of(copy_dir)
    order, copy_commit = product_text.copy_order(pathlib.Path(copy_dir).resolve())
    rows = sorted(rows_of_files + meta_rows(order, copy_commit), key=lambda r: (r["key"].encode("utf-8"), r["lang"]))
    return rows, rows_of_files, held, order, copy_commit


def stray_of(have, rows):
    """The (key, language) pairs a run holds that the expected rows do not give: the files' rows and the four reserved ones are accepted, anything else is a stray."""
    return sorted(set(have) - {(r["key"], r["lang"]) for r in rows})


def script(run_id, rows, commit):
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
        "CREATE TEMP TABLE pc_in (key text, lang text, text text NOT NULL, PRIMARY KEY (key, lang)) ON COMMIT DROP;\n"
        "COPY pc_in (key, lang, text) FROM STDIN;\n", roster_loader.copy_block(rows, COLUMNS), "\\.\n",
        db.bind("INSERT INTO pub.product_copy (run_id, key, lang, text) SELECT %s, key, lang, text FROM pc_in\n"
                " ON CONFLICT (run_id, key, lang) DO UPDATE SET text = EXCLUDED.text;\n", [run_id]),
        readback_sql(run_id), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def readback_sql(run_id):
    return db.bind("SELECT 'stored' || chr(9) || key || chr(9) || lang || chr(9) || text FROM pub.product_copy WHERE run_id = %s ORDER BY key COLLATE \"C\", lang;\n", [run_id])


def stored_of(output):
    """{(key, lang): text} from the `stored` lines."""
    out = {}
    for line in output.splitlines():
        parts = line.split(TAB, 3)
        if len(parts) == 4 and parts[0] == "stored":
            out[(parts[1], parts[2])] = parts[3]
    return out


def problems(rows, stored):
    """Sentences on every way the stored rows differ from the files' (empty when they are the same rows with the same texts)."""
    want = {(r["key"], r["lang"]): r["text"] for r in rows}
    out = [f"not stored: {k[0]} ({k[1]})" for k in sorted(set(want) - set(stored))[:5]]
    out += [f"stored but not in the files: {k[0]} ({k[1]})" for k in sorted(set(stored) - set(want))[:5]]
    out += [f"differs: {k[0]} ({k[1]})" for k in sorted(set(want) & set(stored)) if want[k] != stored[k]][:5]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--copy-dir", default=str(COPY_DIR))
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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.product_copy WHERE run_id = %s;\nCOMMIT;\n", [run]).encode())
        print(f"run {run}: the product copy removed")
        return 0
    rows, rows_of_files, held, order, copy_commit = expected_rows(args.copy_dir)          # the files' rows and exactly the four reserved ones
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run]).strip() != "1":
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    have = {tuple(line.split(TAB)) for line in apply_pub.psql(name, "SELECT key || chr(9) || lang FROM pub.product_copy WHERE run_id = %s", params=[run]).splitlines() if TAB in line}
    stray = stray_of(have, rows)
    if stray:
        sys.exit(f"pub.product_copy already holds {len(stray)} rows of this run that the files do not give, first {stray[0][0]!r} ({stray[0][1]}); remove them with --rollback first")
    found = problems(rows, stored_of(apply_pub.psql(name, data=script(run, rows, commit=False).encode("utf-8"))))
    if found:
        sys.exit("the rehearsal read back something other than the files:\n  " + "\n  ".join(found))
    print(f"run {run}: {len(rows_of_files)} product copy rows from the copy files ({held} rows held back), plus the copy order {order} (commit {copy_commit[:12]}), rehearsed and compared with the files, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=script(run, rows, commit=True).encode("utf-8"))
    found = problems(rows, stored_of(apply_pub.psql(name, readback_sql(run))))          # a separate read of the committed table
    if found:
        sys.exit("COMMITTED, but what was read back differs from the files: run --rollback and look:\n  " + "\n  ".join(found))
    print(f"run {run}: committed {len(rows_of_files)} product copy rows and the copy order {order}, read back equal to the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
