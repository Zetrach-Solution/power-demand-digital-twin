"""The station roster (#1524, epic #1395): one row per register station with the columns of pub.station and of pub_internal.station_internal, from the
facts export (source pub_inputs.station_roster, the output of db/pub/station_roster_input.sql), the tier file (pub_inputs.tier_notes) and the
municipality file (pub_inputs.register_municipality). A table of the pub target's in-memory catalog (database memory): nothing of it reaches
pgdt_pub; pub_station and pub_station_internal merge it into the run's rows.

The rules are not restated here: dt/publish/station_roster.py (read_facts, read_tier_notes, problems, build) and dt/publish/register_municipality.py
(load, load_codes) are loaded by file path, as dbt's lock has not the dt package; both are the standard library alone. The register coverage is
stations.headline of docs/key_numbers.json, read through stg_pub__key_number. Every stop of station_roster.problems raises, and so does a malformed
input, so `dbt build` fails at this stage with its message and nothing is written. Two stops read the run's tables and are error-severity tests
instead (tests/pub_build/stg_pub__station_roster_stops.sql): every area is in the run's pub.area, and the run's pub.station holds no other station.
The rule files are vars pub_target.station_roster_file and register_municipality_file, handed over as config values (pub_build.yml), relative to dbt/."""

import importlib.util
import sys

STATION_COLUMNS = ("station_key", "utility", "name", "municipality", "municipality_code", "operating_capacity_mw", "operating_capacity_source",
                   "rank_eligible_member", "reverse_eligible")
INTERNAL_COLUMNS = ("validation_tier", "layer", "series_basis", "ineligible_reason", "rank_eligible_strict", "load_eligible", "radius_km")
TYPES = {"operating_capacity_mw": "real", "radius_km": "double", "rank_eligible_member": "boolean", "reverse_eligible": "boolean",
         "rank_eligible_strict": "boolean", "load_eligible": "boolean"}


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def headline(values):
    """The register coverage from the stage's values of key stations.headline: exactly one, an integer."""
    if len(values) != 1 or not str(values[0]).isdigit():
        raise ValueError(f"stations.headline of docs/key_numbers.json is not one integer: {values!r}")
    return int(values[0])


def rows(fact_lines, tier_text, municipality_file, coverage, station_roster_file, register_municipality_file):
    """[(pub.station's columns, then station_internal's but the key)] in byte order of the key. Raises on every stop of the rule."""
    roster = _module("pgdt_station_roster", station_roster_file)
    municipality = _module("pgdt_register_municipality", register_municipality_file)
    facts = roster.read_facts(fact_lines)
    tier_stations = roster.read_tier_notes(tier_text)
    found = roster.problems(facts, tier_stations, {f["utility"] for f in facts}, coverage)    # the areas against pub.area: the stops test
    if found:
        raise ValueError("the station roster is unfit to build:\n  " + "\n  ".join(found))
    keys = {f["key"] for f in facts}
    try:
        names, codes = municipality.load(municipality_file, keys), municipality.load_codes(municipality_file, keys)
    except SystemExit as stop:
        raise ValueError(str(stop)) from None
    stations, internals = roster.build(facts, tier_stations, names, codes)
    # a real goes over as its text, as the loader's COPY did, so the database parses the decimal once
    return [tuple(str(s[c]) if c == "operating_capacity_mw" and s[c] is not None else s[c] for c in STATION_COLUMNS) + tuple(i[c] for c in INTERNAL_COLUMNS)
            for s, i in zip(stations, internals, strict=True)]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    lines = [r[0] for r in dbt.source("pub_inputs", "station_roster").fetchall()]
    (tier_text,) = [r[0] for r in dbt.source("pub_inputs", "tier_notes").project("content").fetchall()]
    (municipality_file,) = [r[0] for r in dbt.source("pub_inputs", "register_municipality").project("filename").fetchall()]
    coverage = headline([r[0] for r in dbt.ref("stg_pub__key_number").filter("key = 'stations.headline'").project("value").fetchall()])
    columns = STATION_COLUMNS + INTERNAL_COLUMNS
    session.execute("create or replace temp table stg_pub__station_roster_rows (" + ", ".join(f"{c} {TYPES.get(c, 'varchar')}" for c in columns) + ")")
    session.executemany("insert into stg_pub__station_roster_rows values (" + ", ".join("?" for _ in columns) + ")",  # noqa: S608 (placeholders only)
                        rows(lines, tier_text, municipality_file, coverage, dbt.config.get("station_roster_file"), dbt.config.get("register_municipality_file")))
    return session.table("stg_pub__station_roster_rows")
