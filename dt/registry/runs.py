"""Each area's champion run (IWA-75, db/migrate_019): which run of `lab_data.estimation_run` counts as current for an area.

A consumer that builds what people look at selects an area's estimate by champion, never by a literal run id:

    from dt.registry import runs
    runs.champions()                           # {area: run_id}; stops when an area has none or two
    f"... WHERE run_id IN {runs.CHAMPION_RUNS}"
    runs.promote("TEPCO", "<run id>", reason="...", decision_ref="IWA-nn")

dbt reads the same pointer as the model `champion_run` (dbt/models/), over the view `canonical.v_champion_run` (migrate_202612231600): a dbt test or
model that needs an area's current run joins that model (#1715). The publication build reads the view too: `db/pub/build_values.sql` and
`db/pub/station_roster_input.sql` join it as `pgdt_ops_ro` through `pgdt_read` (migrate_202612250000, #2101), so a promotion reaches the next build.

The registration this module wrote with every run (`lab_data.run_registration`, `lab_data.run_input`) retired with decision 0082 point 2
(#1241): every estimate run is an MLflow run (`dt/registry/tracking.py`), and its row of `lab_data.estimation_run` carries the MLflow run
id (`mlflow_run_id`, migrate_202612181400). The two tables stay as append-only history. A champion still names a registration
(`lab_data.champion.reg_id`), so `promote` takes the latest registration of a run that has one; moving the area champions to the MLflow
Model Registry's alias is the follow-up the pull request of #1241 names.
"""

import json
import pathlib
import sys
import types
from collections.abc import Sequence
from typing import Any

# The binding dt/db uses on its own routes: promote() sends its statement through psql -c, so it binds here.
from dt.db import bind

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ── the registry ─────────────────────────────────────────────────────────────


def _db() -> types.ModuleType:
    from dt import db

    return db


def present(db: Any = None) -> bool:  # db: dt.db, or a stand-in with its text(), rows() and psql()
    db = db or _db()
    return db.text("SELECT to_regclass('lab_data.run_registration') IS NOT NULL") == "t"


# The rows of lab_data.champion that are current. A consumer that selects an area's estimate by champion writes `run_id IN CHAMPION_RUNS` (or asks champion_of) instead of a
# literal run id; it also calls champions() once at its start, because a select by champion over an empty table returns no rows and a silent empty result is a shrunken one.
CHAMPION_RUNS = "(SELECT run_id FROM lab_data.champion WHERE retired_at IS NULL)"


def champions(regions: Sequence[str] | None = None, db: Any = None) -> dict[str, str]:
    """{area: run_id} of the current champions. Stops, naming them, when the registry is absent or any area in `regions` (default: conf/run/fy2024.yaml) has none or two."""
    db = db or _db()
    if regions is None:
        import yaml

        regions = yaml.safe_load(
            (ROOT / "conf" / "run" / "fy2024.yaml").read_text(encoding="utf-8")
        )["regions"]
    if not present(db):
        sys.exit(
            "[runs] lab_data.champion does not exist (migrate_019 is not applied); no consumer can select by champion."
        )
    rows = [
        l.split("|")
        for l in db.text(
            "SELECT utility || '|' || run_id FROM lab_data.champion WHERE retired_at IS NULL ORDER BY 1"
        ).splitlines()
        if l.strip()
    ]
    out: dict[str, list[str]] = {}
    for u, r in rows:
        out.setdefault(u, []).append(r)
    bad = [u for u in regions if len(out.get(u, [])) != 1]
    if bad:
        sys.exit(
            "[runs] no single current champion for: "
            + ", ".join(f"{u} ({len(out.get(u, []))})" for u in bad)
            + ". A consumer that selects by champion would read nothing for them."
        )
    return {u: out[u][0] for u in regions}


def champion_of(utility: str, db: Any = None) -> str:
    """The run id of one area's current champion; stops when there is not exactly one."""
    return champions([utility], db)[utility]


def latest(run_id: str | None, db: Any = None) -> dict[str, Any] | None:
    """The latest registration of a run, with its inputs, or None."""
    db = db or _db()
    if not run_id or not present(db):
        return None
    r = db.text(
        """SELECT row_to_json(r) FROM (
                      SELECT * FROM lab_data.run_registration WHERE run_id = %s
                      ORDER BY reg_id DESC LIMIT 1) r""",
        params=[run_id],
    )
    if not r:
        return None
    reg = json.loads(r)
    ins = db.text(
        """SELECT coalesce(json_agg(i ORDER BY kind, name), '[]') FROM lab_data.run_input i
                      WHERE reg_id = %s""",
        params=[reg["reg_id"]],
    )
    reg["inputs"] = json.loads(ins)
    return reg


def promote(
    utility: str, run_id: str, reason: str, decision_ref: str | None = None, db: Any = None
) -> int:
    """Make this run's latest registration the area's champion. The only way one changes."""
    db = db or _db()
    reg = latest(run_id, db)
    if reg is None:
        sys.exit(f"[runs] {run_id} has no registration; only a registered run can be champion.")
    sql = bind(PROMOTE_SQL, [utility, utility, run_id, reg["reg_id"], reason, decision_ref])
    db.psql(["-q", "-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)
    return reg["reg_id"]


# promote(): retire the area's champion and insert the new one, in one transaction (psql -c runs it as one).
PROMOTE_SQL = (
    "BEGIN; UPDATE lab_data.champion SET retired_at = now() "
    "WHERE utility = %s AND retired_at IS NULL; "
    "INSERT INTO lab_data.champion (utility, run_id, reg_id, reason, decision_ref) "
    "VALUES (%s, %s, %s, %s, %s); COMMIT;"
)
