#!/usr/bin/env python3
"""Persist the v6.5 estimate, one run per utility area, and register every run.

The engine is dt/engine/estimate/v6_5, imported and never copied. For the areas
asked for, this script:

  1. prepares the target table (a trial's; the published table is the migrations', and is never created here);
  2. registers each area's run through dt.registry.runs, recording its code, model
     and data versions (IWA-75, IWA-79). Every area is registered before any
     estimate is computed or any row written. If a registration is refused, the
     script stops and no estimate rows are written. Registrations already made
     stay in the log, which is append-only by design, and the script names them on
     the way out;
  3. computes the area's hourly net flow, total demand and PV;
  4. replaces that run's rows in the target table and checks the row count.

Two targets, chosen by the run-id prefix:

  published   the default prefix (conf/run/fy2024.yaml run_id_prefix). Rows go to
              lab_data.estimated_demand, and the run record goes to
              lab_data.estimation_run. Replacing the published baseline needs
              ALLOW_DB_WRITE=1, a dump first (db/BOOTSTRAP.md section 2), and the
              database role that writes it, pgdt_engine (db/migrate_080; pgdt_pipeline's
              estimate task sets DT_DB_ROLE=pgdt_engine and its DSN file).
  trial       any other prefix, e.g. DT_RUN_PREFIX=trial_0911_. Rows go to
              exp_estimation.estimated_demand; lab_data.estimated_demand and
              lab_data.estimation_run are not touched. The registration is appended
              to lab_data.run_registration like any other. The parent is the area's
              current champion, where there is one.

Scores are not written here. The model's builder does not score its own output
(project charter, principle 2): the validator's scorer attaches metrics to a run.
Until 2026-09 this script copied monthly metrics from a summary file that scores
an intermediate model rather than the stored run (H0, IWA-67). When a published
run is replaced, the metrics it carried are moved under "superseded", because they
scored the rows that were just deleted.

Environment:
  DT_RUN_PREFIX            run-id prefix; anything but the default makes a trial
  ALLOW_DB_WRITE=1         required to replace the published runs
  DT_ALLOW_DIRTY=1         register from a dirty tree; the hash of the diff is recorded
  DT_ACCEPT_INPUT_CHANGE   why the run is registered although its inputs moved (recorded)

Usage:
  DT_RUN_PREFIX=trial_0911_ python pipelines/persist_stage2_fy2024.py OKINAWA
"""
import json
import os
import pathlib
import shutil
import sys
import tempfile

import numpy as np
import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
sys.path.insert(0, str(_R))
from dt import config as _cfg  # noqa: E402
from dt.db import bind as _bind  # noqa: E402
from dt.engine import registry as _engines  # noqa: E402
from dt.registry import runs as _runs  # noqa: E402

# The engine is the registry's champion (decision 0034): persist calls its interface and imports no engine. What the engine module used to
# supply is read from conf/ where it always came from, so the values are the ones it gave (tests/unit/test_persist_engine_seam.py holds them equal).
_ENTRY = _engines.champion()
MODEL_VERSION = _ENTRY["params"]
ENGINE_ID = _ENTRY["module"]                                                        # what the run record has always stored
ROOT = str(_cfg.ROOT)
_ALL = _cfg.regions()
_RUN = _cfg.run("fy2024")
IDX = pd.date_range(_RUN["period"]["start"], periods=_RUN["period"]["hours"], freq="h")
Z1_GATE = tuple(_cfg.model(MODEL_VERSION)["level"]["z1_gate"])
FY = int(_RUN["fiscal_year"])
DEFAULT_PREFIX = _RUN["run_id_prefix"]
COLUMNS = "run_id,utility,fiscal_year,station_id,ts,demand_net_mw,demand_gross_mw,pv_mw,src"
PUBLISHED_TABLE = "lab_data.estimated_demand"
TRIAL_TABLE = "exp_estimation.estimated_demand"
SUMMARY = pathlib.Path(ROOT) / "artifacts/out/persist_stage2_summary.csv"
SUMMARY_COLUMNS = ["utility", "stations", "rows", "z1", "net_mw", "gross_mw", "pv_mw", "f_src"]
CHUNK = 150                      # stations per CSV chunk, to bound memory

