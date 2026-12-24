"""dt/registry/estimate_job.py: plan, record and fail of the DAG estimate_run on a temporary SQLite store, a fake export and a truth
folder in tmp_path (nothing here is real data)."""

import json
import pathlib

import pytest

mlflow = pytest.importorskip("mlflow")
pa = pytest.importorskip("pyarrow")
import pyarrow.parquet as pq  # noqa: E402
from mlflow import MlflowClient  # noqa: E402

from dt.registry import estimate_job as J  # noqa: E402
from dt.registry import model_inputs as M  # noqa: E402
from dt.validate import evaluation_harness as H  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "ab" * 32
KPIS = {name: float(i) / 10 for i, name in enumerate(H.NAMES, 1)}
DERIVED = {"calibration_area_load_factor_recomputed": 0.41}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    uri = f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    mlflow.set_tracking_uri(uri)
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("PGDT_RUN_ENVIRONMENT", "dev")
    truth = tmp_path / "truth"
    truth.mkdir()
    for f in J.TRUTH_FILES:
        (truth / f).write_bytes(f.encode())
    monkeypatch.setenv(J.TRUTH_SETTING, str(truth))
    client = MlflowClient(tracking_uri=uri)
    exp = client.create_experiment("m", artifact_location=(tmp_path / "artifacts").as_uri())
    source = client.create_run(exp).info.run_id
    client.create_registered_model("m-candidates")
    v = client.create_model_version("m-candidates", f"runs:/{source}/model", run_id=source, tags={"git_sha": SHA, "image_digest": DIGEST})
    client.set_registered_model_alias("m-candidates", "challenger", v.version)
    evaluation = client.create_run(exp, tags={"model_name": "m-candidates", "model_version": v.version, "in_sample": "true"})
    for k, val in KPIS.items():
        client.log_metric(evaluation.info.run_id, k, val)
    client.set_terminated(evaluation.info.run_id)
    exports = {"not_exported": [], "argv": []}

    def export(argv):
        exports["argv"].append(argv)
        out = pathlib.Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "s.parquet").write_bytes(b"inputs")
        (out / M.MANIFEST).write_text(json.dumps({
            "fiscal_year": int(argv[argv.index("--fiscal-year") + 1]), "hash": {"algorithm": "sha256"},
            "exported": [{"file": "s.parquet", "relation": "dbt_prod.s", "sha256": "cd" * 32}], "not_exported": exports["not_exported"]}),
            encoding="utf-8")
        return 0

    monkeypatch.setattr(M, "main", export)
    return client, str(v.version), evaluation.info.run_id, exports


def plan(capsys, year=("--fiscal-year", "2024")):
    code = J.plan_main(["--model", "m", "--alias", "challenger", "--areas", "TEPCO,KANSAI", *year])
    return code, capsys.readouterr().out.strip().splitlines()[-1]


def runs(client):
    found = client.search_runs([client.get_experiment_by_name("m").experiment_id])
    return [r for r in found if "estimate_outputs" in r.data.tags]


def write_outputs(run_id, version, areas=("TEPCO", "KANSAI"), derived=None, ids=None):
    out = J.current() / "out"
    for area in areas:
        pq.write_table(pa.table({"run_id": ids or [run_id, run_id], "model_version": [version, version], "net_load_mw": [1.0, 2.0]}),
                       out / f"hourly_{area}.parquet")
        (out / f"derived_{area}.json").write_text(json.dumps((derived or {}).get(area, DERIVED)), encoding="utf-8")


