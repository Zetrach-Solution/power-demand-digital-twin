"""dt/validate/challenger.py (#1246): the substation load engine registered at `@challenger`, scored in one evaluation run and held to
the characterization baseline in a gate run, on a SQLite MLflow in a temporary folder. The engine is a stub pyfunc with the engine's
signature, which returns synthetic rows from the input folder it is configured with; `golden.collect` is replaced. No database, network
or real data."""

import json
import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

from dt.registry import model_registry as R
from dt.validate import challenger as CH
from dt.validate import characterization as C
from dt.validate import evaluation_harness as H
from dt.validate import evaluation_set as ES

mlflow = pytest.importorskip("mlflow")
from mlflow.pyfunc import PythonModel  # noqa: E402

from substation_load import pyfunc  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import golden  # noqa: E402

HOURS = pd.date_range("2024-04-01", periods=8760, freq="h")
T = np.arange(len(HOURS))
DAYLIGHT = np.clip(np.sin(2 * np.pi * (T % 24 - 6) / 24), 0, None)
WIGGLE = 0.5 * np.sin(2 * np.pi * T / 12)  # the same in MW at every substation: their errors differ, so the intervals have width
SHA = "c" * 40
DIGEST = "sha256:" + "d" * 64
PROTOCOL = "synthetic-protocol"
KNOWN = "#9999"


def population():
    """Four substations in the calibration area and four in KANSAI, two layers, capacities 10 to 17 MW."""
    rows = [("TEPCO", f"T{i}") for i in range(4)] + [("KANSAI", f"K{i}") for i in range(4)]
    return pd.DataFrame(
        {
            "area": [u for u, _ in rows],
            "layer": ["z1" if i % 2 else "z2" for i in range(len(rows))],
            "capacity_mw": 10.0 + np.arange(len(rows)),
        },
        index=[k for _, k in rows],
    )


SUBS = population()
TRUTH = pd.DataFrame(
    {k: 0.4 * cap * (1.2 + 0.3 * np.sin(2 * np.pi * T / 24)) for k, cap in SUBS.capacity_mw.items()},
    index=HOURS,
)


def outputs(scale, pv_peak=0.2):
    """(net, gross, pv): net `scale` times the truth plus the wiggle; PV one area-wide shape allocated by capacity, its peak `pv_peak`
    times capacity at the first substation and 0.2 elsewhere."""
    net = TRUTH * scale + WIGGLE[:, None]
    pv = pd.DataFrame({k: 0.2 * cap * DAYLIGHT for k, cap in SUBS.capacity_mw.items()}, index=HOURS)
    pv[SUBS.index[0]] *= pv_peak / 0.2
    return net, net + pv, pv


def rows(net, gross, pv):
    """The engine's long rows, in the signature's columns."""
    long = pd.concat(
        {"net_load_mw": net.stack(), "gross_demand_mw": gross.stack(), "pv_mw": pv.stack()}, axis=1
    ).rename_axis(["hour", "substation"]).reset_index()
    long["utility"] = long.substation.map(SUBS.area)
    long["class"] = 1
    return long[["utility", "substation", "hour", "net_load_mw", "gross_demand_mw", "pv_mw", "class"]]


class Stub(PythonModel):
    """The engine's interface: the rows of the requested areas from `<inputs>/rows.parquet`, with the lineage columns."""

    def load_context(self, context):
        self.inputs = pathlib.Path(context.model_config["input_location"]["inputs"])

    def predict(self, context, model_input, params=None):
        frame = pd.read_parquet(self.inputs / "rows.parquet")
        frame = frame[frame.utility.isin(set(model_input.area))]
        return frame.assign(run_id=params["run_id"], model_version=params["model_version"])


def stub_log_model(estimator, name="substation-load", input_location=None, git_sha=None, image_digest=None, **kwargs):
    return mlflow.pyfunc.log_model(
        name=name,
        python_model=Stub(),
        signature=pyfunc.SIGNATURE,
        model_config={"input_location": input_location.model_dump(mode="json")},
        tags={"git_sha": git_sha, "image_digest": image_digest},
    )


