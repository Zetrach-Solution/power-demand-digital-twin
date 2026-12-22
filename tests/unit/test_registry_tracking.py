"""Every estimate run is one MLflow run (dt/registry/tracking.py; decision 0082 point 2, #1241): a temporary SQLite store, nothing else.

A complete run logs every key; each missing field raises before a stub writer runs; an input's full hash is its tag; the KPIs carry the
in-sample tag; a dev run outside a built image records `none` and is not promotable, a production run stops (the Lead's ruling of 2026-12-18).
"""

import hashlib
import json
import pathlib
import re

import pytest

mlflow = pytest.importorskip("mlflow")
from mlflow import MlflowClient  # noqa: E402

from dt.registry import tracking as T  # noqa: E402
from dt.validate import evaluation_harness as H  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "ab" * 32
FULL = "sha256:" + "cd" * 32
PARAMS = {"utility": "TEPCO", "fiscal_year": 2024, "period": {"start": "2024-04-01", "hours": 8760}}
DERIVED = {"LF_REAL": 0.4058, "PLOAD_SCALE": 1.0383}
KPIS = {name: float(i) / 10 for i, name in enumerate(H.NAMES, 1)}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    mlflow.set_tracking_uri(uri)
    client = MlflowClient(tracking_uri=uri)
    exp = client.create_experiment("national_estimate", artifact_location=(tmp_path / "artifacts").as_uri())
    evaluation = client.create_run(exp, tags={"in_sample": "true", "characterization_baseline": "true"})
    for k, v in {**KPIS, "substations": 1196.0, "hourly_error_rate_pct_ci_low": 0.01}.items():
        client.log_metric(evaluation.info.run_id, k, v)
    client.set_terminated(evaluation.info.run_id)
    return client, evaluation.info.run_id


def production(**over):
    fields = dict(environment="production", git_sha=SHA, image_digest=DIGEST, dag_run_id="manual__2026-12-18", lineage_run_id="01938f0e-lineage",
                  dbt_manifest_sha256="ef" * 32, snapshots={"lake.flow_measured": 42})
    return T.Context(**{**fields, **over})


def inputs():
    return [T.Input("artifacts/out/station_levels_v6.csv", FULL, "artifacts/out/station_levels_v6.csv"),
            T.Input("public_data.flow_estimation_input", "coarse:fy=2024,rows=10,latest=2025-03-31", "public_data.flow_estimation_input")]


def run_once(context, *, params=PARAMS, ins=None, derived=DERIVED, kpi_run_id=None, kpis=None, written=None):
    """One estimate run: the stub writer appends to `written` after ready(), as a caller's first write would."""
    written = [] if written is None else written
    with T.estimate_run(engine="national_estimate", run_name="stage2_pvaware_fy2024_tepco", params=params,
                        inputs=inputs() if ins is None else ins, context=context, derived=derived) as run:
        if kpi_run_id:
            run.log_kpis_from(kpi_run_id)
        if kpis is not None:
            run.log_kpis(kpis, in_sample=True, source_run_id="given")
        run.ready()
        written.append(run.run_id)
    return written


def test_a_complete_run_logs_every_key(store):
    client, evaluation = store
    (run_id,) = run_once(production(), kpi_run_id=evaluation)
    run = client.get_run(run_id)
    tags, metrics, params = run.data.tags, run.data.metrics, run.data.params
    assert run.info.status == "FINISHED" and client.get_experiment(run.info.experiment_id).name == "national_estimate"
    assert tags["mlflow.source.git.commit"] == SHA and tags["image_digest"] == DIGEST
    assert tags["dag_run_id"] == "manual__2026-12-18" and tags["openlineage_run_id"] == "01938f0e-lineage"
    assert tags["dbt_manifest_sha256"] == "ef" * 32 and tags["snapshot.lake.flow_measured"] == "42"
    assert tags["environment"] == "production" and tags["promotable"] == "true" and tags["engine"] == "national_estimate"
    assert params == {"utility": "TEPCO", "fiscal_year": "2024", "period": json.dumps(PARAMS["period"], sort_keys=True)}
    assert {k: metrics[k] for k in DERIVED} == DERIVED
    assert {k: metrics[k] for k in H.NAMES} == KPIS and "substations" not in metrics           # the eight, nothing else of the scoring
    assert tags["kpi_source_run_id"] == evaluation and tags["kpi_in_sample"] == "true"
    names = {i.dataset.name for i in run.inputs.dataset_inputs}
    assert names == {"artifacts/out/station_levels_v6.csv", "public_data.flow_estimation_input"}


