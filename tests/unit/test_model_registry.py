"""Registering a logged pyfunc as a model version at @challenger (#1177, decision 0080): a temporary SQLite store, a toy models-from-code
pyfunc, nothing else."""

import re
import textwrap

import pandas as pd
import pytest

mlflow = pytest.importorskip("mlflow")
from mlflow import MlflowClient  # noqa: E402
from mlflow.models import infer_signature  # noqa: E402

from dt.registry import model_registry as R  # noqa: E402
from substation_load.config import AREAS  # noqa: E402

DIGEST = "sha256:" + "ab" * 32
SHA = "0123456789abcdef0123456789abcdef01234567"
SNAPSHOT, MANIFEST = "5a" * 32, "6b" * 32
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
    monkeypatch.setenv(
        "MLFLOW_REGISTRY_URI", uri
    )  # set_registry_uri writes it too; monkeypatch removes it after the test
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    monkeypatch.setattr(R, "CHANGELOG", tmp_path / "data-platform.md")
    monkeypatch.setattr(R, "FRAGMENTS", tmp_path)
    exp = mlflow.create_experiment("toy", artifact_location=(tmp_path / "artifacts").as_uri())
    yield tmp_path, exp, MlflowClient(tracking_uri=uri, registry_uri=uri)
    # MLflow holds the registry URI in a module global. Left set, a later test on the same worker that sets only its tracking URI
    # registers into this test's store, where "toy" may already exist (test_promotion_gate, PR #1203's unit job).
    mlflow.set_registry_uri(None)


def log_toy(tmp_path, exp, *, git_sha=SHA, snapshot=SNAPSHOT, manifest=MANIFEST):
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
        for tag, value in ((R.INPUT_SNAPSHOT_TAG, snapshot), (R.MANIFEST_TAG, manifest)):
            if value is not None:
                mlflow.set_tag(tag, value)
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
    assert v.tags[R.INPUT_SNAPSHOT_TAG] == SNAPSHOT and v.tags[R.MANIFEST_TAG] == MANIFEST
    assert v.tags[R.VALIDATION_TAG] == R.PENDING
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
    client.set_model_version_tag("toy-candidates", first.version, R.VALIDATION_TAG, R.VALIDATED)
    R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    kept = client.get_model_version("toy-candidates", first.version)
    assert (
        kept.tags[R.VALIDATION_TAG] == R.VALIDATED
    )  # a repeat registration never resets the status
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


@pytest.mark.parametrize("snapshot", [None, "", "5a" * 31, "5A" * 32, "sha256:" + "5a" * 32])
def test_a_run_without_its_input_snapshot_is_refused(store, snapshot):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp, snapshot=snapshot)
    with pytest.raises(ValueError, match=R.INPUT_SNAPSHOT_TAG):
        R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert client.search_registered_models() == []


def test_a_run_logged_outside_dbt_records_no_manifest(store):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp, manifest=None)
    v = R.register(info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client)
    assert v.tags[R.INPUT_SNAPSHOT_TAG] == SNAPSHOT and R.MANIFEST_TAG not in v.tags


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


def candidate(tmp_path, exp, client):
    """A fresh version of toy-candidates at @challenger, and its logged model."""
    info = log_toy(tmp_path, exp)
    return R.register(
        info.model_uri, "toy", engine_class="R", image_digest=DIGEST, client=client
    ), info


def shadow_run(client, exp, version, *, outputs=R.COMPLETE, areas=AREAS):
    """The shadow run `estimate_job` leaves of toy-candidates `version`: its areas param and, once `record` ran, its outputs tag."""
    run = client.create_run(
        exp,
        tags={
            R.MODEL_NAME_TAG: "toy-candidates",
            R.MODEL_VERSION_TAG: str(version),
            R.OUTPUTS_TAG: outputs,
        },
    )
    client.log_param(run.info.run_id, R.AREAS_PARAM, ",".join(areas))
    return run.info.run_id


EVALUATION_SET = {
    "evaluation_set": "toy_set",
    "evaluation_set_version": "3",
    "evaluation_set_digest": "7c" * 32,
}


