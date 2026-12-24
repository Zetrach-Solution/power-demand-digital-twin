"""dt/validate/challenger.py (#1246): the substation load engine registered at `@challenger`, scored in one evaluation run and held to
the characterization baseline in a gate run, on a SQLite MLflow in a temporary folder. The engine is a stub pyfunc with the engine's
signature, which returns synthetic rows from the input folder it is configured with; `golden.collect` is replaced. No database, network
or real data."""

import contextlib
import hashlib
import json
import pathlib
import shutil
import sys

import numpy as np
import pandas as pd
import pytest

from dt.registry import model_registry as R
from dt.validate import challenger as CH
from dt.validate import characterization as C
from dt.validate import evaluation_harness as H
from dt.validate import evaluation_set as ES
from dt.validate import promotion_gate as G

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
    """The engine's interface: the rows of the requested areas from `<inputs>/rows.parquet`, with the lineage columns. With `own`, the
    rows are read from that folder whatever the input location: the version's own output, as a fitted version's coefficients are its own."""

    def __init__(self, own=None):
        self.own = own

    def load_context(self, context):
        self.inputs = pathlib.Path(self.own or context.model_config["input_location"]["inputs"])


    def predict(self, context, model_input, params=None):
        if set(model_input.fiscal_year) != {2024}:                # as the engine, the folder refuses a year it does not hold
            raise ValueError(f"FY{sorted(set(model_input.fiscal_year))} requested, the folder holds FY2024")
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