# Every table this script writes is spelled out below, so the write-direction
# contract (C23) sees it. Do not build these names from variables.
DELETE_SQL = {
    PUBLISHED_TABLE: "DELETE FROM lab_data.estimated_demand WHERE {where}",
    TRIAL_TABLE: "DELETE FROM exp_estimation.estimated_demand WHERE {where}",
}
# The load reads the CSV from psql's own stdin (pstdin), so it can share one transaction
# with the DELETE above (review S3 of Zetrach-Solution/power-grid-dt-history#27).
COPY_SQL = {
    PUBLISHED_TABLE: "\\copy lab_data.estimated_demand(" + COLUMNS + ") FROM pstdin WITH (FORMAT csv)",
    TRIAL_TABLE: "\\copy exp_estimation.estimated_demand(" + COLUMNS + ") FROM pstdin WITH (FORMAT csv)",
}
TRIAL_DDL = "CREATE TABLE IF NOT EXISTS exp_estimation.estimated_demand (LIKE lab_data.estimated_demand)"
TRIAL_INDEX = ("CREATE INDEX IF NOT EXISTS estimated_demand_run_idx "
               "ON exp_estimation.estimated_demand (run_id, utility, fiscal_year)")
SLOT_SQL = """INSERT INTO lab_data.estimation_run
  (run_id, utility, method, period_start, period_end, params, git_commit, created_by, created_at,
   is_published, notes, metrics, season, fy, rep_week, engine, level_method, persist_record)
  VALUES (%(run_id)s, %(utility)s, 'stage2_pvaware_unified', %(start)s, %(end)s, %(params)s::jsonb, %(commit)s,
          current_user, now(), false, %(notes)s, '{}'::jsonb, 'fullyear', %(fy)s, NULL,
          %(engine)s, 'capacity_structuralLF_sectorcurve', %(persist_record)s::jsonb)
  ON CONFLICT (run_id) DO UPDATE SET
    params = EXCLUDED.params, git_commit = EXCLUDED.git_commit, created_by = EXCLUDED.created_by,
    created_at = EXCLUDED.created_at, notes = EXCLUDED.notes, engine = EXCLUDED.engine,
    level_method = EXCLUDED.level_method, persist_record = EXCLUDED.persist_record,
    metrics = CASE WHEN lab_data.estimation_run.metrics = '{}'::jsonb THEN '{}'::jsonb
                   ELSE jsonb_build_object('superseded', lab_data.estimation_run.metrics,
                                           'superseded_at', now()::text,
                                           'reason', 'rows replaced by a re-run of persist; '
                                                     'awaiting the validator''s scorer') END"""


def persist_record(stations, src, rows_per_station, utility):
    """What the run's rows contain, recorded in the transaction that writes them (migrate_056): stations, rows and the stations by source layer.

    Kept here and not imported from dt/registry/run_record.py: that module reads the record back (C15), and the engine's side imports nothing
    of the validation side.
    tests/unit/test_run_record.py holds this equal to run_record.build and to a fresh count of the rows."""
    by_src = {}
    for sid, s in zip(stations, src, strict=False):
        by_src.setdefault(str(s), []).append([utility, str(sid)])
    for k in by_src:
        by_src[k].sort()
    n = sum(len(v) for v in by_src.values())
    return {"fiscal_year": FY, "stations": n, "rows": n * int(rows_per_station), "by_src": dict(sorted(by_src.items())), "recorded_by": "persist"}


def target_for(prefix):
    """(table, published) for a run-id prefix, or stop and say why."""
    if prefix == DEFAULT_PREFIX:
        if os.environ.get("ALLOW_DB_WRITE") != "1":
            sys.exit("\n".join([
                "[guard] the default run ids are the published baseline; writing them deletes and replaces it.",
                "  For a comparison run, set DT_RUN_PREFIX=trial_<date>_ (rows go to exp_estimation).",
                "  To replace the baseline, dump first (db/BOOTSTRAP.md section 2), then set ALLOW_DB_WRITE=1.",
                "  See docs/reports/RERUN.md."]))
        return PUBLISHED_TABLE, True
    if prefix.startswith("stage2_pvaware"):
        sys.exit("[guard] a trial DT_RUN_PREFIX must not start with 'stage2_pvaware': consumers select runs "
                 "with LIKE 'stage2_pvaware%' and would count it twice. Choose another prefix.")
    return TRIAL_TABLE, False