def gate_run(
    client,
    exp,
    version,
    *,
    champion=None,
    passed=True,
    baseline="baseline-run",
    tag_version=True,
    shadow=True,
):
    """The runs `challenger.compare --estimate-run` leaves: the challenger's evaluation run of `version`'s complete shadow run (none
    with `shadow` False, or the shadow run id given), the champion's run (an evaluation run of `champion`, toy's version, or the
    baseline run while it is None), and a finished gate run, its verdict tagged on `version`."""
    tags = {
        R.MODEL_NAME_TAG: "toy-candidates",
        R.MODEL_VERSION_TAG: str(version.version),
        R.IN_SAMPLE_TAG: "true",
    }
    if shadow:
        tags[R.ESTIMATE_RUN_TAG] = (
            shadow if isinstance(shadow, str) else shadow_run(client, exp, version.version)
        )
    scored = client.create_run(exp, tags=tags)
    held = client.create_run(
        exp,
        tags={}
        if champion is None
        else {R.MODEL_NAME_TAG: "toy", R.MODEL_VERSION_TAG: str(champion)},
    )
    verdict = R.PASSED if passed else "failed"
    tags = {
        R.CHALLENGER_RUN_TAG: scored.info.run_id,
        R.CHAMPION_RUN_TAG: held.info.run_id,
        R.GATE_TAG: verdict,
        R.CHAMPION_SOURCE_TAG: R.BASELINE_RUN if champion is None else R.REGISTRY,
        **EVALUATION_SET,
    }
    if baseline:
        tags[R.BASELINE_TAG] = baseline
    gate = client.create_run(exp, run_name="promotion-gate", tags=tags)
    client.set_terminated(gate.info.run_id)
    if tag_version:
        status = R.VALIDATED if passed else R.REJECTED
        client.set_model_version_tag("toy-candidates", version.version, R.VALIDATION_TAG, status)
        client.set_model_version_tag(
            "toy-candidates", version.version, R.GATE_RUN_TAG, gate.info.run_id
        )
    return gate.info.run_id, scored.info.run_id, held.info.run_id


def registry_state(client):
    """Every version of toy and toy-candidates with its source and tags, and both aliases."""
    versions = sorted(
        (v.name, int(v.version), v.source, tuple(sorted((v.tags or {}).items())))
        for name in ("toy", "toy-candidates")
        for v in client.search_model_versions(f"name = '{name}'")
    )
    aliases = {}
    for model, alias in (("toy", "champion"), ("toy-candidates", "challenger")):
        v = R._by_alias(client, model, alias)
        aliases[alias] = None if v is None else int(v.version)
    return versions, aliases


REL = "data-platform-1.0.0"


def release_names(gate, release=REL):
    """The store's changelog, its section `release` naming the gate run `gate`, as the release's entry does."""
    text = R.CHANGELOG.read_text(encoding="utf-8") if R.CHANGELOG.is_file() else ""
    head = f"## [{release}] - 2026-12-24\n"
    if head not in text:
        text = f"{head}\n{text}"
    R.CHANGELOG.write_text(text.replace(head, f"{head}- gate run {gate}\n", 1), encoding="utf-8")


def promote(client, gate, release=REL):
    """`promote` in `release`, whose changelog section names `gate`."""
    release_names(gate, release)
    return R.promote("toy", gate_run_id=gate, release=release, client=client)