def test_each_input_carries_its_full_hash_as_a_tag_and_its_cut_digest(store):
    client, evaluation = store
    (run_id,) = run_once(production(), kpi_run_id=evaluation)
    by_name = {i.dataset.name: i for i in client.get_run(run_id).inputs.dataset_inputs}
    levels = by_name["artifacts/out/station_levels_v6.csv"]
    assert {t.key: t.value for t in levels.tags}["digest"] == FULL
    assert levels.dataset.digest == FULL.removeprefix("sha256:")[: T.DIGEST_CHARS] and len(levels.dataset.digest) == 32
    view = by_name["public_data.flow_estimation_input"]
    coarse = "coarse:fy=2024,rows=10,latest=2025-03-31"
    assert {t.key: t.value for t in view.tags}["digest"] == coarse
    assert view.dataset.digest == hashlib.sha256(coarse.encode()).hexdigest()[: T.DIGEST_CHARS]


def test_the_kpis_carry_the_in_sample_tag_of_their_scoring(store):
    client, _ = store
    exp = client.get_experiment_by_name("national_estimate").experiment_id
    out_of_sample = client.create_run(exp, tags={"in_sample": "false"})
    for k, v in KPIS.items():
        client.log_metric(out_of_sample.info.run_id, k, v)
    (run_id,) = run_once(production(), kpi_run_id=out_of_sample.info.run_id)
    assert client.get_run(run_id).data.tags["kpi_in_sample"] == "false"
    (given,) = run_once(production(), kpis=KPIS)
    assert client.get_run(given).data.tags["kpi_in_sample"] == "true"


@pytest.mark.parametrize(
    "case, match",
    [
        (dict(context=production(git_sha=None)), "git sha"),
        (dict(params={}), "params"),
        (dict(ins=[]), "inputs"),
        (dict(ins=[T.Input("x", "", "x")]), "content hash of input x"),
        (dict(context=production(image_digest=None)), "image_digest"),
        (dict(context=production(dag_run_id=None)), "dag_run_id"),
        (dict(context=production(lineage_run_id=None)), "openlineage_run_id"),
        (dict(context=production(dbt_manifest_sha256=None)), "dbt_manifest_sha256"),
        (dict(context=production(dirty=True)), "clean tree"),
        (dict(context=production(environment="staging", image_digest=None)), "image_digest"),
        (dict(context=production(environment="prod")), "environment"),
    ],
)
def test_a_field_missing_when_the_run_opens_raises_before_mlflow_is_called_and_before_the_writer(store, case, match):
    client, evaluation = store
    before = len(client.search_runs([client.get_experiment_by_name("national_estimate").experiment_id]))
    written = []
    args = {"context": production(), **case}
    with pytest.raises(T.MissingField, match=match):
        run_once(args.pop("context"), kpi_run_id=evaluation, written=written, **args)
    assert written == []
    assert len(client.search_runs([client.get_experiment_by_name("national_estimate").experiment_id])) == before     # no run started


@pytest.mark.parametrize(
    "case, match",
    [
        (dict(derived={}), "derived quantities"),
        (dict(kpis={}), "KPIs"),
        (dict(kpis={k: v for k, v in KPIS.items() if k != H.NAMES[-1]}), H.NAMES[-1]),
    ],
)
def test_a_field_missing_after_the_run_opens_raises_at_ready_before_the_writer_and_the_run_fails(store, case, match):
    client, _ = store
    written = []
    with pytest.raises(T.MissingField, match=match):
        run_once(production(), written=written, **case)
    assert written == []
    exp = client.get_experiment_by_name("national_estimate").experiment_id
    (failed,) = client.search_runs([exp], filter_string="attributes.run_name = 'stage2_pvaware_fy2024_tepco'")
    assert failed.info.status == "FAILED"


def test_no_tracking_server_stops_the_run(store, monkeypatch):
    _, evaluation = store
    monkeypatch.delenv("MLFLOW_TRACKING_URI")
    with pytest.raises(T.MissingField, match="MLFLOW_TRACKING_URI"):
        run_once(production(), kpi_run_id=evaluation)


def test_a_dev_run_outside_a_built_image_records_none_and_is_not_promotable(store):
    """The Lead's ruling of 2026-12-18: only production and staging stop without the digest; dev and experiment runs are not blocked."""
    client, evaluation = store
    for environment in ("dev", "experiment"):
        context = T.Context(environment=environment, git_sha=SHA)
        (run_id,) = run_once(context, kpi_run_id=evaluation)
        tags = client.get_run(run_id).data.tags
        assert tags["image_digest"] == tags["dag_run_id"] == tags["openlineage_run_id"] == tags["dbt_manifest_sha256"] == "none"
        assert tags["promotable"] == "false" and tags["environment"] == environment
    dirty = T.Context(environment="dev", git_sha=SHA, image_digest=DIGEST, dag_run_id="d", lineage_run_id="l", dbt_manifest_sha256="m", dirty=True)
    (run_id,) = run_once(dirty, kpi_run_id=evaluation)
    assert client.get_run(run_id).data.tags["promotable"] == "false" and client.get_run(run_id).data.tags["git_dirty"] == "true"


