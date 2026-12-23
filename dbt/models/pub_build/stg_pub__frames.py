"""The run's member frames as pub.frames's rows (#1591, epic #1395): (variable, frame, column_order), one row for each of net, pv and demand. A table
of the pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub; pub_frames merges it into the run's rows.

The rule is not restated here: dt/publish/station_frames.py (build, blank_columns) is loaded by file path, as dbt's lock has not the dt package; it
needs numpy and the two modules it imports, dt/publish/hourly_export.py and dt/core/disclosure_rules.py (the standard library alone), which are placed
in sys.modules under their own names, hourly_export after the module it imports, dt/core/fiscal_calendar.py (the standard library alone), under empty dt, dt.core and dt.publish modules where none exist. The units are the run's pub.service_area
(pub_service_area) in frame_col order, a unit placed unless its geometry is the JSON value null; the series are the float16 net, pv and gross of
pub.station_series (source pgdt_pub.estimated_net_flow) for the run, read in key order and CHUNK stations per request. Each stop raises ValueError, so
`dbt build` fails at this stage and nothing is written: a frame_col that is not 0 to n-1, n other than stations.headline (stg_pub__key_number), units
that are not the run's pub.station, a series of a station that is not a unit, a pv or demand frame whose counts or blank columns are not the net
frame's, and every stop of the rule (FramesStop, raised again).

The rule's build definitions (frames_*, frames_pv_*, frames_demand_*) go to the table DEFINITIONS of the same in-memory catalog, which the stage
stg_pub__frames_definition serves: a Python model returns one relation, and the build runs once. The run is the config value run_id and the rules'
files hourly_export_file, disclosure_rules_file, station_frames_file and fiscal_calendar_file (pub_build.yml), relative to dbt/."""

import importlib.util
import re
import sys
import types

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
DEFINITIONS = "memory.main.stg_pub__frames_definition_rows"


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rule(hourly_export_file, disclosure_rules_file, station_frames_file, fiscal_calendar_file):
    """station_frames, loaded by path, with the two modules it imports and hourly_export's own (fiscal_calendar) in sys.modules; dt, dt.core and
    dt.publish are empty modules unless they exist."""
    for name in ("dt", "dt.core", "dt.publish"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    _module("dt.core.disclosure_rules", disclosure_rules_file)
    _module("dt.core.fiscal_calendar", fiscal_calendar_file)
    _module("dt.publish.hourly_export", hourly_export_file)
    return _module("pgdt_station_frames", station_frames_file)


def headline(values):
    """The register coverage from the stage's values of key stations.headline: exactly one, an integer."""
    if len(values) != 1 or not str(values[0]).isdigit():
        raise ValueError(f"stations.headline of docs/key_numbers.json is not one integer: {values!r}")
    return int(values[0])


def units(rows, coverage, roster):
    """(keys in column order, {key: placed}) from the run's [(station_key, frame_col, geometry type or '')] in frame_col order."""
    if [r[1] for r in rows] != list(range(len(rows))):
        raise ValueError(f"pub.service_area holds {len(rows)} units of the run whose frame_col is not 0 to n-1: build the service areas first")
    if len(rows) != coverage:
        raise ValueError(f"pub.service_area holds {len(rows)} units of the run, but the register has {coverage} (stations.headline)")
    keys = [r[0] for r in rows]
    if set(keys) != set(roster):
        raise ValueError(f"pub.service_area holds {len(keys)} units of the run and pub.station {len(roster)} stations: not the same stations")
    return keys, {r[0]: r[2] != "" for r in rows}


def series(session, run_id, chunk=CHUNK):
    """field -> key -> float16 bytes, for net, pv and gross of the run's stations, read `chunk` per request in key order."""
    out, offset = {field: {} for field in ("net", "pv", "gross")}, 0
    while True:
        got = session.execute("select station_key, net, pv, gross from stg_pub__frames_series where run_id = ? order by station_key limit ? offset ?",
                              [run_id, int(chunk), int(offset)]).fetchall()
        for key, net, pv, gross in got:
            out["net"][key], out["pv"][key], out["gross"][key] = bytes(net), bytes(pv), bytes(gross)
        if len(got) < chunk:
            return out
        offset += chunk


def frames(frames_rule, keys, placed, by_field, year):
    """([(variable, frame, column order)], [(name, value, unit)]) for every variable of the rule, over the hours of the run's recorded `year`. Raises on every stop."""
    strays = sorted(set(by_field["net"]) - set(keys))
    if strays:
        raise ValueError(f"pub.station_series holds {len(strays)} stations of the run that are not units of pub.service_area, first {strays[0]!r}")
    try:
        built = {v: frames_rule.build(keys, by_field[frames_rule.SERIES_FIELD[v]], placed, year, variable=v) for v in frames_rule.VARIABLES}
    except SystemExit as stop:                                          # FramesStop, from this copy of the rule or another
        raise ValueError(str(stop)) from None
    net_frame, net_stats, _ = built["net"]
    blanks = frames_rule.blank_columns(net_frame, len(keys), year)
    for v in frames_rule.VARIABLES:
        if built[v][1] != net_stats or frames_rule.blank_columns(built[v][0], len(keys), year) != blanks:
            raise ValueError(f"stop: the {v} frame and the net frame differ in their blank units, which one rule over the same units cannot produce")
    rows = [(v, built[v][0], list(keys)) for v in frames_rule.VARIABLES]
    return rows, sorted((name, value, unit or None) for v in frames_rule.VARIABLES for name, (value, unit) in built[v][2].items())


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    frames_rule = rule(*(dbt.config.get(k) for k in ("hourly_export_file", "disclosure_rules_file", "station_frames_file", "fiscal_calendar_file")))
    coverage = headline([r[0] for r in dbt.ref("stg_pub__key_number").filter("key = 'stations.headline'").project("value").fetchall()])
    dbt.ref("pub_service_area").create_view("stg_pub__frames_units", replace=True)
    dbt.ref("pub_station").create_view("stg_pub__frames_roster", replace=True)
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__frames_series", replace=True)
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__frames_build", replace=True)
    recorded = session.execute("select fiscal_year from stg_pub__frames_build where run_id = ?", [run_id]).fetchall()
    if len(recorded) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    unit_rows = session.execute("select station_key, frame_col, coalesce(geometry ->> 'type', '') from stg_pub__frames_units where run_id = ?"
                                " order by frame_col", [run_id]).fetchall()
    roster = [r[0] for r in session.execute("select station_key from stg_pub__frames_roster where run_id = ?", [run_id]).fetchall()]
    keys, placed = units(unit_rows, coverage, roster)
    rows, definitions = frames(frames_rule, keys, placed, series(session, run_id), recorded[0][0])
    session.execute(f"create or replace table {DEFINITIONS} (name varchar, value varchar, unit varchar)")
    session.executemany(f"insert into {DEFINITIONS} values (?, ?, ?)", definitions)  # noqa: S608 (a constant)
    session.execute("create or replace temp table stg_pub__frames_rows (variable varchar, frame blob, column_order varchar[])")
    session.executemany("insert into stg_pub__frames_rows values (?, ?, ?)", rows)
    return session.table("stg_pub__frames_rows")