def test_plan_resolves_exports_and_opens_a_pending_run(env, capsys):
    client, version, evaluation, _ = env
    code, line = plan(capsys)
    assert code == 0
    got = json.loads(line)
    assert got["model_uri"] == f"models:/m-candidates/{version}" and got["image_digest"] == DIGEST and got["areas"] == ["TEPCO", "KANSAI"]
    run = client.get_run(got["run_id"])
    tags = run.data.tags
    assert tags["mlflow.source.git.commit"] == SHA and tags["image_digest"] == DIGEST and tags["estimate_outputs"] == "pending"
    assert tags["kpi_source_run_id"] == evaluation and len(tags["input_snapshot_sha256"]) == 64 and tags["model_alias"] == "challenger"
    assert {k: run.data.metrics[k] for k in H.NAMES} == KPIS
    assert {i.dataset.name for i in run.inputs.dataset_inputs} == {"s.parquet", *(f"truth/{f}" for f in J.TRUTH_FILES)}
    assert run.data.params["areas"] == "TEPCO,KANSAI" and run.data.params["model_version"] == version
    assert run.data.params["fiscal_year"] == "2024" and run.data.tags["mlflow.runName"] == "m-challenger-fy2024" and got["fiscal_year"] == 2024


def test_a_plan_with_no_year_resolves_the_newest_complete_year_once(env, capsys, monkeypatch):
    """#1510, #1614: with no --fiscal-year, one bound query names the newest year in which every rows-required input (the export's
    ROWS_REQUIRED) covers every requested area; the export, the run's params and name, and plan's output all carry it."""
    from dt import db

    client, _, _, exports = env
    asked = []
    monkeypatch.setattr(db, "text", lambda statement, params=None: asked.append((statement.as_string(), params)) or "2025")
    code, line = plan(capsys, year=())
    assert code == 0 and json.loads(line)["fiscal_year"] == 2025
    (text, params), = asked
    schema = M.prod_schema()
    assert f'FROM "{schema}"."substation_load_line_flows"' in text and f'FROM "{schema}"."substation_load_area_pv_potential"' in text
    assert f'FROM "{schema}"."substation_load_pv_registry_size_bands"' in text                                      # #1641
    assert f'SELECT DISTINCT "fiscal_year" FROM "{schema}"."substation_load_pv_capacity_commercial_cells"' in text  # #1963, no area column
    assert text.count(" INTERSECT ") == 3 and text.count('"utility" = ANY(%(areas)s)') == 3 and text.startswith('SELECT max("fiscal_year")')
    assert params == {"areas": ["KANSAI", "TEPCO"], "count": 2} and "TEPCO" not in text and "KANSAI" not in text
    assert exports["argv"][-1][-4:] == ["--fiscal-year", "2025", "--areas", "TEPCO,KANSAI"]  # the areas whose inputs it checked
    run = client.get_run(json.loads(line)["run_id"])
    assert run.data.params["fiscal_year"] == "2025" and run.data.tags["mlflow.runName"] == "m-challenger-fy2025"
    monkeypatch.setattr(M, "ROWS_REQUIRED", frozenset({M.LINE_FLOWS}))  # the rule follows the set, with no other edit
    asked.clear()
    assert plan(capsys, year=())[0] == 0
    (text, _), = asked
    assert "substation_load_line_flows" in text and "pv_potential" not in text and "INTERSECT" not in text


