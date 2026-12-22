"""The run's served headroom (#1671, epic #1395; decision 0081 point 7): the rows of pub.station_headroom, pub.headroom_load and pub.headroom_flags,
read from the base case's Iceberg table scenario.base_case_headroom (source scenario_lake.base_case_headroom, which the DAG scenario_run with base_run writes
through pddt_scenarios.lake.write_headroom), one relation with the table each row belongs to in `tbl`. The map's two build definitions
(headroom_map_scale_mw, headroom_gridlines_mw) are left in a table of the in-memory catalog (DEFINITIONS) for stg_pub__headroom_definition. A table of
the pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub; pub_station_headroom, pub_headroom_load and pub_headroom_flags merge
it into the run's rows.

The lake holds two rows per station, reverse and load, each with the values of its side and its flag (lake.write_headroom). This inverts that layout as
lake.read_headroom does, without the lake package: the reverse row is the station's pub.station_headroom row, the load row is its pub.headroom_load row
when it holds a value (reached90 not null) and none otherwise, and both carry a pub.headroom_flags row. The lake's capacity_mw and capacity_source are
pub's operating_capacity_mw and operating_capacity_source. The rule is not restated: dt/publish/headroom.py (map_values, map_definitions) is loaded by file
path, as dbt's lock has not the dt package; it needs numpy alone.

Each stop raises ValueError, so `dbt build` fails at this stage and nothing is written: the run not in metadata.build_info; the lake holding no rows of
the run; a model_version of the lake's rows that is not the build's estimate_version; the stations not the run's pub.station keys; a station without
exactly one row of each kind; and a map scale the rule refuses (map_definitions). The run is the config value run_id and the rule's file headroom_file
(pub_build.yml), relative to dbt/."""

import datetime
import importlib.util
import re

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KINDS = ("load", "reverse")
DEFINITIONS = "memory.main.stg_pub__headroom_definition_rows"
LAKE_NAME = {"capacity_mw": "operating_capacity_mw", "capacity_source": "operating_capacity_source"}   # pddt_scenarios.lake._PLAN_NAME: the lake's name -> pub's
VALUES = ("capacity_mw", "capacity_source", "reached90", "exceeds_capacity", "long_feeder_likely", "median", "hours_above", "lowest_hour", "lowest_value",
          "duration_curve", "member_reason", "as_of", "claim_id")                       # the lake's value columns (lake._HEADROOM_VALUES), in its order
COLUMNS = ("tbl", "station_key", "kind", "operating_capacity_mw", "operating_capacity_source", "reached90", "exceeds_capacity", "long_feeder_likely",
           "median", "hours_above", "lowest_hour", "lowest_value", "duration_curve", "member_reason", "as_of", "claim_id", "basis", "reason")
TYPES = ("varchar", "varchar", "varchar", "float", "varchar", "float", "boolean", "boolean", "float", "integer", "integer", "float", "blob", "varchar",
         "date", "varchar", "varchar", "varchar")                                       # pub's real, integer, bytea and date columns