def own_log_model(
    estimator,
    name="substation-load",
    input_location=None,
    git_sha=None,
    image_digest=None,
    **kwargs,
):
    return mlflow.pyfunc.log_model(
        name=name,
        python_model=Stub(own=str(input_location.inputs)),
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


# The candidates model's aliases as each onboarding in this module left them, by version: a later onboarding (the injected regression)
# moves `@challenger`, and xdist's worksteal may run it first on the same worker.
ALIASES_AT_ONBOARDING: dict[str, dict[str, int]] = {}


@pytest.fixture(scope="module")
def known(store):
    """A challenger 5 % over the truth whose PV still has one shape per area."""
    result = onboard(store, "known", scale=1.05)
    ALIASES_AT_ONBOARDING[result.version] = dict(store[0].get_registered_model(R.candidates(CH.NAME)).aliases)
    return result


def test_the_version_is_at_challenger_with_its_signature_and_tags(store, known):
    client = store[0]
    held = R.candidates(CH.NAME)
    version = client.get_model_version(held, known.version)
    assert mlflow.models.get_model_info(f"models:/{held}/{known.version}").signature == pyfunc.SIGNATURE
    assert version.tags["git_sha"] == SHA and version.tags["image_digest"] == DIGEST
    assert client.get_registered_model(held).tags["engine_class"] == pyfunc.ENGINE_CLASS == "R"
    assert ALIASES_AT_ONBOARDING[known.version][R.CHALLENGER] == int(known.version)


def test_the_fit_run_and_the_version_record_the_data_it_was_fitted_from(store, known):
    client, folder, _, paths, _ = store
    version = client.get_model_version(R.candidates(CH.NAME), known.version)
    fit = client.get_run(version.run_id)
    hashes = mlflow.artifacts.load_dict(f"{fit.info.artifact_uri}/{CH.INPUT_SNAPSHOT_FILE}")
    from substation_load.inputs import InputLocation

    known_folder = folder / "known"
    assert hashes == CH.input_hashes(InputLocation(inputs=known_folder, truth=known_folder)) and "inputs/rows.parquet" in hashes
    assert fit.data.tags[CH.INPUT_SNAPSHOT_TAG] == CH.snapshot_digest(hashes) == version.tags[R.INPUT_SNAPSHOT_TAG]
    manifest = CH.manifest_digest(paths["manifest_path"])
    assert fit.data.tags[CH.MANIFEST_TAG] == manifest == version.tags[R.MANIFEST_TAG]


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


def test_the_version_scores_the_fiscal_year_it_is_given(monkeypatch, tmp_path):
    """#1510: `predict` asks every area for the year it is given; `score` gives the year of the evaluation set's truth (the stub,
    like the engine, refuses a year its folder does not hold, so the onboarding above scored FY2024)."""
    from substation_load.inputs import InputLocation

    seen = []

    class Model:
        def predict(self, frame, params):
            seen.append((frame.area.tolist(), frame.fiscal_year.tolist()))
            return frame

    monkeypatch.setattr(mlflow.pyfunc, "load_model", lambda uri, model_config: Model())
    CH.predict(InputLocation(inputs=tmp_path), ["TEPCO", "KANSAI"], fiscal_year=2025)
    assert seen == [(["TEPCO"], [2025]), (["KANSAI"], [2025])]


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
    assert client.get_registered_model(R.candidates(CH.NAME)).aliases[R.CHALLENGER] == int(result.version)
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
    with pytest.raises(SystemExit) as exit_:
        main(["challenger", "compare", "--help"])
    assert exit_.value.code == 0


def test_the_verb_registers_with_the_records_digest_of_its_git_sha(tmp_path, monkeypatch, capsys):
    """`--image-record`: the digest is the record's for --git-sha; a record of another commit is refused before anything is registered."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("image_digests", R.IMAGE_DIGESTS)
    idg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(idg)
    engine, other = "sha256:" + "e" * 64, "f" * 40

    def record(sha):
        path = tmp_path / f"{sha[:4]}.json"
        digests = {n: engine for n in idg.PUBLISHED}  # the publish job's record of `sha`
        path.write_text(json.dumps(idg.published_record(sha, digests)), encoding="utf-8")
        return path

    got = {}

    def onboard(*args, **kwargs):
        got.update(kwargs)
        raise ValueError("stop after the digest")

    monkeypatch.setattr(CH, "onboard", onboard)
    monkeypatch.setattr(CH, "_common", lambda a: {"input_location": None})
    monkeypatch.setattr(CH, "published", lambda location: None)
    monkeypatch.setattr(CH.pd, "read_parquet", lambda path: None)
    args = ["--inputs", "i", "--truth-folder", "t", "--truth", "T", "--substations", "S", "--evaluation-set", "e@1"]
    args += ["--protocol", "p", "--manifest", "m", "--run-results", "r", "--baseline", "b", "--git-sha", SHA, "--image-record"]
    assert CH.main([*args, str(record(other))]) == 2
    assert "challenger refused: " in capsys.readouterr().err and got == {}
    assert CH.main([*args, str(record(SHA))]) == 2
    assert got["image_digest"] == engine and got["git_sha"] == SHA
    for both in ([], ["--image-digest", DIGEST, "--image-record", "r.json"]):
        with pytest.raises(SystemExit) as exit_:
            CH.main(args[:-1] + both)
        assert exit_.value.code == 2


# ---------------------------------------------------------------- champion and challenger on one evaluation set (#1101)
#
# A store of its own, so the tests above keep theirs: no `@champion` at first, a stub 8 % over the truth at `@challenger`, the set
# registered at versions 1 and 2 with the same members, and the baseline pinned on version 1 from outputs 10 % over. `promoted` then
# copies that version to `substation-load@champion`, as a promotion would, and registers a stub 5 % over at `@challenger`.


@contextlib.contextmanager
def store_in(folder):
    before = mlflow.get_tracking_uri()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
        mp.setattr(golden, "collect", lambda *a, **k: {"regions": {}})
        mp.setattr(pyfunc, "log_model", own_log_model)
        uri = f"sqlite:///{(folder / 'mlflow.db').as_posix()}"
        mlflow.set_tracking_uri(uri)
        exp = mlflow.create_experiment(
            CH.EXPERIMENT, artifact_location=(folder / "artifacts").as_uri()
        )
        mlflow.set_experiment(experiment_id=exp)
        manifest, results = folder / "manifest.json", folder / "run_results.json"
        nodes = {
            f"model.pgdt.evaluation_set.v{v}": {
                "resource_type": "model",
                "name": "evaluation_set",
                "version": v,
            }
            for v in (1, 2)
        }
        manifest.write_text(json.dumps({"nodes": nodes}), encoding="utf-8")
        results.write_text(
            json.dumps(
                {
                    "results": [
                        {
                            "unique_id": f"test.pgdt.{C.CAPACITY_TEST}",
                            "status": "pass",
                            "failures": 0,
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        paths = {"manifest_path": manifest, "run_results_path": results}
        sets = {}
        for v in ("1", "2"):
            members = pd.DataFrame(
                {
                    "evaluation_set": "evaluation_set",
                    "version": v,
                    "node_id": SUBS.index,
                    "utility": SUBS.area.to_numpy(),
                    "period_start": HOURS[0].tz_localize(ES.TIMEZONE),
                    "period_end": HOURS[-1].tz_localize(ES.TIMEZONE),
                }
            )
            ES.register(members, name="evaluation_set", version=v, manifest_path=manifest)
            sets[v] = ES.load(f"evaluation_set@{v}")
        baseline = C.pin(
            *outputs(1.1),
            TRUTH,
            SUBS,
            evaluation_set=sets["1"],
            protocol=PROTOCOL,
            git_sha=SHA,
            known_failures={"pv_shapes_differ": KNOWN},
            **paths,
        )
        first = location(folder / "first", *outputs(1.08))
        CH.register(object(), input_location=first, git_sha=SHA, image_digest=DIGEST, manifest_path=manifest)
        mlflow.set_tracking_uri(before)
        try:
            yield {
                "uri": uri,
                "folder": folder,
                "baseline": baseline,
                "paths": paths,
                "sets": sets,
                "first": first,
            }
        finally:
            mlflow.set_tracking_uri(before)


@pytest.fixture(scope="module")
def arena(tmp_path_factory):
    with store_in(tmp_path_factory.mktemp("arena")) as made:
        yield made


@pytest.fixture(scope="module")
def bare(tmp_path_factory):
    """A store as the arena's, whose `@champion` stays unset: nothing here promotes in it (#1979)."""
    with store_in(tmp_path_factory.mktemp("bare")) as made:
        yield made


@contextlib.contextmanager
def tracking(uri):
    """`uri` as the tracking store, and its client."""
    before = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(uri)
    try:
        yield mlflow.MlflowClient()
    finally:
        mlflow.set_tracking_uri(before)


@pytest.fixture
def ring(arena):
    """The arena's store as the tracking store for one test, and its client."""
    with tracking(arena["uri"]) as client:
        yield client


@pytest.fixture
def bare_ring(bare):
    with tracking(bare["uri"]) as client:
        yield client


def compare(arena, loc=None, version="1", **kwargs):
    return CH.compare(
        TRUTH,
        SUBS,
        evaluation_set=arena["sets"][version],
        input_location=loc or arena["first"],
        protocol=PROTOCOL,
        baseline_run_id=arena["baseline"],
        **{"areas": ("TEPCO", "KANSAI"), **arena["paths"], **kwargs},
    )


def runs(client, filter_string):
    experiment = client.get_experiment_by_name(CH.EXPERIMENT).experiment_id
    return client.search_runs([experiment], filter_string, max_results=1000)


def evaluations(client):
    return runs(client, f"tags.{CH.MODEL_VERSION_TAG} != ''")


def gates(client):
    return runs(client, "tags.promotion_gate != ''")


def test_an_unset_champion_needs_the_baseline_run(bare, bare_ring):
    """On the store whose `@champion` stays unset: in the arena's, `promoted` sets it, and xdist's worksteal may run that first."""
    assert CH.resolved(R.CHAMPION) is None
    with pytest.raises(ValueError, match="not set: name the champion's run"):
        compare(bare)
    result = compare(bare, champion_run_id=bare["baseline"])
    assert result.champion_source == CH.BASELINE_RUN and result.champion_version is None
    assert result.champion_run_id == bare["baseline"] and result.gate.passed
    tags = bare_ring.get_run(result.gate.run_id).data.tags
    assert (
        tags[CH.CHAMPION_SOURCE_TAG] == CH.BASELINE_RUN
        and tags["champion_run_id"] == bare["baseline"]
    )
    assert R.CHAMPION not in bare_ring.get_registered_model(R.candidates(CH.NAME)).aliases


@pytest.fixture(scope="module")
def promoted(arena):
    """The first version copied to `substation-load@champion` by the test, as a promotion would; a stub 5 % over at `@challenger`."""
    before = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(arena["uri"])
    try:
        client = mlflow.MlflowClient()
        copy = client.copy_model_version(R.alias_uri(CH.NAME, R.CHALLENGER), CH.NAME)
        client.set_registered_model_alias(CH.NAME, R.CHAMPION, copy.version)
        second = location(arena["folder"] / "second", *outputs(1.05))
        version = CH.register(
            object(), input_location=second, git_sha=SHA, image_digest=DIGEST, manifest_path=arena["paths"]["manifest_path"]
        )
        return {"champion": str(copy.version), "challenger": str(version.version), "second": second}
    finally:
        mlflow.set_tracking_uri(before)


def test_compare_scores_both_aliases_on_one_set_and_moves_no_alias(arena, promoted, ring):
    aliases = ring.get_registered_model(CH.NAME).aliases
    result = compare(arena, promoted["second"])
    assert (
        ring.get_registered_model(CH.NAME).aliases
        == aliases
        == {R.CHAMPION: int(promoted["champion"])}
    )
    assert result.champion_source == CH.REGISTRY and result.champion_version == promoted["champion"]
    assert result.challenger_version == promoted["challenger"]
    challenger, champion = (
        ring.get_run(result.challenger_run_id),
        ring.get_run(result.champion_run_id),
    )
    assert challenger.data.tags[CH.MODEL_NAME_TAG] == R.candidates(CH.NAME)
    assert champion.data.tags[CH.MODEL_NAME_TAG] == CH.NAME
    assert champion.data.tags["model_uri"] == R.alias_uri(CH.NAME, R.CHAMPION)
    for tag in (
        "kpi_set",
        "evaluation_protocol",
        "evaluation_set_digest",
        ES.NAME_TAG,
        ES.VERSION_TAG,
    ):
        assert challenger.data.tags[tag] == champion.data.tags[tag]
    assert result.gate.passed, result.gate.message
    gate = ring.get_run(result.gate.run_id)
    assert gate.data.tags[CH.CHAMPION_SOURCE_TAG] == CH.REGISTRY
    assert gate.data.tags["champion_run_id"] == result.champion_run_id
    report = mlflow.artifacts.load_text(f"{gate.info.artifact_uri}/{G.REPORT_FILE}")
    assert "# Promotion gate: passed" in report and "evaluation_set@1" in report
    assert f"{CH.NAME} version {promoted['champion']}" in report
    assert f"{R.candidates(CH.NAME)} version {promoted['challenger']}" in report
    version = ring.get_model_version(R.candidates(CH.NAME), promoted["challenger"])
    assert (
        version.tags["validation_status"] == "validated"
        and version.tags["promotion_gate_run_id"] == result.gate.run_id
    )


def test_a_champion_run_beside_a_set_champion_is_refused(arena, promoted, ring):
    with pytest.raises(ValueError, match="it is scored, not a champion_run_id"):
        compare(arena, promoted["second"], champion_run_id=arena["baseline"])


def test_repeating_compare_reuses_the_evaluation_runs_and_rescore_does_not(arena, promoted, ring):
    first = compare(arena, promoted["second"])
    scored, gated = len(evaluations(ring)), len(gates(ring))
    again = compare(arena, promoted["second"])
    assert len(evaluations(ring)) == scored and len(gates(ring)) == gated + 1
    assert (again.challenger_run_id, again.champion_run_id) == (
        first.challenger_run_id,
        first.champion_run_id,
    )
    fresh = compare(arena, promoted["second"], rescore=True)
    assert len(evaluations(ring)) == scored + 2 and len(gates(ring)) == gated + 2
    assert (
        fresh.challenger_run_id != first.challenger_run_id
        and fresh.champion_run_id != first.champion_run_id
    )


def test_other_inputs_or_manifest_are_scored_again(arena, promoted, ring, tmp_path):
    """The real engine predicts from the caller's input folder, so a run is reused only on the same input snapshot and dbt manifest."""
    first = compare(arena, promoted["second"])
    run = ring.get_run(first.challenger_run_id)
    hashes = mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/{CH.INPUT_SNAPSHOT_FILE}")
    assert hashes == CH.input_hashes(promoted["second"]) and "inputs/rows.parquet" in hashes
    assert run.data.tags[CH.INPUT_SNAPSHOT_TAG] == CH.snapshot_digest(hashes)
    assert len(run.data.tags[CH.MANIFEST_TAG]) == 64
    scored = len(evaluations(ring))

    # The same rows, with one more file in the folder.
    third = location(tmp_path / "third", *outputs(1.05))
    (third.inputs / "extra.parquet").write_bytes(b"another input")
    moved = compare(arena, third)
    assert len(evaluations(ring)) == scored + 2
    assert moved.challenger_run_id != first.challenger_run_id
    assert moved.champion_run_id != first.champion_run_id
    tags = ring.get_run(moved.challenger_run_id).data.tags
    assert tags[CH.INPUT_SNAPSHOT_TAG] != run.data.tags[CH.INPUT_SNAPSHOT_TAG]

    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(arena["paths"]["manifest_path"].read_bytes() + b"\n")
    reparsed = compare(arena, promoted["second"], manifest_path=manifest)
    assert len(evaluations(ring)) == scored + 4
    assert reparsed.challenger_run_id != first.challenger_run_id
    assert compare(arena, promoted["second"]).challenger_run_id == first.challenger_run_id


def test_other_run_results_key_map_or_areas_are_scored_again(arena, promoted, ring, tmp_path):
    """The invariants come from dbt's run results, the key map picks the scored columns and the areas the predicted rows: each is in the
    reuse key and tagged on the run."""
    first = compare(arena, promoted["second"])
    tags = ring.get_run(first.challenger_run_id).data.tags
    results = arena["paths"]["run_results_path"]
    assert tags[CH.RUN_RESULTS_TAG] == hashlib.sha256(results.read_bytes()).hexdigest()
    assert tags[CH.KEY_MAP_TAG] == ES.key_map_digest(None) and tags[CH.AREAS_TAG] == "KANSAI,TEPCO"
    assert compare(arena, promoted["second"], areas=("KANSAI", "TEPCO")).challenger_run_id == first.challenger_run_id
    scored = len(evaluations(ring))

    failing = tmp_path / "run_results.json"
    failing.write_text(results.read_text(encoding="utf-8").replace('"pass"', '"fail"'), encoding="utf-8")
    rerun = compare(arena, promoted["second"], run_results_path=failing)
    assert len(evaluations(ring)) == scored + 2 and rerun.challenger_run_id != first.challenger_run_id
    assert ring.get_run(rerun.challenger_run_id).data.tags[CH.RUN_RESULTS_TAG] != tags[CH.RUN_RESULTS_TAG]

    wider = compare(arena, promoted["second"], areas=("TEPCO", "KANSAI", "HOKKAIDO"))
    assert len(evaluations(ring)) == scored + 4 and wider.challenger_run_id != first.challenger_run_id
    assert ring.get_run(wider.challenger_run_id).data.tags[CH.AREAS_TAG] == "HOKKAIDO,KANSAI,TEPCO"
    assert compare(arena, promoted["second"]).challenger_run_id == first.challenger_run_id


def test_the_key_map_digest_follows_the_map_not_its_order():
    """The arena's set members carry no `utility:id` node id, so a key map is checked by its digest, the reuse key's entry."""
    one = {("TEPCO", "1"): "a", ("KANSAI", "1"): "b"}
    assert ES.key_map_digest(one) == ES.key_map_digest(dict(reversed(one.items())))
    assert len({ES.key_map_digest(m) for m in (None, {}, one, {**one, ("KANSAI", "1"): "c"})}) == 4


def test_an_empty_input_folder_is_refused(tmp_path):
    from substation_load.inputs import InputLocation

    with pytest.raises(ValueError, match="no input file"):
        CH.input_hashes(InputLocation(inputs=tmp_path))


def test_another_set_version_is_refused_against_the_baseline(arena, promoted, ring):
    gated = len(gates(ring))
    with pytest.raises(ValueError, match="evaluation_set_version"):
        compare(arena, promoted["second"], version="2")
    assert len(gates(ring)) == gated
    assert ring.get_registered_model(CH.NAME).aliases == {R.CHAMPION: int(promoted["champion"])}


def test_the_compare_verb_exits_as_the_gate_does(arena, promoted, ring, tmp_path, capsys):
    TRUTH.to_parquet(tmp_path / "truth.parquet")
    SUBS.to_parquet(tmp_path / "substations.parquet")
    argv = [
        "compare", "--inputs", str(promoted["second"].inputs), "--truth-folder", str(promoted["second"].truth),
        "--truth", str(tmp_path / "truth.parquet"), "--substations", str(tmp_path / "substations.parquet"),
        "--protocol", PROTOCOL, "--manifest", str(arena["paths"]["manifest_path"]),
        "--run-results", str(arena["paths"]["run_results_path"]), "--baseline", arena["baseline"],
    ]  # fmt: skip
    assert CH.main([*argv, "--evaluation-set", "evaluation_set@1"]) == 0
    out = capsys.readouterr().out
    assert "evaluation set evaluation_set@1" in out and "gate run" in out and ": passed" in out
    assert CH.main([*argv, "--evaluation-set", "evaluation_set@2"]) == 2
    assert (
        CH.main([*argv, "--evaluation-set", "evaluation_set@1", "--champion", arena["baseline"]])
        == 2
    )


# ---------------------------------------------------------------- a shadow run's output scored as @challenger (#1329)


def shadow(
    promoted, folder, *, outputs=None, version=None, snapshot=None, areas=("TEPCO", "KANSAI"), row_run=None, long=None, year=2024
):
    """A run as `estimate_run`'s record leaves it: the rows @challenger would predict (or `long`), per area under `hourly/`, its
    tags and its param `fiscal_year`."""
    from dt.registry import estimate_job as J

    version = version or promoted["challenger"]
    long = pd.read_parquet(promoted["second"].inputs / "rows.parquet") if long is None else long
    mlflow.set_experiment(CH.EXPERIMENT)
    with mlflow.start_run(run_name="substation-load-challenger-shadow") as run:
        mlflow.set_tags(
            {
                J.OUTPUTS_TAG: outputs or J.COMPLETE,
                CH.MODEL_NAME_TAG: R.candidates(CH.NAME),
                CH.MODEL_VERSION_TAG: version,
                CH.INPUT_SNAPSHOT_TAG: snapshot or CH.snapshot_digest(CH.input_hashes(promoted["second"])),
            }
        )
        mlflow.log_param("fiscal_year", year)
        folder.mkdir(parents=True)
        for area in areas:
            rows = long[long.utility == area].assign(run_id=row_run or run.info.run_id, model_version=version)
            rows.to_parquet(folder / f"hourly_{area}.parquet")
        mlflow.log_artifacts(str(folder), "hourly")
    return run.info.run_id


def report(client, gate_run_id):
    return mlflow.artifacts.load_text(f"{client.get_run(gate_run_id).info.artifact_uri}/{G.REPORT_FILE}")


def test_a_shadow_runs_output_is_scored_as_the_prediction_and_reused(arena, promoted, ring, tmp_path):
    predicted = compare(arena, promoted["second"])
    run_id = shadow(promoted, tmp_path / "out")
    shadowed = compare(arena, promoted["second"], estimate_run_id=run_id)
    assert shadowed.challenger_run_id != predicted.challenger_run_id
    assert shadowed.champion_run_id == predicted.champion_run_id
    ours, theirs = (ring.get_run(r).data for r in (shadowed.challenger_run_id, predicted.challenger_run_id))
    for name in H.NAMES:
        assert ours.metrics[name] == pytest.approx(theirs.metrics[name])
    assert ours.tags[CH.ESTIMATE_RUN_TAG] == run_id and CH.ESTIMATE_RUN_TAG not in theirs.tags
    assert f"- Challenger's output: shadow run `{run_id}`" in report(ring, shadowed.gate.run_id)
    assert "- Challenger's output: predicted in the evaluation run" in report(ring, predicted.gate.run_id)
    scored = len(evaluations(ring))
    again = compare(arena, promoted["second"], estimate_run_id=run_id)
    assert again.challenger_run_id == shadowed.challenger_run_id and len(evaluations(ring)) == scored


def test_a_predicted_scoring_never_reuses_a_shadow_runs_scoring(arena, promoted, ring, tmp_path):
    """A shadow run's scoring carries the predicted scoring's whole reuse key plus `estimate_run_id`: a regressed shadow output scored
    first must not become the predicted scoring's run."""
    from substation_load.config import AREAS

    regressed = rows(*outputs(1.05, pv_peak=4.0))  # PV peak twice the bound at one substation
    run_id = shadow(promoted, tmp_path / "out", areas=AREAS, long=regressed)
    shadowed = compare(arena, promoted["second"], estimate_run_id=run_id, areas=AREAS)
    assert not shadowed.gate.passed
    predicted = compare(arena, promoted["second"], areas=AREAS)
    assert predicted.challenger_run_id != shadowed.challenger_run_id and predicted.gate.passed
    assert CH.ESTIMATE_RUN_TAG not in ring.get_run(predicted.challenger_run_id).data.tags


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"outputs": "pending"}, "estimate_outputs"),
        ({"outputs": "failed"}, "estimate_outputs"),
        ({"version": "1"}, "model_version"),
        ({"snapshot": "0" * 64}, "input_snapshot_sha256"),
        ({"areas": ("TEPCO",)}, "no hourly file of KANSAI"),
        ({"row_run": "another"}, "run_id is not"),
        ({"year": 2025}, "scored FY2025, the evaluation set is FY2024"),
    ],
)
def test_a_shadow_run_that_does_not_match_is_refused(arena, promoted, ring, tmp_path, change, match):
    run_id = shadow(promoted, tmp_path / "out", **change)
    scored, gated = len(evaluations(ring)), len(gates(ring))
    with pytest.raises(ValueError, match=match):
        compare(arena, promoted["second"], estimate_run_id=run_id)
    assert (len(evaluations(ring)), len(gates(ring))) == (scored, gated)


