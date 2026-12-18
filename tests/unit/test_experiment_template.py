"""The experiment template (#1242, decision 0082 points 5-6): rendered by Copier into tmp_path, the README's sections equal to the brief's,
and the skeleton's run logged and scored by the harness on synthetic frames in a local SQLite MLflow."""

import json
import shutil
import sys

import numpy as np
import pandas as pd
import pytest
import yaml

from dt.registry import experiment as E
from dt.validate import evaluation_harness as H

SHA = "0123456789abcdef0123456789abcdef01234567"
ANSWERS = {
    "issue": 1300,
    "slug": "pv-shape",
    "hypothesis": "Per-substation PV shapes cut the midday error",
    "engine": "substation-load",
}
PLAIN = ("model.py", "run.py", "__main__.py")  # copied as they are; the .jinja files are rendered


def brief():
    return E.BRIEF.read_text(encoding="utf-8")


def test_the_brief_is_an_issue_and_its_sections_are_the_readme_source():
    text = brief()
    assert "Linear" not in text and "GitHub issue" in text
    sections = E.headings(text)
    assert (
        "## Claim" in sections
        and "## Decision rule" in sections
        and sections[-1].startswith("## Result")
    )
    assert E.headings(E.brief_body(text)) == sections


def test_the_template_holds_no_copy_of_the_brief():
    readme = (E.TEMPLATE / "template" / "README.md.jinja").read_text(encoding="utf-8")
    assert "{{ brief }}" in readme and E.headings(readme) == []
    for heading in E.headings(brief()):
        assert all(
            heading not in p.read_text(encoding="utf-8")
            for p in E.TEMPLATE.rglob("*")
            if p.is_file()
        )


@pytest.mark.parametrize("slug", ["PV", "pv_shape", "-pv", "pv--shape", ""])
def test_a_slug_is_lower_case_words_and_hyphens(slug, tmp_path):
    with pytest.raises(ValueError, match="slug"):
        E.new(1300, slug, "h", "substation-load", workspaces=tmp_path)
    assert not (tmp_path / f"1300-{slug}").exists()


@pytest.fixture()
def rendered(tmp_path):
    pytest.importorskip("copier")
    from dt.__main__ import main as dt_main

    args = [f"--{k}={v}" for k, v in ANSWERS.items()]
    assert dt_main(["experiment", "new", *args, f"--workspaces={tmp_path}"]) == 0
    return tmp_path / "1300-pv-shape"


def test_new_renders_the_workspace(rendered):
    for name in PLAIN:
        assert (rendered / name).read_bytes() == (E.TEMPLATE / "template" / name).read_bytes()
    answers = yaml.safe_load((rendered / ".copier-answers.yml").read_text(encoding="utf-8"))
    assert {k: answers[k] for k in ANSWERS} == ANSWERS and "brief" not in answers
    assert yaml.safe_load((rendered / "dbt_vars.yml").read_text(encoding="utf-8")) == {
        "sandbox_schema": "sandbox_1300"
    }
    readme = (rendered / "README.md").read_text(encoding="utf-8")
    assert E.headings(readme) == E.headings(brief())
    assert (
        ANSWERS["hypothesis"] in readme
        and "`experiment-1300`" in readme
        and "`sandbox_1300`" in readme
    )


def test_a_second_workspace_for_the_same_experiment_is_refused(rendered):
    with pytest.raises(FileExistsError):
        E.new(1300, "pv-shape", "h", "substation-load", workspaces=rendered.parent)


# ---------------------------------------------------------------- the skeleton's run


@pytest.fixture()
def workspace(tmp_path):
    """The workspace as Copier renders it (test_new_renders_the_workspace holds the two equal), assembled without Copier so the run is
    tested wherever MLflow is installed."""
    ws = tmp_path / "1300-pv-shape"
    ws.mkdir()
    for name in PLAIN:
        shutil.copyfile(E.TEMPLATE / "template" / name, ws / name)
    (ws / ".copier-answers.yml").write_text(yaml.safe_dump(ANSWERS), encoding="utf-8")
    (ws / "dbt_vars.yml").write_text("sandbox_schema: sandbox_1300\n", encoding="utf-8")
    return ws


