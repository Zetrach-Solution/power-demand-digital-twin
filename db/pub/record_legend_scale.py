#!/usr/bin/env python3
"""Record the map's legend scale (`legend_scale_mw`) on a run, derived from the net series the run already holds.

    python db/pub/record_legend_scale.py --run-id R                                 # dry run: reads the series, prints the scale it would record
    ALLOW_DB_WRITE=1 python db/pub/record_legend_scale.py --run-id R --apply        # records it in one transaction, then reads it back

The value is never typed: it is the rule of dt/publish/legend_scale.py applied to pub.station_series for the stations the run marks ranking-eligible (pub.station.rank_eligible_member).
Stops before it writes on: a run not in metadata.build_info; a sealed run; a run that already records the definition (nothing is overwritten); no eligible station with a series.
Refuses any container not named pgdt_pub*. The series are read in chunks, so no request holds more than one chunk of hex in memory.
"""
import argparse
import os
import pathlib
import re
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import apply_pub  # noqa: E402

from dt import db  # noqa: E402
from dt.publish import legend_scale  # noqa: E402

RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,64}")
CHUNK = 250


def eligible_series(name, run, chunk=CHUNK, reader=None):
    """Yield each ranking-eligible station's net as a float16 array, in key order, `chunk` stations per database request."""
    read = reader or (lambda sql: apply_pub.psql(name, sql, read_only=True))
    offset = 0
    while True:
        out = read(db.bind("SELECT encode(q.net, 'hex') FROM pub.station s JOIN pub.station_series q ON q.run_id = s.run_id AND q.station_key = s.station_key "
                           "WHERE s.run_id = %s AND s.rank_eligible_member ORDER BY s.station_key COLLATE \"C\" LIMIT %s OFFSET %s", [run, int(chunk), int(offset)]))
        lines = [x for x in out.split() if x]
        for line in lines:
            yield np.frombuffer(bytes.fromhex(line), dtype="<f2")
        if len(lines) < chunk:
            return
        offset += chunk


def script(run, value):
    if not re.fullmatch(r"[0-9]+\.[0-9]{4}", value):
        sys.exit(f"stop: the legend scale would be {value!r}: not a number with four decimals")
    return db.bind("BEGIN;\nINSERT INTO metadata.build_definition (run_id, name, value, unit) VALUES (%s, %s, %s, 'MW');\nCOMMIT;\n", [run, legend_scale.NAME, value])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    run = args.run_id
    if not RUN_ID.fullmatch(run):
        sys.exit(f"refusing run id {run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
    if args.apply and os.environ.get("ALLOW_DB_WRITE") != "1":
        sys.exit("refusing to write to the publication database. Set ALLOW_DB_WRITE=1 to opt in (in an Operator slot).")
    name = apply_pub.container()
    if args.apply:
        apply_pub.refuse_if_sealed(run, name)
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_info WHERE run_id = %s", params=[run]).strip() != "1":
        sys.exit(f"run {run} is not in metadata.build_info")
    if apply_pub.psql(name, "SELECT count(*) FROM metadata.build_definition WHERE run_id = %s AND name = %s", params=[run, legend_scale.NAME]).strip() != "0":
        sys.exit(f"run {run} already records {legend_scale.NAME}: nothing is overwritten")
    try:
        value = legend_scale.legend_scale(eligible_series(name, run))
    except ValueError as e:
        sys.exit(f"stop: {e}")
    print(f"run {run}: {legend_scale.NAME} = {value} MW ({legend_scale.PERCENTILE}th percentile of |net| over the ranking-eligible stations and all hours, at least {legend_scale.FLOOR_MW:g})")
    if not args.apply:
        print("dry run: nothing was written. Add --apply (with ALLOW_DB_WRITE=1) to record it.")
        return 0
    apply_pub.psql(name, data=script(run, value).encode("utf-8"))
    got = apply_pub.psql(name, "SELECT value || chr(9) || unit FROM metadata.build_definition WHERE run_id = %s AND name = %s", params=[run, legend_scale.NAME]).strip()
    if got != f"{value}\tMW":
        sys.exit(f"COMMITTED, but the definition reads back as {got!r}, not {value!r}: look before anything else is done")
    print("recorded and read back equal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
