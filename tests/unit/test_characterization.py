"""The characterization baseline (dt/validate/characterization.py, decision 0082 point 1, #1240): the golden sample, the three invariants,
the baseline run and the comparison with it, on synthetic frames and a SQLite MLflow in a temporary folder. No database, network or
real data: `golden.collect` is replaced."""

import json
import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

from dt.validate import characterization as C
from dt.validate import evaluation_harness as H
from dt.validate import evaluation_set as ES

mlflow = pytest.importorskip("mlflow")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "governance"))
import golden  # noqa: E402

HOURS = pd.date_range("2024-04-01", periods=8760, freq="h")
T = np.arange(len(HOURS))
DAYLIGHT = np.clip(np.sin(2 * np.pi * (T % 24 - 6) / 24), 0, None)
AGGREGATES = {"regions": {"A": {"rows": 1, "net": 1.0}}}


def population(n=40):
    """n substations over two areas and two layers, capacities 10 to 10 + n - 1 MW."""
    keys = [f"s{i:02d}" for i in range(n)]
    return pd.DataFrame(
        {
            "area": ["A" if i % 2 else "B" for i in range(n)],
            "layer": ["z1" if i % 3 else "z2" for i in range(n)],
            "capacity_mw": 10.0 + np.arange(n),
        },
        index=keys,
    )


def pv_frame(subs, alike=False):
    """Hourly PV at 20 % of capacity at noon: one shape for all (`alike`), or each its own cloud cover."""
    rng = np.random.default_rng(7)
    cols = {}
    for k, cap in subs["capacity_mw"].items():
        cloud = 1.0 if alike else rng.uniform(0.3, 1.0, len(T))
        cols[k] = 0.2 * cap * DAYLIGHT * cloud
    return pd.DataFrame(cols, index=HOURS)


def outputs(subs, alike=False):
    """(net, gross, pv, truth): gross a daily cycle at 40 % of capacity, net = gross - pv, truth the net 10 % lower."""
    pv = pv_frame(subs, alike)
    gross = pd.DataFrame(
        {k: 0.4 * cap * (1.2 + 0.3 * np.sin(2 * np.pi * T / 24)) for k, cap in subs["capacity_mw"].items()},
        index=HOURS,
    )
    net = gross - pv
    return net, gross, pv, net / 1.1


def run_results(status="pass", failures=0, tests=(C.CAPACITY_TEST,)):
    """dbt's run_results.json with the capacity test's verdict, beside another test's."""
    other = {"unique_id": "test.pgdt.station_features_not_empty", "status": "fail", "failures": 3}
    return {
        "results": [other]
        + [{"unique_id": f"test.pgdt.{t}", "status": status, "failures": failures} for t in tests]
    }


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    monkeypatch.setattr(golden, "collect", lambda *a, **k: AGGREGATES)
    before = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    exp = mlflow.create_experiment("baseline", artifact_location=(tmp_path / "artifacts").as_uri())
    mlflow.set_experiment(experiment_id=exp)
    path = tmp_path / "manifest.json"
    node = {"resource_type": "model", "name": "evaluation_set", "version": 1}
    path.write_text(json.dumps({"nodes": {"model.pgdt.evaluation_set.v1": node}, "sources": {}}), encoding="utf-8")
    (tmp_path / "run_results.json").write_text(json.dumps(run_results()), encoding="utf-8")
    try:
        yield mlflow.MlflowClient(), path
    finally:
        mlflow.set_tracking_uri(before)


def registered(path, keys, version="1"):
    """The evaluation set `evaluation_set@<version>` of the keys over HOURS, registered and loaded."""
    members = pd.DataFrame(
        {
            "evaluation_set": "evaluation_set", "version": version, "node_id": list(keys), "utility": "A",
            "period_start": HOURS[0].tz_localize(ES.TIMEZONE), "period_end": HOURS[-1].tz_localize(ES.TIMEZONE),
        }
    )
    ES.register(members, name="evaluation_set", version=version, manifest_path=path)
    return ES.load(f"evaluation_set@{version}")


# ---------------------------------------------------------------- the golden sample


