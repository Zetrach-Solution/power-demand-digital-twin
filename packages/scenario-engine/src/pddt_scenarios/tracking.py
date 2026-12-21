"""Each scenario run is an MLflow run (decision 0081 point 4).

The base case's engine is resolved through its alias, `models:/<name>@<alias>`, once, when the run starts (`resolve_base_case`). The
resolution is logged with the run, so a rerun of the same scenario version that reuses it (`ResolvedBaseCase.from_run`) reads the same
model version after the alias has moved. A run logs:

- params: the scenario version (the spec hash), the base case's model name, alias, version and weather year, and the modifications'
  count and ordered types;
- tags: `dag_run_id`, `scenario_version`, `scenario_run_id`, `base_run_id` and, where the version has one, `base_model_id`;
- the spec, `spec.json`, through `mlflow.log_dict`: `ScenarioSpec.model_validate` of it has the run's spec hash;
- inputs: the base case's logged model (where its version has one) and the Iceberg snapshots the run read or wrote (`log_snapshots`);
- summary metrics, computed from the run's deltas (`log_summary`).

A run whose steps are separate processes (the DAG `scenario_run`, `pddt_scenarios.job`) is started once by `scenario_run`; each later step
finds it by its scenario run id (`find_run`) and logs into it again (`resume`).

The experiment carries the tag `engine_class=W`, the scenario engine's class (decision 0081 point 1).

MLflow is readable by every signed-in MLflow user (RUNBOOK, "MLflow on ESI"), so nothing here logs the member's organisation or
subject: the organisation stays in `scenario_version` and `scenario.scenario_run`. The run's `mlflow.user` tag is set to the engine's
name, never the user the process runs as.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import mlflow
from mlflow import MlflowClient
from mlflow.data.dataset import Dataset
from mlflow.data.dataset_source import DatasetSource
from mlflow.data.meta_dataset import MetaDataset
from mlflow.entities import LoggedModelInput, Run
from mlflow.exceptions import MlflowException
from mlflow.protos.databricks_pb2 import INVALID_PARAMETER_VALUE, RESOURCE_DOES_NOT_EXIST, ErrorCode
from mlflow.tracking.fluent import ActiveRun

from pddt_scenarios.base_case import Delta
from pddt_scenarios.contract import DISCRIMINATOR
from pddt_scenarios.spec import BaseCaseRef, ScenarioSpec, spec_hash

EXPERIMENT = "scenario-engine"
"""The MLflow experiment of scenario runs."""

ENGINE_CLASS = "W"
"""The scenario engine's class in MLflow (decision 0081 point 1): the experiment's tag `engine_class`."""

SPEC_ARTIFACT = "spec.json"
"""The run's artifact holding the resolved spec, `spec.model_dump(mode="json")`."""

RUN_USER = "scenario-engine"
"""The run's `mlflow.user` tag: the engine, never the member who asked for the scenario."""

_NOT_FOUND = {ErrorCode.Name(RESOURCE_DOES_NOT_EXIST), ErrorCode.Name(INVALID_PARAMETER_VALUE)}
"""The error codes of an unknown model (RESOURCE_DOES_NOT_EXIST) and of an unknown alias (INVALID_PARAMETER_VALUE, MLflow 3.18.1)."""


@dataclass(frozen=True)
class ResolvedBaseCase:
    """A base case reference resolved to one registered model version, when the run started."""

    model_name: str
    alias: str
    version: str
    run_id: str | None
    model_id: str | None
    weather_year: int

    @property
    def model_uri(self) -> str:
        """The resolved version's MLflow model URI, `models:/<model_name>/<version>`: it does not move with the alias."""
        return f"models:/{self.model_name}/{self.version}"

    @classmethod
    def from_run(cls, run: Run) -> ResolvedBaseCase:
        """The resolution a scenario run logged (`scenario_run`), so a rerun of the same scenario version reads the same base case."""
        params, tags = run.data.params, run.data.tags
        return cls(
            model_name=params["base_model_name"],
            alias=params["base_alias"],
            version=params["base_version"],
            run_id=tags.get("base_run_id") or None,
            model_id=tags.get("base_model_id") or None,
            weather_year=int(params["weather_year"]),
        )


