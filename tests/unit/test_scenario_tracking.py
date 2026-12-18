"""Each scenario run is an MLflow run (decision 0081 point 4), on an MLflow tracking store and registry over SQLite in a temporary folder.

Nothing here reaches a network or a server. The tests need the `tracking` extra and MLflow's SQL store (`mlflow` in the lock).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

pytest.importorskip("mlflow")
pytest.importorskip("sqlalchemy")

import mlflow  # noqa: E402
import numpy as np  # noqa: E402
from mlflow import MlflowClient  # noqa: E402

from pddt_scenarios import tracking  # noqa: E402
from pddt_scenarios.base_case import HOURS, BaseCase, Delta  # noqa: E402
from pddt_scenarios.engine import run  # noqa: E402
from pddt_scenarios.spec import ScenarioSpec, spec_hash  # noqa: E402
from tests.unit.scenario_strategies import base_cases, tile_day  # noqa: E402

MODEL = "toy-estimate"
ORG = "org-sentinel-7f3a"
SUBJECT = "subject-sentinel-91c2"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MlflowClient]:
    """A SQLite MLflow with the registered model `toy-estimate`: version 1 from a logged model, at `@champion`, and version 2."""
    # MLflow's default artifact root is relative to the working directory.
    monkeypatch.chdir(tmp_path)
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)
    monkeypatch.setenv("MLFLOW_DISABLE_AGENT_HINT", "1")
    # The process's user stands in for a member's subject: it must not reach the run.
    for name in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.setenv(name, SUBJECT)
    c = MlflowClient(uri, registry_uri=uri)
    experiment = c.create_experiment("estimate")
    c.create_registered_model(MODEL)
    for _ in range(2):
        source = c.create_run(experiment)
        c.set_terminated(source.info.run_id)
        model = c.create_logged_model(experiment, name="estimate", source_run_id=source.info.run_id)
        c.create_model_version(
            MODEL, f"models:/{model.model_id}", run_id=source.info.run_id, model_id=model.model_id
        )
    c.set_registered_model_alias(MODEL, "champion", "1")
    yield c
    while mlflow.active_run() is not None:
        mlflow.end_run()


def _spec(size_kw: float = 1.5) -> ScenarioSpec:
    return ScenarioSpec.model_validate(
        {
            "base_case": {"model_name": MODEL, "weather_year": 2024},
            "modifications": [
                {"type": "add_pv", "station_id": "S1", "size_kw": size_kw},
                {"type": "add_load", "station_id": "S1", "size_kw": 2.0},
            ],
            "parameters": {"note": "synthetic"},
        }
    )


def _start(client: MlflowClient, spec: ScenarioSpec, run_id: str = "run-1") -> str:
    resolved = tracking.resolve_base_case(spec.base_case, client)
    with tracking.scenario_run(
        spec, version=spec_hash(spec), run_id=run_id, resolved=resolved, dag_run_id="manual__1"
    ) as active:
        return active.info.run_id


def test_the_alias_is_resolved_once_and_the_resolution_is_logged(client: MlflowClient):
    spec = _spec()
    resolved = tracking.resolve_base_case(spec.base_case, client)
    champion = client.get_model_version(MODEL, "1")
    model_id = champion.source.removeprefix("models:/")
    assert model_id.startswith("m-")
    assert resolved == tracking.ResolvedBaseCase(
        MODEL, "champion", "1", champion.run_id, model_id, 2024
    )
    assert resolved.model_uri == f"models:/{MODEL}/1"

    logged = client.get_run(_start(client, spec))
    assert tracking.ResolvedBaseCase.from_run(logged) == resolved
    assert [m.model_id for m in logged.inputs.model_inputs] == [model_id]


def test_a_rerun_after_the_alias_moved_reads_the_same_version(client: MlflowClient):
    spec = _spec()
    first = client.get_run(_start(client, spec))
    client.set_registered_model_alias(MODEL, "champion", "2")
    assert tracking.resolve_base_case(spec.base_case, client).version == "2"

    resolved = tracking.ResolvedBaseCase.from_run(first)
    with tracking.scenario_run(
        spec, version=spec_hash(spec), run_id="run-2", resolved=resolved
    ) as active:
        pass
    rerun = client.get_run(active.info.run_id)
    assert rerun.data.params["base_version"] == "1"
    assert rerun.data.tags["base_run_id"] == first.data.tags["base_run_id"]


def test_an_unknown_model_or_alias_raises_with_the_model_uri(client: MlflowClient):
    for ref in (
        {"model_name": "no-such-model", "weather_year": 2024},
        {"model_name": MODEL, "alias": "nowhere", "weather_year": 2024},
    ):
        spec = ScenarioSpec.model_validate({"base_case": ref})
        with pytest.raises(ValueError, match=spec.base_case.model_uri):
            tracking.resolve_base_case(spec.base_case, client)


def test_the_logged_spec_rebuilds_to_the_runs_scenario_version(
    client: MlflowClient, tmp_path: Path
):
    spec = _spec()
    logged = client.get_run(_start(client, spec))
    path = client.download_artifacts(logged.info.run_id, tracking.SPEC_ARTIFACT, str(tmp_path))
    rebuilt = ScenarioSpec.model_validate(json.loads(Path(path).read_text()))
    assert spec_hash(rebuilt) == logged.data.params["scenario_version"] == spec_hash(spec)


def test_params_tags_and_the_engine_class(client: MlflowClient):
    spec = _spec()
    logged = client.get_run(_start(client, spec))
    champion = client.get_model_version(MODEL, "1")
    assert logged.info.run_name == "run-1"
    assert logged.data.params == {
        "scenario_version": spec_hash(spec),
        "base_model_name": MODEL,
        "base_alias": "champion",
        "base_version": "1",
        "weather_year": "2024",
        "modifications": "2",
        "modification_types": "add_pv,add_load",
    }
    tags = logged.data.tags
    assert tags["dag_run_id"] == "manual__1"
    assert tags["scenario_version"] == spec_hash(spec)
    assert tags["scenario_run_id"] == "run-1"
    assert tags["base_run_id"] == champion.run_id
    assert tags["mlflow.user"] == tracking.RUN_USER
    experiment = client.get_experiment(logged.info.experiment_id)
    assert experiment.name == tracking.EXPERIMENT
    assert experiment.tags["engine_class"] == "W"


def test_a_version_that_is_not_the_specs_hash_starts_no_run(client: MlflowClient):
    spec = _spec()
    resolved = tracking.resolve_base_case(spec.base_case, client)
    with pytest.raises(ValueError, match="not the spec's hash"):
        with tracking.scenario_run(
            spec, version=spec_hash(_spec(2.0)), run_id="r", resolved=resolved
        ):
            pass
    assert mlflow.active_run() is None


def test_the_snapshots_are_logged_as_inputs(client: MlflowClient):
    spec = _spec()
    snapshots = {"scenario.scenario_version": 11, "scenario.scenario_result_hourly": 2**62 + 3}
    resolved = tracking.resolve_base_case(spec.base_case, client)
    with tracking.scenario_run(
        spec, version=spec_hash(spec), run_id="r", resolved=resolved
    ) as active:
        tracking.log_snapshots(snapshots)
    inputs = client.get_run(active.info.run_id).inputs.dataset_inputs
    logged = {
        i.dataset.name: (i.dataset.digest, i.dataset.source_type, json.loads(i.dataset.source))
        for i in inputs
    }
    assert logged == {
        table: (str(snapshot), "iceberg", {"table": table, "snapshot_id": snapshot})
        for table, snapshot in snapshots.items()
    }
    source = json.loads(inputs[0].dataset.source)
    assert tracking.IcebergSnapshotSource.from_dict(source).to_dict() == source


def _deltas(cases: list[BaseCase]) -> list[Delta]:
    return [
        run(
            case,
            ScenarioSpec.model_validate(
                {
                    "base_case": {"model_name": MODEL, "weather_year": 2024},
                    "modifications": [
                        {
                            "type": "add_pv",
                            "station_id": case.station_id,
                            "size_kw": 100.0 * (i + 1),
                        }
                    ],
                }
            ),
        )
        for i, case in enumerate(cases)
    ]


@settings(max_examples=20, deadline=None)
@given(st.data())
def test_the_summary_is_the_hand_sum_over_the_stations(data: st.DataObject):
    cases = [data.draw(base_cases(station_id=f"S{i}")) for i in range(data.draw(st.integers(0, 3)))]
    deltas = _deltas(cases)
    expected: dict[str, float] = {"stations": float(len(deltas))}
    for name in (
        "curtailed_energy_kwh",
        "overload_energy_kwh",
        "overload_energy_kwh_base",
        "overload_hours",
        "overload_hours_base",
        "reverse_flow_hours",
        "reverse_flow_hours_base",
    ):
        if deltas:
            expected[name] = sum(d.kpis[name] for d in deltas)
    for name in ("overload_energy_kwh", "overload_hours", "reverse_flow_hours"):
        if deltas:
            expected[f"{name}_change"] = expected[name] - expected[f"{name}_base"]
    assert tracking.summary(deltas) == pytest.approx(expected)


def _station() -> BaseCase:
    pv = tile_day([0.0] * 8 + [50.0] * 8 + [0.0] * 8)
    demand = np.full(pv.shape, 20.0)
    # 30 kW of export at noon, beyond the 27 kW operating margin: added PV there is curtailed.
    return BaseCase("S1", demand - pv, demand, pv, 30.0)


def test_the_summary_is_logged_as_metrics(client: MlflowClient):
    spec = _spec()
    resolved = tracking.resolve_base_case(spec.base_case, client)
    deltas = [run(_station(), spec)]
    with tracking.scenario_run(
        spec, version=spec_hash(spec), run_id="r", resolved=resolved
    ) as active:
        metrics = tracking.log_summary(deltas)
    assert metrics == tracking.summary(deltas)
    assert metrics["curtailed_energy_kwh"] > 0
    assert client.get_run(active.info.run_id).data.metrics == pytest.approx(metrics)


def test_the_summary_refuses_a_station_given_twice():
    zero = np.zeros(HOURS)
    with pytest.raises(ValueError, match="more than once"):
        tracking.summary([Delta("S1", zero, zero, zero), Delta("S1", zero, zero, zero)])


def test_no_organisation_or_subject_reaches_the_run(client: MlflowClient, tmp_path: Path):
    """The spec is registered under an organisation and the process runs as a member's subject; neither reaches MLflow."""
    pytest.importorskip("pyiceberg")
    from pyiceberg.catalog.sql import SqlCatalog

    from pddt_scenarios import lake

    warehouse = tmp_path / "warehouse"
    warehouse.mkdir()
    catalog = SqlCatalog(
        "test", uri=f"sqlite:///{tmp_path / 'catalog.db'}", warehouse=warehouse.as_uri()
    )
    lake.ensure_tables(catalog)
    spec = _spec()
    version = lake.register(catalog, spec, ORG)
    resolved = tracking.resolve_base_case(spec.base_case, client)
    with tracking.scenario_run(spec, version=version, run_id="r", resolved=resolved) as active:
        deltas = [run(_station(), spec)]
        hourly = lake.write_result(catalog, version, "r", deltas)
        snapshot = catalog.load_table(lake.VERSION_TABLE).current_snapshot()
        assert snapshot is not None
        tracking.log_snapshots(
            {
                ".".join(lake.VERSION_TABLE): snapshot.snapshot_id,
                ".".join(lake.HOURLY_TABLE): hourly,
            }
        )
        tracking.log_summary(deltas)
    logged = client.get_run(active.info.run_id)
    texts = [*logged.data.params.items(), *logged.data.tags.items(), *logged.data.metrics.items()]
    texts += [(m.model_id, "") for m in logged.inputs.model_inputs]
    texts += [(i.dataset.name, i.dataset.source) for i in logged.inputs.dataset_inputs]
    artifacts = Path(client.download_artifacts(logged.info.run_id, "", str(tmp_path / "artifacts")))
    texts += [(str(p), p.read_text()) for p in artifacts.rglob("*") if p.is_file()]
    assert len(logged.inputs.dataset_inputs) == 2
    for pair in texts:
        for text in pair:
            assert ORG not in str(text) and SUBJECT not in str(text)