def test_the_golden_sample_is_deterministic_and_covers_every_non_empty_stratum():
    subs = population()
    first, again = C.golden_sample(subs), C.golden_sample(subs)
    pd.testing.assert_frame_equal(first, again)
    strata = C.strata(subs).groupby(["area", "layer", "tercile"]).size()
    drawn = first.groupby(["area", "layer", "tercile"]).size()
    assert drawn.index.equals(strata.index)
    assert (drawn == strata.clip(upper=C.SAMPLE_PER_STRATUM)).all()
    assert (strata > C.SAMPLE_PER_STRATUM).any(), "a stratum is sampled, not taken whole"
    assert not C.golden_sample(subs, seed=H.SEED + 1).index.equals(first.index)


def test_a_substation_without_capacity_is_its_own_stratum():
    subs = population(12)
    subs.loc["s00", "capacity_mw"] = np.nan
    sample = C.golden_sample(subs)
    assert sample.loc["s00", "tercile"] == C.UNKNOWN_TERCILE
    assert set(C.strata(subs).tercile) == {*H.TERCILES, C.UNKNOWN_TERCILE}


# ---------------------------------------------------------------- the invariants


def test_pv_peak_within_capacity():
    subs = population(6)
    pv = pv_frame(subs)
    assert C.pv_peak_within_capacity(pv, subs["capacity_mw"]).passed
    pv.loc[HOURS[12], "s03"] = 2.01 * subs.loc["s03", "capacity_mw"]
    found = C.pv_peak_within_capacity(pv, subs["capacity_mw"])
    assert not found.passed and found.value == pytest.approx(2.01) and found.detail["over"] == 1


def test_identical_pv_shapes_trip_the_shape_invariant():
    subs = population(10)
    alike = C.pv_shapes_differ(pv_frame(subs, alike=True), subs["area"])
    assert not alike.passed and alike.value == 1.0
    assert C.pv_shapes_differ(pv_frame(subs), subs["area"]).passed


def test_the_capacity_invariant_is_the_dbt_tests_verdict():
    found = C.capacity_columns_described(run_results())
    assert found.passed and found.value == 0.0  # the other test's failure is not this invariant's
    assert found.detail == {"test": f"test.pgdt.{C.CAPACITY_TEST}", "status": "pass"}
    failed = C.capacity_columns_described(run_results("fail", 2))
    assert not failed.passed and failed.value == 2.0
    for status in ("error", "skipped"):
        with pytest.raises(ValueError, match="no verdict"):
            C.capacity_columns_described(run_results(status))
    for tests in ((), (C.CAPACITY_TEST, C.CAPACITY_TEST)):
        with pytest.raises(ValueError, match="not once"):
            C.capacity_columns_described(run_results(tests=tests))


def test_the_dbt_test_exists_and_names_the_glossarys_capacity_concepts():
    sql = pathlib.Path(__file__).resolve().parents[2] / "dbt" / "tests" / f"{C.CAPACITY_TEST}.sql"
    text = sql.read_text(encoding="utf-8")
    assert "models/published/" in text and "graph.sources" in text and "graph.nodes" in text
    glossary = (sql.parents[2] / "docs" / "GLOSSARY.md").read_text(encoding="utf-8").lower()
    concepts = text.split("set concepts = [", 1)[1].split("]", 1)[0]
    for concept in (c.strip().strip("'") for c in concepts.split(",")):
        assert concept.lower() in glossary, concept


# ---------------------------------------------------------------- the baseline run and the comparison


def _pin(store, subs=None, alike=True, known=None, truth=None):
    _, path = store
    subs = population(12) if subs is None else subs
    net, gross, pv, scored = outputs(subs, alike)
    return C.pin(
        net, gross, pv, scored if truth is None else truth, subs, evaluation_set=registered(path, subs.index),
        protocol="synthetic", manifest_path=path,
        run_results_path=path.with_name("run_results.json"), git_sha="abc123",
        known_failures={"pv_shapes_differ": "#9999"} if known is None else known,
    )


def _candidate(store, subs, net, gross, pv):
    _, path = store
    with mlflow.start_run() as run:
        C.characterize(net, gross, pv, subs, path, path.with_name("run_results.json"))
    return run.info.run_id