def resolve_base_case(ref: BaseCaseRef, client: MlflowClient) -> ResolvedBaseCase:
    """Resolve `models:/<model_name>@<alias>` to a model version, in one registry call. An unknown model or alias raises ValueError."""
    try:
        version = client.get_model_version_by_alias(ref.model_name, ref.alias)
    except MlflowException as e:
        if e.error_code not in _NOT_FOUND:
            raise
        raise ValueError(f"{ref.model_uri}: no such registered model or alias ({e.message})") from e
    return ResolvedBaseCase(
        model_name=ref.model_name,
        alias=ref.alias,
        version=str(version.version),
        run_id=version.run_id or None,
        model_id=version.model_id or _logged_model_id(version.source),
        weather_year=ref.weather_year,
    )


def _logged_model_id(source: str | None) -> str | None:
    """The logged model id of a version registered from `models:/<model_id>`, the source MLflow 3 gives a version registered from a
    logged model; a registry that does not store the version's model id (the SQL store) still keeps its source. Else None."""
    prefix = "models:/"
    if source and source.startswith(prefix):
        rest = source.removeprefix(prefix)
        if rest and "/" not in rest and "@" not in rest:
            return rest
    return None


def _experiment_id(name: str) -> str:
    """The experiment's id, created where it is missing, with the tag `engine_class`."""
    experiment = mlflow.get_experiment_by_name(name)
    experiment_id = (
        experiment.experiment_id
        if experiment is not None
        else mlflow.create_experiment(name, tags={"engine_class": ENGINE_CLASS})
    )
    if experiment is not None and experiment.tags.get("engine_class") != ENGINE_CLASS:
        MlflowClient().set_experiment_tag(experiment_id, "engine_class", ENGINE_CLASS)
    return experiment_id


@contextmanager
def scenario_run(
    spec: ScenarioSpec,
    *,
    version: str,
    run_id: str,
    resolved: ResolvedBaseCase,
    dag_run_id: str | None = None,
    experiment: str = EXPERIMENT,
) -> Iterator[ActiveRun]:
    """Start the MLflow run of one scenario run and log its params, tags, spec and base-case input; the run ends with the block.

    `version` is the spec's hash, `run_id` the run's id in `scenario.scenario_run` (the MLflow run's name), and `resolved` the base case
    resolved once by `resolve_base_case` (or read back from an earlier run by `ResolvedBaseCase.from_run`). A version that is not the
    spec's hash, or a resolution of another base case than the spec's, raises ValueError before a run starts.
    """
    if version != spec_hash(spec):
        raise ValueError(f"scenario version {version} is not the spec's hash {spec_hash(spec)}")
    ref = spec.base_case
    if (resolved.model_name, resolved.alias, resolved.weather_year) != (
        ref.model_name,
        ref.alias,
        ref.weather_year,
    ):
        raise ValueError(
            f"the resolved base case {resolved.model_uri} is not the spec's {ref.model_uri}"
        )

    types = [str(getattr(m, DISCRIMINATOR)) for m in spec.modifications]
    tags = {
        "mlflow.user": RUN_USER,
        "scenario_version": version,
        "scenario_run_id": run_id,
        "base_run_id": resolved.run_id or "",
    }
    if dag_run_id is not None:
        tags["dag_run_id"] = dag_run_id
    if resolved.model_id is not None:
        tags["base_model_id"] = resolved.model_id

    with mlflow.start_run(
        experiment_id=_experiment_id(experiment), run_name=run_id, tags=tags
    ) as active:
        mlflow.log_params(
            {
                "scenario_version": version,
                "base_model_name": resolved.model_name,
                "base_alias": resolved.alias,
                "base_version": resolved.version,
                "weather_year": resolved.weather_year,
                "modifications": len(types),
                "modification_types": ",".join(types),
            }
        )
        mlflow.log_dict(spec.model_dump(mode="json"), SPEC_ARTIFACT)
        if resolved.model_id is not None:
            mlflow.log_input(model=LoggedModelInput(resolved.model_id))
        yield active


def find_run(scenario_run_id: str, client: MlflowClient, *, experiment: str = EXPERIMENT) -> Run:
    """The MLflow run `scenario_run` started for the scenario run `scenario_run_id` (its tag `scenario_run_id`). None, or more than one,
    raises LookupError; an id with a quote raises ValueError, as it would change the search's filter."""
    if "'" in scenario_run_id:
        raise ValueError(f"{scenario_run_id!r} is not a scenario run id")
    found = client.get_experiment_by_name(experiment)
    runs = (
        []
        if found is None
        else client.search_runs(
            [found.experiment_id],
            filter_string=f"tags.scenario_run_id = '{scenario_run_id}'",
            max_results=2,
        )
    )
    if len(runs) != 1:
        raise LookupError(
            f"{len(runs)} MLflow runs in {experiment} carry scenario_run_id {scenario_run_id}, not one"
        )
    return runs[0]


