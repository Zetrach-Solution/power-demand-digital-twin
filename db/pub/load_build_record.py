#!/usr/bin/env python3
"""Fill the build record of the publication database: metadata.build_info, the run's one row. dbt's target pub needs it first (dbt's guard refuses a run
missing from metadata.build_info), and builds everything else of the run after it: the run's definitions in metadata.build_definition (pub_build_definition
over stg_pub__build_values, the Operator's build values, the named choices and the estimate run ids, #1791), its ten areas, pub.area, its service areas,
pub.service_area, its frames, pub.frames, its findings, pub.finding and pub_internal.finding, its lenses, pub.lens_unit and pub.lens_frame, its series and
means, pub.station_series and pub.station_mean, and the ranks and typical days built on them (dbt/models/pub_build/); pub_build_w deletes none, so
--rollback (an unsealed run, in an Operator slot) removes them with the record.

    python db/pub/load_build_record.py --run-id R --tier-notes tier_notes.json            # dry run; --engine defaults to the registry's champion
    ALLOW_DB_WRITE=1 python db/pub/load_build_record.py ... --apply                       # commits, then reads the committed row back
    ALLOW_DB_WRITE=1 python db/pub/load_build_record.py --run-id R --rollback             # removes the record and the run's dbt-built rows (refused while any other table of pub or pub_internal holds rows of the run)

Inputs: the tier file (only its sha256 is recorded) and docs/key_numbers.json (likewise). The commit and the estimate version are the champion's
(build_record.champion_provenance, models:/<engine>@champion). A champion that does not resolve, or whose run records no commit, stops; so does a run that is
already in metadata.build_info with different content (a run id names one build; built_at is the one field a re-run keeps). The dry run does the load inside
a transaction that it rolls back and reads the row back there; --apply does the same, commits, and reads it back again. The only SQL text is the run id,
the two hashes, the commit and the version, each checked against a strict pattern first. It refuses any container not named pgdt_pub*.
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

from dt import db  # noqa: E402
from dt.engine import registry as engines  # noqa: E402
from dt.publish import build_record  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KEY_NUMBERS = HERE.parents[1] / "docs" / "key_numbers.json"
TAB = chr(9)
INFO = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")


def script(info, commit):
    return "".join((
        "BEGIN;\nSET LOCAL statement_timeout = '5min';\n",
        db.bind("INSERT INTO metadata.build_info (run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256, built_at) VALUES ("
                "%s, %s, %s, %s, %s, now()) ON CONFLICT (run_id) DO NOTHING;\n", [info[c] for c in INFO]),
        readback_sql(info["run_id"]), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def readback_sql(run_id):
    """The run's row as a tab-separated line."""
    return db.bind("SELECT 'info' || chr(9) || concat_ws(chr(9), run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info"
                   " WHERE run_id = %(run)s;\n", {"run": run_id})


def expected_lines(info):
    return ["info" + TAB + TAB.join(info[c] for c in INFO)]


def lines_of(output):
    return [line for line in output.splitlines() if line.startswith("info" + TAB)]


def compare(got, want):
    return [] if got == want else [f"read back {got!r}, expected {want!r}"]


def existing_info(name, run_id):
    row = apply_pub.psql(name, "SELECT concat_ws(chr(9), run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info WHERE run_id = %s", params=[run_id]).strip()
    return row or None