def test_the_context_comes_from_the_environment(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_bytes(b'{"nodes": {}}')
    env = {"PGDT_RUN_ENVIRONMENT": "staging", "PGDT_IMAGE_DIGEST": DIGEST, "PGDT_DAG_RUN_ID": "scheduled__x", "PGDT_LINEAGE_RUN_ID": "l-1",
           "PGDT_GIT_SHA": SHA}
    c = T.Context.from_environment(env, manifest=manifest, snapshots={"t": 1})
    assert (c.environment, c.git_sha, c.dirty, c.image_digest, c.dag_run_id, c.lineage_run_id) == ("staging", SHA, False, DIGEST, "scheduled__x", "l-1")
    assert c.dbt_manifest_sha256 == hashlib.sha256(b'{"nodes": {}}').hexdigest() and c.snapshots == {"t": 1}
    bare = T.Context.from_environment({}, manifest=tmp_path / "absent.json")
    assert bare.environment == "dev" and bare.image_digest is None and bare.dbt_manifest_sha256 is None
    assert bare.git_sha is None or re.fullmatch(r"[0-9a-f]{40}", bare.git_sha)                  # git's HEAD, where this is a checkout


def test_the_baseline_run_supplies_the_kpis_and_none_pinned_stops(store, tmp_path, monkeypatch):
    _, evaluation = store
    assert T.baseline_run_id() == evaluation
    uri = f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    mlflow.set_tracking_uri(uri)
    with pytest.raises(T.MissingField, match="no characterization baseline"):
        T.baseline_run_id()


def test_a_file_input_is_its_committed_form_and_a_missing_file_raises(tmp_path):
    (tmp_path / "a.csv").write_bytes(b"x,1\r\ny,2\r\n")
    got = T.file_input(tmp_path / "a.csv")
    assert got.digest == "sha256:" + hashlib.sha256(b"x,1\ny,2\n").hexdigest()
    with pytest.raises(T.MissingField, match="missing"):
        T.file_input(tmp_path / "absent.csv")


def test_the_input_folder_manifest_gives_each_exported_files_hash(tmp_path):
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"hash": {"algorithm": "sha256"}, "exported": [
        {"file": "substations.parquet", "model": "m", "relation": "dbt_prod.m", "sha256": "ab" * 32},
        {"file": "line_flows/TEPCO.parquet", "model": "f", "relation": "dbt_prod.f", "sha256": "cd" * 32}]}), encoding="utf-8")
    assert T.manifest_inputs(tmp_path) == [T.Input("substations.parquet", "sha256:" + "ab" * 32, "dbt_prod.m"),
                                           T.Input("line_flows/TEPCO.parquet", "sha256:" + "cd" * 32, "dbt_prod.f")]
    (tmp_path / "MANIFEST.json").write_text(json.dumps({"exported": []}), encoding="utf-8")
    with pytest.raises(T.MissingField):
        T.manifest_inputs(tmp_path)
    with pytest.raises(T.MissingField):
        T.manifest_inputs(tmp_path / "nowhere")


def test_a_resumed_run_starts_with_what_it_already_holds(store):
    _, evaluation = store
    (run_id,) = run_once(production(), kpi_run_id=evaluation)
    with T.resume(run_id) as run:
        assert run.ready() == run_id


def test_no_other_estimate_code_starts_an_mlflow_run():
    """Every estimate entry point opens its run through dt/registry/tracking.py (the acceptance of #1241)."""
    estimate_code = [*REPO.glob("pipelines/*.py"), *REPO.glob("dt/engine/**/*.py"), *REPO.glob("packages/substation-load/src/**/*.py"),
                     REPO / "dt/registry/estimate_job.py"]
    assert estimate_code
    offenders = [p.relative_to(REPO).as_posix() for p in estimate_code if "start_run(" in p.read_text(encoding="utf-8")]
    assert offenders == []
    for caller in ("pipelines/persist_stage2_fy2024.py", "dt/engine/substation_load_score.py", "dt/registry/estimate_job.py"):
        assert "estimate_run" in (REPO / caller).read_text(encoding="utf-8"), caller