def test_a_shadow_run_is_refused_as_the_champion(arena, promoted, ring, tmp_path):
    run_id = shadow(promoted, tmp_path / "out")
    scored = len(evaluations(ring))
    with pytest.raises(ValueError, match="@challenger only"):
        CH.score(
            R.CHAMPION, TRUTH, SUBS, evaluation_set=arena["sets"]["1"], input_location=promoted["second"],
            protocol=PROTOCOL, estimate_run_id=run_id, **arena["paths"],
        )  # fmt: skip
    assert len(evaluations(ring)) == scored


def test_the_compare_verb_lists_the_estimate_run(capsys):
    with pytest.raises(SystemExit):
        CH.main(["compare", "--help"])
    assert "--estimate-run" in capsys.readouterr().out


# ---------------------------------------------------------------- `challenger shadow`, the scoring task (#1898)


def shadow_verb(arena, promoted, tmp_path, run_id, *extra):
    """`python -m dt challenger shadow` on the arena, over every area as the task runs it."""
    TRUTH.to_parquet(tmp_path / "truth.parquet")
    SUBS.to_parquet(tmp_path / "substations.parquet")
    return CH.main([
        "shadow", "--inputs", str(promoted["second"].inputs), "--truth-folder", str(promoted["second"].truth),
        "--truth", str(tmp_path / "truth.parquet"), "--substations", str(tmp_path / "substations.parquet"),
        "--evaluation-set", "evaluation_set@1", "--protocol", PROTOCOL, "--manifest", str(arena["paths"]["manifest_path"]),
        "--run-results", str(arena["paths"]["run_results_path"]), "--baseline", arena["baseline"],
        "--estimate-run", run_id, *extra,
    ])  # fmt: skip


