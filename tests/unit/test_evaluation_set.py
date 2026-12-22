"""The registered evaluation set (dt/validate/evaluation_set.py, #1254), on synthetic members and a SQLite MLflow in a temporary folder;
and the dbt model that states its membership, read as files. No database, network or real data."""

import json
import pathlib
import re

import numpy as np
import pandas as pd
import pytest
import yaml

from dt.validate import evaluation_mlflow as M
from dt.validate import evaluation_set as ES

mlflow = pytest.importorskip("mlflow")

REPO = pathlib.Path(__file__).resolve().parents[2]
MODELS = REPO / "dbt" / "models" / "evaluation"
START, END = "2024-04-01 00:00+09:00", "2025-03-31 23:00+09:00"


def members(keys, name="evaluation_set", version="1", start=START, end=END):
    """Synthetic members: node ids `<utility>:<id>` from (utility, id) pairs, one shared period."""
    return pd.DataFrame(
        {
            "evaluation_set": name,
            "version": version,
            "node_id": [f"{u}:{k}" for u, k in keys],
            "utility": [u for u, _ in keys],
            "period_start": pd.Timestamp(start),
            "period_end": pd.Timestamp(end),
        }
    )


KEYS = [("TEPCO", f"S{i:03d}") for i in range(5)]


def manifest(path, name="evaluation_set", version=1):
    node = {"resource_type": "model", "name": name, "version": version}
    path.write_text(json.dumps({"nodes": {f"model.pgdt.{name}.v{version}": node}}), encoding="utf-8")
    return path


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    before = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    mlflow.create_experiment(ES.EXPERIMENT, artifact_location=(tmp_path / "artifacts").as_uri())
    try:
        yield mlflow.MlflowClient(), manifest(tmp_path / "manifest.json")
    finally:
        mlflow.set_tracking_uri(before)


def test_a_registered_set_loads_by_name_and_version(store):
    client, path = store
    run_id = ES.register(members(KEYS), name="evaluation_set", version=1, manifest_path=path)
    loaded = ES.load("evaluation_set@1")
    assert loaded.run_id == run_id and loaded.ref == "evaluation_set@1"
    pd.testing.assert_frame_equal(loaded.members, ES.normalize(members(KEYS)))
    assert loaded.digest == ES.digest(members(KEYS)) and len(loaded.digest) == M.DIGEST_CHARS
    run = client.get_run(run_id)
    assert client.get_experiment(run.info.experiment_id).name == ES.EXPERIMENT
    tags = run.data.tags
    assert tags[ES.NAME_TAG] == "evaluation_set" and tags[ES.VERSION_TAG] == "1"
    assert tags["dbt_model"] == "model.pgdt.evaluation_set.v1"
    assert tags["dbt_manifest_sha256"] == __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    (logged,) = run.inputs.dataset_inputs
    assert logged.dataset.digest == loaded.digest and logged.dataset.name == "evaluation_set@1"
    assert ES.tags(loaded) == {ES.NAME_TAG: "evaluation_set", ES.VERSION_TAG: "1", ES.RUN_TAG: run_id}
    assert list(ES.calendar(loaded)[[0, -1]]) == [pd.Timestamp(START), pd.Timestamp(END)]


def test_registering_the_same_members_again_returns_the_run_and_other_members_are_refused(store):
    _, path = store
    first = ES.register(members(KEYS), name="evaluation_set", version="1", manifest_path=path)
    shuffled = members(KEYS).iloc[::-1]
    assert ES.register(shuffled, name="evaluation_set", version="1", manifest_path=path) == first
    with pytest.raises(ValueError, match="a change is a new version"):
        ES.register(members(KEYS[:-1]), name="evaluation_set", version="1", manifest_path=path)
    assert len(mlflow.search_runs(experiment_names=[ES.EXPERIMENT])) == 1


def test_register_refuses_members_of_another_version_or_a_version_dbt_does_not_have(store):
    _, path = store
    with pytest.raises(ValueError, match="version"):
        ES.register(members(KEYS, version="2"), name="evaluation_set", version="1", manifest_path=path)
    with pytest.raises(ValueError, match="no model evaluation_set version 2"):
        ES.register(members(KEYS, version="2"), name="evaluation_set", version="2", manifest_path=path)
    with pytest.raises(ValueError, match="twice"):
        ES.register(members(KEYS + KEYS[:1]), name="evaluation_set", version="1", manifest_path=path)


def test_an_unknown_or_doubly_registered_ref_is_refused(store):
    client, path = store
    with pytest.raises(ValueError, match="no evaluation set"):
        ES.load("evaluation_set@1")
    with pytest.raises(ValueError, match="<name>@<version>"):
        ES.load("evaluation_set")
    ES.register(members(KEYS), name="evaluation_set", version="1", manifest_path=path)
    exp = client.get_experiment_by_name(ES.EXPERIMENT).experiment_id
    twin = client.create_run(exp, tags={ES.NAME_TAG: "evaluation_set", ES.VERSION_TAG: "1"})
    client.set_terminated(twin.info.run_id)
    with pytest.raises(ValueError, match="registered 2 times"):
        ES.load("evaluation_set@1")
    assert ES.main(["show", "evaluation_set@1"]) == 2