def test_the_substation_load_caller_records_the_run_before_the_package_writes(store, tmp_path, monkeypatch):
    """dt/engine/substation_load_score.py: the package estimates with the run's id, the derived load factor and the KPIs are recorded,
    and only a ready run reaches write_area; a run that cannot record its KPIs writes nothing."""
    pytest.importorskip("substation_load")
    from dt.engine import substation_load_score as S
    from substation_load import batch

    client, evaluation = store
    (tmp_path / "in").mkdir()
    manifest = {"fiscal_year": 2025, "exported": [{"file": "s.parquet", "relation": "dbt_prod.s", "sha256": "ab" * 32}]}
    (tmp_path / "in" / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    seen, written = {}, []

    def estimate(location, area, year, model_uri, run_id, model_version):
        seen.update(area=area, run_id=run_id, year=year)
        return "frame", {"calibration_area_load_factor_recomputed": 0.41}

    monkeypatch.setattr(batch, "estimate", estimate)
    monkeypatch.setattr(batch, "write_area", lambda out, area, frame: written.append((area, frame)) or out / f"hourly_{area}.parquet")
    path, run_id = S.score(tmp_path / "in", tmp_path / "truth", "TEPCO", tmp_path / "out", kpi_run_id=evaluation, context=production())
    assert path.name == "hourly_TEPCO.parquet" and written == [("TEPCO", "frame")] and seen["run_id"] == run_id
    run = client.get_run(run_id)
    assert run.data.metrics["calibration_area_load_factor_recomputed"] == 0.41 and run.data.params["area"] == "TEPCO"
    assert seen["year"] == 2025 and run.data.params["fiscal_year"] == "2025"     # the year the manifest names (#1510)
    assert client.get_experiment(run.info.experiment_id).name == S.ENGINE
    no_kpis = client.create_run(client.get_experiment_by_name("national_estimate").experiment_id).info.run_id
    with pytest.raises(T.MissingField, match="KPIs"):
        S.score(tmp_path / "in", tmp_path / "truth", "OKINAWA", tmp_path / "out", kpi_run_id=no_kpis, context=production())
    assert written == [("TEPCO", "frame")]


def test_the_package_estimates_and_writes_in_two_steps_and_score_is_both(monkeypatch, tmp_path):
    """substation_load.batch: `score` is `estimate` then `write_area` and `write_derived`; `derived` reads the fit report; an area
    with no derived quantities still leaves `{}`, so a missing file means the area did not finish."""
    pytest.importorskip("substation_load")
    from substation_load import batch

    assert batch.derived({"calibration_area_load_factor": {"recomputed": 0.41, "used": 0.4, "difference": 0.01, "decimals": 2}}) == {
        "calibration_area_load_factor_recomputed": 0.41, "calibration_area_load_factor_used": 0.4, "calibration_area_load_factor_difference": 0.01}
    assert batch.derived({}) == {}
    monkeypatch.setattr(batch, "estimate", lambda *a: ("frame", {}))
    monkeypatch.setattr(batch, "write_area", lambda out, area, frame: (out, area, frame))
    assert batch.score(None, "TEPCO", tmp_path, 2024) == (tmp_path, "TEPCO", "frame")
    assert json.loads((tmp_path / "derived_TEPCO.json").read_text(encoding="utf-8")) == {}


def test_score_writes_the_derived_quantities_beside_the_hourly_file(monkeypatch, tmp_path):
    """The image's `score` leaves hourly_<AREA>.parquet and derived_<AREA>.json, which equals `derived` of the run's fit report."""
    pytest.importorskip("substation_load")
    import pandas as pd

    from substation_load import batch

    report = {"calibration_area_load_factor": {"used": 0.4, "recomputed": 0.41, "difference": 0.01}}
    frame = pd.DataFrame({"utility": ["TEPCO"], "substation": ["s"], "hour": pd.to_datetime(["2024-04-01"]), "net_load_mw": [1.0],
                          "gross_demand_mw": [1.5], "pv_mw": [0.5], "class": [1], "run_id": ["r"], "model_version": ["1"]})
    monkeypatch.setattr(batch, "estimate", lambda *a: (frame, batch.derived(report)))
    out = tmp_path / "out"
    assert batch.score(None, "TEPCO", out, 2024) == out / "hourly_TEPCO.parquet"
    assert (out / "hourly_TEPCO.parquet").is_file()
    text = (out / "derived_TEPCO.json").read_text(encoding="utf-8")
    assert json.loads(text) == batch.derived(report) and list(json.loads(text)) == sorted(batch.derived(report))
