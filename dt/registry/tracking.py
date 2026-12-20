"""Every estimate run is one MLflow run (decision 0082 point 2, step 2 of its point 9 order; amends decision 0080 point 3).

A production, calibration or experiment run of an engine opens its run here, and nowhere else:

    from dt.registry import tracking as T

    context = T.Context.from_environment()
    with T.estimate_run(engine="national_estimate", run_name="stage2_pvaware_fy2024_tepco", params=params,
                        inputs=[T.file_input("artifacts/out/station_levels_v6.csv"), ...], context=context,
                        derived={"LF_REAL": ..., "PLOAD_SCALE": ...}) as run:
        run.log_kpis_from("<the harness's evaluation run>")
        ...                                   # compute
        run.ready()                           # raises MissingField unless every field is recorded
        ...                                   # write the output, carrying run.run_id

What a run records, MLflow's own way:
- tags: the git sha as MLflow's system tag `mlflow.source.git.commit`, `image_digest`, `dag_run_id`, `openlineage_run_id`,
  `dbt_manifest_sha256`, `environment`, `engine` and `promotable`; each Iceberg snapshot id where one exists, `snapshot.<table>`;
- params: every parameter (`log_params`; a nested value as its JSON text);
- inputs: each input through `log_input`, a `MetaDataset` named after it whose digest is the full-content hash cut to DIGEST_CHARS
  (`dt/validate/evaluation_mlflow.py`, the 32 hex digits MLflow's dataset digest holds), with the full hash as the input's tag `digest`;
- metrics: the derived quantities (`LF_REAL`, `PLOAD_SCALE`: discipline 5) and the eight KPIs of the evaluation harness, under their
  own names, with the tags `kpi_in_sample` (`true` when the scoring holds the calibration area, TEPCO, whose metered flows the model was
  fitted on) and `kpi_source_run_id` (the harness's evaluation run they come from).

A run that cannot record one of them stops before it writes an output. The fields known when the run opens (params, inputs, git sha,
the environment's ids) are checked before MLflow is called: a missing one raises MissingField and no run is started. The derived
quantities and the KPIs may be logged after the run opens; `ready()`, which the caller calls before its first write, raises
MissingField when either is still missing, and the run ends FAILED.

A run across tasks. When the compute runs in a model's image, which holds no `dt`, one task opens the run with `estimate_run` and a later
task logs into it again with `resume(run_id)` (`dt/registry/estimate_job.py`); between them the run is FINISHED and tagged to say its
outputs are still pending.

The environment (the Lead's ruling of 2026-12-18 on #1241). `PGDT_RUN_ENVIRONMENT` is `production`, `staging`, `dev` (the default) or
`experiment`. A production or staging run stops when its image digest, its DAG run id, its OpenLineage run id or its dbt manifest is
missing, or when its tree is dirty. A dev or experiment run is not blocked by them: each missing one is recorded as `none` and the run
is tagged `promotable=false`. The git sha, the params, the inputs, the derived quantities and the KPIs are required in every environment.

Where the context comes from (`Context.from_environment`): `PGDT_IMAGE_DIGEST` (set in a built image, `sha256:<64 hex>`),
`PGDT_DAG_RUN_ID` and `PGDT_LINEAGE_RUN_ID` (the DAG task sets them from Airflow's `run_id` and the OpenLineage provider's
`lineage_run_id` macro: orchestration/dags/pgdt_pipeline.py), `PGDT_GIT_SHA` (a built image's commit) or else `git rev-parse HEAD`, and
the dbt manifest `dbt/target/manifest.json`. The tracking server is `MLFLOW_TRACKING_URI`; unset, the run stops, since MLflow would
otherwise log into a local store in the checkout (the scenario engine's rule, `pddt_scenarios.job`).
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from mlflow import MlflowClient

ROOT = pathlib.Path(__file__).resolve().parents[2]
DBT_MANIFEST = ROOT / "dbt" / "target" / "manifest.json"
DIGEST_CHARS = 32  # dt/validate/evaluation_mlflow.py DIGEST_CHARS: MLflow stores a dataset digest of at most 36 characters
GIT_TAG = "mlflow.source.git.commit"  # dt/registry/model_registry.py GIT_TAG
NONE = "none"
ENVIRONMENTS = ("production", "staging", "dev", "experiment")
STRICT = (
    "production",
    "staging",
)  # the environments a missing image digest, DAG id, lineage id or manifest stops
IN_SAMPLE_AREA = (
    "TEPCO"  # the calibration area: a KPI scored on it is in-sample (decision 0082 point 2)
)
TRACKING_VAR = "MLFLOW_TRACKING_URI"
ENV = {
    "environment": "PGDT_RUN_ENVIRONMENT",
    "image_digest": "PGDT_IMAGE_DIGEST",
    "dag_run_id": "PGDT_DAG_RUN_ID",
    "lineage_run_id": "PGDT_LINEAGE_RUN_ID",
    "git_sha": "PGDT_GIT_SHA",
}


class MissingField(RuntimeError):
    """A run cannot record a field decision 0082 point 2 requires; raised before the caller writes any output."""


@dataclass(frozen=True)
class Input:
    """One input of a run: its name, its full-content hash as `<algorithm>:<value>` and where it was read."""

    name: str
    digest: str
    source: str

    def dataset_digest(self) -> str:
        """The hash cut to what MLflow's dataset digest holds: the hex of a `sha256:` hash, else a sha256 of the digest text."""
        algorithm, _, value = self.digest.partition(":")
        if algorithm == "sha256" and len(value) == 64:
            return value[:DIGEST_CHARS]
        return hashlib.sha256(self.digest.encode("utf-8")).hexdigest()[:DIGEST_CHARS]