def aliases(client):
    return {name: client.get_registered_model(name).aliases for name in (CH.NAME, R.candidates(CH.NAME))}


@pytest.mark.parametrize(("long", "verdict"), [(None, G.PASSED), (rows(*outputs(1.05, pv_peak=4.0)), G.FAILED)])
def test_the_shadow_task_records_either_verdict_on_the_shadow_run_and_exits_0(
    arena, promoted, ring, tmp_path, capsys, long, verdict
):
    from substation_load.config import AREAS

    before = aliases(ring)
    run_id = shadow(promoted, tmp_path / "out", areas=AREAS, long=long)
    assert shadow_verb(arena, promoted, tmp_path, run_id) == 0
    assert f": {verdict}" in capsys.readouterr().out
    tags = ring.get_run(run_id).data.tags
    assert tags[CH.GATE_VERDICT_TAG] == verdict
    assert ring.get_run(tags[CH.SHADOW_SCORED_TAG]).data.tags[CH.ESTIMATE_RUN_TAG] == run_id
    assert ring.get_run(tags[R.GATE_RUN_TAG]).data.tags[R.GATE_TAG] == verdict
    assert aliases(ring) == before

    scored, gated = len(evaluations(ring)), len(gates(ring))
    assert shadow_verb(arena, promoted, tmp_path, run_id) == 0  # a retry
    assert f"already scored: evaluation run {tags[CH.SHADOW_SCORED_TAG]}" in capsys.readouterr().out
    assert (len(evaluations(ring)), len(gates(ring))) == (scored, gated)
    assert ring.get_run(run_id).data.tags == tags and aliases(ring) == before