def test_a_passed_matching_gate_promotes_the_challenger(store):
    tmp_path, exp, client = store
    v, info = candidate(tmp_path, exp, client)
    gate, _, _ = gate_run(client, exp, v)
    promoted = promote(client, gate)
    versions = client.search_model_versions("name = 'toy'")
    assert [x.version for x in versions] == [promoted.version]
    assert promoted.source == f"models:/toy-candidates/{v.version}"
    assert promoted.tags["git_sha"] == SHA and promoted.tags["image_digest"] == DIGEST
    assert (
        promoted.tags[R.INPUT_SNAPSHOT_TAG] == SNAPSHOT
        and promoted.tags[R.MANIFEST_TAG] == MANIFEST
    )
    assert promoted.tags[R.VALIDATION_TAG] == R.VALIDATED and promoted.tags[R.GATE_RUN_TAG] == gate
    assert R.GATE_TAG not in promoted.tags
    found = client.search_model_versions(f"tags.{R.VALIDATION_TAG} = '{R.VALIDATED}'")
    assert sorted((x.name, x.version) for x in found) == sorted(
        [("toy-candidates", v.version), ("toy", promoted.version)]
    )
    assert promoted.tags[R.PROMOTED_FROM] == f"toy-candidates/{v.version}"
    assert promoted.tags[R.PROMOTION_RELEASE] == REL
    assert client.get_model_version_by_alias("toy", "champion").version == promoted.version
    assert R.resolve("toy", client=client) == (int(promoted.version), info.run_id, info.model_id)
    assert R.resolve("toy", "challenger", client=client)[0] == int(v.version)
    before = registry_state(client)
    again = promote(client, gate)
    assert again.version == promoted.version and registry_state(client) == before
    with pytest.raises(ValueError, match=f"in '{REL}', not data-platform-1.0.1"):
        promote(client, gate, "data-platform-1.0.1")  # the same gate under another release
    assert registry_state(client) == before


def test_a_challenger_is_promoted_over_the_champion_it_was_gated_against(store):
    tmp_path, exp, client = store
    first, _ = candidate(tmp_path, exp, client)
    one = promote(client, gate_run(client, exp, first)[0])
    second, info = candidate(tmp_path, exp, client)
    two = promote(client, gate_run(client, exp, second, champion=one.version)[0])
    assert int(two.version) == int(one.version) + 1
    assert R.resolve("toy", client=client) == (int(two.version), info.run_id, info.model_id)


def _refused(client, gate, match):
    before = registry_state(client)
    with pytest.raises(ValueError, match=match):
        promote(client, gate)
    assert registry_state(client) == before


def test_promote_refuses_a_gate_that_did_not_pass_or_finish(store):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    _refused(client, gate_run(client, exp, v, passed=False)[0], "not passed")
    gate, _, _ = gate_run(client, exp, v)
    client.update_run(gate, status="RUNNING")
    _refused(client, gate, "not FINISHED")
    _refused(client, gate_run(client, exp, v, baseline=None)[0], R.BASELINE_TAG)
    _refused(client, "0" * 32, "does not exist")


def test_promote_refuses_a_gate_that_is_not_the_challengers_latest(store):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    _refused(client, gate_run(client, exp, v, tag_version=False)[0], "'pending'.*not validated by")
    old, _, _ = gate_run(client, exp, v)
    gate_run(client, exp, v)  # a later gate of the same version
    _refused(client, old, "not validated by")
    later, _, _ = gate_run(client, exp, v, passed=False)
    client.set_tag(later, R.GATE_TAG, R.PASSED)  # the run says passed, the version says rejected
    _refused(client, later, "validation_status='rejected'")


def test_promote_refuses_a_version_gated_before_validation_status(store):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate, _, _ = gate_run(client, exp, v, tag_version=False)
    client.delete_model_version_tag("toy-candidates", v.version, R.VALIDATION_TAG)
    client.set_model_version_tag(
        "toy-candidates", v.version, R.GATE_TAG, R.PASSED
    )  # the old tag only
    client.set_model_version_tag("toy-candidates", v.version, R.GATE_RUN_TAG, gate)
    _refused(client, gate, "validation_status=None.*gated again")


def test_promote_refuses_a_gate_of_another_version(store):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate, scored, _ = gate_run(client, exp, v)
    client.set_tag(scored, R.MODEL_VERSION_TAG, str(int(v.version) + 1))
    _refused(client, gate, "challenger run scored")
    client.set_tag(scored, R.MODEL_VERSION_TAG, str(v.version))
    client.set_tag(scored, R.MODEL_NAME_TAG, "toy")
    _refused(client, gate, "challenger run scored")
    newer, _ = candidate(tmp_path, exp, client)  # @challenger moved on after the gate
    client.set_tag(scored, R.MODEL_NAME_TAG, "toy-candidates")
    assert R.resolve("toy", "challenger", client=client)[0] == int(newer.version)
    _refused(client, gate, "not validated by")


