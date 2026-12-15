#!/usr/bin/env python3
"""Check the raw measured-flow sources against their one declaration.

data/flow_sources.yaml declares which files each utility publishes for each fiscal year, under
the publisher's own names. This checks the two other records against it, and edits neither:

  data/MANIFEST.yaml        what is on disk (path, size, sha256)
  data/flow_retrievals.csv  the append-only log of fetch events
  --db: metadata.source_catalog and public_data.flow_measured, what was loaded (read-only)

Without that declaration, "we ingested half of what the utility publishes" is invisible: a
loader that globs whatever is in a directory cannot tell a missing file from a file that was
never meant to be there (CHUBU's backbone was never ingested for that reason).

  python governance/check_flow_sources.py            declaration, disk manifest, retrieval log
  python governance/check_flow_sources.py --db       also the database (needs DT_DB_CONTAINER or DT_DSN)

The faults it must catch are planted in tests/unit/test_flow_sources.py.
"""
import argparse
import csv
import pathlib
import re
import sys

import yaml

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECLARED = ROOT / "data" / "flow_sources.yaml"
MANIFEST = ROOT / "data" / "MANIFEST.yaml"
LEDGER = ROOT / "data" / "flow_retrievals.csv"
LEDGER_COLUMNS = ["utility", "fiscal_year", "filename", "url", "sha256", "size_bytes",
                  "retrieved_at", "last_modified", "etag", "method"]
_SHA = re.compile(r"^[0-9a-f]{64}$")
_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
_REQUIRED = ("utility", "fiscal_year", "publisher", "official_page", "download_base",
             "raw_dir", "fetch_dir", "naming", "files")
_HOUR = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
LEGACY_YEAR = 2024     # dt.ingest.flow_declaration.LEGACY_YEAR: no other year's load writes into it (the Lead, 2026-10-30)


def accepted(entry):
    """A Validator ruling counts only when it begins "accepted" (as dt.ingest.flow_declaration.accepted)."""
    return str(entry.get("validator_ruling") or "").strip().lower().startswith("accepted")


def other_year_entry_problems(s):
    """The declaration side of `rows_from_other_years`: rows of another year's files that a held leaf already holds
    (a FY2024 file's last hour, stamped 24:00 and kept as the next year's first; a publisher's mislabelled year, which
    migrate_004's precedent leaves as written in the raw layer). Allowed on a held block, and on a block whose hold a
    pull request lifted (`load_authority`): the rows stay in the leaf when the year's own files load beside them
    (KYUSHU FY2023, the Lead's GO of 2026-11-01). Each entry names the other year, its files, an hour range inside this
    leaf's fiscal year, the exact row count, its evidence and an accepted Validator ruling."""
    out, tag = [], f"{s.get('utility')} FY{s.get('fiscal_year')}"
    entries = s.get("rows_from_other_years")
    if entries is None:
        return out
    if not s.get("hold") and not s.get("load_authority"):
        return [f"{tag}: rows_from_other_years is declared on a year that is not held and names no load authority"]
    fy, seen = s.get("fiscal_year"), set()
    for i, e in enumerate(entries if isinstance(entries, list) else [None]):
        label = f"{tag}: rows_from_other_years[{i}]"
        if not isinstance(e, dict):
            out.append(f"{label} is not an entry")
            continue
        if not isinstance(e.get("from_fiscal_year"), int) or e.get("from_fiscal_year") == fy:
            out.append(f"{label}: from_fiscal_year must be another fiscal year")
        files = e.get("files")
        if not files or not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
            out.append(f"{label}: files must list the other year's file names")
        else:
            out += [f"{label}: {f!r} is claimed by two entries" for f in files if f in seen]
            seen.update(files)
        lo, hi = str(e.get("ts_from", "")), str(e.get("ts_to", ""))
        if not (_HOUR.match(lo) and _HOUR.match(hi) and lo <= hi):
            out.append(f"{label}: ts_from and ts_to must be 'YYYY-MM-DD HH:MM' hours, in order")
        elif isinstance(fy, int) and not (f"{fy}-04-01 00:00" <= lo and hi < f"{fy + 1}-04-01 00:00"):
            out.append(f"{label}: {lo} to {hi} lies outside FY{fy}, the leaf these rows sit in")
        if not isinstance(e.get("rows"), int) or isinstance(e.get("rows"), bool) or e["rows"] <= 0:
            out.append(f"{label}: rows must be the exact positive row count")
        if not str(e.get("evidence") or "").strip():
            out.append(f"{label}: gives no evidence")
        if not accepted(e):
            out.append(f"{label}: not accepted by the Validator (a ruling must begin 'accepted')")
    return out