def test_pin_logs_every_key(store):
    client, path = store
    run = client.get_run(_pin(store))
    tags, metrics = run.data.tags, run.data.metrics
    assert tags[C.BASELINE_TAG] == "true" and tags["git_sha"] == "abc123"
    assert tags["known_failure_pv_shapes_differ"] == "#9999"
    assert tags["dbt_manifest_sha256"] == __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    assert {"kpi_set", "evaluation_protocol", "evaluation_set_digest"} <= set(tags)
    the_set = ES.load("evaluation_set@1")
    assert {k: tags[k] for k in ES.tags(the_set)} == ES.tags(the_set)
    for name in H.NAMES:
        assert name in metrics and f"{name}_ci_low" in metrics
    assert "capacity_t1_hourly_error_rate_pct" in metrics
    assert metrics["invariant_pv_peak_within_capacity"] == 1.0
    assert metrics["invariant_pv_shapes_differ"] == 0.0 and metrics["invariant_pv_shapes_differ_value"] == 1.0
    assert metrics["invariant_capacity_columns_described"] == 1.0
    assert mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/{C.AGGREGATES_FILE}") == AGGREGATES
    files = {pathlib.PurePosixPath(f.path).name for f in client.list_artifacts(run.info.run_id, C.SAMPLES)}
    assert files == {"A.npz", "B.npz"}
    assert {f.path for f in client.list_artifacts(run.info.run_id, "invariants")} == {
        f"invariants/{n}.json" for n in C.INVARIANTS
    }


def test_pin_refuses_an_unrecorded_failure_and_a_known_failure_that_passes(store):
    with pytest.raises(ValueError, match="pv_shapes_differ"):
        _pin(store, known={})
    with pytest.raises(ValueError, match="not known failures"):
        _pin(store, alike=False)
    assert mlflow.search_runs(experiment_names=["baseline"]).empty, "no run starts before the refusal"


def test_pin_refuses_truth_that_is_not_the_evaluation_sets(store):
    subs = population(12)
    truth = outputs(subs)[3]
    with pytest.raises(ValueError, match="1 members missing"):
        _pin(store, subs, truth=truth.drop(columns=["s03"]))
    with pytest.raises(ValueError, match="calendar"):
        _pin(store, subs, truth=truth.set_axis(HOURS + pd.Timedelta(hours=1)))
    assert mlflow.search_runs(experiment_names=["baseline"]).empty, "no run starts before the refusal"
    _, path = store
    assert C.main(["pin", *(f"--{n}=x.parquet" for n in ("net", "gross", "pv", "truth", "substations")),
                   "--evaluation-set=evaluation_set@9", "--protocol=p", f"--manifest={path}",
                   f"--run-results={path}", "--git-sha=abc"]) == 2


def test_compare_finds_a_regression_ignores_a_known_failure_and_reports_a_clearance(store):
    subs = population(12)
    baseline = _pin(store, subs)
    net, gross, pv, _ = outputs(subs, alike=True)
    same = C.compare(_candidate(store, subs, net, gross, pv), baseline)
    assert same.regressions == [] and same.known_failures == {"pv_shapes_differ": "#9999"} and same.cleared == {}

    broken = pv.copy()
    broken.loc[HOURS[12], "s01"] = 5 * subs.loc["s01", "capacity_mw"]
    worse = C.compare(_candidate(store, subs, net, gross, broken), baseline)
    assert len(worse.regressions) == 1 and "pv_peak_within_capacity" in worse.regressions[0]

    net2, gross2, pv2, _ = outputs(subs, alike=False)
    better = C.compare(_candidate(store, subs, net2, gross2, pv2), baseline)
    assert better.regressions == [] and better.cleared == {"pv_shapes_differ": "#9999"}


def test_byte_identical_catches_a_difference_of_1e_12_mw(store):
    subs = population(12)
    baseline = _pin(store, subs)
    net, gross, pv, _ = outputs(subs, alike=True)
    assert C.compare(_candidate(store, subs, net, gross, pv), baseline, byte_identical=True).regressions == []
    sampled = C.golden_sample(subs).index[0]
    nudged = net.copy()
    nudged.loc[HOURS[100], sampled] += 1e-12
    result = C.compare(_candidate(store, subs, nudged, gross, pv), baseline, byte_identical=True)
    assert len(result.regressions) == 1 and "golden samples differ" in result.regressions[0]
    assert C.compare(_candidate(store, subs, nudged, gross, pv), baseline).regressions == []