def file_input(path: str | pathlib.Path, name: str | None = None) -> Input:
    """A file as an input, by the sha256 of its committed form (`dt/publish/build_record.py` content_bytes, rule `lf`). A missing file
    raises MissingField."""
    from dt.publish.build_record import file_sha256

    p = pathlib.Path(path)
    p = p if p.is_absolute() else ROOT / p
    if not p.is_file():
        raise MissingField(f"input {path}: the file is missing, so its hash cannot be recorded")
    label = name or (p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else p.as_posix())
    return Input(label, f"sha256:{file_sha256(p, 'lf')}", label)


def manifest_inputs(folder: str | pathlib.Path) -> list[Input]:
    """The inputs an exported input folder holds, from its MANIFEST.json (`dt/registry/model_inputs.py`): each file's content hash."""
    from dt.registry.model_inputs import MANIFEST

    path = pathlib.Path(folder) / MANIFEST
    if not path.is_file():
        raise MissingField(
            f"{path}: the input folder has no manifest, so its inputs' hashes cannot be recorded"
        )
    doc = json.loads(path.read_text(encoding="utf-8"))
    algorithm = doc.get("hash", {}).get("algorithm", "sha256")
    out = [
        Input(str(e["file"]), f"{algorithm}:{e[algorithm]}", str(e.get("relation") or e["file"]))
        for e in doc.get("exported", [])
        if e.get(algorithm)
    ]
    if not out:
        raise MissingField(f"{path}: the manifest names no exported file with its hash")
    return out


def _git(*args: str) -> str:
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


