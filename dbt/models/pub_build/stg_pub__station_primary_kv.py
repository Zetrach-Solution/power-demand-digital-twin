"""The primary-voltage export (source pub_inputs.station_primary_kv, the output of db/pub/station_primary_kv_input.sql) as pub.station.primary_kv's
rows (#1504, epic #1395): (station_key, pri_kv, primary_kv), one per register station. A table of the pub target's in-memory catalog (database
memory): nothing of it reaches pgdt_pub; pub_station joins it to the roster and merges both into the run's pub.station.

The rule is not restated here: dt/publish/station_search.py (parse_primary_kv) is loaded by file path, as dbt's lock has not the dt package. The source
hands over each line as its JSON text, so a number where text belongs is seen and not cast: a stop of the export raises, `dbt build` fails at this
stage with its message, and nothing is written. The rule's file is var pub_target.station_search_file, handed over as the config value
station_search_file (pub_build.yml), relative to dbt/, where every dbt command runs."""

import importlib.util
import json
import sys

FORBIDDEN_IN_KEY = ("\t", "\n", "\r", "\\")


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def values(lines):
    """{key: the roster's text or None} from the export's lines, one JSON object each. Raises on a line that is not a {"key", "pri_kv"} object, on a key
    that is empty or holds a tab, a line break or a backslash, on a pri_kv that is neither text nor null, on a repeated key, and on no line at all."""
    out = {}
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            key, text = row["key"], row["pri_kv"]
        except (ValueError, KeyError, TypeError):
            raise ValueError(f"primary-voltage export, line {number}: not a " + '{"key", "pri_kv"}' + " line") from None
        if not isinstance(key, str) or not key or any(c in key for c in FORBIDDEN_IN_KEY):
            raise ValueError(f"primary-voltage export, line {number}: key {key!r} is empty or holds a tab, a line break or a backslash")
        if text is not None and not isinstance(text, str):
            raise ValueError(f"primary-voltage export, line {number}: pri_kv must be the roster's text or null")
        if key in out:
            raise ValueError(f"primary-voltage export, line {number}: key {key!r} appears twice")
        out[key] = text
    if not out:
        raise ValueError("the primary-voltage export holds no line: PGDT_PUB_PRIMARY_KV_INPUT names the output of db/pub/station_primary_kv_input.sql")
    return out


def rows(lines, station_search_file):
    """[(station_key, pri_kv, primary_kv)] in byte order of the key, primary_kv being station_search.parse_primary_kv of the roster's text."""
    rule = _module("pgdt_station_search", station_search_file)
    return sorted(((k, t, rule.parse_primary_kv(t)) for k, t in values(lines).items()), key=lambda r: r[0].encode("utf-8"))


def model(dbt, session):
    dbt.config(materialized='table', database='memory')
    lines = [r[0] for r in dbt.source("pub_inputs", "station_primary_kv").fetchall()]
    session.execute("create or replace temp table stg_pub__station_primary_kv_rows (station_key varchar, pri_kv varchar, primary_kv integer)")
    session.executemany("insert into stg_pub__station_primary_kv_rows values (?, ?, ?)", rows(lines, dbt.config.get("station_search_file")))
    return session.table("stg_pub__station_primary_kv_rows")