def test_a_year_with_flows_and_pv_potential_but_no_size_bands_is_not_the_newest(monkeypatch):
    """#1641: the size bands are rows-required, so a FY2025 with line flows and PV potential in both areas but no 30 September snapshot
    of Table B leaves FY2024 the newest year. The composed query runs on DuckDB in memory (synthetic rows, no database)."""
    duckdb = pytest.importorskip("duckdb")
    from dt import db

    schema, con = M.prod_schema(), duckdb.connect()
    con.execute(f'CREATE SCHEMA "{schema}"')
    years = {"substation_load_line_flows": (2024, 2025), "substation_load_area_pv_potential": (2024, 2025),
             "substation_load_pv_registry_size_bands": (2024,)}
    for name, held in years.items():
        con.execute(f'CREATE TABLE "{schema}"."{name}" (utility VARCHAR, fiscal_year INTEGER)')
        con.executemany(f'INSERT INTO "{schema}"."{name}" VALUES (?, ?)', [(a, y) for a in ("TEPCO", "KANSAI") for y in held])
    cells = "substation_load_pv_capacity_commercial_cells"                     # #1963: national cells, no area column
    con.execute(f'CREATE TABLE "{schema}"."{cells}" (fiscal_year INTEGER)')
    con.executemany(f'INSERT INTO "{schema}"."{cells}" VALUES (?)', [(2024,), (2025,)])

    def text(statement, params=None):
        query = statement.as_string().replace("= ANY(%(areas)s)", "IN (SELECT unnest($areas))").replace("%(count)s", "$count")
        (found,) = con.execute(query, params).fetchone()
        return "" if found is None else str(found)

    monkeypatch.setattr(db, "text", text)
    assert J.newest_year(["TEPCO", "KANSAI"]) == 2024
    con.execute(f'INSERT INTO "{schema}"."substation_load_pv_registry_size_bands" VALUES (?, ?), (?, ?)', ["TEPCO", 2025, "KANSAI", 2025])
    assert J.newest_year(["TEPCO", "KANSAI"]) == 2025


@pytest.mark.parametrize("case", ["empty", "no_year"])
def test_a_plan_with_no_year_refuses_and_opens_nothing(env, capsys, monkeypatch, case):
    """#1614: no year where every rows-required input covers every area refuses naming the models and the areas; so does a
    rows-required model without fiscal_year, naming it."""
    from dt import db

    client = env[0]
    monkeypatch.setattr(db, "text", lambda statement, params=None: "")
    if case == "no_year":
        stripped = [
            M.Model(m.name, m.engine_input, m.key, tuple(c for c in m.columns if c[0] != M.YEAR_COLUMN))
            if m.name == "substation_load_area_pv_potential" else m
            for m in M.models()
        ]
        monkeypatch.setattr(M, "models", lambda: stripped)
    code, line = plan(capsys, year=())
    assert code == 2 and runs(client) == []
    if case == "empty":
        assert ("no fiscal year has rows of substation_load_pv_capacity_commercial_cells, substation_load_line_flows, "
                "substation_load_area_pv_potential, substation_load_pv_registry_size_bands in every area of TEPCO, KANSAI") in line
    else:
        assert "substation_load_area_pv_potential has no column fiscal_year" in line


@pytest.mark.parametrize("case", ["alias", "digest", "export", "no_flows", "kpis"])
def test_plan_refuses_and_opens_nothing(env, capsys, case):
    client, version, evaluation, exports = env
    if case == "alias":
        client.delete_registered_model_alias("m-candidates", "challenger")
    elif case == "digest":
        client.delete_model_version_tag("m-candidates", version, "image_digest")
    elif case == "export":
        exports["not_exported"] = [{"file": "tokyo_circuit_members.parquet", "reason": "not built yet"}]
    elif case == "no_flows":
        exports["not_exported"] = [{"file": "line_flows/KANSAI.parquet", "reason": "no line flows for FY2024"}]
    else:
        client.delete_run(evaluation)
    code, line = plan(capsys)
    assert code == 2 and line.startswith("refused:")
    assert runs(client) == []
    if case == "export":
        assert "tokyo_circuit_members.parquet" in line
    if case == "no_flows":
        assert "line_flows/KANSAI.parquet (no line flows for FY2024)" in line