@pytest.mark.parametrize(
    "change", [{"outputs": "pending"}, {"version": "1"}, {"areas": ("TEPCO",)}, {"row_run": "another"}]
)
def test_a_shadow_run_the_task_refuses_exits_2_untagged(arena, promoted, ring, tmp_path, change):
    from substation_load.config import AREAS

    run_id = shadow(promoted, tmp_path / "out", **{"areas": AREAS, **change})
    scored, gated = len(evaluations(ring)), len(gates(ring))
    assert shadow_verb(arena, promoted, tmp_path, run_id) == 2
    assert (len(evaluations(ring)), len(gates(ring))) == (scored, gated)
    tags = ring.get_run(run_id).data.tags
    assert not {CH.SHADOW_SCORED_TAG, CH.GATE_VERDICT_TAG, R.GATE_RUN_TAG} & set(tags)
    assert shadow_verb(arena, promoted, tmp_path, "no-such-run") == 2


def test_the_shadow_task_skips_the_champion(arena, promoted, ring, tmp_path, capsys):
    every = len(runs(ring, ""))
    assert shadow_verb(arena, promoted, tmp_path, "no-such-run", "--alias", R.CHAMPION) == 99
    assert "skipped" in capsys.readouterr().out and len(runs(ring, "")) == every


# ---------------------------------------------------------------- `challenger shadow` from two run ids (#1979)


