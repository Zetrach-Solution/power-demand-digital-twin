"""The evaluation harness's result in MLflow (#1100): run metrics, and an optional adapter to MLflow's classic evaluation API.

The scoring is `dt/validate/evaluation_harness.py`'s and nowhere else; this module only carries its numbers into MLflow (pinned at 3.18.1 in
requirements_lock.txt).

The scoring of a model version (decision 0080 point 4, #1139) is an MLflow evaluation run:

    from dt.validate import evaluation_mlflow as M

    result = M.evaluate(estimate, truth, capacity, model_uri="models:/<model>@challenger",
                        protocol="<registered protocol>", dataset_name="<evaluation set>")
    result.metrics["hourly_error_rate_pct"], result.run_id

It runs `mlflow.models.evaluate` with `model_type=None` and the eight KPIs as custom metrics, logs the evaluation set as the run's input
dataset with a full-content digest, and tags the run `kpi_set` (the harness's version), `evaluation_protocol`, `model_uri` and
`evaluation_set_digest` (the same hash without the estimate column, which the promotion gate compares).

Logging a result already scored to the active run, with `substations` (n) and `series_dropped_over_capacity` beside the eight:

    import mlflow
    from dt.validate import evaluation_harness as H

    result = H.score(estimate, truth, capacity)
    with mlflow.start_run(run_name="<engine run id>"):
        M.log_kpis(result, report=H.report(estimate, truth, capacity))   # the report adds the intervals and strata (decision 0080 point 4)

Beside each figure of `all` its bootstrap interval is logged as `<kpi>_ci_low` and `<kpi>_ci_high`; a stratum's figures carry its prefix,
`capacity_t1_hourly_error_rate_pct`, `season_winter_correlation_ci_high`, `capacity_t1_substations`; the hours of measured net flow below
zero as `net_flow_below_zero_hourly_absolute_error_mw` and `net_flow_below_zero_station_hours` (#1291; its NaN rates are not logged).

The custom metrics on their own: the same eight (`mlflow.models.make_metric`) of `mlflow.models.evaluate`, the classic evaluation API
(`mlflow.evaluate` is its name deprecated since MLflow 3.0.0). Its evaluation frame is long, one row per substation and hour:

    frame = M.to_long(estimate, truth, capacity)          # columns substation, hour, capacity_mw, estimate_mw, truth_mw
    with mlflow.start_run(run_name="<engine run id>"):
        mlflow.models.evaluate(data=frame, predictions="estimate_mw", targets="truth_mw",
                               extra_metrics=M.make_metrics(), evaluators="default")

Each KPI is logged under its own name. Other column names are mapped with `evaluator_config={"col_mapping": {...}}`.
"""

import contextlib
import hashlib
import pathlib

import numpy as np
import pandas as pd

from dt.validate import evaluation_harness as H

DIGEST_CHARS = 32  # MLflow stores a dataset digest of at most 36 characters


def log_kpis(result, report=None):
    """Log a `score` result to the active MLflow run: the eight KPIs of `all`, `substations` and `series_dropped_over_capacity`; with a
    `report` (`H.report`), its intervals and strata as well (`report_metrics`). A NaN KPI is not logged (MLflow stores no NaN metric
    reliably); it is visible as a missing metric."""
    import mlflow

    metrics = {name: result["all"][name] for name in H.NAMES if np.isfinite(result["all"][name])}
    metrics["substations"] = result["substations"]
    metrics["series_dropped_over_capacity"] = result["series_dropped_over_capacity"]
    if report is not None:
        metrics.update(report_metrics(report))
    mlflow.log_metrics(metrics)
    return metrics


def report_metrics(report):
    """The metrics of an `H.report` beyond the eight point values of `all`: `<kpi>_ci_low` and `<kpi>_ci_high` beside each figure of
    `all`, and every figure of a stratum with the stratum's prefix, `<stratum>_<kpi>`, `<stratum>_<kpi>_ci_low`, `<stratum>_substations`.
    NaN figures are left out, as in `log_kpis`."""
    metrics = {}
    for group, figs in report["figures"].items():
        for key, value in figs.items():
            if group == "all" and (key in H.NAMES or key == "substations"):
                continue  # logged under their own names by log_kpis and by mlflow.models.evaluate
            if np.isfinite(value):
                metrics[key if group == "all" else f"{group}_{key}"] = value
    return metrics


def to_long(estimate, truth, capacity):
    """The evaluation frame: one row per candidate substation and hour where either series has a value."""
    hours = H.calendar(truth)
    keys = sorted(capacity.index)
    x = estimate.reindex(index=hours, columns=keys).stack(future_stack=True).rename("estimate_mw")
    y = truth.reindex(columns=keys).stack(future_stack=True).rename("truth_mw")
    long = pd.concat([x, y], axis=1).rename_axis(["hour", "substation"]).reset_index()
    long = long[long.estimate_mw.notna() | long.truth_mw.notna()]
    long["capacity_mw"] = long.substation.map(capacity).astype(float)
    cols = ["substation", "hour", "capacity_mw", "estimate_mw", "truth_mw"]
    return long[cols].sort_values(["substation", "hour"], kind="mergesort").reset_index(drop=True)