def test_record_logs_the_outputs_and_completes_the_run(env, capsys):
    client, version, _, _ = env
    run_id = json.loads(plan(capsys)[1])["run_id"]
    write_outputs(run_id, version)
    assert J.record_main(["--run", run_id]) == 0
    run = client.get_run(run_id)
    artifacts = {a.path for a in client.list_artifacts(run_id, "hourly")}
    assert {"hourly/hourly_TEPCO.parquet", "hourly/hourly_KANSAI.parquet"} <= artifacts
    outputs = mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/outputs.json")
    assert outputs["hourly_TEPCO.parquet"]["rows"] == 2 and outputs["hourly_TEPCO.parquet"]["sha256"].startswith("sha256:")
    assert run.data.metrics["calibration_area_load_factor_recomputed"] == 0.41 and run.data.tags["estimate_outputs"] == "complete"
    assert list(J.current().iterdir()) == []
    text = mlflow.artifacts.load_text(f"{run.info.artifact_uri}/model_card.md")
    facts = mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/model_card.json")
    assert text.startswith("Every value on this card is this estimate run's own") and f"`{run_id}`" in text
    assert facts["model_details"]["image_digest"] == DIGEST and facts["evaluation"]["kpis"] == KPIS
    assert facts["fit"] == DERIVED and facts["monitoring"] == {"output_tests": "passed", "output_tests_selector": "tag:estimate_outputs",
                                                             "files": 4, "rows": 4}
    assert J.main(["card", "--run", run_id]) == 0 and capsys.readouterr().out.strip() == text.strip()  # prints the same card
    assert {a.path for a in client.list_artifacts(run_id)} == {"hourly", "outputs.json", "model_card.md", "model_card.json"}


def test_a_card_that_cannot_render_leaves_the_run_pending(env, capsys, monkeypatch):
    from dt.registry import model_card

    client, version, _, _ = env
    run_id = json.loads(plan(capsys)[1])["run_id"]
    write_outputs(run_id, version)
    monkeypatch.setattr(model_card, "render", lambda *a: (_ for _ in ()).throw(KeyError("engine")))
    assert J.record_main(["--run", run_id]) == 2
    assert "run model card cannot be rendered" in capsys.readouterr().out
    run = client.get_run(run_id)
    assert run.data.tags["estimate_outputs"] == "pending"
    assert not {"model_card.md", "model_card.json"} & {a.path for a in client.list_artifacts(run_id)}


def test_card_prints_a_run_and_writes_nothing(env, capsys):
    client, *_ = env
    run_id = json.loads(plan(capsys)[1])["run_id"]
    before = client.get_run(run_id)
    assert J.main(["card", "--run", run_id]) == 0
    out = capsys.readouterr().out
    assert "## Model details" in out and "| output tests (check_outputs) | not recorded |" in out  # a pending run has no outputs.json
    after = client.get_run(run_id)
    assert client.list_artifacts(run_id) == [] and after.data.tags == before.data.tags and after.data.metrics == before.data.metrics


@pytest.mark.parametrize("case", ["missing", "other_run", "disagree"])
def test_record_refuses_and_logs_nothing(env, capsys, case):
    client, version, _, _ = env
    run_id = json.loads(plan(capsys)[1])["run_id"]
    if case == "missing":
        write_outputs(run_id, version, areas=("TEPCO",))
    elif case == "other_run":
        write_outputs(run_id, version, ids=[run_id, "another"])
    else:
        write_outputs(run_id, version, derived={"KANSAI": {"calibration_area_load_factor_recomputed": 0.5}})
    assert J.record_main(["--run", run_id]) == 2
    assert client.list_artifacts(run_id) == [] and client.get_run(run_id).data.tags["estimate_outputs"] == "pending"


def test_fail_ends_the_run_failed_and_empties_the_folder(env, capsys):
    client, *_ = env
    run_id = json.loads(plan(capsys)[1])["run_id"]
    assert J.fail_main(["--run", run_id]) == 0
    run = client.get_run(run_id)
    assert run.info.status == "FAILED" and run.data.tags["estimate_outputs"] == "failed"
    assert list(J.current().iterdir()) == []


def test_python_m_dt_has_the_verb(monkeypatch):
    from dt.__main__ import main as dt_main

    seen = []
    monkeypatch.setattr(J, "fail_main", lambda argv: seen.append(argv) or 0)
    assert dt_main(["estimate-run", "fail", "--run", "r"]) == 0 and seen == [["--run", "r"]]