def build_params(utility, table):
    """What the run is configured to do.

    Configuration only, and no number typed by hand: each value comes from conf/ or
    names what holds it. Results, such as station counts and where the sector curve
    was fitted, are not configuration; they go to the summary and, for published
    runs, to the run record."""
    return {
        "engine": ENGINE_ID,
        "model_version": MODEL_VERSION,
        "utility": utility,
        "fiscal_year": FY,
        "period": dict(_RUN["period"]),
        "target": table,
        "z1_gate": list(Z1_GATE),
        "level": "capacity x LF_REAL x area adjustment x PLOAD_SCALE x P(load); "
                 "the derived constants are recorded with the registration (dt.registry.derived)",
        "shape": "hourly sector-curve regression; z2 stations take the measured shape "
                 "of their nearest measured neighbours",
        "pv": "zero-fit regional PV (lab_data.pv_regional_gen) less curtailment "
              "(public_data.pv_curtailment_fy2024), allocated by effective capacity",
        "inputs_not_read": "no measured flow or examiner statistic outside the TEPCO calibration "
                           "(the model card, docs/MODEL_CARD.md, names the inputs)",
    }


def ordered(regions):
    """Areas in the configured order. TEPCO comes first: every other area falls back on it."""
    unknown = [u for u in regions if u not in _ALL]
    if unknown:
        sys.exit(f"[persist] unknown area(s): {unknown}; expected some of {list(_ALL)}")
    return [u for u in _ALL if u in regions]


def _exec(db, sql):
    """Run a statement for its effect; stop, printing psql's message, if it fails."""
    db.psql(["-q", "-v", "ON_ERROR_STOP=1", "-c", sql], strict=True, capture_output=True)


def _columns(db, table):
    s, t = table.split(".")
    return db.text("""SELECT string_agg(column_name || ' ' || data_type, ', ' ORDER BY ordinal_position)
                       FROM information_schema.columns
                       WHERE table_schema = %s AND table_name = %s""", params=[s, t])


def prepare_trial_table(db):
    """Create the trial table, or check that an existing one still has the published shape."""
    _exec(db, TRIAL_DDL)
    if _columns(db, TRIAL_TABLE) != _columns(db, PUBLISHED_TABLE):
        sys.exit(f"[persist] {TRIAL_TABLE} no longer has the columns of {PUBLISHED_TABLE}. "
                 "It was created for an older shape; rename or drop it, then run again.")
    _exec(db, TRIAL_INDEX)


def champion(utility, db):
    r = db.text("SELECT run_id FROM lab_data.champion "
                "WHERE utility = %s AND retired_at IS NULL", params=[utility])
    return r or None


def register_all(regions, prefix, table, db, register, pending):
    """Register every area's run before anything is written. Stops on the first refusal.

    `pending` collects the run ids registered and not yet written, so a failure later
    on can say which registrations have no rows behind them."""
    allow_dirty = os.environ.get("DT_ALLOW_DIRTY") == "1"
    accept = os.environ.get("DT_ACCEPT_INPUT_CHANGE") or None
    regs = {}
    for u in regions:
        run_id = prefix + u.lower()
        parent = None if prefix == DEFAULT_PREFIX else champion(u, db)
        if parent == run_id:
            parent = None
        regs[u] = register(run_id, u, MODEL_VERSION, build_params(u, table),
                           parent_run_id=parent, allow_dirty=allow_dirty,
                           accept_input_change=accept, db=db)
        pending.append(run_id)
        print(f"[registered] {run_id}: reg_id {regs[u]}, "
              + (f"challenges {parent}" if parent else "no champion to challenge"), flush=True)
    return regs


