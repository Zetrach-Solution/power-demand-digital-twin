"""The run's legend scale as metadata.build_definition's row (#1557, epic #1395): (name, value, unit) = (legend_scale_mw, the scale, MW). A table of the
pub target's in-memory catalog (database memory): nothing of it reaches pgdt_pub; pub_build_definition merges it into the run's rows.

The rule is not restated here: dt/publish/legend_scale.py (legend_scale, over the float16 net of each ranking-eligible station) is loaded by file path,
as dbt's lock has not the dt package; it needs the standard library and numpy (dbt's lock pins the engine's numpy). The series are those of
pub.station_series (source pgdt_pub.estimated_net_flow) for the run's stations that pub_station marks rank_eligible_member, read in key order and
CHUNK stations per request, as the retired loader read them. A stop of the rule (no eligible series, a non-finite value) raises, so `dbt build` fails
at this stage and nothing is written. The run is the config value run_id and the rule's file legend_scale_file (pub_build.yml), relative to dbt/."""

import importlib.util
import re
import sys

import numpy as np

CHUNK = 250
RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def eligible_series(session, run_id, chunk=CHUNK):
    """Yield each ranking-eligible station's net as a float16 array, in key order, `chunk` stations per request: the views the model names first."""
    offset = 0
    while True:
        rows = session.execute("select q.net from stg_pub__legend_scale_station s join stg_pub__legend_scale_series q"
                               " on q.run_id = s.run_id and q.station_key = s.station_key where s.run_id = ? and s.rank_eligible_member"
                               " order by s.station_key limit ? offset ?", [run_id, int(chunk), int(offset)]).fetchall()
        for (net,) in rows:
            yield np.frombuffer(bytes(net), dtype="<f2")
        if len(rows) < chunk:
            return
        offset += chunk


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    run_id = dbt.config.get("run_id")
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError(f"run id {run_id!r} is not a publication run id (seal.RUN_ID)")
    rule = _module("pgdt_legend_scale", dbt.config.get("legend_scale_file"))
    dbt.ref("pub_station").create_view("stg_pub__legend_scale_station", replace=True)
    dbt.source("pgdt_pub", "estimated_net_flow").create_view("stg_pub__legend_scale_series", replace=True)
    value = rule.legend_scale(eligible_series(session, run_id))
    session.execute("create or replace temp table stg_pub__legend_scale_rows (name varchar, value varchar, unit varchar)")
    session.execute("insert into stg_pub__legend_scale_rows values (?, ?, 'MW')", [rule.NAME, value])
    return session.table("stg_pub__legend_scale_rows")
