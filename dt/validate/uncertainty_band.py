#!/usr/bin/env python3
"""Check that `lab_data.uncertainty_band` still holds the rows it was frozen with (IWA-93).

The table is live: the view `lab_data.estimated_demand_fy2024_ub` multiplies each hour's
estimate by its ratios, and nothing else of the repository reads it but the role probes. It has no generator. It was calibrated on
2026-07-18 by a split-half on TEPCO truth (1,199 stations, fit 603 / test 596, test
coverage 73.5-82.2% at a nominal 80%), scored against the v5 estimate of that day. The
code is in neither this repository nor the pre-migration archive, the v5 estimate is in
neither database, and the split was never recorded. The table cannot be rebuilt, so it is
frozen: this module pins its six rows and fails when the table stops matching them. It is
a recorded input, not something this repository produces.

Two questions follow from that and are not decided here (IWA-93, for the project lead):

- The ratios were calibrated on the v5 estimate and are applied to today's published
  run, so their stated coverage belongs to an estimate that is no longer the one they
  scale (`docs/ACCURACY.md` section 1.8: calibration not yet verified). Re-calibrating
  would move what the map shows.
- `canonical.uncertainty_band`, the dormant P2-8 design, is read by nothing. Dropping it
  needs the project lead.

This module reads and compares. It has no write path, and none should be added. It pins:

- the rows, as text. `q10`, `q50` and `q90` are `real`, rendered by `real::text` under
  the server's default `extra_float_digits`; a client that changes that setting makes
  the check fail, not pass;
- an md5 over every column, `method` included, with `calibrated_at` rendered in UTC so
  that the session's TimeZone does not matter;
- the column names and types.

The pinned values were read on 2026-09-15 with `BEGIN READ ONLY` in `pgdt-db`.

Usage:
    DT_DB_CONTAINER=<container> python dt/validate/uncertainty_band.py
Exit 0 when the live table equals the pin, 1 on any difference.
"""

import argparse
import collections
import json
import pathlib
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent

TABLE = "lab_data.uncertainty_band"
SCHEMA = [
    ("utility", "text"),
    ("tier", "text"),
    ("daypart", "text"),
    ("q10", "real"),
    ("q50", "real"),
    ("q90", "real"),
    ("method", "text"),
    ("calibrated_at", "timestamp with time zone"),
]
# utility, tier, daypart, q10, q50, q90, calibrated_at (UTC); the daypart values are the table's own
# cjk-ok-begin: data
ROWS = [
    ("TEPCO", "z1", "夜", "0.4211", "0.9", "1.25", "2026-07-18 00:13:36.534707"),
    ("TEPCO", "z1", "昼", "0.4", "0.8261", "1.1852", "2026-07-18 00:13:36.401193"),
    ("TEPCO", "z1s", "夜", "0.6401", "1.0159", "1.4698", "2026-07-18 00:13:36.798375"),
    ("TEPCO", "z1s", "昼", "0.5177", "0.9324", "1.3742", "2026-07-18 00:13:36.672153"),
    ("TEPCO", "z2", "夜", "0.4753", "0.9638", "1.483", "2026-07-18 00:13:37.046632"),
    ("TEPCO", "z2", "昼", "0.3926", "0.8931", "1.4628", "2026-07-18 00:13:36.926467"),
]
# cjk-ok-end
# md5 over every column, method included; see MD5_SQL
MD5 = "74cf280b47691f6a3483d456ea8ee3e9"

# The rows of TABLE in a fixed order (codepoint), `calibrated_at` rendered in UTC so that the session's TimeZone does not matter.
ROWS_SQL = """SELECT coalesce(json_agg(json_build_array(utility, tier, daypart,
    q10::text, q50::text, q90::text, to_char(calibrated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US')) ORDER BY utility COLLATE "C", tier COLLATE "C", daypart COLLATE "C"), '[]') FROM lab_data.uncertainty_band"""
MD5_SQL = """SELECT md5(string_agg(concat_ws('|', utility, tier, daypart, q10::text,
    q50::text, q90::text, method, to_char(calibrated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US')), E'\\n' ORDER BY utility COLLATE "C", tier COLLATE "C", daypart COLLATE "C")) FROM lab_data.uncertainty_band"""
SCHEMA_SQL = """SELECT coalesce(json_agg(json_build_array(column_name, data_type)
    ORDER BY ordinal_position), '[]') FROM information_schema.columns
    WHERE table_schema = 'lab_data' AND table_name = 'uncertainty_band'"""


def compare(rows, md5, schema):
    """What differs between the live table and the pin. An empty list is the verdict."""
    problems = []
    schema = [tuple(s) for s in schema]
    if schema != SCHEMA:
        problems.append(f"columns {schema} differ from the pinned {SCHEMA}")
    live = collections.Counter(tuple(r) for r in rows)
    pinned = collections.Counter(ROWS)
    if not live:
        problems.append("the live table is empty")
    for r in sorted((pinned - live).elements()):
        problems.append(f"pinned row missing or changed: {r}")
    for r in sorted((live - pinned).elements()):
        problems.append(f"row not in the pin: {r}")
    if md5 != MD5:
        problems.append(
            f"md5 over every column is {md5 or '(none)'}, pinned {MD5}: "
            "a value, `method` or `calibrated_at` has changed"
        )
    return problems


def load():
    """The live rows, their md5 and the table's columns. SELECT only, through dt.db."""
    from dt import db

    rows = json.loads(db.text(ROWS_SQL) or "[]")
    schema = json.loads(db.text(SCHEMA_SQL) or "[]")
    return rows, db.text(MD5_SQL), schema


def main(argv=None):
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    problems = compare(*load())
    for p in problems:
        print(f"  {p}")
    print(
        f"{TABLE}: "
        + (
            "IDENTICAL to the IWA-93 pin"
            if not problems
            else f"{len(problems)} difference(s) from the IWA-93 pin"
        )
    )
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
