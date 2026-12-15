#!/usr/bin/env python3
"""The research lane's scoring service (IWA-147, decision 0019 phase 0).

One entry point: an estimate export (a parquet file with columns run_id, utility,
station_id, ts, demand_net_mw, demand_gross_mw, pv_mw) in, the standard national
metrics out — by calling the validator's own scorers in `dt/validate`
(`station_scores.py`, decision 0004's protocol), unedited. `dt/validate` is the
validator's; this file imports it read-only and never changes it.

**Read-only, always.** Truth comes from the database through `dt.validate.station_scores
.load_truth()` — a `SELECT` only. The candidate's own estimate never touches the
database at all: `load_estimate_from_file()` reads it straight from the parquet,
replicating `station_scores.load_estimate()`'s DB pivot exactly (same wide shape,
FY2024 hours x station key) so the two are interchangeable as far as
`iter_scored()`/`cv_rmse()` can tell. This file calls nothing that writes — no
`dt.db.execute`, no `copy_from_csv`.

**The headline is TEPCO-basis, n=1,249** (matching IWA-144): TEPCO is the one area
with full station-level ground truth, at measurement quality `station` or `partial`
throughout, so it is the only area whose station count is stable across candidates
and comparable to a published number. `score_file()` still scores every area the
file and the database both cover (a candidate may want the fuller picture), but
`national_summary()` reports the TEPCO-basis figures the ticket asks for.

Usage:
    DT_DB_CONTAINER=pgdt-db python orchestration/scoring_service.py <estimate.parquet>
    DT_DB_CONTAINER=pgdt-db python orchestration/scoring_service.py <estimate.parquet> \\
        --run-name v6.6 --tracking-uri http://127.0.0.1:5500

Each call, unless `--no-mlflow` is given, logs one run to the MLflow tracking server
(the host setting MLFLOW_TRACKING_URI: the platform's, RUNBOOK "MLflow on ESI"; unset, the
research lane's `orchestration/wsl/start_mlflow.sh` on 127.0.0.1:5500): the input file's content hash, `dt/validate`'s
own commit, the station basis, n, and the metrics — so a reader can always tell what
produced a number, the same discipline `dt/registry` holds the platform lane to.
"""
import argparse
import hashlib
import json
import pathlib
import subprocess
import sys

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dt import paths  # noqa: E402
from dt.engine.estimate.v6_5 import IDX, REGIONS  # noqa: E402
from dt.validate.station_scores import cv_rmse, iter_scored, load_completeness, load_truth  # noqa: E402

STATION_BASIS = "TEPCO"          # the ticket's n=1,249 basis (see module docstring)
EXPECTED_ESTIMATE_COLUMNS = {"run_id", "utility", "station_id", "ts", "demand_net_mw"}
EXPERIMENT_NAME = "pgdt-research-lane"


class ScoringError(Exception):
    pass


def content_hash(path):
    """sha256 of the estimate file, streamed — the file is hundreds of MB."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dt_validate_commit():
    """The commit dt/validate is at, dirty or not — a scoring run is meaningless without
    knowing which scorer produced it (decision 0004)."""
    r = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--", "dt/validate"],
                       capture_output=True, text=True)
    commit = r.stdout.strip() if r.returncode == 0 else None
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "dt/validate"],
                           capture_output=True, text=True).stdout.strip()
    return commit, bool(dirty)


def service_commit():
    """The commit this file, orchestration/scoring_service.py, is at, dirty or not
    (IWA-155). `dt_validate_commit()` tracks the scorer dt/validate calls into, but a
    run's numbers depend just as much on this file's own logic — its summary, for
    one — and until this function existed, nothing did:
    the reuse key was keyed on dt_validate_commit() alone, so a change here (uncommitted
    or not) could not move the key, and a stale run got silently reused with the label
    "unchanged since the last run" for a scorer state that was not in fact unchanged.
    That is the "checker that narrowed and reported zero violations" shape CLAUDE.md
    records as case law: the idempotency key existed, it just could not see this."""
    r = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--",
                        "orchestration/scoring_service.py"], capture_output=True, text=True)
    commit = r.stdout.strip() if r.returncode == 0 else None
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--",
                            "orchestration/scoring_service.py"],
                           capture_output=True, text=True).stdout.strip()
    return commit, bool(dirty)


def load_estimate_from_file(path, utility):
    """The candidate's estimate for one utility, wide: FY2024 hours x station key. Read
    from `path` alone, never the database — mirrors
    dt.validate.station_scores.load_estimate()'s DB pivot exactly, so the frame this
    returns is interchangeable with that one as far as iter_scored()/cv_rmse() can tell.
    None when the file has no rows for this utility."""
    df = pd.read_parquet(path, columns=["utility", "ts", "station_id", "demand_net_mw"])
    df = df[df.utility == utility]
    if df.empty:
        return None
    ts = pd.to_datetime(df.ts).dt.tz_localize(None)
    ew = (df.assign(ts=ts)
            .pivot_table(index="ts", columns="station_id", values="demand_net_mw", aggfunc="first"))
    return ew.reindex(IDX)


def check_estimate_columns(path):
    """Fail with a clear reason before scoring, not partway through, when the file is not
    shaped like an estimate export."""
    import pyarrow.parquet as pq
    cols = set(pq.ParquetFile(path).schema.names)
    missing = EXPECTED_ESTIMATE_COLUMNS - cols
    if missing:
        raise ScoringError(f"[scoring_service] {path}: missing column(s) {sorted(missing)}; "
                           f"an estimate export needs {sorted(EXPECTED_ESTIMATE_COLUMNS)}")


def score_file(path, regions=REGIONS):
    """(station_scores_df, masked) for every station the file and the database both
    cover, across every area. `masked` tallies truth hours/stations mask_outliers()
    dropped, as h0_rescore.py's does."""
    check_estimate_columns(path)
    compmap = load_completeness()
    masked = {"rows": 0, "stations": 0}
    rows = []
    for U in regions:
        tw = load_truth(U)
        if tw is None:
            continue
        ew = load_estimate_from_file(path, U)
        if ew is None:
            continue
        for k, e, _t0, t, m, s in iter_scored(U, tw, ew, compmap, masked):
            rows.append(dict(area=U, station_key=k, n_hours=int(m.sum()),
                             ape=s["ape"], r=s["r"], mq=s["mq"], cv_rmse=cv_rmse(e, t, m)))
    return pd.DataFrame(rows, columns=["area", "station_key", "n_hours", "ape", "r", "mq", "cv_rmse"]), masked


