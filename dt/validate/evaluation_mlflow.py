"""The evaluation harness's result in MLflow (#1100): run metrics, and an optional adapter to MLflow's classic evaluation API.

The scoring is `dt/validate/evaluation_harness.py`'s and nowhere else; this module only carries its numbers into MLflow (pinned at 3.18.1 in
requirements_lock.txt).

The supported path: score, then log the result to the active run.

    import mlflow
    from dt.validate import evaluation_harness as H, evaluation_mlflow as M

    result = H.score(estimate, truth, capacity)
    with mlflow.start_run(run_name="<engine run id>"):
        M.log_kpis(result)                                 # the eight KPIs, `substations` (n) and `series_dropped_over_capacity`

The optional adapter: the same eight as custom metrics (`mlflow.models.make_metric`) of `mlflow.models.evaluate`, the classic evaluation API
(`mlflow.evaluate` is its name deprecated since MLflow 3.0.0). Its evaluation frame is long, one row per substation and hour:

    frame = M.to_long(estimate, truth, capacity)          # columns substation, hour, capacity_mw, estimate_mw, truth_mw
    with mlflow.start_run(run_name="<engine run id>"):
        mlflow.models.evaluate(data=frame, predictions="estimate_mw", targets="truth_mw",
                               extra_metrics=M.make_metrics(), evaluators="default")

Each KPI is logged under its own name. Other column names are mapped with `evaluator_config={"col_mapping": {...}}`.
"""

import hashlib

import numpy as np
import pandas as pd

from dt.validate import evaluation_harness as H


def log_kpis(result):
    """Log a `score` result to the active MLflow run: the eight KPIs of `all`, `substations` and `series_dropped_over_capacity`. A NaN KPI is
    not logged (MLflow stores no NaN metric reliably); it is visible as a missing metric."""
    import mlflow

    metrics = {name: result["all"][name] for name in H.NAMES if np.isfinite(result["all"][name])}
    metrics["substations"] = result["substations"]
    metrics["series_dropped_over_capacity"] = result["series_dropped_over_capacity"]
    mlflow.log_metrics(metrics)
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


def _scored(predictions, targets, substation, hour, capacity_mw):
    """The harness's result for one evaluation frame, computed once for the eight metrics MLflow calls one by one."""
    digest = hashlib.sha256()
    for col in (predictions, targets, substation, hour, capacity_mw):
        digest.update(
            pd.util.hash_pandas_object(pd.Series(np.asarray(col)), index=False).to_numpy().tobytes()
        )
    key = digest.hexdigest()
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
