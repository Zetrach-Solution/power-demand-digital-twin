#!/usr/bin/env python3
"""Fill pub.station_series (net, gross, PV as float16 runs) and pub.station_mean from the hourly export, for the stations whose card draws a line.

    python db/pub/load_station_series.py --run-id R --export <export folder> --tier-notes tier_notes.json              # dry run: every file checked, the first and last chunk rehearsed
    ALLOW_DB_WRITE=1 python db/pub/load_station_series.py ... --apply                                           # one transaction per chunk, each verified inside the database
    ALLOW_DB_WRITE=1 python db/pub/load_station_series.py --run-id R --rollback                                # removes the run's ranks, typical days, series and means (refused while later tables hold rows)

The source is the export folder written by dt/publish/hourly_export.py (manifest.json and one .f16 file per engine id); the tier file must be the one the export was built with
(its sha256 is in the manifest). A register station is given the file its card links, exactly where the card draws a line (dt/publish/station_series.py). The station key is the
register key UTILITY/station_id.

Before it writes, and stopping on any of it: the run exists in metadata.build_info; pub.station holds exactly the tier file's stations (load the roster first); every file is in the
manifest with its size and sha256 and holds finite values; pub.station_series holds no station of the run that is not in the plan. Each chunk (250 stations by default) goes in one
transaction as a COPY block of hex, upserts both tables, and then checks INSIDE the database that md5(net||gross||pv) equals the md5 of the files: a difference raises, and
the chunk is rolled back. The md5 and both means are then read back from the tables and compared in Python with what the files give (the means from the float16 values, as
station_series.mean takes them): a difference stops the load. The dry run does this on the first and the last chunk and always rolls back; in --apply the read-back follows the
commit, so a stop there says that the chunks up to it are committed and that --rollback removes them. A refusal inside the database rolls back that chunk only. It refuses any container not named pgdt_pub*.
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
from dt.publish import station_series  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
LATER = (("pub", "station_headroom"), ("pub", "headroom_load"), ("pub", "headroom_flags"))


def hex_field(data):
    """A bytea value in COPY text format: the backslash of the hex prefix doubled."""
    return chr(92) * 2 + "x" + data.hex()


def chunk_script(run_id, rows, commit):
    tab, nl = chr(9), chr(10)
    block = "".join(tab.join((r["key"], hex_field(r["net"]), hex_field(r["gross"]), hex_field(r["pv"]), r["md5"],
                              apply_pub.format_real(r["mean_net"]), apply_pub.format_real(r["mean_pv"]))) + nl for r in rows)
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE ss_in (station_key text PRIMARY KEY, net bytea, gross bytea, pv bytea, md5 text, mean_net real, mean_pv real) ON COMMIT DROP;\n"
        "COPY ss_in (station_key, net, gross, pv, md5, mean_net, mean_pv) FROM STDIN;\n", block, "\\.\n",
        db.bind("INSERT INTO pub.station_series (run_id, station_key, net, gross, pv) SELECT %(run)s, station_key, net, gross, pv FROM ss_in\n"
                " ON CONFLICT (run_id, station_key) DO UPDATE SET net = EXCLUDED.net, gross = EXCLUDED.gross, pv = EXCLUDED.pv;\n"
                "INSERT INTO pub.station_mean (run_id, station_key, mean_net_mw, mean_pv_mw) SELECT %(run)s, station_key, mean_net, mean_pv FROM ss_in\n"
                " ON CONFLICT (run_id, station_key) DO UPDATE SET mean_net_mw = EXCLUDED.mean_net_mw, mean_pv_mw = EXCLUDED.mean_pv_mw;\n"
                "DO $check$ DECLARE bad text; BEGIN\n"
                "  SELECT string_agg(i.station_key, ', ') INTO bad FROM ss_in i\n"
                "   LEFT JOIN pub.station_series s ON s.run_id = %(run)s AND s.station_key = i.station_key\n"
                "   LEFT JOIN pub.station_mean m ON m.run_id = %(run)s AND m.station_key = i.station_key\n", {"run": run_id}),
        "   WHERE s.station_key IS NULL OR m.station_key IS NULL OR md5(s.net || s.gross || s.pv) <> i.md5;\n"
        "  IF bad IS NOT NULL THEN RAISE EXCEPTION 'read-back differs from the files for: %', left(bad, 400); END IF;\n"
        "END $check$;\n"
        "SELECT 'loaded' || chr(9) || count(*) FROM ss_in;\n", stored_sql(run_id, [r["key"] for r in rows]), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def stored_sql(run_id, keys):
    """One `stored` line per station: what the two tables hold (the md5 of the three runs, and both means), read after the writes."""
    return db.bind("SELECT 'stored' || chr(9) || s.station_key || chr(9) || md5(s.net || s.gross || s.pv) || chr(9) || m.mean_net_mw || chr(9) || m.mean_pv_mw FROM pub.station_series s\n"
                   " JOIN pub.station_mean m ON m.run_id = s.run_id AND m.station_key = s.station_key WHERE s.run_id = %s AND s.station_key = ANY(%s) ORDER BY s.station_key COLLATE \"C\";\n",
                   [run_id, list(keys)])


def mismatches(rows, output):
    """Stations whose stored md5 or means differ from what the export's files give (a station the output lacks counts)."""
    got = {}
    for line in output.splitlines():
        parts = line.split(chr(9))
        if len(parts) == 5 and parts[0] == "stored":
            got[parts[1]] = parts[2:]
    bad = []
    for r in rows:
        g = got.get(r["key"])
        if g is None or g[0] != r["md5"] or np.float32(g[1]) != np.float32(r["mean_net"]) or np.float32(g[2]) != np.float32(r["mean_pv"]):
            bad.append(r["key"])
    return bad