def file_digests(tier_notes, key_numbers):
    """(tier notes, key numbers) digests for build_info: the tier notes as they sit on disk (not in git; the export manifests carry that value), docs/key_numbers.json by its LF form
    so a Windows checkout and the committed blob agree."""
    return build_record.file_sha256(tier_notes, "bytes"), build_record.file_sha256(key_numbers, "lf")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--tier-notes")
    ap.add_argument("--engine", help="the engine whose champion the build records (models:/<engine>@champion); default: the engine registry's champion")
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
        tables = [t.split(TAB) for t in apply_pub.psql(name, "SELECT table_schema || chr(9) || table_name FROM information_schema.columns WHERE column_name = 'run_id'"
                                                          " AND table_schema IN ('pub', 'pub_internal') AND table_name NOT IN ('area', 'service_area', 'frames', 'finding', 'lens_frame', 'lens_unit',"
                                                          " 'station_rank', 'station_rank_strict', 'station_typical', 'station_mean', 'station_series', 'station_headroom', 'headroom_load',"
                                                          " 'headroom_flags') ORDER BY 1").splitlines() if t]
        busy = [f"{s}.{t}" for s, t in tables if apply_pub.psql(name, db.bind(db.sql.SQL("SELECT count(*) FROM {} WHERE run_id = %s").format(db.sql.Identifier(s, t)), [run])).strip() != "0"]
        if busy:
            sys.exit("refusing the rollback: other tables hold rows for this run (" + ", ".join(busy) + "). Remove those first, in the reverse of the load order; this rollback then removes the record, the run's headroom (pub.station_headroom, pub.headroom_load, pub.headroom_flags), its areas (pub.area), its service areas (pub.service_area), its frames (pub.frames), its findings (pub.finding, pub_internal.finding), its lenses (pub.lens_frame, pub.lens_unit), its ranks (pub.station_rank, pub_internal.station_rank_strict), its typical days (pub.station_typical) and its series (pub.station_mean, pub.station_series).")
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub.station_headroom WHERE run_id = %(run)s;\nDELETE FROM pub.headroom_load WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.headroom_flags WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.station_rank WHERE run_id = %(run)s;\nDELETE FROM pub_internal.station_rank_strict WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.station_typical WHERE run_id = %(run)s;\nDELETE FROM pub.station_mean WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.station_series WHERE run_id = %(run)s;\nDELETE FROM pub.lens_frame WHERE run_id = %(run)s;\nDELETE FROM pub.lens_unit WHERE run_id = %(run)s;\nDELETE FROM pub.finding WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub_internal.finding WHERE run_id = %(run)s;\nDELETE FROM pub.frames WHERE run_id = %(run)s;\nDELETE FROM pub.service_area WHERE run_id = %(run)s;\n"
                                          "DELETE FROM pub.area WHERE run_id = %(run)s;\nDELETE FROM metadata.build_definition WHERE run_id = %(run)s;\nDELETE FROM metadata.build_info WHERE run_id = %(run)s;\nCOMMIT;\n", {"run": run}).encode())
        print(f"run {run}: the build record, the run's headroom, ranks, typical days, series, means, areas, service areas, frames, findings and lenses removed "
              "(pub.station_headroom, pub.headroom_load, pub.headroom_flags, pub.station_rank, "
              "pub_internal.station_rank_strict, pub.station_typical, pub.station_mean, pub.station_series, build_info, build_definition, pub.area, pub.service_area, pub.frames, "
              "pub.finding, pub_internal.finding, pub.lens_frame, pub.lens_unit)")
        return 0
    if not args.tier_notes:
        sys.exit("--tier-notes is required")
    main_sha, version = build_record.champion_provenance(args.engine or engines.champion()["id"])
    tier_sha, key_sha = file_digests(args.tier_notes, args.key_numbers)
    info = build_record.info(run, main_sha, version, tier_sha, key_sha)
    have = existing_info(name, run)
    if have is not None and have != TAB.join(info[c] for c in INFO):
        sys.exit(f"run {run} is already in metadata.build_info with different content (a run id names one build): use a new run id, or --rollback first")
    want = expected_lines(info)
    problems = compare(lines_of(apply_pub.psql(name, data=script(info, commit=False).encode("utf-8"))), want)
    if problems:
        sys.exit("the rehearsal read back something other than the row it wrote:\n  " + "\n  ".join(problems))
    print(f"run {run}: build_info, main {info['main_sha'][:8]}, {info['estimate_version']}; rehearsed and rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=script(info, commit=True).encode("utf-8"))
    problems = compare(lines_of(apply_pub.psql(name, readback_sql(run))), want)
    if problems:
        sys.exit("COMMITTED, but the committed row differs from the rule's: run --rollback and look:\n  " + "\n  ".join(problems))
    print(f"run {run}: committed the build record, read back equal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