def held_leaf_problems(tag, s, per_file):
    """A held leaf holds nothing undeclared, and every declared entry matches exactly: its files' rows add up to
    `rows`, all within ts_from..ts_to, and every declared file has rows there. `per_file`: {source_file:
    (first ts, last ts, rows)}, the hours as 'YYYY-MM-DD HH:MM' in Japan time (ts is timestamptz, so the query names the
    zone instead of trusting the session's), from the database."""
    out, entries = [], s.get("rows_from_other_years") or []
    claimed = {f for e in entries for f in (e.get("files") or [])}
    undeclared = sorted(f for f in per_file if f not in claimed)
    if undeclared:
        more = f" and {len(undeclared) - 5} more" if len(undeclared) > 5 else ""
        out.append(f"{tag}: held from load ({s['hold']}) but loaded: {undeclared[:5]}{more}")
    return out + other_year_rows_problems(tag, s, per_file)


def other_year_rows_problems(tag, s, per_file):
    """Each `rows_from_other_years` entry against the leaf: its files' rows add up to `rows`, all within ts_from..ts_to,
    and every declared file has rows there. `per_file` as in held_leaf_problems."""
    out = []
    for e in s.get("rows_from_other_years") or []:
        files = e.get("files") or []
        got = {f: per_file[f] for f in files if f in per_file}
        label = f"{tag}: rows from FY{e.get('from_fiscal_year')}"
        n = sum(v[2] for v in got.values())
        if n != e.get("rows"):
            out.append(f"{label}: declared {e.get('rows')} rows, the leaf holds {n}")
        absent = sorted(set(files) - set(got))
        if absent:
            out.append(f"{label}: declared files hold no rows in this leaf: {absent[:5]}")
        lo, hi = str(e.get("ts_from", "")), str(e.get("ts_to", ""))
        outside = sorted(f for f, (first, last, _) in got.items() if first < lo or last > hi)
        if outside:
            out.append(f"{label}: rows outside the declared {lo} to {hi}: {outside[:5]}")
        if not accepted(e):
            out.append(f"{label}: not accepted by the Validator")
    return out


def load_declared(path=DECLARED):
    return yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))


def load_manifest_files(path=MANIFEST):
    """{relative path: (size, sha256)} from data/MANIFEST.yaml."""
    d = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    return {k: (v[0], v[1]) for k, v in (d.get("files") or {}).items()}


