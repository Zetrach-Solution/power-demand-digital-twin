"""The run's municipality and prefecture lenses as pub.lens_unit's rows (#1609, epic #1395): (lens, unit_index, unit_key, name_ja, parent, grain,
coverage_demand, coverage_pv, centre_lon, centre_lat, geometry), one row per unit of each lens. A table of the pub target's in-memory catalog (database
memory): nothing of it reaches pgdt_pub; pub_lens_unit merges it into the run's rows.

The rule is not restated here: dt/publish/lens.py (prepare, the retired loader's, over build) is loaded by file path, as dbt's lock has not the dt
package; it needs numpy and shapely and the two modules it imports, dt/publish/hourly_export.py and dt/publish/lens_geometry.py, the latter over
dt/publish/service_areas.py, and hourly_export's own, dt/core/fiscal_calendar.py, which are placed in sys.modules under their own names, under empty
dt, dt.core and dt.publish modules where none exist. The
register is the run's pub.station (pub_station); the series are the float16 gross, pv and net of pub.station_series (source
pgdt_pub.estimated_net_flow) for the run, read in key order and CHUNK stations per request; the two input files of dt/publish/lens_inputs.py (sources
pub_inputs.lens_inputs and lens_geometry) are read as bytes, and lens_inputs_sha256 is the sha256 of the inputs file's bytes. Each stop raises
ValueError, so `dbt build` fails at this stage and nothing is written: the run not in metadata.build_info, a series of a station that is not in the
run's pub.station, an input file that is not one file, and every stop of the rule (LensStop and GeometryStop, raised again), a prefecture code with no
name among them.

Each geometry is GeoJSON text with every object's keys in jsonb's order (the shorter key first, then byte order), or null for a unit with no polygon.
The six frames and the run's lens_* build definitions go to the tables FRAMES and DEFINITIONS of the same in-memory catalog, which the stages
stg_pub__lens_frame and stg_pub__lens_definition serve: a Python model returns one relation, and the build runs once. The run is the config value
run_id and the rules' files hourly_export_file, service_areas_file, lens_geometry_file, lens_file and fiscal_calendar_file (pub_build.yml), relative
to dbt/."""