@contextmanager
def resume(run: Run) -> Iterator[ActiveRun]:
    """Log into a scenario run's MLflow run again (`find_run`), from a later step; the run ends with the block, FAILED if it raises."""
    with mlflow.start_run(run_id=run.info.run_id) as active:
        yield active


class IcebergSnapshotSource(DatasetSource):
    """An Iceberg table at one snapshot, as an MLflow dataset source of type `iceberg`: MLflow 3.18.1 has no Iceberg source of its own.

    It names the table and the snapshot; it does not load them (PyIceberg does, `pddt_scenarios.lake.read_result`).
    """

    def __init__(self, table: str, snapshot_id: int) -> None:
        self.table = table
        self.snapshot_id = snapshot_id

    @staticmethod
    def _get_source_type() -> str:
        return "iceberg"

    def load(self) -> Any:
        raise NotImplementedError("read the snapshot with PyIceberg: pddt_scenarios.lake")

    @staticmethod
    def _can_resolve(raw_source: Any) -> bool:
        return False

    @classmethod
    def _resolve(cls, raw_source: Any) -> IcebergSnapshotSource:
        raise NotImplementedError

    def to_dict(self) -> dict[str, Any]:
        return {"table": self.table, "snapshot_id": self.snapshot_id}

    @classmethod
    def from_dict(cls, source_dict: dict[Any, Any]) -> IcebergSnapshotSource:
        return cls(str(source_dict["table"]), int(source_dict["snapshot_id"]))


def log_snapshots(snapshots: Mapping[str, int]) -> None:
    """Log the Iceberg tables the active run read or wrote, each at its snapshot id, as dataset inputs.

    Each is a `MetaDataset` named after the table, whose digest is the snapshot id and whose source (`IcebergSnapshotSource`) names both.
    """
    # MLflow's Dataset declares `profile` abstract and MetaDataset leaves it out; Dataset is no ABC, so it is not enforced when it runs.
    datasets: list[Dataset | None] = [
        MetaDataset(IcebergSnapshotSource(table, snapshot_id), name=table, digest=str(snapshot_id))  # type: ignore[abstract]
        for table, snapshot_id in snapshots.items()
    ]
    if datasets:
        none: list[Any] = [None] * len(datasets)
        mlflow.log_inputs(datasets=datasets, contexts=none, tags_list=none)


def logged_snapshots(run: Run, table: str) -> list[int]:
    """The snapshot ids of `table` that `run` logged as inputs (`log_snapshots`), in no particular order."""
    inputs = run.inputs.dataset_inputs if run.inputs is not None else []
    return [int(d.dataset.digest) for d in inputs if d.dataset.name == table]


def summary(deltas: Sequence[Delta]) -> dict[str, float]:
    """The run's summary metrics, computed from its deltas (`engine.run`, one per station):

    - `stations`: the number of stations;
    - each scenario-level KPI (a name without a position, as `curtailed_energy_kwh` or `reverse_flow_hours`) summed over the stations;
    - `<kpi>_change`, for each KPI with a `<kpi>_base`: the sum of the KPI minus the sum of its base, as `reverse_flow_hours_change`.

    A station given twice, or a scenario-level KPI one station has and another has not, raises ValueError.
    """
    stations = [d.station_id for d in deltas]
    if len(set(stations)) != len(stations):
        raise ValueError("a station is given more than once")
    names = {k for d in deltas for k in d.kpis if "." not in k}
    totals: dict[str, float] = {}
    for name in sorted(names):
        missing = [d.station_id for d in deltas if name not in d.kpis]
        if missing:
            raise ValueError(f"KPI {name!r} is missing at station {missing[0]!r}")
        totals[name] = float(sum(d.kpis[name] for d in deltas))
    changes = {
        f"{name}_change": totals[name] - totals[f"{name}_base"]
        for name in totals
        if f"{name}_base" in totals
    }
    return {"stations": float(len(stations))} | totals | changes


def log_summary(deltas: Sequence[Delta]) -> dict[str, float]:
    """Log the run's summary metrics (`summary`) to the active run, and return them."""
    metrics = summary(deltas)
    mlflow.log_metrics(metrics)
    return metrics