@dataclass(frozen=True)
class Context:
    """Where a run happens: the environment, the code and image, the orchestrator's ids and the data versions."""

    environment: str = "dev"
    git_sha: str | None = None
    dirty: bool = False
    image_digest: str | None = None
    dag_run_id: str | None = None
    lineage_run_id: str | None = None
    dbt_manifest_sha256: str | None = None
    snapshots: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def from_environment(
        cls,
        environ: Mapping[str, str] | None = None,
        manifest: pathlib.Path = DBT_MANIFEST,
        snapshots: Mapping[str, int] | None = None,
    ) -> Context:
        env = os.environ if environ is None else environ
        sha = env.get(ENV["git_sha"]) or _git("rev-parse", "HEAD") or None
        # A built image carries its commit and no checkout; a checkout's own state decides whether it is dirty.
        dirty = not env.get(ENV["git_sha"]) and bool(
            _git("status", "--porcelain", "--untracked-files=no")
        )
        return cls(
            environment=env.get(ENV["environment"]) or "dev",
            git_sha=sha,
            dirty=dirty,
            image_digest=env.get(ENV["image_digest"]) or None,
            dag_run_id=env.get(ENV["dag_run_id"]) or None,
            lineage_run_id=env.get(ENV["lineage_run_id"]) or None,
            dbt_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest()
            if manifest.is_file()
            else None,
            snapshots=dict(snapshots or {}),
        )

    @property
    def strict(self) -> bool:
        return self.environment in STRICT

    def environmental(self) -> dict[str, str | None]:
        """The fields a dev or experiment run may lack: their values, None where missing."""
        return {
            "image_digest": self.image_digest,
            "dag_run_id": self.dag_run_id,
            "openlineage_run_id": self.lineage_run_id,
            "dbt_manifest_sha256": self.dbt_manifest_sha256,
        }


def missing(params: Mapping[str, Any], inputs: Sequence[Input], context: Context) -> list[str]:
    """The fields a run cannot record, in a fixed order: empty when the run may open."""
    out = []
    if context.environment not in ENVIRONMENTS:
        out.append(
            f"environment ({ENV['environment']}={context.environment!r}, not one of {', '.join(ENVIRONMENTS)})"
        )
    if not context.git_sha:
        out.append("git sha")
    if not params:
        out.append("params")
    if not inputs:
        out.append("inputs")
    bad = [i.name for i in inputs if not i.digest or ":" not in i.digest]
    if bad:
        out.append(f"the content hash of input {bad[0]}")
    if context.strict:
        out += [
            f"{k} (a {context.environment} run)"
            for k, v in context.environmental().items()
            if not v
        ]
        if context.dirty:
            out.append(
                f"a clean tree (a {context.environment} run is not made from uncommitted code)"
            )
    return out


def check(
    run_name: str, params: Mapping[str, Any], inputs: Sequence[Input], context: Context
) -> None:
    """MissingField when a run could not open (`missing`, or no tracking server): what a caller asks before it computes anything."""
    gaps = missing(params, inputs, context)
    if not os.environ.get(TRACKING_VAR):
        gaps.append(f"a tracking server ({TRACKING_VAR} is not set)")
    if gaps:
        raise MissingField(f"run {run_name} cannot record: {'; '.join(gaps)}; nothing is written")


def baseline_run_id() -> str:
    """The newest characterization baseline run (`dt/validate/characterization.py`, the tag `characterization_baseline=true`): the
    champion's eight KPIs from the harness, which a production run of the champion records. None pinned raises MissingField."""
    import mlflow

    found = mlflow.search_runs(
        search_all_experiments=True,
        filter_string="tags.characterization_baseline = 'true'",
        order_by=["attributes.start_time DESC"],
        max_results=1,
        output_format="list",
    )
    if not found:
        raise MissingField(
            "no characterization baseline run is pinned (python -m dt baseline pin), so the KPIs cannot be recorded"
        )
    return str(found[0].info.run_id)


def _kpi_names() -> tuple[str, ...]:
    from dt.validate.evaluation_harness import NAMES

    return NAMES


def _param(value: Any) -> str:
    return (
        value
        if isinstance(value, str)
        else json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    )


