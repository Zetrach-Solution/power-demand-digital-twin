#!/usr/bin/env python3
"""Fill the build record of the publication database: metadata.build_info and metadata.build_definition. Every later loader and dbt's target pub need these first (dbt's
guard refuses a run missing from metadata.build_info). The run's ten areas, pub.area, its service areas, pub.service_area, its frames, pub.frames, its findings, pub.finding
and pub_internal.finding, its lenses, pub.lens_unit and pub.lens_frame, its series and means, pub.station_series and pub.station_mean, and the ranks and typical days built on them
are dbt's (dbt/models/pub_build/: pub_area.sql, #1549; pub_service_area.sql, #1580; pub_frames.sql, #1591; pub_finding.sql, #1605; pub_lens_unit.sql, #1609; pub_station_series.sql,
#1613), built after this record; pub_build_w deletes none, so --rollback (an unsealed run, in an Operator slot) removes them with the record.

    python db/pub/load_build_record.py --run-id R --values build_values_out.txt --tier-notes tier_notes.json            # dry run; --engine defaults to the registry's champion
    ALLOW_DB_WRITE=1 python db/pub/load_build_record.py ... --apply                                                                        # commits, then reads the committed rows back
    ALLOW_DB_WRITE=1 python db/pub/load_build_record.py --run-id R --rollback                                                              # removes the record and the run's dbt-built rows (refused while any other table of pub or pub_internal holds rows of the run)

Inputs: the Operator's output of db/pub/build_values.sql (`name|value|unit` lines; counts and shares, nothing typed here), the tier file (only its sha256 is recorded) and
docs/key_numbers.json (likewise). The commit and the estimate version are the champion's (build_record.champion_provenance, models:/<engine>@champion).
The only values written by this code are the build's named definitions (dt/publish/build_record.NAMED) and the two the changelog gives (the run ids of the estimate and the changelog's sha256).
A champion that does not resolve, or whose run records no commit, stops.

Before it writes, and stopping on any of it: a values line that is not `name|value|unit`, a repeated name, a name that is also a named definition; a run that is already in
metadata.build_info with different content (a run id names one build; built_at is the one field a re-run keeps); a definition of the run that the new values lack or change.
The dry run does the whole load inside a transaction that it rolls back and reads the two tables back there; --apply does the same, commits, and reads them back again.
Free text (definitions, names) reaches the database as COPY blocks (text format, escaped); the only SQL text is the run id, the two hashes, the commit and the version, each checked against a
strict pattern first. It refuses any container not named pgdt_pub*.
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
OTHER_LOADERS = ("frames_", "lens_", "station_primary_kv_", "service_area_")          # the names dbt's pub_build_definition (the frames, the lenses and the service areas) writes into the same run, and those the retired primary-voltage loader wrote into sealed runs


def script(run_id, info, definitions, commit):
    ic = ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256")
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '5min';\n"
        "CREATE TEMP TABLE bd_in (name text PRIMARY KEY, value text, unit text) ON COMMIT DROP;\n"
        "COPY bd_in (name, value, unit) FROM STDIN;\n", apply_pub.copy_block(definitions, ("name", "value", "unit")), "\\.\n",
        db.bind("INSERT INTO metadata.build_info (run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256, built_at) VALUES ("
                "%s, %s, %s, %s, %s, now()) ON CONFLICT (run_id) DO NOTHING;\n", [info[c] for c in ic]),
        db.bind("INSERT INTO metadata.build_definition (run_id, name, value, unit) SELECT %(run)s, name, value, unit FROM bd_in\n"
                " ON CONFLICT (run_id, name) DO UPDATE SET value = EXCLUDED.value, unit = EXCLUDED.unit;\n", {"run": run_id}),
        readback_sql(run_id, with_join=True), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def readback_sql(run_id, with_join, names=()):
    """The two tables as tab-separated lines, in a fixed order. The definitions are those the run is writing (the join on the temporary table); after the
    commit the temporary table is gone, so the committed read-back takes the names it is given."""
    info = ("SELECT 'info' || chr(9) || concat_ws(chr(9), run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info"
            " WHERE run_id = %(run)s;\n")
    if with_join:
        definition = ("SELECT 'definition' || chr(9) || concat_ws(chr(9), d.name, d.value, coalesce(d.unit, '\\N')) FROM metadata.build_definition d JOIN bd_in USING (name)"
                      " WHERE d.run_id = %(run)s ORDER BY d.name COLLATE \"C\";\n")
    else:
        definition = ("SELECT 'definition' || chr(9) || concat_ws(chr(9), name, value, coalesce(unit, '\\N')) FROM metadata.build_definition"
                      " WHERE run_id = %(run)s AND name = ANY(%(names)s::text[]) ORDER BY name COLLATE \"C\";\n")
    return db.bind(info + definition, {"run": run_id, "names": list(names)})


def expected_lines(info, definitions):
    out = ["info" + TAB + TAB.join(info[c] for c in ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256"))]
    out += ["definition" + TAB + TAB.join((d["name"], d["value"], d["unit"] if d["unit"] is not None else chr(92) + "N")) for d in definitions]
    return out


def lines_of(output):
    return [line for line in output.splitlines() if line.startswith(("info" + TAB, "definition" + TAB))]


def committed_lines(name, run_id, definitions):
    return lines_of(apply_pub.psql(name, readback_sql(run_id, with_join=False, names=[d["name"] for d in definitions])))


def compare(got, want):
    out = []
    if len(got) != len(want):
        out.append(f"{len(got)} rows read back, {len(want)} expected")
    for g, w in zip(got, want, strict=False):
        if g != w:
            out.append(f"read back {g!r}, expected {w!r}")
            break
    return out


def existing_info(name, run_id):
    row = apply_pub.psql(name, "SELECT concat_ws(chr(9), run_id, main_sha, estimate_version, tier_notes_sha256, key_numbers_sha256) FROM metadata.build_info WHERE run_id = %s", params=[run_id]).strip()
    return row or None


def existing_definitions(name, run_id):
    """{name: line} of the definitions the run already holds, as `name<TAB>value<TAB>unit` lines."""
    out = apply_pub.psql(name, "SELECT concat_ws(chr(9), name, value, coalesce(unit, '\\N')) FROM metadata.build_definition WHERE run_id = %s ORDER BY name COLLATE \"C\"", params=[run_id])
    return {line.split(TAB)[0]: line for line in out.splitlines() if line}


def file_digests(tier_notes, key_numbers):
    """(tier notes, key numbers) digests for build_info: the tier notes as they sit on disk (not in git; the export manifests carry that value), docs/key_numbers.json by its LF form
    so a Windows checkout and the committed blob agree."""
    return build_record.file_sha256(tier_notes, "bytes"), build_record.file_sha256(key_numbers, "lf")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--values")
    ap.add_argument("--tier-notes")
    ap.add_argument("--engine", help="the engine whose champion the build records (models:/<engine>@champion); default: the engine registry's champion")
    ap.add_argument("--changelog", default=str(build_record.CHANGELOG))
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
    if not (args.values and args.tier_notes):
        sys.exit("--values and --tier-notes are required")
    values = build_record.parse_values(pathlib.Path(args.values).read_text(encoding="utf-8"))
    changelog = pathlib.Path(args.changelog).read_text(encoding="utf-8")
    main_sha, version = build_record.champion_provenance(args.engine or engines.champion()["id"])
    definitions = build_record.definitions(values, changelog)
    tier_sha, key_sha = file_digests(args.tier_notes, args.key_numbers)
    info = build_record.info(run, main_sha, version, tier_sha, key_sha)
    have = existing_info(name, run)
    want_info = TAB.join(info[c] for c in ("run_id", "main_sha", "estimate_version", "tier_notes_sha256", "key_numbers_sha256"))
    if have is not None and have != want_info:
        sys.exit(f"run {run} is already in metadata.build_info with different content (a run id names one build): use a new run id, or --rollback first")
    want = expected_lines(info, definitions)
    held = existing_definitions(name, run)
    new = {d["name"]: TAB.join((d["name"], d["value"], d["unit"] if d["unit"] is not None else chr(92) + "N")) for d in definitions}
    left = sorted(n for n in set(held) - set(new) if not n.startswith(OTHER_LOADERS))          # definitions of the later loaders are not this loader's to judge
    changed = sorted(k for k in held if k in new and held[k] != new[k])
    if left or changed:
        sys.exit(f"run {run} already holds definitions this load would not leave as they are ({len(left)} that the new values do not have, first {left[:1]}; {len(changed)} with another value, "
                 f"first {changed[:1]}): a run id names one build. Use a new run id, or --rollback first")
    out = apply_pub.psql(name, data=script(run, info, definitions, commit=False).encode("utf-8"))
    problems = compare(lines_of(out), want)
    if problems:
        sys.exit("the rehearsal read back something other than the rows it wrote:\n  " + "\n  ".join(problems))
    print(f"run {run}: {len(definitions)} build definitions ({len(build_record.NAMED)} named, 2 from the changelog), main {info['main_sha'][:8]}, {info['estimate_version']}; rehearsed and rolled back")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=script(run, info, definitions, commit=True).encode("utf-8"))
    problems = compare(committed_lines(name, run, definitions), want)
    if problems:
        sys.exit("COMMITTED, but the committed rows differ from the rule's: run --rollback and look:\n  " + "\n  ".join(problems))
    print(f"run {run}: committed the build record, read back equal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