def location(folder, net, gross, pv):
    from substation_load.inputs import InputLocation

    folder.mkdir(parents=True)
    rows(net, gross, pv).to_parquet(folder / "rows.parquet")
    return InputLocation(inputs=folder, truth=folder)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """A SQLite store with the experiment `substation-load`, an engine model `substation-load` whose `@champion` is version 1, and the
    baseline pinned from a champion 10 % over the truth whose PV has one shape per area (the known failure `pv_shapes_differ`)."""
    folder = tmp_path_factory.mktemp("mlflow")
    before = mlflow.get_tracking_uri()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
        mp.setattr(golden, "collect", lambda *a, **k: {"regions": {}})
        mp.setattr(pyfunc, "log_model", stub_log_model)
        mlflow.set_tracking_uri(f"sqlite:///{(folder / 'mlflow.db').as_posix()}")
        exp = mlflow.create_experiment(CH.EXPERIMENT, artifact_location=(folder / "artifacts").as_uri())
        mlflow.set_experiment(experiment_id=exp)
        client = mlflow.MlflowClient()
        client.create_registered_model(CH.NAME)
        client.create_model_version(CH.NAME, source=(folder / "artifacts" / "champion").as_uri())
        client.set_registered_model_alias(CH.NAME, R.CHAMPION, "1")
        manifest, results = folder / "manifest.json", folder / "run_results.json"
        node = {"resource_type": "model", "name": "evaluation_set", "version": 1}
        manifest.write_text(json.dumps({"nodes": {"model.pgdt.evaluation_set.v1": node}}), encoding="utf-8")
        results.write_text(
            json.dumps({"results": [{"unique_id": f"test.pgdt.{C.CAPACITY_TEST}", "status": "pass", "failures": 0}]}),
            encoding="utf-8",
        )
        paths = {"manifest_path": manifest, "run_results_path": results}
        members = pd.DataFrame(
            {
                "evaluation_set": "evaluation_set", "version": "1", "node_id": SUBS.index, "utility": SUBS.area.to_numpy(),
                "period_start": HOURS[0].tz_localize(ES.TIMEZONE), "period_end": HOURS[-1].tz_localize(ES.TIMEZONE),
            }
        )
        ES.register(members, name="evaluation_set", version="1", manifest_path=manifest)
        the_set = ES.load("evaluation_set@1")
        baseline = C.pin(
            *outputs(1.1), TRUTH, SUBS, evaluation_set=the_set, protocol=PROTOCOL, git_sha=SHA,
            known_failures={"pv_shapes_differ": KNOWN}, **paths
        )
        try:
            yield client, folder, baseline, paths, the_set
        finally:
            mlflow.set_tracking_uri(before)


def onboard(store, label, truth=TRUTH, **kwargs):
    client, folder, baseline, paths, the_set = store
    loc = location(folder / label, *outputs(**kwargs))
    return CH.onboard(
        object(),  # the stub logs no estimator
        truth,
        SUBS,
        evaluation_set=the_set,
        input_location=loc,
        protocol=PROTOCOL,
        git_sha=SHA,
        image_digest=DIGEST,
        baseline_run_id=baseline,
        areas=("TEPCO", "KANSAI"),
        **paths,
    )


@pytest.fixture(scope="module")
def known(store):
    """A challenger 5 % over the truth whose PV still has one shape per area."""
    return onboard(store, "known", scale=1.05)


def test_the_version_is_at_challenger_with_its_signature_and_tags(store, known):
    client = store[0]
    held = R.candidates(CH.NAME)
    version = client.get_model_version(held, known.version)
    assert mlflow.models.get_model_info(f"models:/{held}/{known.version}").signature == pyfunc.SIGNATURE
    assert version.tags["git_sha"] == SHA and version.tags["image_digest"] == DIGEST
    assert client.get_registered_model(held).tags["engine_class"] == pyfunc.ENGINE_CLASS == "R"
    assert client.get_registered_model(held).aliases[R.CHALLENGER] == int(known.version)


def test_champion_is_never_set_or_moved(store, known):
    client = store[0]
    assert client.get_registered_model(CH.NAME).aliases == {R.CHAMPION: 1}
    assert R.CHAMPION not in client.get_registered_model(R.candidates(CH.NAME)).aliases
    assert len(client.search_model_versions(f"name = '{CH.NAME}'")) == 1