def two_ids(store, run_id):
    """The task as #1431 schedules it: the shadow run and the baseline run, nothing else."""
    return CH.main(["shadow", "--estimate-run", run_id, "--baseline", store["baseline"]])


@pytest.mark.parametrize(("long", "verdict"), [(None, G.PASSED), (rows(*outputs(1.05, pv_peak=4.0)), G.FAILED)])
def test_the_shadow_task_needs_only_two_run_ids_while_champion_is_unset(bare, bare_ring, tmp_path, long, verdict):
    from substation_load.config import AREAS

    scratch = location(tmp_path / "scratch", *outputs(1.08))  # the shadow run's scratch folder
    assert CH.resolved(R.CHAMPION) is None
    before = bare_ring.get_registered_model(R.candidates(CH.NAME)).aliases
    run_id = shadow({"challenger": "1", "second": scratch}, tmp_path / "out", areas=AREAS, long=long)
    shutil.rmtree(scratch.inputs)  # `record` empties it
    assert two_ids(bare, run_id) == 0
    tags = bare_ring.get_run(run_id).data.tags
    assert tags[CH.GATE_VERDICT_TAG] == verdict
    scored = bare_ring.get_run(tags[CH.SHADOW_SCORED_TAG]).data
    assert set(H.NAMES) <= set(scored.metrics) and scored.tags[CH.ESTIMATE_RUN_TAG] == run_id
    assert scored.tags[CH.INPUT_SNAPSHOT_TAG] == tags[CH.INPUT_SNAPSHOT_TAG]
    gate = bare_ring.get_run(tags[R.GATE_RUN_TAG]).data.tags
    assert gate[R.GATE_TAG] == verdict and gate[CH.CHAMPION_SOURCE_TAG] == CH.BASELINE_RUN
    assert gate["champion_run_id"] == gate["baseline_run_id"] == bare["baseline"]
    assert bare_ring.get_registered_model(R.candidates(CH.NAME)).aliases == before
    assert CH.resolved(R.CHAMPION) is None


