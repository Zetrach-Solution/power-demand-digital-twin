"""The run's typical days as pub.station_typical's rows (#1569, epic #1395): for each station of the run's series, 24 rows (month 4..12 then 1..3, weekday
then weekend), each with 24 hourly means of net, gross and PV as float32. A table of the pub target's in-memory catalog (database memory): nothing of it
reaches pgdt_pub; pub_station_typical merges it into the run's rows.

The rule is not restated here: dt/publish/station_typical.py (rows) and the definition it applies, dt/publish/hourly_export.py (typical_days), are loaded
by file path, as dbt's lock has not the dt package; both need the standard library and numpy alone. hourly_export is placed in sys.modules as
dt.publish.hourly_export, after the module it imports, dt/core/fiscal_calendar.py, as dt.core.fiscal_calendar, under empty dt, dt.core and dt.publish
modules where none exist, so station_typical's own import finds it. The series are the float16
net, gross and pv of pub.station_series (source pgdt_pub.estimated_net_flow) for the run, read in key order and CHUNK stations per request, as the
retired loader took its means over them. A stop of the rule (TypicalStop, ExportStop: both SystemExit) is raised again as a RuntimeError, so `dbt build`
fails at this stage and nothing is written. The run is the config value run_id and the rules' files hourly_export_file, station_typical_file and
fiscal_calendar_file (pub_build.yml), relative to dbt/."""

import importlib.util
import re
import sys
import types

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
COLUMNS = "station_key varchar, month smallint, daytype varchar, net float[], gross float[], pv float[]"


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rules(hourly_export_file, station_typical_file, fiscal_calendar_file):
    """(hourly_export, station_typical), loaded by path, hourly_export after the module it imports (dt.core.fiscal_calendar); dt, dt.core and dt.publish
    are empty modules unless they exist already."""
    for name in ("dt", "dt.core", "dt.publish"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    _module("dt.core.fiscal_calendar", fiscal_calendar_file)
    export = _module("dt.publish.hourly_export", hourly_export_file)
    return export, _module("pgdt_station_typical", station_typical_file)


def series(session, run_id, chunk=CHUNK):
    """Yield the run's stations' series, `chunk` per request in key order, as station_typical.rows takes them: {key, net, gross, pv} with float16 bytes."""
    offset = 0
    while True:
        got = session.execute("select station_key, net, gross, pv from stg_pub__station_typical_series where run_id = ? order by station_key limit ? offset ?",
                              [run_id, int(chunk), int(offset)]).fetchall()
        yield [{"key": k, "net": bytes(n), "gross": bytes(g), "pv": bytes(p)} for k, n, g, p in got]
        if len(got) < chunk:
            return
        offset += chunk


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    export, rule = rules(dbt.config.get("hourly_export_file"), dbt.config.get("station_typical_file"), dbt.config.get("fiscal_calendar_file"))
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__station_typical_series", replace=True)
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__station_typical_build", replace=True)
    recorded = session.execute("select fiscal_year from stg_pub__station_typical_build where run_id = ?", [run_id]).fetchall()
    if len(recorded) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    session.execute(f"create or replace temp table stg_pub__station_typical_rows ({COLUMNS})")
    for part in series(session, run_id):
        try:
            rows = rule.rows(part, recorded[0][0])
        except (rule.TypicalStop, export.ExportStop, SystemExit) as stop:     # the rules' stops; SystemExit also catches them from another copy of dt
            raise RuntimeError(str(stop)) from stop
        if rows:
            session.execute("insert into stg_pub__station_typical_rows select unnest(?), unnest(?), unnest(?), unnest(?), unnest(?), unnest(?)",
                            [[r[c] for r in rows] for c in ("key", "month", "daytype", "net", "gross", "pv")])
    return session.table("stg_pub__station_typical_rows")