def write_rows(u, run_id, r, table, db, scratch, record=None, pending=None):
    """Replace one run's rows in `table`, check their count and, for a published run, write
    its record, all in one transaction. Returns the summary row.

    `record(row)` returns the run-record SQL for this area, or `record` is None (trials).
    `pending` is the list of registered runs not yet written; this run leaves it the moment
    its transaction commits."""
    st, net, gross, pv, src = r["stations"], r["net"], r["gross"], r["pv"], r["src"]
    n = len(st)
    path = scratch / f"ed_{u}.csv"
    path.unlink(missing_ok=True)
    ts = IDX.strftime("%Y-%m-%d %H:%M:%S").values
    for i0 in range(0, n, CHUNK):
        i1 = min(i0 + CHUNK, n)
        pd.DataFrame({
            "run_id": run_id, "utility": u, "fiscal_year": FY,
            "station_id": np.repeat(st[i0:i1], len(IDX)),
            "ts": np.tile(ts, i1 - i0),
            "demand_net_mw": np.round(net[i0:i1].ravel(), 3),
            "demand_gross_mw": np.round(gross[i0:i1].ravel(), 3),
            "pv_mw": np.round(pv[i0:i1].ravel(), 3),
            "src": np.repeat(src[i0:i1], len(IDX)),
        }).to_csv(path, mode="a", header=False, index=False)
    expected = n * len(IDX)
    row = dict(utility=u, run_id=run_id, stations=n, rows=expected, z1=int((src == "z1").sum()),
               net_mw=round(float(net.mean(axis=1).sum())), gross_mw=round(float(gross.mean(axis=1).sum())),
               pv_mw=round(float(pv.mean(axis=1).sum())), f_src=r["f_src"])
    where = _bind("utility = %s AND fiscal_year = %s AND run_id = %s", [u, FY, run_id])
    # One transaction (IWA-131): psql -1 wraps the DELETE, the load, the row-count check and,
    # for a published run, the run record. A failure anywhere leaves the previous rows and the
    # previous record in place. The load reads the CSV from psql's stdin.
    # Every command must be ASCII. On the DSN route dt/db checks only the *first* -c for
    # non-ASCII text (dt/db/client.py:119-123), so a later non-ASCII command would go out on
    # the Windows command line in cp932 and reach the server mangled. slot_sql therefore keeps
    # the record ASCII. (That dt/db behaviour is platform's; IWA-84.)
    count_check = (f"DO $$ DECLARE n bigint; BEGIN SELECT count(*) INTO n FROM {table} WHERE {where}; "
                   f"IF n <> {expected} THEN RAISE EXCEPTION 'persist {u}: expected {expected} rows, "
                   f"found %', n; END IF; END $$")
    commands = ["-c", DELETE_SQL[table].format(where=where), "-c", COPY_SQL[table], "-c", count_check]
    if record is not None:
        # what the rows contain, recorded in the same transaction (migrate_056): C15 reads it instead of scanning the rows
        commands += ["-c", record(dict(row, record=persist_record(st, src, len(IDX), u)))]
    with open(path, "rb") as fh:
        db.psql(["-q", "-1", "-v", "ON_ERROR_STOP=1", *commands], stdin=fh, capture_output=True, strict=True)
    # Committed. Leave `pending` before anything else can fail, so a later error (a file lock
    # on the unlink below, say) is never reported as "wrote nothing" for this area.
    if pending is not None:
        pending.remove(run_id)
    path.unlink()
    return row