def test_promote_refuses_a_gate_against_another_champion(store):
    tmp_path, exp, client = store
    first, _ = candidate(tmp_path, exp, client)
    _refused(client, gate_run(client, exp, first, champion="1")[0], "not set")
    one = promote(client, gate_run(client, exp, first)[0])
    second, _ = candidate(tmp_path, exp, client)
    _refused(client, gate_run(client, exp, second)[0], f"is version {one.version}")
    _refused(
        client,
        gate_run(client, exp, second, champion=int(one.version) + 1)[0],
        "champion now in place",
    )


def test_promote_refuses_a_challenger_without_a_complete_shadow_run(store):
    """A gate whose challenger was predicted in the evaluation run, or whose shadow run did not pass the output tests, is of
    another version or skipped an area, promotes nothing (decision 0080 points 4 and 5)."""
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    _refused(client, gate_run(client, exp, v, shadow=False)[0], R.ESTIMATE_RUN_TAG)
    _refused(client, gate_run(client, exp, v, shadow="0" * 32)[0], "shadow run .* does not exist")
    for outputs in ("pending", "failed"):
        shadow = shadow_run(client, exp, v.version, outputs=outputs)
        _refused(client, gate_run(client, exp, v, shadow=shadow)[0], f"'{outputs}', not complete")
    shadow = shadow_run(client, exp, int(v.version) + 1)
    _refused(client, gate_run(client, exp, v, shadow=shadow)[0], "not toy-candidates/")
    shadow = shadow_run(client, exp, v.version, areas=AREAS[:-1])
    _refused(client, gate_run(client, exp, v, shadow=shadow)[0], f"did not estimate {AREAS[-1]}")


def test_main_refuses_a_gate_predicted_in_the_evaluation_run(store, capsys):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate = gate_run(client, exp, v, shadow=False)[0]
    release_names(gate)
    assert R.main(["promote", "toy", "--gate-run", gate, "--release", REL]) == 2
    assert R.ESTIMATE_RUN_TAG in capsys.readouterr().out
    assert R._by_alias(client, "toy", "champion") is None


def test_the_fragment_names_the_gate_promote_accepts_against_the_baseline(store):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate, scored, held = gate_run(client, exp, v)
    text = R.release_fragment("toy", gate_run_id=gate, client=client)
    shadow = client.get_run(scored).data.tags[R.ESTIMATE_RUN_TAG]
    for part in (
        f"`toy-candidates/{v.version}`",
        SHA,
        DIGEST,
        f"no registered champion; the characterization baseline run `{held}`",
        f"Gate run `{gate}`, verdict `{R.PASSED}`",
        f"shadow run `{shadow}`",
        "`toy_set@3`, digest `" + "7c" * 32 + "`",
        "in-sample: `true`",
        "promotion_gate/comparison.json",
    ):
        assert part in text
    assert re.search(r"\d+\.\d+", text) is None  # no KPI figure, nor any other decimal


def test_the_fragment_names_the_registry_champion_it_replaces(store):
    tmp_path, exp, client = store
    first, _ = candidate(tmp_path, exp, client)
    one = promote(client, gate_run(client, exp, first)[0])
    with pytest.raises(ValueError, match="already the copy"):
        R.release_fragment(
            "toy", gate_run_id=gate_run(client, exp, first, champion=one.version)[0], client=client
        )
    second, _ = candidate(tmp_path, exp, client)
    gate = gate_run(client, exp, second, champion=one.version)[0]
    text = R.release_fragment("toy", gate_run_id=gate, client=client)
    assert (
        f"It replaces `toy` version {one.version}." in text and re.search(r"\d+\.\d+", text) is None
    )


def test_the_fragment_and_promote_refuse_a_failed_or_stale_gate(store, capsys):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    failed = gate_run(client, exp, v, passed=False)[0]
    with pytest.raises(ValueError, match="not passed"):
        R.release_fragment("toy", gate_run_id=failed, client=client)
    gate = gate_run(client, exp, v)[0]
    candidate(tmp_path, exp, client)  # @challenger moved on after the gate
    assert R.main(["fragment", "toy", "--gate-run", gate, "--issue", "77"]) == 2
    assert "not validated by" in capsys.readouterr().out
    assert not (tmp_path / "77.changed.md").exists()
    _refused(client, gate, "not validated by")