def test_the_shadow_task_takes_the_newest_baseline_from_the_estimate_run_alone(bare, bare_ring, tmp_path, capsys):
    """#1431: the `score` task of estimate_run passes only `--estimate-run`; the baseline is the newest pinned run."""
    from substation_load.config import AREAS

    scratch = location(tmp_path / "scratch", *outputs(1.08))
    before = bare_ring.get_registered_model(R.candidates(CH.NAME)).aliases
    run_id = shadow({"challenger": "1", "second": scratch}, tmp_path / "out", areas=AREAS)
    shutil.rmtree(scratch.inputs)
    assert CH.main(["shadow", "--estimate-run", run_id]) == 0
    assert ": passed" in capsys.readouterr().out
    tags = bare_ring.get_run(run_id).data.tags
    assert tags[CH.GATE_VERDICT_TAG] == G.PASSED
    scored = bare_ring.get_run(tags[CH.SHADOW_SCORED_TAG]).data
    assert set(H.NAMES) <= set(scored.metrics) and scored.tags[CH.ESTIMATE_RUN_TAG] == run_id
    gate = bare_ring.get_run(tags[R.GATE_RUN_TAG]).data.tags
    assert gate[CH.CHAMPION_SOURCE_TAG] == CH.BASELINE_RUN and gate["baseline_run_id"] == bare["baseline"]
    assert bare_ring.get_registered_model(R.candidates(CH.NAME)).aliases == before
    assert CH.resolved(R.CHAMPION) is None