def national_summary(df, basis=STATION_BASIS):
    """The headline figures on `basis` (TEPCO by default, matching IWA-144): median APE,
    r and CV-RMSE over every included station (measurement quality 'station' or
    'partial') — the same convention dt/validate/h0_rescore.py's micro_accuracy.csv and
    docs/ACCURACY.md's canonical aggregation use."""
    scope = df[df.area == basis] if basis else df
    micro = scope[scope.mq.isin(["station", "partial"])]
    if micro.empty:
        raise ScoringError(f"[scoring_service] no scored stations on basis {basis!r}; "
                           "nothing to report")
    return {"station_basis": basis, "n": int(len(micro)),
            "ape_median": round(float(micro.ape.median()), 1),
            "r_median": round(float(micro.r.median()), 3),
            "cv_rmse_median": round(float(micro.cv_rmse.median()), 1)}


def find_existing_run(tracking_uri, estimate_sha256, scorer_commit, service_commit):
    """The run already recorded for this exact (file content, scorer, service) triple,
    if any — the idempotency key of a rescore (decision 0019 phase 0, the lead's
    must-fix 1; extended to include `service_commit` by IWA-155). A rerun of the same
    week must not create a second run for an unchanged candidate — but "unchanged" has
    to mean the scoring service too, not only dt/validate, or a run scored under a
    since-changed scoring_service.py gets silently reused with a label claiming nothing
    changed. None when there is none yet.

    **Excludes a run tagged `superseded` (IWA-155, review of Zetrach-Solution/power-grid-dt-history#121, second must-fix):**
    IWA-155's two draft-era runs were tagged rather than deleted, on purpose, so the
    record is never edited — but a tag nobody reads back is not a real exclusion. Without
    this filter, the moment a *validly-keyed* run is later retired this way (a superseded
    run's own service_commit can be perfectly real), the very next rerun would find it
    again and print "reused: unchanged since the last run" for a run deliberately taken
    out of service. Superseding only holds if nothing can reuse what it marks."""
    import mlflow
    mlflow.set_tracking_uri(tracking_uri)
    exp = mlflow.get_experiment_by_name(EXPERIMENT_NAME)
    if exp is None:
        return None
    # The `superseded` tag is excluded in Python, not the filter string: MLflow's filter
    # DSL treats a missing tag as NULL, and `tags.superseded != 'true'` on a NULL is NULL
    # (neither true nor false) in the usual SQL sense — excluding every untagged run
    # along with the superseded ones, which is every ordinary run there is. Proven by a
    # direct test (review of Zetrach-Solution/power-grid-dt-history#121, second must-fix) rather than assumed.
    rows = mlflow.search_runs(
        experiment_ids=[exp.experiment_id],
        filter_string=(f"params.estimate_sha256 = '{estimate_sha256}' "
                       f"and params.scorer_commit = '{scorer_commit}' "
                       f"and params.service_commit = '{service_commit}'"),
        output_format="list")
    live = [r for r in rows if r.data.tags.get("superseded") != "true"]
    return live[0] if live else None