def from_long(predictions, targets, substation, hour, capacity_mw):
    """(estimate, truth, capacity) back from the columns of an evaluation frame. The calendar runs from its first hour to its last."""
    f = pd.DataFrame(
        dict(
            substation=np.asarray(substation),
            hour=pd.to_datetime(np.asarray(hour)),
            x=np.asarray(predictions, float),
            y=np.asarray(targets, float),
            c=np.asarray(capacity_mw, float),
        )
    )
    hours = pd.date_range(f.hour.min(), f.hour.max(), freq="h")
    estimate = f.pivot(index="hour", columns="substation", values="x").reindex(hours)
    truth = f.pivot(index="hour", columns="substation", values="y").reindex(hours)
    return estimate, truth, f.groupby("substation").c.first()


_cache: dict[str, dict] = {}


def _content_hash(*columns):
    """sha256 over every value of the columns, in order: a full-content hash, unlike MLflow's dataset digest, which reads 10,000 rows."""
    digest = hashlib.sha256()
    for col in columns:
        digest.update(
            pd.util.hash_pandas_object(pd.Series(np.asarray(col)), index=False).to_numpy().tobytes()
        )
    return digest.hexdigest()


def _scored(predictions, targets, substation, hour, capacity_mw):
    """The harness's result for one evaluation frame, computed once for the eight metrics MLflow calls one by one."""
    key = _content_hash(predictions, targets, substation, hour, capacity_mw)
    if key not in _cache:
        _cache.clear()
        _cache[key] = H.score(*from_long(predictions, targets, substation, hour, capacity_mw))
    return _cache[key]


def _eval_fn(name):
    def eval_fn(predictions, targets, substation, hour, capacity_mw):
        return _scored(predictions, targets, substation, hour, capacity_mw)["all"][name]

    eval_fn.__name__ = name
    return eval_fn


def make_metrics():
    """The eight KPIs as MLflow custom metrics, for `mlflow.models.evaluate(..., extra_metrics=make_metrics())`."""
    from mlflow.models import make_metric

    return [
        make_metric(eval_fn=_eval_fn(name), greater_is_better=better, name=name, long_name=label)
        for name, label, better in H.KPIS
    ]


def kpi_set():
    """The harness's version, the tag `kpi_set`: the first 12 hex digits of the sha256 of `evaluation_harness.py`, computed, never
    configured, so any change to the harness gives its scorings a new value."""
    return hashlib.sha256(pathlib.Path(H.__file__).read_bytes()).hexdigest()[:12]


def evaluation_dataset(estimate, truth, capacity, name):
    """The evaluation set as an MLflow dataset (`mlflow.data.from_pandas`) over the long frame of `to_long`. Its digest is the full-content
    hash of the frame, cut to the 32 hex digits MLflow's dataset digest holds, not MLflow's own digest of the first 10,000 rows."""
    from mlflow.data.pandas_dataset import (
        from_pandas,
    )  # mlflow.data.from_pandas, by the module mypy can see

    frame = to_long(estimate, truth, capacity)
    digest = _content_hash(*(frame[c] for c in frame.columns))[:DIGEST_CHARS]
    return from_pandas(
        frame, targets="truth_mw", predictions="estimate_mw", name=name, digest=digest
    )


TRUTH_COLUMNS = ("substation", "hour", "capacity_mw", "truth_mw")


def evaluation_set_digest(truth, capacity):
    """The tag `evaluation_set_digest`: the full-content hash, cut as the dataset digest is, of the evaluation set without the estimate, the
    long frame's rows with a truth value and its columns TRUTH_COLUMNS. The input dataset's digest covers the estimate column too, so it
    differs between any two models; this one is equal exactly when two scorings judged against the same truth, the promotion gate's test
    (#1178)."""
    frame = to_long(pd.DataFrame(index=truth.index), truth, capacity)
    frame = frame[frame.truth_mw.notna()]
    return _content_hash(*(frame[c] for c in TRUTH_COLUMNS))[:DIGEST_CHARS]


def evaluate(
    estimate, truth, capacity, *, model_uri, protocol, dataset_name, model_id=None, strata=None
):
    """Score an hourly estimate as an MLflow evaluation run: `mlflow.models.evaluate` with `model_type=None` and the eight KPIs as custom
    metrics, on the evaluation set logged as the run's input dataset with its digest, tagged `kpi_set`, `evaluation_protocol`,
    `model_uri` and `evaluation_set_digest`. Beside them it logs the bootstrap intervals and the strata of `H.report` (`report_metrics`); `strata`, optional, is the
    caller's own map, as in `H.score`. It logs to the active run, or starts one. The estimate is already computed, so the model is not
    loaded: `model_uri` names the version scored (`models:/<name>@challenger`, `runs:/<run id>/<path>`), and `model_id`, optional, links
    the run to a logged model. Returns MLflow's EvaluationResult; its `metrics` hold the harness's eight values under their own names."""
    import mlflow

    data = evaluation_dataset(estimate, truth, capacity, dataset_name)
    with contextlib.nullcontext() if mlflow.active_run() else mlflow.start_run():
        mlflow.set_tags(
            {
                "kpi_set": kpi_set(),
                "evaluation_protocol": protocol,
                "model_uri": model_uri,
                "evaluation_set_digest": evaluation_set_digest(truth, capacity),
            }
        )
        result = mlflow.models.evaluate(
            data=data,
            model_type=None,
            extra_metrics=make_metrics(),
            evaluators="default",
            model_id=model_id,
        )
        mlflow.log_metrics(report_metrics(H.report(estimate, truth, capacity, strata)))
        return result
