#!/usr/bin/env python3
"""Write the published capture percentage onto the published runs: the validation side's step, run after pipelines/sync_canonical.py.

`lab_data.estimation_run.t2_capture_pct` is published as `capture_fy2024` (dt/publish/gen_key_numbers.py) and shown on the map. Its one producer is
dt/validate/coverage_reconcile.py: estimated net over EGC high- plus low-voltage sales, FY2024 annual. EGC is an examiner statistic, so this step belongs
on the validation side. It used to be step 3 of pipelines/sync_canonical.py, which loaded coverage_reconcile through a dynamic import
(issue #339).

Same values, same column, same runs as before the move: each area's champion run, and every `v5r_reconciled_fy2024_%` run of the area.

    DT_DB_CONTAINER=pgdt-db python dt/validate/publish_capture.py            # after sync_canonical.py
    DT_DB_CONTAINER=pgdt-db python dt/validate/publish_capture.py --dry-run  # print the statements, write nothing
"""

import pathlib
import sys

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
sys.path.insert(0, str(_R))

from dt import db as _db  # noqa: E402
from dt.registry import runs as _runs  # noqa: E402

RECONCILED_RUNS = "v5r_reconciled_fy2024_%"
UPDATE_SQL = """UPDATE lab_data.estimation_run SET t2_capture_pct=%s
              WHERE utility=%s AND (run_id = %s OR run_id LIKE %s)"""
LOG_SQL = """INSERT INTO canonical.correction_log(actor,target,action,reason)
          VALUES ('publish_capture.py','estimation_run.t2_capture_pct',%s,
                  'the published capture, from the one measuring instrument shared with the map table; moved out of sync_canonical.py (issue 1751)')"""


def update_statements(areas, champions):
    """One UPDATE per area that has a capture percentage, as (area, statement, params): its champion run and its
    v5r_reconciled_fy2024_% runs. dt.db.bind gives the text sent. Pure, so a test can read it."""
    out = []
    for u, a in areas.items():
        if a.get("capture_pct") is None:
            continue
        out.append((u, UPDATE_SQL, [int(a["capture_pct"]), u, champions[u], RECONCILED_RUNS]))
    return out


def q(sql):
    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-tA", "-F", "|", "-c", sql], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[:400])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    champions = _runs.champions()  # a missing champion stops here, before any write
    from dt.validate import coverage_reconcile  # runs its queries when imported

    stmts = update_statements(coverage_reconcile.out["areas"], champions)
    for u, sql, params in stmts:
        if "--dry-run" in argv:
            print(f"[{u}] {' '.join(_db.bind(sql, params).split())}")
        else:
            q(_db.bind(sql, params))
    if "--dry-run" in argv:
        print(f"dry run: {len(stmts)} areas, nothing written")
        return 0
    q(_db.bind(LOG_SQL, [f"refresh from coverage_reconcile ({len(stmts)} areas)"]))
    print(f"OK: t2_capture_pct refreshed for {len(stmts)} areas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