def refuse_missing_commits(commit, svc_commit):
    """Raises ScoringError when either the dt/validate commit or the scoring service's
    own commit is missing — the shared half of log_to_mlflow()'s refusal, pulled out so
    a caller can refuse **before** querying with an untrustworthy value, not only before
    recording one (review of Zetrach-Solution/power-grid-dt-history#121, second must-fix on IWA-155: `find_existing_run()`
    itself refuses nothing, so a caller that queries first and only checks before
    logging queries the idempotency key with exactly the value that key exists to
    guard against). `commit` is None when `git log` on `dt/validate` itself failed (a
    non-git checkout, in principle, or `git` unavailable); `svc_commit` is the same for
    `orchestration/scoring_service.py` itself (`service_commit()`, IWA-155)."""
    if not commit:
        raise ScoringError("[scoring_service] refusing: dt/validate's own git commit "
                           "could not be determined (git log failed or found nothing). "
                           "A run with no scorer commit can never be reused correctly later, and "
                           "no reader could tell what produced its numbers. Use --no-mlflow for a "
                           "quick, unrecorded check.")
    if not svc_commit:
        raise ScoringError("[scoring_service] refusing: this file's own git commit "
                           "could not be determined (git log failed or found nothing). "
                           "A run with no service commit can never be reused correctly later, and "
                           "no reader could tell what produced its numbers. Use --no-mlflow for a "
                           "quick, unrecorded check.")


def log_to_mlflow(tracking_uri, run_name, estimate_path, summary, commit, dirty,
                  svc_commit, svc_dirty):
    """Refuses to record a run with no trustworthy scorer commit (review of Zetrach-Solution/power-grid-dt-history#116,
    must-fix 2 and a later note on the same PR, via `refuse_missing_commits()`): the
    idempotency key is (estimate hash, scorer commit, service commit), so a run
    recorded without one is a provenance hole from the other side of the dirty-tree
    case below — nothing to key on later, and nothing to tell a reader what actually
    produced the numbers. Checked before the dirty check, since a dirty check on a
    None commit would raise its own, more confusing error.

    Also refuses a dirty `dt/validate` or scoring-service tree: the commit does not move
    while the tree is dirty, so a run recorded against dirty code would later be reused,
    silently, under the clean commit that eventually lands — a result nobody could
    reproduce standing in for one the code doesn't currently match. Refusing outright is
    simpler than adding dirtiness to the key: a dirty scoring is for a quick local check
    (`--no-mlflow`, or read the printed summary), never a recorded, later-reused one."""
    refuse_missing_commits(commit, svc_commit)
    if dirty:
        raise ScoringError(f"[scoring_service] refusing to record a run: dt/validate is dirty "
                           f"at {commit[:12]}. A run recorded against uncommitted scorer code "
                           "would be reused later under whatever commit eventually lands, which "
                           "may no longer match what actually scored it. Commit dt/validate "
                           "first, or use --no-mlflow for a quick, unrecorded check.")
    if svc_dirty:
        raise ScoringError(f"[scoring_service] refusing to record a run: "
                           f"orchestration/scoring_service.py is dirty at {svc_commit[:12]}. "
                           "A run recorded against uncommitted service code would be reused "
                           "later under whatever commit eventually lands, which may no longer "
                           "match what actually scored it. Commit scoring_service.py first, or "
                           "use --no-mlflow for a quick, unrecorded check.")
    import mlflow
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT_NAME)
    with mlflow.start_run(run_name=run_name):
        mlflow.log_param("estimate_file", str(estimate_path))
        mlflow.log_param("estimate_sha256", content_hash(estimate_path))
        mlflow.log_param("scorer_commit", commit)
        mlflow.log_param("scorer_dirty", dirty)
        mlflow.log_param("service_commit", svc_commit)
        mlflow.log_param("service_dirty", svc_dirty)
        mlflow.log_param("station_basis", summary["station_basis"])
        mlflow.log_metric("n", summary["n"])
        mlflow.log_metric("ape_median", summary["ape_median"])
        mlflow.log_metric("r_median", summary["r_median"])
        mlflow.log_metric("cv_rmse_median", summary["cv_rmse_median"])
        return mlflow.active_run().info.run_id


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("estimate", type=pathlib.Path, help="the estimate export (parquet)")
    ap.add_argument("--run-name", help="MLflow run name (default: the file's own name)")
    ap.add_argument("--tracking-uri", default=paths.setting("MLFLOW_TRACKING_URI", required=False) or "http://127.0.0.1:5500")
    ap.add_argument("--no-mlflow", action="store_true", help="score only; do not log a run")
    a = ap.parse_args(argv)
    if not a.estimate.exists():
        ap.error(f"{a.estimate}: not found")

    df, masked = score_file(a.estimate)
    summary = national_summary(df)
    commit, dirty = dt_validate_commit()
    svc_commit, svc_dirty = service_commit()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"scorer commit {commit}{' (dirty)' if dirty else ''}; "
         f"service commit {svc_commit}{' (dirty)' if svc_dirty else ''}; "
         f"{masked['rows']} truth hour(s) masked at {masked['stations']} station(s)")

    if not a.no_mlflow:
        try:
            run_id = log_to_mlflow(a.tracking_uri, a.run_name or a.estimate.stem, a.estimate, summary,
                                   commit, dirty, svc_commit, svc_dirty)
        except ScoringError as e:
            print(f"★{e}", file=sys.stderr)
            return 1
        print(f"logged to MLflow at {a.tracking_uri}: run {run_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