import hashlib
import importlib.util
import json
import re
import sys
import types

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
FRAMES = "memory.main.stg_pub__lens_frame_rows"
DEFINITIONS = "memory.main.stg_pub__lens_definition_rows"
COLUMNS = ("lens", "unit_index", "unit_key", "name_ja", "parent", "grain", "coverage_demand", "coverage_pv", "centre_lon", "centre_lat", "geometry")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rule(hourly_export_file, service_areas_file, lens_geometry_file, lens_file, fiscal_calendar_file):
    """lens, loaded by path, with the modules it imports in sys.modules; dt, dt.core and dt.publish are empty modules unless they exist."""
    for name in ("dt", "dt.core", "dt.publish"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    _module("dt.core.fiscal_calendar", fiscal_calendar_file)
    _module("dt.publish.hourly_export", hourly_export_file)
    _module("dt.publish.service_areas", service_areas_file)
    _module("dt.publish.lens_geometry", lens_geometry_file)
    return _module("pgdt_lens", lens_file)


def one_file(name, contents):
    """The bytes of the one file a source read: exactly one, not empty."""
    if len(contents) != 1 or not contents[0]:
        raise ValueError(f"the lens {name} file is not one file with content ({len(contents)} read): set its environment name to the run's file")
    return bytes(contents[0])


def jsonb_order(value):
    """The value with every object's keys in jsonb's order: the shorter key first, then byte order."""
    if isinstance(value, dict):
        return dict((k, jsonb_order(value[k])) for k in sorted(value, key=lambda k: (len(k.encode("utf-8")), k.encode("utf-8"))))
    if isinstance(value, list):
        return [jsonb_order(v) for v in value]
    return value


def series(session, run_id, chunk=CHUNK):
    """[{key, net, gross, pv}] of the run's stations, float16 bytes, read `chunk` per request in key order."""
    out, offset = [], 0
    while True:
        got = session.execute("select station_key, net, gross, pv from stg_pub__lens_series where run_id = ? order by station_key limit ? offset ?",
                              [run_id, int(chunk), int(offset)]).fetchall()
        out += [dict(key=key, net=bytes(net), gross=bytes(gross), pv=bytes(pv)) for key, net, gross, pv in got]
        if len(got) < chunk:
            return out
        offset += chunk


def build(lens_rule, inputs_bytes, geometry_bytes, series_rows, register, year):
    """([unit row as COLUMNS], [(lens, variable, frame)], [(name, value, unit)]) of the run, over the hours of its recorded fiscal `year`. Raises on every stop."""
    strays = sorted(set(r["key"] for r in series_rows) - set(register))
    if strays:
        raise ValueError(f"pub.station_series holds {len(strays)} stations of the run that are not in its pub.station, first {strays[0]!r}")
    stops = (lens_rule.LensStop, sys.modules["dt.publish.lens_geometry"].GeometryStop)
    try:
        prepared = lens_rule.prepare(json.loads(inputs_bytes.decode("utf-8")), json.loads(geometry_bytes.decode("utf-8")), series_rows, set(register), year)
    except stops as stop:
        raise ValueError(str(stop)) from None
    units = []
    for u in prepared["units"]:
        geometry = None if u["geometry"] is None else json.dumps(jsonb_order(json.loads(u["geometry"])), separators=(",", ":"))
        units.append(tuple(geometry if c == "geometry" else u[c] for c in COLUMNS))
    frames = [(lens, variable, frame) for (lens, variable), frame in sorted(prepared["frames"].items())]
    definitions = dict(prepared["definitions"])
    definitions["lens_inputs_sha256"] = (hashlib.sha256(inputs_bytes).hexdigest(), "sha256")
    return units, frames, [(name, value, unit or None) for name, (value, unit) in sorted(definitions.items())]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    lens_rule = rule(*(dbt.config.get(k) for k in ("hourly_export_file", "service_areas_file", "lens_geometry_file", "lens_file", "fiscal_calendar_file")))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__lens_build", replace=True)
    dbt.ref("pub_station").create_view("stg_pub__lens_roster", replace=True)
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__lens_series", replace=True)
    recorded = session.execute("select fiscal_year from stg_pub__lens_build where run_id = ?", [run_id]).fetchall()
    if len(recorded) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    inputs_bytes = one_file("inputs", [r[0] for r in dbt.source("pub_inputs", "lens_inputs").project("content").fetchall()])
    geometry_bytes = one_file("geometry", [r[0] for r in dbt.source("pub_inputs", "lens_geometry").project("content").fetchall()])
    register = [r[0] for r in session.execute("select station_key from stg_pub__lens_roster where run_id = ?", [run_id]).fetchall()]
    units, frames, definitions = build(lens_rule, inputs_bytes, geometry_bytes, series(session, run_id), register, recorded[0][0])
    session.execute(f"create or replace table {FRAMES} (lens varchar, variable varchar, frame blob)")
    session.executemany(f"insert into {FRAMES} values (?, ?, ?)", frames)  # noqa: S608 (a constant)
    session.execute(f"create or replace table {DEFINITIONS} (name varchar, value varchar, unit varchar)")
    session.executemany(f"insert into {DEFINITIONS} values (?, ?, ?)", definitions)  # noqa: S608 (a constant)
    session.execute("create or replace temp table stg_pub__lens_rows (lens varchar, unit_index integer, unit_key varchar, name_ja varchar, parent varchar,"
                    " grain varchar, coverage_demand real, coverage_pv real, centre_lon double, centre_lat double, geometry json)")
    session.executemany("insert into stg_pub__lens_rows values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", units)
    return session.table("stg_pub__lens_rows")
