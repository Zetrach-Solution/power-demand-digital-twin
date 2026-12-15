"""Registering a logged pyfunc as a model version at @challenger (#1177, decision 0080): a temporary SQLite store, a toy models-from-code
pyfunc, nothing else."""

import textwrap

import pandas as pd
import pytest

mlflow = pytest.importorskip("mlflow")
from mlflow import MlflowClient  # noqa: E402
from mlflow.models import infer_signature  # noqa: E402

from dt.registry import model_registry as R  # noqa: E402

DIGEST = "sha256:" + "ab" * 32
SHA = "0123456789abcdef0123456789abcdef01234567"
TOY = textwrap.dedent(
    """
    import mlflow


    class Toy(mlflow.pyfunc.PythonModel):
        def predict(self, context, model_input, params=None):
            return model_input[["x"]].rename(columns={"x": "y"}) * (params or {}).get("scale", 1.0)


    mlflow.models.set_model(Toy())
    """
)


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "MLFLOW_DISABLE_TELEMETRY", "true"
    )  # nothing leaves the host from a unit test
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.setenv("MLFLOW_REGISTRY_URI", uri)  # set_registry_uri writes it too; monkeypatch removes it after the test
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    exp = mlflow.create_experiment("toy", artifact_location=(tmp_path / "artifacts").as_uri())
    yield tmp_path, exp, MlflowClient(tracking_uri=uri, registry_uri=uri)
    # MLflow holds the registry URI in a module global. Left set, a later test on the same worker that sets only its tracking URI
    # registers into this test's store, where "toy" may already exist (test_promotion_gate, PR #1203's unit job).
    mlflow.set_registry_uri(None)


def log_toy(tmp_path, exp, *, git_sha=SHA):
    code = tmp_path / "toy_model.py"
    code.write_text(TOY)
    frame = pd.DataFrame({"x": [1.0, 2.0]})
    signature = infer_signature(frame, frame.rename(columns={"x": "y"}), params={"scale": 1.0})
    with mlflow.start_run(experiment_id=exp) as run:
        info = mlflow.pyfunc.log_model(
            name="model", python_model=str(code), signature=signature, input_example=frame
        )
        if git_sha:
            mlflow.set_tag(R.GIT_TAG, git_sha)
    if (
        not git_sha and R.GIT_TAG in mlflow.get_run(run.info.run_id).data.tags
    ):  # MLflow tags the commit itself inside a checkout
        MlflowClient().delete_tag(run.info.run_id, R.GIT_TAG)
    return info


def test_a_logged_pyfunc_is_registered_at_challenger(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    assert info.signature.params is not None and info.signature.outputs is not None
    v = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert v.tags["git_sha"] == SHA and v.tags["image_digest"] == DIGEST
    model = client.get_registered_model("toy-candidates")
    assert model.tags["engine_class"] == "R"
    assert model.aliases == {"challenger": v.version} or model.aliases == {
        "challenger": int(v.version)
    }
    assert client.get_model_version_by_alias("toy-candidates", "challenger").version == v.version
    out = mlflow.pyfunc.load_model("models:/toy-candidates@challenger").predict(
        pd.DataFrame({"x": [1.0, 2.0]}), params={"scale": 2.0}
    )
    assert list(out["y"]) == [2.0, 4.0]


def test_a_second_register_creates_no_version(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    first = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    again = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert again.version == first.version
    assert len(client.search_model_versions("name = 'toy-candidates'")) == 1
    second = R.register(
        log_toy(tmp_path, exp).model_uri,
        "toy",
        engine_class="R",
        image_digest=DIGEST,
        client=client,
    )
    assert int(second.version) == int(first.version) + 1
    assert R.resolve("toy", "challenger", client=client)[0] == int(second.version)


def test_resolve_agrees_with_the_alias(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    v = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    version, run_id, model_id = R.resolve("toy", "challenger", client=client)
    assert (version, run_id, model_id) == (int(v.version), info.run_id, info.model_id)
    by_alias = client.get_model_version_by_alias("toy-candidates", "challenger")
    assert (version, run_id) == (int(by_alias.version), by_alias.run_id)
    assert R.resolve("toy", "challenger") == (
        version,
        run_id,
        model_id,
    )  # the client of MLFLOW_TRACKING_URI


def test_champion_lives_on_a_model_register_never_writes(store):
    """MLflow grants per registered model, so the champion's model is one the registering account may not write (RUNBOOK)."""
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    v = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert [m.name for m in client.search_registered_models()] == ["toy-candidates"]
    # what the promotion account does
    promoted = client.copy_model_version("models:/toy-candidates@challenger", "toy")
    client.set_registered_model_alias("toy", "champion", promoted.version)
    assert promoted.tags == v.tags
    assert R.resolve("toy", client=client) == (int(promoted.version), info.run_id, info.model_id)


def test_an_engine_class_mismatch_is_refused(store):
    tmp_path, exp, client = store
    R.register(
        log_toy(tmp_path, exp).model_uri,
        "toy",
        engine_class="R",
        image_digest=DIGEST,
        client=client,
    )
    with pytest.raises(ValueError, match="engine_class"):
        R.register(
            log_toy(tmp_path, exp).model_uri,
            "toy",
            engine_class="W",
            image_digest=DIGEST,
            client=client,
        )
    assert len(client.search_model_versions("name = 'toy-candidates'")) == 1


def test_a_run_without_its_git_sha_is_refused(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp, git_sha=None)
    with pytest.raises(ValueError, match=R.GIT_TAG):
        R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert client.search_registered_models() == []


@pytest.mark.parametrize(
    "digest", ["unknown", "", "sha256:abc", "sha256:" + "AB" * 32, DIGEST + "0"]
)
def test_a_bad_image_digest_is_refused(store, digest):
    tmp_path, exp, client = store
    with pytest.raises(ValueError, match="image_digest"):
        R.register(
            log_toy(tmp_path, exp).model_uri,
            "toy",
            engine_class="R",
            image_digest=digest,
            client=client,
        )
    assert client.search_registered_models() == []


def test_champion_is_never_set_here(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    with pytest.raises(ValueError, match="champion"):
        R.register(
            info.model_uri,
            "toy",
            engine_class="R",
            image_digest=DIGEST,
            alias="champion",
            client=client,
        )
    v = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    with pytest.raises(ValueError, match="champion"):
        R.set_alias("toy", "champion", v.version, client=client)
    assert "champion" not in client.get_registered_model("toy-candidates").aliases


def test_main_registers_and_resolves(store, capsys):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    assert (
        R.main(
            [
                "register",
                info.model_uri,
                "--name",
                "toy",
                "--engine-class",
                "R",
                "--image-digest",
                DIGEST,
            ]
        )
        == 0
    )
    assert R.main(["resolve", "toy", "--alias", "challenger"]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith("1 ")
    assert (
        R.main(
            [
                "register",
                info.model_uri,
                "--name",
                "toy",
                "--engine-class",
                "R",
                "--image-digest",
                "unknown",
            ]
        )
        == 2
    )
