"""The run's build values, named choices and estimate run ids as metadata.build_definition's rows (#1791, epic #1395): (name, value, unit). A table of the
pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub; pub_build_definition merges it into the run's rows, and stg_pub__finding
reads its three named definitions here.

The rule is not restated here: dt/publish/build_record.py (parse_values, NAMED, definitions) is loaded by file path, as dbt's lock has not the dt package,
with dt/publish/hourly_export.py (run_ids_from_changelog, which estimate_definitions imports) placed in sys.modules as dt.publish.hourly_export, after
dt/core/fiscal_calendar.py (which hourly_export imports) as dt.core.fiscal_calendar, under empty dt, dt.core and dt.publish modules where none exist. The values are the Operator's output of db/pub/build_values.sql (`name|value|unit` lines, the file the config
value values_file names, PGDT_PUB_BUILD_VALUES); the changelog is estimate_changelog_file; both are read as UTF-8 text. Each stop raises ValueError, so
`dbt build` fails at this stage and nothing is written: the run not in metadata.build_info, no values file, and every stop of the rule (RecordStop, raised
again): a line that is not a build value, a repeated name, a non-zero exit code in the capture footer, a name that is also a named definition, and a
claim that names an estimate tag; and the changelog's parser (ExportStop, raised again). The run is the config value run_id and the rules' files build_record_file, hourly_export_file and fiscal_calendar_file (pub_build.yml),
relative to dbt/."""

import importlib.util
import pathlib
import re
import sys
import types

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rule(build_record_file, hourly_export_file, fiscal_calendar_file):
    """(build_record, hourly_export), loaded by path; hourly_export as dt.publish.hourly_export, after the module it imports, dt.core.fiscal_calendar,
    under empty dt, dt.core and dt.publish modules unless they exist."""
    for name in ("dt", "dt.core", "dt.publish"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    _module("dt.core.fiscal_calendar", fiscal_calendar_file)
    export = _module("dt.publish.hourly_export", hourly_export_file)
    return _module("pgdt_build_record", build_record_file), export


def rows(record, export, values_text, changelog_text):
    """[(name, value, unit)] of the rule, in byte order of the name. Raises ValueError on every stop of the rule and of the changelog's parser."""
    try:
        got = record.definitions(record.parse_values(values_text), changelog_text)
    except (record.RecordStop, export.ExportStop) as stop:
        raise ValueError(str(stop)) from None
    return [(d["name"], d["value"], d["unit"]) for d in got]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    values_file = dbt.config.get("values_file")
    if not values_file:
        raise ValueError("PGDT_PUB_BUILD_VALUES names no file: the Operator's output of db/pub/build_values.sql for the run")
    record, export = rule(dbt.config.get("build_record_file"), dbt.config.get("hourly_export_file"), dbt.config.get("fiscal_calendar_file"))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__build_values_build", replace=True)
    if session.execute("select count(*) from stg_pub__build_values_build where run_id = ?", [run_id]).fetchone()[0] != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    out = rows(record, export, pathlib.Path(values_file).read_text(encoding="utf-8"),
               pathlib.Path(dbt.config.get("estimate_changelog_file")).read_text(encoding="utf-8"))
    session.execute("create or replace temp table stg_pub__build_values_rows (name varchar, value varchar, unit varchar)")
    session.executemany("insert into stg_pub__build_values_rows values (?, ?, ?)", out)
    return session.table("stg_pub__build_values_rows")
