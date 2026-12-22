#!/usr/bin/env python3
"""Fill the station roster of the publication database: pub.station and pub_internal.station_internal, one row of each per register station.

    python db/pub/load_station_roster.py --run-id R --facts station_roster_input.jsonl --tier-notes tier_notes.json --municipality register_municipality.json      # dry run
    ALLOW_DB_WRITE=1 python db/pub/load_station_roster.py ... --apply                                    # commits, then reads the committed tables back and checks them
    ALLOW_DB_WRITE=1 python db/pub/load_station_roster.py --run-id R --rollback                         # removes the run's roster (refused if another table holds rows for the run)

The station key is the register key UTILITY/station_id (the form of the service-area input and the tier file), not the engine id and not the utility:station_id
of a comment in migrate_pub_002 (a migration is never edited once it can have been applied).

Inputs: the facts (db/pub/station_roster_input.sql, read-only, an Operator read slot), the tier file (output/tier_notes.json, read at build time and never
served) and the municipality file (dt/publish/register_municipality.py: the name and the 5-digit code of each station's municipality). The rules that turn them into the two rows are dt/publish/station_roster.py's.

Before it writes, and stopping on any of it: the run exists in metadata.build_info; pub.area holds every area the stations are in (load pub.area first); the register
coverage in docs/key_numbers.json equals the number of stations; every station has a tier-file entry and the tier file holds no other; the run's pub.station holds no
station that is not in the facts. The dry run does the whole load inside a transaction that it ROLLBACKs and reads both tables back there; --apply does the same and
COMMITs, then reads the committed tables back once more. primary_kv, set by dbt from source pub_inputs.station_primary_kv, is never touched by a re-run of this loader.
Values reach the database as COPY blocks (text format, escaped), never as SQL text; the run id must match a strict pattern; it refuses any container not named pgdt_pub*.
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

from dt import db  # noqa: E402
from dt.publish import register_municipality, service_areas, station_roster  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
STATION_COLUMNS = ("station_key", "utility", "name", "municipality", "municipality_code", "operating_capacity_mw", "operating_capacity_source", "rank_eligible_member", "reverse_eligible")
INTERNAL_COLUMNS = ("station_key", "validation_tier", "layer", "series_basis", "ineligible_reason", "rank_eligible_strict", "load_eligible", "radius_km")
DEPENDENTS = (("pub", "station_series"), ("pub", "service_area"), ("pub", "station_mean"), ("pub", "station_typical"), ("pub", "station_rank"), ("pub", "station_headroom"),
              ("pub_internal", "station_rank_strict"), ("pub", "headroom_load"), ("pub", "headroom_flags"))


def copy_field(value):
    """One value in COPY text format: \\N for null, t and f for booleans, and backslash, tab, newline and carriage return escaped."""
    if value is None:
        return chr(92) + "N"
    if isinstance(value, bool):
        return "t" if value else "f"
    text = str(value)
    for raw, escaped in ((chr(92), chr(92) * 2), (chr(9), chr(92) + "t"), (chr(10), chr(92) + "n"), (chr(13), chr(92) + "r")):
        text = text.replace(raw, escaped)
    return text


def copy_block(rows, columns):
    return "".join(chr(9).join(copy_field(row[c]) for c in columns) + chr(10) for row in rows)


def read_facts(path):
    facts = []
    for number, line in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            row["key"], row["utility"], row["name"], row["layer"], row["neg_gross"], row["opcap_mva"], row["series_fallback"], row["radius_km"]
        except (ValueError, KeyError, TypeError):
            sys.exit(f"{path}:{number}: not a roster fact line")
        facts.append(row)
    return facts


def area_counts(facts, stations, internals, tier_stations):
    """One line per area for the Validator's check: member and strict stations, and the stations with `series_fallback` set, all of them and those among them that the member filter would
    otherwise have kept (an own series and no hour of negative total demand): 50 and 46 on the recorded data."""
    fallback, taken = {}, {}
    for f in facts:
        if f["series_fallback"]:
            fallback[f["utility"]] = fallback.get(f["utility"], 0) + 1
            if tier_stations.get(f["key"], {}).get("series") == "own" and not f["neg_gross"]:
                taken[f["utility"]] = taken.get(f["utility"], 0) + 1
    areas = sorted({s["utility"] for s in stations}, key=lambda a: a.encode("utf-8"))
    out = []
    for area in areas:
        member = sum(1 for s in stations if s["utility"] == area and s["rank_eligible_member"])
        strict = sum(1 for s, i in zip(stations, internals, strict=False) if s["utility"] == area and i["rank_eligible_strict"])
        out.append(f"{area}: member {member}, strict {strict}, series fallback {fallback.get(area, 0)} of which {taken.get(area, 0)} taken out of the member set")
    out.append(f"series fallback in all: {sum(fallback.values())}, taken out of the member set: {sum(taken.values())}")
    return out


def read_tier_notes(path):
    text = pathlib.Path(path).read_bytes()
    try:
        return json.loads(text.decode("utf-8"))["stations"], hashlib.sha256(text).hexdigest()
    except (ValueError, KeyError):
        sys.exit(f"{path}: not a tier file (no 'stations')")


def sql_text(run_id, stations, internals, commit):
    return "".join((                                                       # statements bound one by one; the COPY data stays data
        "BEGIN;\nSET LOCAL statement_timeout = '10min';\n"
        "CREATE TEMP TABLE st_in (station_key text PRIMARY KEY, utility text, name text, municipality text, municipality_code text, operating_capacity_mw real, operating_capacity_source text,"
        " rank_eligible_member boolean, reverse_eligible boolean) ON COMMIT DROP;\n"
        "CREATE TEMP TABLE si_in (station_key text PRIMARY KEY, validation_tier text, layer text, series_basis text, ineligible_reason text,"
        " rank_eligible_strict boolean, load_eligible boolean, radius_km double precision) ON COMMIT DROP;\n"
        f"COPY st_in ({', '.join(STATION_COLUMNS)}) FROM STDIN;\n", copy_block(stations, STATION_COLUMNS), "\\.\n"
        f"COPY si_in ({', '.join(INTERNAL_COLUMNS)}) FROM STDIN;\n", copy_block(internals, INTERNAL_COLUMNS), "\\.\n",
        db.bind(f"INSERT INTO pub.station (run_id, {', '.join(STATION_COLUMNS)}) SELECT %(run)s, {', '.join(STATION_COLUMNS)} FROM st_in\n"  # noqa: S608 (STATION_COLUMNS, INTERNAL_COLUMNS)
                " ON CONFLICT (run_id, station_key) DO UPDATE SET utility = EXCLUDED.utility, name = EXCLUDED.name, municipality = EXCLUDED.municipality, municipality_code = EXCLUDED.municipality_code,"
                " operating_capacity_mw = EXCLUDED.operating_capacity_mw, operating_capacity_source = EXCLUDED.operating_capacity_source, rank_eligible_member = EXCLUDED.rank_eligible_member,"
                " reverse_eligible = EXCLUDED.reverse_eligible;\n"
                f"INSERT INTO pub_internal.station_internal (run_id, {', '.join(INTERNAL_COLUMNS)}) SELECT %(run)s, {', '.join(INTERNAL_COLUMNS)} FROM si_in\n"
                " ON CONFLICT (run_id, station_key) DO UPDATE SET validation_tier = EXCLUDED.validation_tier, layer = EXCLUDED.layer, series_basis = EXCLUDED.series_basis,"
                " ineligible_reason = EXCLUDED.ineligible_reason, rank_eligible_strict = EXCLUDED.rank_eligible_strict, load_eligible = EXCLUDED.load_eligible, radius_km = EXCLUDED.radius_km;\n", {"run": run_id}),
        readback_sql(run_id), "COMMIT;\n" if commit else "ROLLBACK;\n"))


def readback_sql(run_id):
    return db.bind("SELECT 'station' || chr(9) || concat_ws(chr(9), station_key, utility, name, coalesce(municipality, '\\N'), coalesce(municipality_code, '\\N'),"
                   " coalesce(operating_capacity_mw::text, '\\N'), coalesce(operating_capacity_source, '\\N'), rank_eligible_member::text, reverse_eligible::text) FROM pub.station"
                   " WHERE run_id = %(run)s ORDER BY station_key COLLATE \"C\";\n"
                   "SELECT 'internal' || chr(9) || concat_ws(chr(9), station_key, coalesce(validation_tier, '\\N'), coalesce(layer, '\\N'), coalesce(series_basis, '\\N'),"
                   " coalesce(ineligible_reason, '\\N'), rank_eligible_strict::text, load_eligible::text, coalesce(radius_km::text, '\\N')) FROM pub_internal.station_internal WHERE run_id = %(run)s"
                   " ORDER BY station_key COLLATE \"C\";\n", {"run": run_id})


def expected_lines(stations, internals):
    """What the read-back must give, line by line, as strings (the database prints booleans as true and false, and a real or a double as the shortest text that reads back)."""
    def text(value, double=False):
        if value is None:
            return chr(92) + "N"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, float):
            return format_real(value, double)
        return str(value)
    out = []
    for s in stations:
        out.append("station" + chr(9) + chr(9).join(text(s[c]) for c in STATION_COLUMNS))
    for i in internals:
        out.append("internal" + chr(9) + chr(9).join(text(i[c], c == "radius_km") for c in INTERNAL_COLUMNS))
    return out


def format_real(value, double=False):
    """PostgreSQL prints a real (4 bytes), or a double precision (radius_km), as the shortest text that reads back as the same float; so does numpy for a float32 or float64."""
    import numpy as np
    return np.format_float_positional((np.float64 if double else np.float32)(value), unique=True, trim="-")


def read_back_lines(output):
    return [line for line in output.splitlines() if line.startswith(("station" + chr(9), "internal" + chr(9)))]


def committed_lines(name, run_id):
    return read_back_lines(apply_pub.psql(name, readback_sql(run_id)))


def compare(got, want):
    """Sentences on every way the read-back differs from the rule's rows (empty when it is exactly the same, in the same order)."""
    out = []
    if len(got) != len(want):
        out.append(f"{len(got)} rows read back, {len(want)} expected")
    for g, w in zip(got, want, strict=False):
        if g != w:
            out.append(f"read back {g!r}, expected {w!r}")
            break
    return out