def slot_sql(row, reg_id, params, commit):
    """The published run record. Metrics are left to the validator, and retired on a re-run. `row["record"]` is the persist record: what the rows contain (migrate_056)."""
    slot = {**params, "registration": reg_id, "z1_stations": row["z1"], "sector_curve_source": row["f_src"]}
    persist_record = json.dumps(row["record"], sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    notes = ("FY2024 full year, hourly; net flow, total demand and PV; one engine for every area; "
             "no examiner statistic in the estimate. Scores are attached by the validator's scorer.")
    # The record is a later -c in write_rows' psql call, so its SQL must be ASCII (see the
    # comment there). JSON's \uXXXX escapes keep it so, and jsonb decodes them: the stored
    # value is the same as before. A JSON text with a backslash in it (an escape) is bound as
    # an E'' string with the backslash doubled: other text, the same value.
    params_json = json.dumps(slot, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)
    return _bind(SLOT_SQL, dict(run_id=row["run_id"], utility=row["utility"],
                                start=str(IDX[0].date()), end=str(IDX[-1].date()), params=params_json,
                                commit=(commit or "")[:7], notes=notes, fy=f"FY{FY}", engine=ENGINE_ID, persist_record=persist_record))


def write_summary(rows, published, scratch):
    """Published runs update the results file of record, area by area; trials write to scratch."""
    new = pd.DataFrame(rows)
    if not published:
        p = scratch / "persist_summary_trial.csv"
        new.to_csv(p, index=False, encoding="utf-8-sig")
        return p
    old = pd.read_csv(SUMMARY, encoding="utf-8-sig") if SUMMARY.exists() else pd.DataFrame(columns=SUMMARY_COLUMNS)
    out = pd.concat([old[~old.utility.isin(new.utility)], new[SUMMARY_COLUMNS]], ignore_index=True)
    out["_o"] = out.utility.map({u: i for i, u in enumerate(_ALL)})
    out.sort_values("_o").drop(columns="_o").to_csv(SUMMARY, index=False, encoding="utf-8-sig")
    return SUMMARY


def main(argv, db=None, compute=None, register=None):
    """`db`, `compute` and `register` are replaceable for tests; the defaults are the real ones.

    The scratch directory is made here and removed here, whatever happens (an error, a refused run, a
    trial): a run used to leave one behind in the temp directory every time (52 from one reviewer alone).
    One per process, not a fixed path: two runs at once must not delete and rewrite each other's CSV
    (IWA-150)."""
    scratch = pathlib.Path(tempfile.mkdtemp(prefix=f"persist_stage2_{os.getpid()}_"))
    try:
        return _main(argv, db, compute, register, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _main(argv, db, compute, register, scratch):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    if db is None:
        from dt import db
    engine = _engines.create(_ENTRY, compute=compute) if compute else _engines.create(_ENTRY)
    register = register or _runs.register
    regions = ordered([a.upper() for a in argv] or list(_ALL))
    prefix = os.environ.get("DT_RUN_PREFIX", DEFAULT_PREFIX)
    table, published = target_for(prefix)
    print(f"[persist] {', '.join(regions)} -> {table} as {db.text('SELECT current_user')} "
          f"({db.describe()['route']})", flush=True)

    if published:
        # replacing the published baseline excludes the gate and other writers (IWA-150)
        from dt.db import lock as _dblock
        _dblock.acquire_for_process("persist_stage2_fy2024")
        # No DDL here: the table and its partitions are Flyway's (decision 0064), and pgdt_engine, which this runs as, creates nothing (migrate_080).
    else:
        prepare_trial_table(db)

    pending, rows = [], []
    try:
        regs = register_all(regions, prefix, table, db, register, pending)
        engine.fit()                            # the TEPCO calibration: the fallback basis for every other area (persisted only if TEPCO is asked for)
        for u in regions:
            run_id = prefix + u.lower()
            r = engine.predict(u)
            record = None
            if published:
                commit, params, reg = _runs.code_state()["commit"], build_params(u, table), regs[u]
                record = lambda row, reg=reg, params=params, commit=commit: slot_sql(row, reg, params, commit)   # noqa: E731
            row = write_rows(u, run_id, r, table, db, scratch, record=record, pending=pending)
            rows.append(row)
            print(f"{u:9} {row['stations']:>5} stations {row['rows']:>11,} rows (z1 {row['z1']:>3})  "
                  f"net {row['net_mw']:>6} MW  total demand {row['gross_mw']:>6} MW  PV {row['pv_mw']:>5} MW  "
                  f"sector curve: {row['f_src']}", flush=True)
    finally:
        if pending:
            sys.stderr.write("[persist] registered, but this run wrote nothing for them: their rows and "
                             "any run record were never started or rolled back, so the previous ones "
                             "stand: " + ", ".join(pending) + "\n")

    where = write_summary(rows, published, scratch)
    s = pd.DataFrame(rows)
    if not published:
        # a trial's summary file is in the scratch directory, which is removed: print it instead of keeping it
        print("\n[trial summary] (not kept)\n" + s.to_string(index=False))
        where = "printed above, not kept (a trial)"
    print(f"\n[persisted] {len(s)} area(s), {int(s.stations.sum())} stations, {int(s.rows.sum()):,} rows "
          f"in {table}; summary {where}")
    print(f"  net {s.net_mw.sum():,} MW, total demand {s.gross_mw.sum():,} MW, PV {s.pv_mw.sum():,} MW, "
          f"z1 {int(s.z1.sum())} stations")
    print(f"  trail: python -m dt trail {rows[0]['run_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