def test_the_shadow_task_refuses_a_shadow_run_of_another_year(bare, bare_ring, tmp_path, capsys):
    from substation_load.config import AREAS

    scratch = location(tmp_path / "scratch", *outputs(1.08))
    run_id = shadow({"challenger": "1", "second": scratch}, tmp_path / "out", areas=AREAS, year=2025)
    scored, gated = len(evaluations(bare_ring)), len(gates(bare_ring))
    assert CH.main(["shadow", "--estimate-run", run_id]) == 2
    assert "FY2025" in capsys.readouterr().err
    assert (len(evaluations(bare_ring)), len(gates(bare_ring))) == (scored, gated)
    assert not {CH.SHADOW_SCORED_TAG, CH.GATE_VERDICT_TAG, R.GATE_RUN_TAG} & set(bare_ring.get_run(run_id).data.tags)


def test_the_shadow_task_refuses_without_a_pinned_baseline(tmp_path, capsys):
    """A store with no characterization baseline: the newest one cannot be found, so the task is refused (exit 2) and tags nothing."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
        with tracking(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}") as client:
            mlflow.set_experiment(CH.EXPERIMENT)
            with mlflow.start_run(run_name="substation-load-challenger-shadow") as run:
                mlflow.set_tag(CH.INPUT_SNAPSHOT_TAG, "0" * 64)
            assert CH.main(["shadow", "--estimate-run", run.info.run_id]) == 2
            assert "no characterization baseline run is pinned" in capsys.readouterr().err
            assert not {CH.SHADOW_SCORED_TAG, CH.GATE_VERDICT_TAG, R.GATE_RUN_TAG} & set(
                client.get_run(run.info.run_id).data.tags
            )


def test_two_run_ids_are_refused_while_champion_is_set(arena, promoted, ring, tmp_path):
    """A set `@champion` predicts from the input folders, which the two-id form does not have."""
    from substation_load.config import AREAS

    before = aliases(ring)
    run_id = shadow(promoted, tmp_path / "out", areas=AREAS)
    scored, gated = len(evaluations(ring)), len(gates(ring))
    assert two_ids(arena, run_id) == 2
    assert (len(evaluations(ring)), len(gates(ring))) == (scored, gated)
    assert CH.SHADOW_SCORED_TAG not in ring.get_run(run_id).data.tags and aliases(ring) == before


def test_the_challenger_module_moves_no_alias():
    """#1431 step 3: scoring and gating never promote, roll back or move an alias."""
    import ast

    tree = ast.parse(pathlib.Path(CH.__file__).read_text(encoding="utf-8"))
    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", None)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert not called & {"promote", "rollback", "set_registered_model_alias"}