@pytest.fixture()
def run_module(workspace, monkeypatch):
    monkeypatch.syspath_prepend(str(workspace))
    for name in ("run", "model"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import run  # the workspace's run.py

    yield run
    for name in ("run", "model"):
        sys.modules.pop(name, None)


@pytest.fixture()
def mlflow_store(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setenv(
        "MLFLOW_DISABLE_TELEMETRY", "true"
    )  # nothing leaves the host from a unit test
    before = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    mlflow.create_experiment("experiment-1300", artifact_location=(tmp_path / "artifacts").as_uri())
    yield mlflow
    mlflow.set_tracking_uri(before)


@pytest.fixture()
def registered(mlflow_store, tmp_path):
    """evaluation_set@1 over the synthetic substations and year, registered and loaded."""
    from dt.validate import evaluation_set as ES

    truth, _ = synthetic()
    manifest = tmp_path / "manifest.json"
    node = {"resource_type": "model", "name": "evaluation_set", "version": 1}
    manifest.write_text(json.dumps({"nodes": {"model.pgdt.evaluation_set.v1": node}}), encoding="utf-8")
    members = pd.DataFrame(
        {
            "evaluation_set": "evaluation_set", "version": "1", "node_id": list(truth.columns), "utility": "TEPCO",
            "period_start": truth.index[0].tz_localize(ES.TIMEZONE), "period_end": truth.index[-1].tz_localize(ES.TIMEZONE),
        }
    )
    ES.register(members, name="evaluation_set", version="1", manifest_path=manifest)
    return ES.load("evaluation_set@1")


def synthetic():
    hours = pd.date_range(
        "2024-04-01", periods=8760, freq="h"
    )  # a full year: the annual KPIs need one
    t = np.arange(len(hours))
    rng = np.random.default_rng(11)
    capacity = pd.Series({"s0": 20.0, "s1": 30.0, "s2": 40.0})
    truth = pd.DataFrame(
        {
            k: c * (0.45 + 0.1 * np.sin(2 * np.pi * t / 24)) + rng.normal(0, 0.5, len(t))
            for k, c in capacity.items()
        },
        index=hours,
    )
    return truth, capacity


def test_the_skeleton_logs_and_scores_a_run_in_the_workspace_experiment(run_module, mlflow_store, registered):
    mlflow = mlflow_store
    truth, capacity = synthetic()
    run_id = run_module.run(truth, capacity, data_snapshot="snapshot-1", git_sha=SHA, evaluation_set=registered)
    logged = mlflow.get_run(run_id)
    assert mlflow.get_experiment(logged.info.experiment_id).name == "experiment-1300"
    tags = logged.data.tags
    assert tags["hypothesis"] == ANSWERS["hypothesis"] and tags["issue"] == "1300"
    assert tags["data_snapshot"] == "snapshot-1" and tags["git_sha"] == SHA
    assert (
        tags["sandbox_schema"] == "sandbox_1300"
        and tags["evaluation_protocol"] == "development-folds"
    )
    assert set(H.NAMES) <= set(logged.data.metrics)
    # The placeholder estimate is flat, so its correlation is undefined; every error rate is a number.
    assert all(np.isfinite(logged.data.metrics[n]) for n in H.NAMES if n != "correlation")
    assert logged.inputs.dataset_inputs  # the evaluation set is the run's input dataset
    assert tags["evaluation_set"] == "evaluation_set" and tags["evaluation_set_version"] == "1"
    assert tags["evaluation_set_run_id"] == registered.run_id


def test_a_run_without_a_data_snapshot_or_on_truth_not_the_sets_stops_before_it_logs(run_module, mlflow_store, registered):
    truth, capacity = synthetic()
    with pytest.raises(ValueError, match="data snapshot"):
        run_module.run(truth, capacity, data_snapshot="", git_sha=SHA, evaluation_set=registered)
    with pytest.raises(ValueError, match="1 members missing"):
        run_module.run(truth.drop(columns=["s2"]), capacity, data_snapshot="s", git_sha=SHA, evaluation_set=registered)
    assert mlflow_store.search_runs(experiment_names=["experiment-1300"]).empty


def test_the_evaluation_set_is_loaded_by_name_and_its_members_go_to_read_truth(run_module, registered, monkeypatch):
    truth, capacity = synthetic()
    seen = []
    monkeypatch.setattr(run_module, "read_truth", lambda members: seen.append(members) or (truth, capacity))
    got_truth, got_capacity, got = run_module.load_evaluation_set()
    assert run_module.EVALUATION_SET == "evaluation_set@1" and got.run_id == registered.run_id
    pd.testing.assert_frame_equal(seen[0], registered.members)
    assert got_truth is truth and got_capacity is capacity
