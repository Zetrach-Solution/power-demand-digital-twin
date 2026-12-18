"""The experiment's run (decision 0082 point 5): each variant is one MLflow run in the workspace's experiment, scored by the harness.

    MLFLOW_TRACKING_URI=<the dev environment's tracking server> .venv/bin/python experiments/<issue>-<slug> --data-snapshot <id>

`run` logs the variant (model.py) as a model from code; tags the run with its hypothesis, issue, data snapshot and git sha; estimates
every substation and hour of the evaluation set with the logged model; and scores the estimate on the same run with
`evaluation_mlflow.evaluate`, the evaluation harness as an MLflow evaluation run. A score from any other scorer is not evidence
(docs/EXPERIMENTATION.md).

`load_evaluation_set` is the part an experiment writes: it reads the protocol's evaluation set from silver and gold through dt/db
into the frames `run` takes. The workspace's answers (.copier-answers.yml) and dbt variables (dbt_vars.yml) are read, never retyped.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess

import mlflow
import pandas as pd
import yaml
from model import SIGNATURE

from dt.validate import evaluation_mlflow

HERE = pathlib.Path(__file__).resolve().parent
ANSWERS = yaml.safe_load((HERE / ".copier-answers.yml").read_text(encoding="utf-8"))
DBT_VARS = yaml.safe_load((HERE / "dbt_vars.yml").read_text(encoding="utf-8"))
ISSUE = int(ANSWERS["issue"])
EXPERIMENT = f"experiment-{ISSUE}"
# Selection uses the development folds; the sealed hold-out is scored once per frozen candidate (docs/EXPERIMENTATION.md, "Score").
PROTOCOL = "development-folds"


def head_sha() -> str:
    """The commit checked out, the run's `git_sha` tag. A workspace outside a git checkout cannot record it, and stops."""
    done = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=HERE, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def model_input(hours: pd.DatetimeIndex, capacity: pd.Series) -> pd.DataFrame:
    """The model's input: one row per substation and hour of the evaluation set, with the substation's capacity."""
    keys = pd.MultiIndex.from_product([sorted(capacity.index), hours], names=["substation", "hour"])
    rows = keys.to_frame(index=False)
    rows["capacity_mw"] = rows["substation"].map(capacity).astype(float)
    return rows


def run(
    truth: pd.DataFrame,
    capacity: pd.Series,
    *,
    data_snapshot: str,
    git_sha: str | None = None,
    protocol: str = PROTOCOL,
    dataset_name: str = "evaluation-set",
    run_name: str | None = None,
) -> str:
    """Log, estimate and score one variant; returns the MLflow run id. `truth` is hours by substation (a contiguous hourly index),
    `capacity` the substations' capacity in MW, as the harness takes them. The tracking server is MLflow's own setting
    (MLFLOW_TRACKING_URI)."""
    if not data_snapshot:
        raise ValueError("a run records its data snapshot (decision 0082 point 2)")
    sha = git_sha or head_sha()
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=run_name) as active:
        mlflow.set_tags(
            {
                "hypothesis": ANSWERS["hypothesis"],
                "issue": str(ISSUE),
                "data_snapshot": data_snapshot,
                "git_sha": sha,
                "engine": ANSWERS["engine"],
                "sandbox_schema": DBT_VARS["sandbox_schema"],
            }
        )
        info = mlflow.pyfunc.log_model(
            name="model", python_model=str(HERE / "model.py"), signature=SIGNATURE
        )
        predicted = mlflow.pyfunc.load_model(info.model_uri).predict(
            model_input(truth.index, capacity)
        )
        estimate = predicted.pivot(index="hour", columns="substation", values="estimate_mw")
        evaluation_mlflow.evaluate(
            estimate,
            truth,
            capacity,
            model_uri=info.model_uri,
            protocol=protocol,
            dataset_name=dataset_name,
            model_id=info.model_id,
        )
        return active.info.run_id


def load_evaluation_set(protocol: str) -> tuple[pd.DataFrame, pd.Series]:
    """(truth, capacity) of the protocol's evaluation set, read from silver and gold through dt/db. The experiment writes this."""
    raise NotImplementedError(
        f"load_evaluation_set({protocol!r}): read the evaluation set through dt/db (docs/EXPERIMENTATION.md, 'Run')"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=f"experiments/{ISSUE}-{ANSWERS['slug']}")
    ap.add_argument(
        "--data-snapshot", required=True, help="the release's data snapshot the inputs come from"
    )
    ap.add_argument("--protocol", default=PROTOCOL)
    ap.add_argument("--run-name")
    a = ap.parse_args(argv)
    truth, capacity = load_evaluation_set(a.protocol)
    print(
        run(
            truth, capacity, data_snapshot=a.data_snapshot, protocol=a.protocol, run_name=a.run_name
        )
    )
    return 0