def load_ledger(path=LEDGER):
    p = pathlib.Path(path)
    if not p.exists():
        return []
    with open(p, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def declared_files(declared):
    """Every (source, file entry) pair."""
    return [(s, f) for s in declared.get("sources", []) for f in s.get("files", [])]


def declared_paths(sources):
    """{raw_dir: every path under data/ the sources sharing that raw_dir account for}: held copies, exclusions, and
    the verbatim copies in fetch_dir. Several years may share one raw_dir (a publisher archive spanning years), so a
    file one year declares is not undeclared for another."""
    out = {}
    for s in sources:
        acc = out.setdefault(s.get("raw_dir", ""), set())
        for f in s.get("files", []):
            acc.add(f"{s.get('fetch_dir', '')}/{f.get('filename', '')}")
            if f.get("held_as"):
                acc.add(f["held_as"])
        acc.update(e.get("held_as") for e in s.get("excluded", []))
    return out


def problems(declared, manifest, ledger):
    """What disagrees with the declaration. Each entry is a sentence naming the fault."""
    out = []
    seen_names, seen_held = set(), set()
    sources = declared.get("sources") or []
    if not sources:
        return ["the declaration lists no sources (a check that examines nothing)"]
    accounted = declared_paths(sources)
    if manifest is not None:
        # nothing directly under a raw_dir may be undeclared: neither a source's file nor an exclusion
        for raw_dir, acc in sorted(accounted.items()):
            for path in manifest:
                if path.startswith(raw_dir + "/") and "/" not in path[len(raw_dir) + 1:] and path not in acc:
                    out.append(f"{raw_dir}: {path!r} is on disk (manifest) but neither declared nor excluded")
    for s in sources:
        tag = f"{s.get('utility')} FY{s.get('fiscal_year')}"
        for k in _REQUIRED:
            if k not in s:
                out.append(f"{tag}: missing field {k!r}")
        if not isinstance(s.get("fiscal_year"), int):
            out.append(f"{tag}: fiscal_year must be an integer")
        try:
            naming = re.compile(s.get("naming", ""))
        except re.error as e:
            out.append(f"{tag}: naming is not a valid pattern ({e})")
            naming = None
        if "hold" in s and not str(s.get("hold") or "").strip():
            out.append(f"{tag}: hold gives no reason")
        out += other_year_entry_problems(s)
        for f in s.get("files", []):
            fn, held = f.get("filename", ""), f.get("held_as")
            if naming is not None and not naming.fullmatch(fn):
                out.append(f"{tag}: {fn!r} does not match the publisher's declared naming scheme")
            if (s.get("utility"), s.get("fiscal_year"), fn) in seen_names:
                out.append(f"{tag}: {fn!r} is declared twice")
            seen_names.add((s.get("utility"), s.get("fiscal_year"), fn))
            if held:
                if held in seen_held:
                    out.append(f"{tag}: held copy {held!r} is declared for two files")
                seen_held.add(held)
                if manifest is not None and held not in manifest:
                    out.append(f"{tag}: held copy {held!r} of {fn!r} is not in data/MANIFEST.yaml")
            elif manifest is not None and f"{s.get('fetch_dir')}/{fn}" not in manifest:
                # with no held copy, the verbatim copy in fetch_dir is the only one; a declaration of a file we do not hold
                # claims what is not there
                out.append(f"{tag}: {fn!r} has no held copy and its verbatim copy {s.get('fetch_dir')}/{fn} is not in "
                           "data/MANIFEST.yaml")
        for e in s.get("excluded", []):
            if not e.get("reason"):
                out.append(f"{tag}: exclusion of {e.get('held_as')!r} gives no reason")
    # the retrieval log: every row about a declared file, with a real hash and time
    names = {(s["utility"], s["fiscal_year"], f["filename"]): s for s, f in declared_files(declared)}
    latest = {}
    for i, r in enumerate(ledger, start=1):
        key = (r.get("utility"), int(r["fiscal_year"]) if str(r.get("fiscal_year", "")).isdigit() else r.get("fiscal_year"),
               r.get("filename"))
        if key not in names:
            out.append(f"retrieval log row {i}: {r.get('filename')!r} is not a declared file")
            continue
        if not _SHA.match(r.get("sha256", "")):
            out.append(f"retrieval log row {i}: sha256 for {r.get('filename')!r} is not a full 64-hex digest")
        if not _TS.match(r.get("retrieved_at", "")):
            out.append(f"retrieval log row {i}: retrieved_at for {r.get('filename')!r} is missing or not ISO 8601")
        latest[key] = r
    # a file held only as fetched has its provenance in the log or nowhere
    for s, f in declared_files(declared):
        key = (s["utility"], s["fiscal_year"], f["filename"])
        if not f.get("held_as") and key not in latest:
            out.append(f"{s['utility']} FY{s['fiscal_year']}: {f['filename']!r} has no held copy and no retrieval in "
                       "data/flow_retrievals.csv")
    # the newest retrieval of a file must be the bytes on disk, when that file is on disk
    if manifest is not None:
        for key, r in latest.items():
            s = names[key]
            on_disk = manifest.get(f"{s['fetch_dir']}/{key[2]}")
            if on_disk is not None and on_disk[1] != r.get("sha256"):
                out.append(f"{key[2]}: the newest retrieval says {r.get('sha256', '')[:12]}... but data/MANIFEST.yaml "
                           f"has {on_disk[1][:12]}... on disk")
    return out


def revisions(ledger):
    """Publisher filenames retrieved more than once with different content: silent revisions."""
    by = {}
    for r in ledger:
        by.setdefault((r["utility"], r["fiscal_year"], r["filename"]), set()).add(r["sha256"])
    return {k: v for k, v in by.items() if len(v) > 1}


def db_problems(declared, run):
    """What the database says against the declaration (read-only). `run(sql)` returns rows; the values are bound by dt.db (#345)."""
    from dt.db import bind
    out = []
    for s in declared.get("sources", []):
        u, fy = s["utility"], s["fiscal_year"]
        sid = f"tso_flow_{u.lower()}_fy{fy}"
        rows = run(bind("SELECT official_url FROM metadata.source_catalog WHERE source_id = %s", [sid]))
        if not rows:
            out.append(f"{u} FY{fy}: source_catalog has no row {sid!r}")
        elif rows[0][0] != s["official_page"]:
            out.append(f"{u} FY{fy}: source_catalog official_url {rows[0][0]!r} differs from the declared {s['official_page']!r}")
        per_file = {r[0]: (r[1], r[2], int(r[3])) for r in run(bind(
            "SELECT source_file, to_char(min(ts) AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD HH24:MI'), "
            "to_char(max(ts) AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM-DD HH24:MI'), "
            "count(*) FROM public_data.flow_measured WHERE utility = %s AND fiscal_year = %s "
            "GROUP BY source_file ORDER BY source_file", [u, fy]))}
        if s.get("hold"):
            # declared for collection and held from load: anything in the leaf is the fault, except the rows of another
            # year's files that the block declares exactly (rows_from_other_years)
            out += held_leaf_problems(f"{u} FY{fy}", s, per_file)
            continue
        held = {pathlib.PurePosixPath(f["held_as"]).name for f in s["files"] if f.get("held_as")}
        verbatim = {f["filename"] for f in s["files"]}
        # Besides the year's own files, a loaded leaf may hold two kinds of rows from another year's files:
        # - the rows its block declares exactly (rows_from_other_years), checked as on a held leaf;
        # - the previous year's last hour, which an hour-ending file dates at this year's first hour, 1 April 00:00, and
        #   flow_reload.spill_plan writes into this leaf (KYUSHU's backbone workbooks): files of the previous year's block,
        #   every row at that one hour. A file of that block with a row at any other hour stays an undeclared file.
        #   Never into FY2024: another year's load never changes it (the Lead, 2026-10-30), and its loader drops that hour
        #   (flow_reload.outside_the_year: KYUSHU FY2023's 186 rows), so a FY2023 file's row in the FY2024 leaf is a fault.
        claimed = {f for e in s.get("rows_from_other_years") or [] for f in (e.get("files") or [])}
        if claimed:
            out += other_year_rows_problems(f"{u} FY{fy}", s, {f: v for f, v in per_file.items() if f in claimed})
        prev = [x for x in declared.get("sources", []) if x["utility"] == u and x["fiscal_year"] == fy - 1]
        prev_names = {n for x in prev for f in x["files"]
                      for n in (f["filename"], pathlib.PurePosixPath(f.get("held_as") or f["filename"]).name)}
        first = f"{fy}-04-01 00:00"
        spill = {f for f, (lo, hi, _) in per_file.items()
                 if fy != LEGACY_YEAR and f in prev_names and f not in verbatim | held and lo == hi == first}
        loaded = set(per_file) - claimed - spill
        if not loaded:
            out.append(f"{u} FY{fy}: nothing is loaded")
            continue
        missing = sorted(verbatim - loaded) if loaded <= verbatim else sorted(held - loaded)
        extra = sorted(loaded - (verbatim if loaded <= verbatim else held))
        if missing:
            out.append(f"{u} FY{fy}: declared but not loaded: {missing}")
        if extra:
            out.append(f"{u} FY{fy}: loaded but not declared: {extra}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", action="store_true", help="also check the database (read-only)")
    a = ap.parse_args()
    declared = load_declared()
    probs = problems(declared, load_manifest_files(), load_ledger())
    for k, v in revisions(load_ledger()).items():
        print(f"  note: {k[2]} was retrieved with {len(v)} different contents (a silent revision)")
    if a.db:
        from dt import db as _db
        probs += db_problems(declared, lambda sql: _db.rows(sql))
    n = len(declared_files(declared))
    print(f"{n} declared files in {len(declared['sources'])} source(s); " + (f"{len(probs)} PROBLEM(S)" if probs else "no problems"))
    for p in probs:
        print("  -", p)
    return 1 if probs else 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.exit(main())