def chunks(rows, size):
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def count(name, sql, params=None):
    return apply_pub.psql(name, sql, params=params).strip()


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
    if not 1 <= args.chunk <= 2000:
        sys.exit("refusing --chunk outside 1 to 2000")
    if (args.apply or args.rollback) and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    if args.apply or args.rollback:
        apply_pub.refuse_if_sealed(args.run_id)
    name, run = apply_pub.container(), args.run_id
    if args.rollback:
        busy = [f"{s}.{t}" for s, t in LATER if count(name, f"SELECT count(*) FROM {s}.{t} WHERE run_id = %s", [run]) != "0"]  # noqa: S608 (LATER)
        if busy:
            sys.exit("refusing the rollback: later tables hold rows for this run (" + ", ".join(busy) + "). Remove those first, in the reverse of the load order.")
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.station_rank WHERE run_id = %(run)s;\nDELETE FROM pub_internal.station_rank_strict WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.station_typical WHERE run_id = %(run)s;\nDELETE FROM pub.station_mean WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.station_series WHERE run_id = %(run)s;\nCOMMIT;\n", {"run": run}).encode())
        print(f"run {run}: the ranks and typical days (dbt's pub_station_rank, pub_station_rank_strict and pub_station_typical), the series and the means removed")
        return 0
    if not (args.export and args.tier_notes):
        sys.exit("--export and --tier-notes are required")
    export = pathlib.Path(args.export)
    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    notes_path = pathlib.Path(args.tier_notes)
    if hashlib.sha256(notes_path.read_bytes()).hexdigest() != manifest.get("tier_notes_sha256"):
        sys.exit("stop: these tier notes are not the ones the export was built with (sha256 differs)")
    notes = sc.load_notes(notes_path)
    if count(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", [run]) != "1":
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    roster = {k for k in apply_pub.psql(name, "SELECT station_key FROM pub.station WHERE run_id = %s", params=[run]).splitlines() if k}
    if roster != set(notes["stations"]):
        sys.exit(f"pub.station holds {len(roster)} stations of run {run} and the tier file {len(notes['stations'])}: load the roster first, and from the same tier file")
    rows = station_series.plan(notes, manifest["files"], lambda path: (export / path).read_bytes())
    planned = {r["key"] for r in rows}
    stray = sorted({k for k in apply_pub.psql(name, "SELECT station_key FROM pub.station_series WHERE run_id = %s", params=[run]).splitlines() if k} - planned)
    if stray:
        sys.exit(f"pub.station_series already holds {len(stray)} stations of this run that are not in the plan, first {stray[0]!r}; remove them with --rollback first")
    parts = chunks(rows, args.chunk)
    sample = [parts[0]] + ([parts[-1]] if len(parts) > 1 else []) if parts else []
    for part in sample:
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=False).encode("utf-8"))
        if f"loaded{chr(9)}{len(part)}" not in out:
            sys.exit("the rehearsal of a chunk did not report its rows loaded")
        bad = mismatches(part, out)
        if bad:
            sys.exit(f"the rehearsal read back something other than the files for {len(bad)} stations, first {bad[0]!r}")
    print(f"run {run}: {len(rows)} stations drawn of {len(notes['stations'])}, {len(parts)} chunks of up to {args.chunk}; every file matches the manifest; the first and last chunk"
          " were loaded and read back against the files, then rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    for number, part in enumerate(parts, 1):
        out = apply_pub.psql(name, data=chunk_script(run, part, commit=True).encode("utf-8"))
        bad = mismatches(part, out)
        if bad:
            sys.exit(f"chunk {number} COMMITTED, but what the database holds differs from the files for {len(bad)} stations, first {bad[0]!r}. Chunks 1 to {number} are committed: "
                     "run --rollback to remove them, and look")
        print(f"  chunk {number} of {len(parts)}: {len(part)} stations committed")
    total = count(name, "SELECT count(*) FROM pub.station_series WHERE run_id = %s", [run])
    means = count(name, "SELECT count(*) FROM pub.station_mean WHERE run_id = %s", [run])
    if total != str(len(rows)) or means != str(len(rows)):
        sys.exit(f"COMMITTED, but the run holds {total} series and {means} means for {len(rows)} planned: run --rollback and look")
    print(f"run {run}: committed {total} series and {means} means, each chunk read back against the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