def test_compare_refuses_a_run_that_is_not_a_baseline(store):
    subs = population(12)
    net, gross, pv, _ = outputs(subs)
    run = _candidate(store, subs, net, gross, pv)
    with pytest.raises(ValueError, match="not a characterization baseline"):
        C.compare(run, run)
    assert C.main(["compare", run, run]) == 2


# ---------------------------------------------------------------- the baseline's evaluation files (#1979)


def written(client, run_id):
    """What a run holds that `log_evaluation_files` writes: its tags, its evaluation and dbt artifacts and its input datasets."""
    run = client.get_run(run_id)
    files = [f.path for folder in (C.EVALUATION, C.DBT) for f in client.list_artifacts(run_id, folder)]
    return run.data.tags, sorted(files), len(run.inputs.dataset_inputs)


def attach_argv(store, tmp_path, run_id, truth, manifest=None):
    _, path = store
    truth.to_parquet(tmp_path / "truth.parquet")
    population(12).to_parquet(tmp_path / "substations.parquet")
    return C.main([
        "attach", run_id, "--truth", str(tmp_path / "truth.parquet"), "--substations", str(tmp_path / "substations.parquet"),
        "--manifest", str(manifest or path), "--run-results", str(path.with_name("run_results.json")),
    ])  # fmt: skip


def test_pin_logs_the_evaluation_files_and_attaching_them_again_writes_nothing(store, tmp_path):
    client, path = store
    subs = population(12)
    run_id = _pin(store, subs)
    before = written(client, run_id)
    assert before[1] == [
        "dbt/manifest.json", "dbt/run_results.json", "evaluation/substations.parquet", "evaluation/truth.parquet"
    ]  # fmt: skip
    assert before[2] == 2 and before[0][C.KEY_MAP_TAG] == ES.key_map_digest(None)
    files = C.evaluation_files(run_id, tmp_path / "files")
    assert (files.evaluation_set, files.protocol, files.key_map) == ("evaluation_set@1", "synthetic", None)
    assert pathlib.Path(files.manifest).read_bytes() == path.read_bytes()
    truth = outputs(subs, alike=True)[3]
    pd.testing.assert_frame_equal(pd.read_parquet(files.truth), truth, check_freq=False)
    assert attach_argv(store, tmp_path, run_id, truth) == 0
    assert written(client, run_id) == before


def test_attach_refuses_other_truth_or_another_manifest(store, tmp_path):
    client, path = store
    run_id = _pin(store)
    before = written(client, run_id)
    truth = outputs(population(12), alike=True)[3]
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(path.read_bytes() + b"\n")
    assert attach_argv(store, tmp_path, run_id, truth * 1.01) == 2
    assert attach_argv(store, tmp_path, run_id, truth, manifest=manifest) == 2
    assert written(client, run_id) == before


def test_attach_logs_the_files_to_a_baseline_pinned_without_them(store, tmp_path, monkeypatch):
    client, path = store
    subs = population(12)
    with monkeypatch.context() as mp:
        mp.setattr(C, "log_evaluation_files", lambda *a, **k: None)  # a baseline pinned before #1979
        run_id = _pin(store, subs)
    with pytest.raises(ValueError, match="baseline attach"):
        C.evaluation_files(run_id, tmp_path / "none")
    truth = outputs(subs, alike=True)[3]
    files = dict(manifest_path=path, run_results_path=path.with_name("run_results.json"))
    assert C.attach(run_id, truth, subs, **files) is True
    after = written(client, run_id)
    assert C.attach(run_id, truth, subs, **files) is False and written(client, run_id) == after
    assert C.evaluation_files(run_id, tmp_path / "files").evaluation_set == "evaluation_set@1"
    rerun = tmp_path / "run_results.json"
    rerun.write_text(json.dumps(run_results(), indent=1), encoding="utf-8")  # the same verdict, other bytes
    with pytest.raises(ValueError, match="never replaced"):
        C.attach(run_id, truth, subs, manifest_path=path, run_results_path=rerun)
