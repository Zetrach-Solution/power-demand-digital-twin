#!/usr/bin/env python3
"""Fill pub.station_typical: for each station that has a series, the typical weekday and weekend day (24 hourly means) of each calendar month, for net, gross and PV.

    python db/pub/load_station_typical.py --run-id R --export <export folder> --tier-notes tier_notes.json             # dry run: every file checked, the first and last chunk rehearsed
    ALLOW_DB_WRITE=1 python db/pub/load_station_typical.py ... --apply                                          # one transaction per chunk, each read back against the files
    ALLOW_DB_WRITE=1 python db/pub/load_station_typical.py --run-id R --rollback                               # removes the run's typical days

The source is the same hourly export as pub.station_series (dt/publish/station_series.py reads and checks the files; dt/publish/station_typical.py takes the means, over the
stored float16 values, with the definition of dt/publish/hourly_export.py: weekend is Saturday and Sunday, holidays count as weekdays). The station key is the register key
UTILITY/station_id.

Before it writes, and stopping on any of it: the tier file is not the one the export was built with; the run is not in metadata.build_info; pub.station does not hold exactly the
tier file's stations; pub.station_series does not hold exactly the stations that get typical days (load the series first); the stations that get typical days are not the stations
the card gives an embedded block (station_card.typical_keys); pub.station_typical holds a station of the run that is not in the plan. Each chunk (250 stations, 6,000 rows) is one
transaction: a COPY block into a temporary table, an upsert, and a check INSIDE the database that every row equals what was sent (it shows that the upsert ran, nothing more). The three arrays are then read back
from the table and compared, value for value as float32, in Python with the rows station_typical.rows takes from the files: a difference stops the load. The dry run does this on the first
and the last chunk and rolls both back; in --apply the read-back follows the commit, so a stop there says that the chunks up to it are committed and that --rollback removes them. It refuses any container not named pgdt_pub*.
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
from dt.publish import station_card as sc  # noqa: E402
from dt.publish import station_series, station_typical  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
ROWS_PER_STATION = 24


def array_text(values):
    """A real[] in COPY text format: {a,b,...} with each float32 in the shortest text that reads back as the same value."""
    return "{" + ",".join(roster_loader.format_real(v) for v in values) + "}"


def chunk_script(run_id, series_chunk, commit, rows=None):
    rows = station_typical.rows(series_chunk) if rows is None else rows
    flat = [{"station_key": r["key"], "month": r["month"], "daytype": r["daytype"], "net": array_text(r["net"]), "gross": array_text(r["gross"]), "pv": array_text(r["pv"])}
            for r in rows]
    columns = ("station_key", "month", "daytype", "net", "gross", "pv")
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE ty_in (station_key text, month smallint, daytype text, net real[], gross real[], pv real[], PRIMARY KEY (station_key, month, daytype)) ON COMMIT DROP;\n"
        f"COPY ty_in ({', '.join(columns)}) FROM STDIN;\n", roster_loader.copy_block(flat, columns), "\\.\n",
        db.bind(f"INSERT INTO pub.station_typical (run_id, {', '.join(columns)}) SELECT %(run)s, {', '.join(columns)} FROM ty_in\n"  # noqa: S608 (columns)
                " ON CONFLICT (run_id, station_key, month, daytype) DO UPDATE SET net = EXCLUDED.net, gross = EXCLUDED.gross, pv = EXCLUDED.pv;\n"
                "DO $check$ DECLARE bad text; BEGIN\n"
                "  SELECT string_agg(i.station_key || '/' || i.month || '/' || i.daytype, ', ') INTO bad FROM ty_in i\n"
                "   LEFT JOIN pub.station_typical t ON t.run_id = %(run)s AND t.station_key = i.station_key AND t.month = i.month AND t.daytype = i.daytype\n", {"run": run_id}),
        "   WHERE t.station_key IS NULL OR t.net <> i.net OR t.gross <> i.gross OR t.pv <> i.pv;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'the table differs from the rows sent for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM ty_in;\n", stored_sql(run_id, sorted({r["key"] for r in rows})), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def stored_sql(run_id, keys):
    """One `stored` line per row of the stations: the three arrays as the table holds them, read after the writes."""
    return db.bind("SELECT 'stored' || chr(9) || station_key || chr(9) || month || chr(9) || daytype || chr(9) || net::text || chr(9) || gross::text || chr(9) || pv::text\n"
                   " FROM pub.station_typical WHERE run_id = %s AND station_key = ANY(%s) ORDER BY station_key COLLATE \"C\", month, daytype;\n", [run_id, list(keys)])


def mismatches(rows, output):
    """Rows (station/month/daytype) whose stored arrays are not, value for value as float32, what the files give; a row the output lacks counts."""
    got = {}
    for line in output.splitlines():
        parts = line.split(chr(9))
        if len(parts) == 7 and parts[0] == "stored":
            got[(parts[1], int(parts[2]), parts[3])] = parts[4:]
    bad = []
    for r in rows:
        g = got.get((r["key"], r["month"], r["daytype"]))
        if g is None or any(not np.array_equal(np.array([float(x) for x in text.strip("{}").split(",")], dtype=np.float32), np.asarray(r[v], dtype=np.float32))
                            for text, v in zip(g, ("net", "gross", "pv"), strict=False)):
            bad.append(f"{r['key']}/{r['month']}/{r['daytype']}")
    return bad


def chunks(rows, size):
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def keys_of(name, sql, params=None):
    return {k for k in apply_pub.psql(name, sql, params=params).splitlines() if k}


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
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.station_typical WHERE run_id = %s;\nCOMMIT;\n", [run]).encode())
        print(f"run {run}: the typical days removed")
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
    roster = keys_of(name, "SELECT station_key FROM pub.station WHERE run_id = %s", [run])
    if roster != set(notes["stations"]):
        sys.exit(f"pub.station holds {len(roster)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    series = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    planned = {r["key"] for r in series}
    if planned != set(sc.typical_keys(notes)):
        sys.exit("stop: the stations with a series are not the stations that get an embedded typical day (station_card.typical_keys)")
    loaded = keys_of(name, "SELECT station_key FROM pub.station_series WHERE run_id = %s", [run])
    if loaded != planned:
        sys.exit(f"pub.station_series holds {len(loaded)} stations of run {run} and the plan {len(planned)}: load the series first, from the same export")
    stray = sorted(keys_of(name, "SELECT DISTINCT station_key FROM pub.station_typical WHERE run_id = %s", [run]) - planned)
    if stray:
        sys.exit(f"pub.station_typical already holds {len(stray)} stations of this run that are not in the plan, first {stray[0]!r}; remove them with --rollback first")
    parts = chunks(series, args.chunk)
    for part in ([parts[0]] + ([parts[-1]] if len(parts) > 1 else [])):
        rows = station_typical.rows(part)
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=False, rows=rows).encode("utf-8"))
        if f"loaded{chr(9)}{len(part) * ROWS_PER_STATION}" not in out:
            sys.exit("the rehearsal of a chunk did not report its rows loaded")
        bad = mismatches(rows, out)
        if bad:
            sys.exit(f"the rehearsal read back something other than the files for {len(bad)} rows, first {bad[0]!r}")
    print(f"run {run}: {len(series)} stations, {len(series) * ROWS_PER_STATION} rows, {len(parts)} chunks of up to {args.chunk}; the first and last chunk were loaded and read back against"
          " the files, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    for number, part in enumerate(parts, 1):
        rows = station_typical.rows(part)
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=True, rows=rows).encode("utf-8"))
        if f"loaded{chr(9)}{len(part) * ROWS_PER_STATION}" not in out:
            sys.exit(f"chunk {number} did not report its rows loaded; the earlier chunks are committed: run --rollback and look")
        bad = mismatches(rows, out)
        if bad:
            sys.exit(f"chunk {number} COMMITTED, but what the database holds differs from the files for {len(bad)} rows, first {bad[0]!r}. Chunks 1 to {number} are committed: run --rollback and look")
        print(f"  chunk {number} of {len(parts)}: {len(part)} stations committed")
    total = apply_pub.psql(name, "SELECT count(*) FROM pub.station_typical WHERE run_id = %s", params=[run]).strip()
    if total != str(len(series) * ROWS_PER_STATION):
        sys.exit(f"COMMITTED, but the run holds {total} rows for {len(series) * ROWS_PER_STATION} planned: run --rollback and look")
    print(f"run {run}: committed {total} typical-day rows, each chunk read back against the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
