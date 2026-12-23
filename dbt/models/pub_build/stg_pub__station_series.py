"""The run's hourly series as pub.station_series's and pub.station_mean's rows (#1613, epic #1395): (station_key, net, gross, pv, md5, mean_net_mw,
mean_pv_mw), one row per register station whose card draws a line, in byte order of the key. A table of the pub target's in-memory catalog (database
memory): nothing of it reaches pgdt_pub; pub_station_series and pub_station_mean merge it into the run's rows.

The rule is not restated here: dt/publish/station_series.py (plan) is loaded by file path, as dbt's lock has not the dt package, with the three modules
it imports, dt/publish/product_text.py, station_card.py and hourly_export.py, and hourly_export's own, dt/core/fiscal_calendar.py, placed in sys.modules
under their own names, under empty dt, dt.core and dt.publish modules where none exist; they need the standard library and numpy alone. The export is the folder of dt/publish/hourly_export.py (manifest.json and one
float16 file per engine id), named by the config value export_dir (PGDT_PUB_EXPORT); the tier file is read as bytes (source pub_inputs.tier_notes_bytes,
PGDT_PUB_TIER_NOTES). Each stop raises ValueError, so `dbt build` fails at this stage and nothing is written: the run not in metadata.build_info, no
export folder, a tier file whose sha256 is not the manifest's tier_notes_sha256, the run's pub.station (pub_station, which also orders this stage after
the roster) not the tier file's stations, a tier file the card cannot read (NotesError), and every stop of the rule (SeriesStop): a file missing from the manifest, of the wrong size or
sha256, or holding a value that is not finite. The run is the config value run_id and the rules' files product_text_file, station_card_file,
hourly_export_file, station_series_file and fiscal_calendar_file (pub_build.yml), relative to dbt/."""

import hashlib
import importlib.util
import json
import pathlib
import re
import sys
import types

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
COLUMNS = ("station_key", "net", "gross", "pv", "md5", "mean_net_mw", "mean_pv_mw")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def rules(product_text_file, station_card_file, hourly_export_file, station_series_file, fiscal_calendar_file):
    """(station_card, station_series), loaded by path with the modules they import in sys.modules; dt, dt.core and dt.publish are empty modules unless
    they exist."""
    for name in ("dt", "dt.core", "dt.publish"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name].__path__ = []
    _module("dt.publish.product_text", product_text_file)
    card = _module("dt.publish.station_card", station_card_file)
    _module("dt.core.fiscal_calendar", fiscal_calendar_file)
    _module("dt.publish.hourly_export", hourly_export_file)
    return card, _module("pgdt_station_series", station_series_file)


def plan(card, rule, run_id, export_dir, notes_bytes, roster, recorded_year):
    """[row as COLUMNS] of the run, in byte order of the key. Raises ValueError on every stop, the rule's SeriesStop raised again."""
    if not export_dir:
        raise ValueError("PGDT_PUB_EXPORT names no export folder: set it to the run's hourly export")
    export = pathlib.Path(export_dir)
    manifest = json.loads((export / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256(notes_bytes).hexdigest() != manifest.get("tier_notes_sha256"):
        raise ValueError("stop: these tier notes are not the ones the export was built with (sha256 differs)")
    if manifest.get("fiscal_year") != recorded_year:
        raise ValueError(f"stop: the export is of fiscal year {manifest.get('fiscal_year')!r} and run {run_id}'s build record of {recorded_year!r}")
    try:
        notes = card.check_notes(json.loads(notes_bytes.decode("utf-8")))
    except card.NotesError as stop:
        raise ValueError(str(stop)) from None
    if set(roster) != set(notes["stations"]):
        raise ValueError(f"pub.station holds {len(set(roster))} stations of run {run_id} and the tier file {len(notes['stations'])}: build the roster from the"
                         " same tier file")
    try:
        rows = rule.plan(notes, manifest, lambda path: (export / path).read_bytes())
    except rule.SeriesStop as stop:
        raise ValueError(str(stop)) from None
    return [(r["key"], r["net"], r["gross"], r["pv"], r["md5"], r["mean_net"], r["mean_pv"]) for r in rows]


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    card, rule = rules(*(dbt.config.get(k) for k in ("product_text_file", "station_card_file", "hourly_export_file", "station_series_file",
                                                     "fiscal_calendar_file")))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__station_series_build", replace=True)
    dbt.ref("pub_station").create_view("stg_pub__station_series_roster", replace=True)
    recorded = session.execute("select fiscal_year from stg_pub__station_series_build where run_id = ?", [run_id]).fetchall()
    if len(recorded) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    contents = [r[0] for r in dbt.source("pub_inputs", "tier_notes_bytes").project("content").fetchall()]
    if len(contents) != 1 or not contents[0]:
        raise ValueError(f"the tier file is not one file with content ({len(contents)} read): set PGDT_PUB_TIER_NOTES to the run's file")
    roster = [r[0] for r in session.execute("select station_key from stg_pub__station_series_roster where run_id = ?", [run_id]).fetchall()]
    rows = plan(card, rule, run_id, dbt.config.get("export_dir"), bytes(contents[0]), roster, recorded[0][0])
    session.execute("create or replace temp table stg_pub__station_series_rows (station_key varchar, net blob, gross blob, pv blob, md5 varchar,"
                    " mean_net_mw float, mean_pv_mw float)")
    session.executemany("insert into stg_pub__station_series_rows values (?, ?, ?, ?, ?, ?, ?)", rows)
    return session.table("stg_pub__station_series_rows")