def test_main_writes_the_fragment_once(store, capsys):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate = gate_run(client, exp, v)[0]
    assert R.main(["fragment", "toy", "--gate-run", gate, "--issue", "77"]) == 0
    written = (tmp_path / "77.changed.md").read_text(encoding="utf-8")
    assert written == R.release_fragment("toy", gate_run_id=gate, client=client)
    assert R.main(["fragment", "toy", "--gate-run", gate, "--issue", "77"]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == "refused: 77.changed.md exists"
    assert (tmp_path / "77.changed.md").read_text(encoding="utf-8") == written


@pytest.mark.parametrize(
    "release", ["", "data-platform-1.0", "platform-1.0.0", "data-platform-1.0.0-rc1"]
)
def test_promote_refuses_a_malformed_release(store, release):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate = gate_run(client, exp, v)[0]
    release_names(gate, release)
    before = registry_state(client)
    with pytest.raises(ValueError, match="data-platform-X.Y.Z"):
        R.promote("toy", gate_run_id=gate, release=release, client=client)
    assert registry_state(client) == before


def test_promote_refuses_a_release_whose_entry_does_not_name_the_gate(store, capsys):
    tmp_path, exp, client = store
    v, _ = candidate(tmp_path, exp, client)
    gate = gate_run(client, exp, v)[0]
    before = registry_state(client)
    assert R.main(["promote", "toy", "--gate-run", gate, "--release", REL]) == 2  # no changelog
    release_names(gate, "data-platform-1.0.1")
    release_names("another-gate")
    assert (
        R.main(["promote", "toy", "--gate-run", gate, "--release", REL]) == 2
    )  # another release names it
    assert f"[{REL}] of data-platform.md does not name gate run {gate}" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        R.main(["promote", "toy", "--gate-run", gate])  # no release
    assert registry_state(client) == before
    own = tmp_path / "own.md"
    own.write_text(f"## [{REL}]\n\n- gate run {gate}\n", encoding="utf-8")
    promoted = R.promote("toy", gate_run_id=gate, release=REL, changelog=own, client=client)
    assert promoted.tags[R.PROMOTION_RELEASE] == REL and promoted.tags[R.PROMOTED_FROM]


def test_the_shadow_run_tags_are_estimate_jobs_and_the_gates():
    from dt.registry import estimate_job
    from dt.validate import promotion_gate

    assert (R.OUTPUTS_TAG, R.COMPLETE) == (estimate_job.OUTPUTS_TAG, estimate_job.COMPLETE)
    assert R.ESTIMATE_RUN_TAG == promotion_gate.ESTIMATE_RUN_TAG


def test_rollback_points_champion_back_at_an_earlier_promoted_version(store):
    tmp_path, exp, client = store
    first, _ = candidate(tmp_path, exp, client)
    one = promote(client, gate_run(client, exp, first)[0])
    second, _ = candidate(tmp_path, exp, client)
    two = promote(client, gate_run(client, exp, second, champion=one.version)[0])
    replaced = R.rollback("toy", one.version, client=client)
    assert replaced is not None and replaced.version == two.version
    assert R.resolve("toy", client=client)[0] == int(one.version)
    assert R.resolve("toy", "challenger", client=client)[0] == int(second.version)


def test_rollback_refuses_a_missing_unpromoted_or_current_version(store):
    tmp_path, exp, client = store
    first, _ = candidate(tmp_path, exp, client)
    one = promote(client, gate_run(client, exp, first)[0])
    hand = client.copy_model_version(f"models:/toy-candidates/{first.version}", "toy")
    before = registry_state(client)
    for version, match in (
        (int(hand.version) + 1, "has no version"),
        (hand.version, R.PROMOTED_FROM),
        (one.version, "already holds"),
    ):
        with pytest.raises(ValueError, match=match):
            R.rollback("toy", version, client=client)
        assert registry_state(client) == before


def test_main_promotes_and_rolls_back(store, capsys):
    tmp_path, exp, client = store

    def main_promote(gate):
        release_names(gate)
        return R.main(["promote", "toy", "--gate-run", gate, "--release", REL])

    first, _ = candidate(tmp_path, exp, client)
    assert main_promote(gate_run(client, exp, first)[0]) == 0
    second, _ = candidate(tmp_path, exp, client)
    assert main_promote(gate_run(client, exp, second)[0]) == 2
    assert capsys.readouterr().out.splitlines()[-1].startswith("refused: ")
    assert main_promote(gate_run(client, exp, second, champion=1)[0]) == 0
    assert R.main(["rollback", "toy", "--version", "1"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "toy @champion: version 2 -> 1"
    assert R.main(["rollback", "toy", "--version", "1"]) == 2


def test_main_refuses_on_permission_denied(store, monkeypatch, capsys):
    from mlflow.exceptions import MlflowException
    from mlflow.protos.databricks_pb2 import PERMISSION_DENIED

    def denied(*args, **kwargs):
        raise MlflowException("Permission denied", error_code=PERMISSION_DENIED)

    monkeypatch.setattr(R, "promote", denied)
    assert R.main(["promote", "toy", "--gate-run", "x", "--release", REL]) == 2
    assert capsys.readouterr().out.strip() == "refused: Permission denied"


def test_promote_and_rollback_are_called_only_by_a_release():
    """Nothing in validation, the pipelines or orchestration moves @champion (decision 0080 point 4)."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    call = re.compile(r"\b(?:R|model_registry)\.(?:promote|rollback)\b")
    found = [
        str(p.relative_to(root))
        for top in ("dt/validate", "pipelines", "orchestration")
        for p in (root / top).rglob("*.py")
        if call.search(p.read_text(encoding="utf-8"))
    ]
    assert found == []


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


def record(tmp_path, sha, images=None):
    """A GHCR record of `sha` as the publish job writes it (`image_digests.published_record`), the engine's digest ENGINE."""
    import importlib.util
    import json

    spec = importlib.util.spec_from_file_location("image_digests", R.IMAGE_DIGESTS)
    idg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(idg)
    digests = {n: "sha256:" + str(i) * 64 for i, n in enumerate(idg.PUBLISHED)} | {
        "pgdt-substation-load": ENGINE
    }
    rec = idg.published_record(sha, digests)
    if images is not None:
        rec["images"] = {n: e for n, e in rec["images"].items() if n in images}
    path = tmp_path / f"image-digests-{sha[:4]}.json"
    path.write_text(json.dumps(rec), encoding="utf-8")
    return path


ENGINE = "sha256:" + "e" * 64
OTHER = "f" * 40


def test_the_published_digest_is_the_records_for_its_commit_only(tmp_path):
    assert R.published_digest(record(tmp_path, SHA), SHA) == ENGINE
    with pytest.raises(ValueError, match=f"{OTHER[:10]}, not {SHA[:10]}"):
        R.published_digest(record(tmp_path, OTHER), SHA)
    with pytest.raises(ValueError, match="images does not name"):
        R.published_digest(record(tmp_path, SHA, images={"pgdt-api", "pgdt-web"}), SHA)


def test_main_registers_with_the_records_digest_of_the_source_commit(store, capsys):
    tmp_path, exp, client = store
    info = log_toy(tmp_path, exp)
    argv = ["register", info.model_uri, "--name", "n", "--engine-class", "R", "--image-record"]
    assert R.main([*argv, str(record(tmp_path, OTHER))]) == 2
    assert capsys.readouterr().out.strip().startswith("refused: ")
    assert client.search_registered_models() == []
    assert R.main([*argv, str(record(tmp_path, SHA))]) == 0
    assert client.get_model_version("n-candidates", "1").tags["image_digest"] == ENGINE


@pytest.mark.parametrize("image", [[], ["--image-digest", DIGEST, "--image-record", "r.json"]])
def test_register_takes_one_of_record_or_digest(image):
    with pytest.raises(SystemExit) as exit_:
        R.main(["register", "runs:/x/model", "--name", "n", "--engine-class", "R", *image])
    assert exit_.value.code == 2
