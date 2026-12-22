"""The run's service areas as pub.service_area's rows (#1580, epic #1395): (station_key, geometry, label_lon, label_lat, frame_col), one per register
station, from the Operator's export (source pub_inputs.service_area, the output of db/pub/service_area_input.sql). A table of the pub target's in-memory
catalog (database memory): nothing of it reaches pgdt_pub; pub_service_area merges it into the run's rows.

The rule is not restated here: dt/publish/service_areas.py (parse_input, build: repair, shapely's coverage simplification, then the checks) is loaded by
file path, as dbt's lock has not the dt package; it needs shapely and numpy, both in dbt's lock at the engine's pins. The lines are read in file order by
the reader's own row number (WITH ORDINALITY in the source), so frame_col is the unit's place in the export, never a reordering of DuckDB's. The register
coverage is stations.headline of docs/key_numbers.json, read through stg_pub__key_number. Every stop of the rule raises as ValueError, and so does a
count of units with no geometry that differs from the rule's own service_area_unplaced, so `dbt build` fails here and nothing is written. A unit with
no polygon and no coordinates keeps its row with the JSON value null as its geometry (never an SQL null: the column is NOT NULL).

The rule's build definitions (service_area_*) go to the table DEFINITIONS of the same in-memory catalog, which the stage stg_pub__service_area_definition
serves: a Python model returns one relation, and the build runs once. The rule's file is var pub_target.service_areas_file, handed over as the config
value service_areas_file (pub_build.yml), relative to dbt/."""

import importlib.util
import json
import sys

COLUMNS = ("station_key", "geometry", "label_lon", "label_lat", "frame_col")
DEFINITIONS = "memory.main.stg_pub__service_area_definition_rows"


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


def in_file_order(numbered):
    """The lines of [(text, row number)] by their number, which must be 1 to n: a line lost or read twice raises."""
    ordered = sorted(numbered, key=lambda r: r[1])
    if [n for _, n in ordered] != list(range(1, len(ordered) + 1)):
        raise ValueError("the service-area export's row numbers are not 1 to n")
    return [text for text, _ in ordered]


def rows(lines, coverage, service_areas_file):
    """([pub.service_area's columns but run_id, the geometry as JSON text], [(name, value, unit)]) in the export's order. Raises on every stop."""
    rule = _module("pgdt_service_areas", service_areas_file)
    try:
        geo, units = rule.parse_input(lines)
        built, definitions = rule.build(geo, units, rule.TOLERANCE_DEG, expected_units=coverage)
    except SystemExit as stop:
        raise ValueError(str(stop)) from None
    unplaced = sum(r["geometry"] is None for r in built)
    if unplaced != int(definitions["service_area_unplaced"][0]):
        raise ValueError(f"{unplaced} units have no geometry, but the build records service_area_unplaced = {definitions['service_area_unplaced'][0]}")
    out = [(r["station_key"], json.dumps(r["geometry"], separators=(",", ":")), r["label_lon"], r["label_lat"], r["frame_col"]) for r in built]
    return out, [(name, value, unit or None) for name, (value, unit) in sorted(definitions.items())]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    numbered = dbt.source("pub_inputs", "service_area").project("json, ordinality").fetchall()
    coverage = headline([r[0] for r in dbt.ref("stg_pub__key_number").filter("key = 'stations.headline'").project("value").fetchall()])
    areas, definitions = rows(in_file_order(numbered), coverage, dbt.config.get("service_areas_file"))
    session.execute(f"create or replace table {DEFINITIONS} (name varchar, value varchar, unit varchar)")
    session.executemany(f"insert into {DEFINITIONS} values (?, ?, ?)", definitions)  # noqa: S608 (a constant)
    session.execute("create or replace temp table stg_pub__service_area_rows"
                    " (station_key varchar, geometry json not null, label_lon double, label_lat double, frame_col integer)")
    session.executemany("insert into stg_pub__service_area_rows values (?, ?, ?, ?, ?)", areas)
    return session.table("stg_pub__service_area_rows")