def test_the_digest_covers_every_row_beyond_mlflows_ten_thousand():
    many = members([("TEPCO", f"S{i:05d}") for i in range(12_000)])
    changed = many.copy()
    changed.loc[len(changed) - 1, "utility"] = "KANSAI"  # the last row, beyond MLflow's 10,000
    assert ES.digest(many) != ES.digest(changed)
    later = many.copy()
    later.loc[len(later) - 1, "period_end"] = pd.Timestamp("2025-04-01 00:00+09:00")
    assert ES.digest(many) != ES.digest(later)


def _registered(store, keys=KEYS):
    _, path = store
    ES.register(members(keys), name="evaluation_set", version="1", manifest_path=path)
    return ES.load("evaluation_set@1")


def test_check_holds_the_truth_to_the_members_and_the_calendar(store):
    registered = _registered(store)
    hours = pd.date_range("2024-04-01", periods=8760, freq="h")
    truth = pd.DataFrame(np.ones((len(hours), len(KEYS))), index=hours, columns=[f"{u}:{k}" for u, k in KEYS])
    ES.check(truth, registered)
    ES.check(truth.tz_localize(ES.TIMEZONE).tz_convert("UTC"), registered)  # an aware index is compared in JST
    with pytest.raises(ValueError, match="1 members missing"):
        ES.check(truth.iloc[:, 1:], registered)
    with pytest.raises(ValueError, match="1 columns not members"):
        ES.check(truth.assign(extra=1.0), registered)
    with pytest.raises(ValueError, match="calendar"):
        ES.check(truth.iloc[:-1], registered)
    with pytest.raises(ValueError, match="calendar"):
        ES.check(truth.set_axis(hours + pd.Timedelta(hours=9)), registered)
    key_map = {(u, k): k.lower() for u, k in KEYS}
    ES.check(truth.set_axis([k.lower() for _, k in KEYS], axis=1), registered, key_map)
    with pytest.raises(ValueError, match="no key for 1 members"):
        ES.check(truth, registered, dict(list(key_map.items())[1:]))


def test_the_verb_registers_and_shows(store, tmp_path, capsys):
    _, path = store
    from dt.__main__ import main

    file = tmp_path / "members.parquet"
    members(KEYS).to_parquet(file)
    assert main(["evaluation-set", "register", str(file), "--version", "1", "--manifest", str(path)]) == 0
    assert main(["evaluation-set", "show", "evaluation_set@1"]) == 0
    assert "5 substations" in capsys.readouterr().out


# ---------------------------------------------------------------- the dbt model


def _entry():
    doc = yaml.safe_load((MODELS / "_evaluation__models.yml").read_text(encoding="utf-8"))
    (model,) = doc["models"]
    return model


def _query(version):
    """A version's query without its comments, from the file its `defined_in` names."""
    (entry,) = [v for v in _entry()["versions"] if v["v"] == version]
    return re.sub(r"--[^\n]*", "", (MODELS / f"{entry['defined_in']}.sql").read_text(encoding="utf-8"))


def test_the_model_is_versioned_and_contracted_with_every_column_described():
    model = _entry()
    assert model["name"] == "evaluation_set" and model["latest_version"] == 1
    assert [v["v"] for v in model["versions"]] == [1]
    assert model["config"]["contract"] == {"enforced": True}
    assert [c["name"] for c in model["columns"]] == list(ES.COLUMNS)
    for c in model["columns"]:
        assert c["data_type"] and c["description"].strip(), c["name"]
    assert re.findall(r"\bas (\w+),?\s*$", _query(1), re.M) == list(ES.COLUMNS)
    # every query file is a version's (decision 0026: the file is named by its rule, the version lives in the properties)
    assert {p.stem for p in MODELS.glob("*.sql")} == {v["defined_in"] for v in model["versions"]}


def test_version_1_is_a_rule_over_the_tier_view_not_a_list_of_substations():
    from substation_load.config import CALIBRATION_AREA

    year = 2024  # version 1 is the calibration area's FY2024 truth
    sql = _query(1)
    assert "source('canonical_tier', 'v_demand_tier')" in sql and "'T1_measured'" in sql
    assert f"'{CALIBRATION_AREA}'" in sql and "ref(" not in sql
    assert f"{year}-04-01 00:00:00+09" in sql and f"{year + 1}-03-31 23:00:00+09" in sql
    assert not re.search(r"'[A-Z]+:[^']+'", sql), "no substation id is committed (decision 0057)"