def run_state(name, run_id):
    run = apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run_id]).strip()
    areas = apply_pub.psql(name, "SELECT utility FROM pub.area WHERE run_id = %s ORDER BY utility COLLATE \"C\"", params=[run_id]).split()
    have = [k for k in apply_pub.psql(name, "SELECT station_key FROM pub.station WHERE run_id = %s ORDER BY station_key COLLATE \"C\"", params=[run_id]).splitlines() if k]
    return run == "1", areas, have


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--facts")
    ap.add_argument("--tier-notes")
    ap.add_argument("--municipality")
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
    name = apply_pub.container()
    run = args.run_id
    if args.rollback:
        busy = [f"{schema}.{table}" for schema, table in DEPENDENTS
                if apply_pub.psql(name, f"SELECT count(*) FROM {schema}.{table} WHERE run_id = %s", params=[run]).strip() != "0"]  # noqa: S608 (DEPENDENTS)
        if busy:
            sys.exit("refusing the rollback: other tables hold rows for this run (" + ", ".join(busy) + "). Remove those first, in the reverse of the load order.")
        apply_pub.psql(name, data=db.bind("BEGIN;\nDELETE FROM pub_internal.station_internal WHERE run_id = %(run)s;\nDELETE FROM pub.station WHERE run_id = %(run)s;\nCOMMIT;\n", {"run": run}).encode())
        print(f"run {run}: the roster removed from pub.station and pub_internal.station_internal")
        return 0
    if not (args.facts and args.tier_notes and args.municipality):
        sys.exit("--facts, --tier-notes and --municipality are required")
    facts = read_facts(args.facts)
    tier_stations, tier_sha = read_tier_notes(args.tier_notes)
    keys = {f["key"] for f in facts}
    municipalities = register_municipality.load(args.municipality, keys)
    municipality_codes = register_municipality.load_codes(args.municipality, keys)
    exists, areas, have = run_state(name, run)
    if not exists:
        sys.exit(f"run {run} is not in metadata.build_info: load the build record first")
    if not areas:
        sys.exit(f"run {run} has no areas in pub.area: load pub.area first")
    found = station_roster.problems(facts, tier_stations, areas, service_areas.register_count())
    stray = sorted(set(have) - keys)
    if stray:
        found.append(f"pub.station already holds {len(stray)} stations of this run that are not in the facts, first {stray[0]!r}; remove them with --rollback first")
    if found:
        sys.exit("stopped before any write:\n  " + "\n  ".join(found))
    stations, internals = station_roster.build(facts, tier_stations, municipalities, municipality_codes)
    want = expected_lines(stations, internals)
    rehearsal = read_back_lines(apply_pub.psql(name, data=sql_text(run, stations, internals, commit=False).encode("utf-8")))
    found = compare(rehearsal, want)
    if found:
        sys.exit("the rehearsal read back something other than the rule gives:\n  " + "\n  ".join(found))
    member = sum(1 for s in stations if s["rank_eligible_member"])
    strict = sum(1 for i in internals if i["rank_eligible_strict"])
    print(f"run {run}: {len(stations)} stations; member-eligible {member}, strict-eligible {strict}, reverse-eligible {sum(1 for s in stations if s['reverse_eligible'])},"
          f" load-eligible {sum(1 for i in internals if i['load_eligible'])}, with a capacity {sum(1 for s in stations if s['operating_capacity_mw'] is not None)};"
          f" tier file sha256 {tier_sha[:12]}; the rehearsal (rolled back) read back exactly the rule's rows")
    for line in area_counts(facts, stations, internals, tier_stations):
        print("  " + line)
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to commit.")
        return 0
    apply_pub.psql(name, data=sql_text(run, stations, internals, commit=True).encode("utf-8"))
    found = compare(committed_lines(name, run), want)
    if found:
        sys.exit("COMMITTED, but the committed tables differ from the rule: run --rollback and look.\n  " + "\n  ".join(found))
    print(f"run {run}: committed; the committed tables were read back and equal the rule's rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