class EstimateRun:
    """The open run: log the derived quantities and the KPIs, then `ready()` before the first write."""

    def __init__(self, run_id: str, client: MlflowClient) -> None:
        self.run_id = run_id
        self._client = client
        self._derived: dict[str, float] = {}
        self._kpis: dict[str, float] = {}

    def log_derived(self, values: Mapping[str, float]) -> None:
        """The quantities the run derives from data (LF_REAL, PLOAD_SCALE, a recomputed load factor), as metrics."""
        import mlflow

        clean = {k: float(v) for k, v in values.items()}
        if clean:
            mlflow.log_metrics(clean)
        self._derived.update(clean)

    def log_kpis(self, values: Mapping[str, float], *, in_sample: bool, source_run_id: str) -> None:
        """The eight KPIs of the harness, as metrics under their own names, tagged in-sample or not and with the run that scored them."""
        import mlflow

        names = _kpi_names()
        kpis = {k: float(values[k]) for k in names if k in values}
        mlflow.log_metrics(kpis)
        mlflow.set_tags(
            {"kpi_in_sample": str(bool(in_sample)).lower(), "kpi_source_run_id": source_run_id}
        )
        self._kpis.update(kpis)

    def log_kpis_from(self, evaluation_run_id: str) -> None:
        """Copy the eight KPIs of an evaluation run of the harness (`evaluation_mlflow.evaluate`, `characterization.pin`), with its
        `in_sample` tag; a run without one is in-sample, as its scoring holds the calibration area unless it says otherwise."""
        run = self._client.get_run(evaluation_run_id)
        in_sample = run.data.tags.get("in_sample", "true") != "false"
        self.log_kpis(run.data.metrics, in_sample=in_sample, source_run_id=evaluation_run_id)

    def ready(self) -> str:
        """The run id, once every field is recorded; else MissingField, before the caller writes anything."""
        out = []
        if not self._derived:
            out.append("derived quantities")
        lacking = [k for k in _kpi_names() if k not in self._kpis]
        if lacking:
            out.append(f"KPIs ({', '.join(lacking)})")
        if out:
            raise MissingField(
                f"run {self.run_id} cannot record: {'; '.join(out)}; nothing is written"
            )
        return self.run_id


def _experiment_id(name: str) -> str:
    import mlflow

    found = mlflow.get_experiment_by_name(name)
    return found.experiment_id if found is not None else mlflow.create_experiment(name)


@contextmanager
def estimate_run(
    *,
    engine: str,
    run_name: str,
    params: Mapping[str, Any],
    inputs: Sequence[Input],
    context: Context,
    derived: Mapping[str, float] | None = None,
    experiment: str | None = None,
) -> Iterator[EstimateRun]:
    """Open the MLflow run of one estimate run in the experiment `experiment` (default: the engine's), record what it is known to need,
    and yield it; it ends with the block, FAILED if the block raises. MissingField before any run is started when a field is missing."""
    check(run_name, params, inputs, context)
    import mlflow
    from mlflow.data.code_dataset_source import CodeDatasetSource
    from mlflow.data.meta_dataset import MetaDataset

    env = context.environmental()
    promotable = all(env.values()) and not context.dirty
    tags = {
        GIT_TAG: str(context.git_sha),
        "engine": engine,
        "environment": context.environment,
        "promotable": str(promotable).lower(),
        "git_dirty": str(context.dirty).lower(),
        **{k: v or NONE for k, v in env.items()},
        **{f"snapshot.{t}": str(s) for t, s in context.snapshots.items()},
    }
    with mlflow.start_run(
        experiment_id=_experiment_id(experiment or engine), run_name=run_name, tags=tags
    ) as active:
        mlflow.log_params({k: _param(v) for k, v in params.items()})
        for i in inputs:
            data = MetaDataset(
                CodeDatasetSource({"source": i.source}), name=i.name, digest=i.dataset_digest()
            )  # type: ignore[abstract]
            mlflow.log_input(data, context="input", tags={"digest": i.digest})
        run = EstimateRun(active.info.run_id, mlflow.MlflowClient())
        if derived:
            run.log_derived(derived)
        yield run


@contextmanager
def resume(run_id: str) -> Iterator[EstimateRun]:
    """Log into an estimate run again from a later task (MLflow's `start_run(run_id=...)`, as `pddt_scenarios.tracking.resume`). The run
    yielded starts with the derived quantities and KPIs already logged, so `ready()` judges the run as a whole; it ends with the block,
    FAILED if the block raises."""
    import mlflow

    client = mlflow.MlflowClient()
    metrics = client.get_run(run_id).data.metrics
    names = set(_kpi_names())
    with mlflow.start_run(run_id=run_id):
        run = EstimateRun(run_id, client)
        run._kpis.update({k: v for k, v in metrics.items() if k in names})
        run._derived.update({k: v for k, v in metrics.items() if k not in names})
        yield run