def test_the_evaluation_run_has_every_kpi_interval_and_tag(store, known):
    run = store[0].get_run(known.evaluation_run_id)
    for name in H.NAMES:
        assert {name, f"{name}_ci_low", f"{name}_ci_high"} <= set(run.data.metrics)
    tags = run.data.tags
    assert {"kpi_set", "evaluation_protocol", "evaluation_set_digest", "model_uri", CH.IN_SAMPLE_TAG} <= set(tags)
    assert tags["model_uri"] == CH.MODEL_URI and tags["evaluation_protocol"] == PROTOCOL
    assert tags[CH.IN_SAMPLE_TAG] == "true" and known.in_sample
    assert {k: tags[k] for k in ES.tags(store[4])} == ES.tags(store[4])
    assert run.data.metrics["invariant_pv_shapes_differ"] == 0  # the engine's area-wide PV shape fails it too


def test_a_known_failure_on_both_passes_the_gate_which_names_both_runs_and_the_baseline(store, known):
    client, _, baseline, _, the_set = store
    gate = known.gate
    assert gate.passed and gate.regressions == [] and gate.cleared == {}
    tags = client.get_run(gate.run_id).data.tags
    assert tags["challenger_run_id"] == known.evaluation_run_id
    assert tags["champion_run_id"] == baseline and tags["baseline_run_id"] == baseline
    assert tags[ES.VERSION_TAG] == the_set.version
    assert client.get_run(gate.run_id).data.metrics["baseline_invariant_pv_shapes_differ"] == 0
    assert gate.model_version == f"{R.candidates(CH.NAME)}/{known.version}"


def test_an_injected_regression_fails_the_gate(store, known):
    client = store[0]
    result = onboard(store, "regressed", scale=1.05, pv_peak=4.0)  # PV peak twice the bound at one substation
    assert int(result.version) > int(known.version)
    assert all(m >= 0 for m in result.gate.margins.values()), "better on every KPI"
    assert not result.gate.passed and len(result.gate.regressions) == 1
    assert "pv_peak_within_capacity" in result.gate.regressions[0]
    assert client.get_run(result.gate.run_id).data.tags["promotion_gate"] == "failed"
    assert client.get_registered_model(CH.NAME).aliases == {R.CHAMPION: 1}


def test_truth_that_is_not_the_evaluation_sets_is_refused_before_anything_is_registered(store):
    client = store[0]
    before = len(client.search_model_versions(f"name = '{R.candidates(CH.NAME)}'"))
    with pytest.raises(ValueError, match="1 members missing"):
        onboard(store, "fewer", truth=TRUTH.drop(columns=["K3"]), scale=1.05)
    with pytest.raises(ValueError, match="calendar"):
        onboard(store, "shifted", truth=TRUTH.iloc[1:], scale=1.05)
    assert len(client.search_model_versions(f"name = '{R.candidates(CH.NAME)}'")) == before


# ---------------------------------------------------------------- the reshaping, on its own


def test_in_sample_follows_the_calibration_area_in_the_truth():
    long = rows(*outputs(1.0))
    assert CH.in_sample(long, TRUTH)
    assert not CH.in_sample(long, TRUTH.drop(columns=[k for k in SUBS.index if k.startswith("T")]))


def test_the_rows_become_the_harness_frames_and_a_shared_key_is_refused():
    net, gross, pv = outputs(1.0)
    frames = CH.wide(rows(net, gross, pv))
    pd.testing.assert_frame_equal(frames["pv"], pv[sorted(pv.columns)], check_freq=False)
    shared = rows(net, gross, pv).replace({"substation": {"K0": "T0"}})
    with pytest.raises(ValueError, match="key_map"):
        CH.wide(shared)
    mapped = CH.wide(shared, {(u, s): f"{u}:{s}" for u, s in zip(shared.utility, shared.substation, strict=True)})
    assert {"TEPCO:T0", "KANSAI:T0"} <= set(mapped["net"].columns)


def test_the_verb_is_dispatched():
    from dt.__main__ import main

    with pytest.raises(SystemExit) as exit_:
        main(["challenger", "--help"])
    assert exit_.value.code == 0