def rule(headroom_file):
    """headroom, loaded by path: it imports numpy alone."""
    spec = importlib.util.spec_from_file_location("pgdt_headroom", headroom_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def plan(lake_rows, run_id, model_version, roster):
    """key -> {'pub': row, 'load': row or None, 'flags': [two rows]}, in byte order of the key, from the lake's rows of the run as dicts. Raises on a stop."""
    if not lake_rows:
        raise ValueError(f"stop: scenario.base_case_headroom holds no rows of run {run_id}: trigger scenario_run with base_run (RUNBOOK.md, "
                         "\"The headroom of a build\"), then build again")
    versions = sorted({r["model_version"] for r in lake_rows})
    if versions != [model_version]:
        raise ValueError(f"stop: scenario.base_case_headroom holds run {run_id} of model_version {', '.join(versions)} and the build records "
                         f"estimate_version {model_version}")
    by_key = {}
    for r in lake_rows:
        by_key.setdefault(r["station_key"], []).append(r)
    if set(by_key) != set(roster):
        raise ValueError(f"stop: scenario.base_case_headroom holds {len(by_key)} stations of run {run_id} and its pub.station {len(set(roster))}, "
                         f"first difference {sorted(set(by_key) ^ set(roster))[0]!r}")
    out = {}
    for key in sorted(by_key, key=lambda k: k.encode("utf-8")):
        rows = {r["kind"]: r for r in by_key[key]}
        if sorted(r["kind"] for r in by_key[key]) != list(KINDS):
            raise ValueError(f"stop: {key} has the rows {sorted(str(r['kind']) for r in by_key[key])} in scenario.base_case_headroom, not one per kind")
        values = {kind: dict(station_key=key, **{LAKE_NAME.get(c, c): rows[kind][c] for c in VALUES}) for kind in KINDS}
        load = values["load"] if values["load"]["reached90"] is not None else None
        out[key] = {"pub": {**values["reverse"], "kind": "reverse"},
                    "load": None if load is None else {k: v for k, v in load.items() if k != "member_reason"},
                    "flags": [{"station_key": key, "kind": kind, "basis": rows[kind]["basis"], "reason": rows[kind]["reason"]} for kind in KINDS]}
    return out


def rows(entries):
    """[row as COLUMNS]: the three tables' rows of the plan, each station's reverse row, its load row where it has one, and its two flags."""
    def row(tbl, values):
        out = {c: values.get(c) for c in COLUMNS}
        if out["as_of"] is not None:
            out["as_of"] = datetime.date.fromisoformat(str(out["as_of"]))
        if out["duration_curve"] is not None:
            out["duration_curve"] = bytes(out["duration_curve"])
        return tuple({**out, "tbl": tbl}[c] for c in COLUMNS)
    out = []
    for e in entries.values():
        out.append(row("station_headroom", e["pub"]))
        if e["load"] is not None:
            out.append(row("headroom_load", e["load"]))
        out.extend(row("headroom_flags", f) for f in e["flags"])
    return out


def definitions(headroom_rule, entries):
    """[(name, value, unit)] of the map's scale and gridlines, as the rule derives them from the rows. Raises on the rule's stop."""
    try:
        return headroom_rule.map_definitions(*headroom_rule.map_values(entries))
    except ValueError as e:
        raise ValueError(f"stop: {e}") from None


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    headroom_rule = rule(dbt.config.get("headroom_file"))
    dbt.source("pgdt_pub", "build_info").create_view("stg_pub__headroom_build", replace=True)
    dbt.ref("pub_station").create_view("stg_pub__headroom_roster", replace=True)
    dbt.source("scenario_lake", "base_case_headroom").create_view("stg_pub__headroom_lake", replace=True)
    built = session.execute("select estimate_version from stg_pub__headroom_build where run_id = ?", [run_id]).fetchall()
    if len(built) != 1:
        raise ValueError(f"run {run_id} is not in metadata.build_info: load the build record first")
    roster = [k for (k,) in session.execute("select station_key from stg_pub__headroom_roster where run_id = ?", [run_id]).fetchall()]
    got = session.execute("select * from stg_pub__headroom_lake where base_run = ?", [run_id])
    names = [d[0] for d in got.description]
    entries = plan([dict(zip(names, r, strict=True)) for r in got.fetchall()], run_id, built[0][0], roster)
    named = definitions(headroom_rule, entries)
    session.execute(f"create or replace table {DEFINITIONS} (name varchar, value varchar, unit varchar)")
    session.executemany(f"insert into {DEFINITIONS} values (?, ?, ?)", named)  # noqa: S608 (a constant)
    session.execute("create or replace temp table stg_pub__headroom_rows (" + ", ".join(f"{c} {t}" for c, t in zip(COLUMNS, TYPES, strict=True)) + ")")
    session.executemany(f"insert into stg_pub__headroom_rows values ({', '.join('?' * len(COLUMNS))})", rows(entries))  # noqa: S608 (constants)
    return session.table("stg_pub__headroom_rows")
