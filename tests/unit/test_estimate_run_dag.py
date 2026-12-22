"""The DAG estimate_run (orchestration/dags/estimate_run.py, decision 0081 point 3), without Airflow.

The DAG file is loaded against the stand-ins of tests/unit/test_dag_files.py, and the tasks it builds are read: the Params, the order, the
mapping of score_area over the arguments `areas` builds from plan's JSON, the container's settings, the run ids and the failure path.
"""
import datetime
import importlib.util
import json
import re
import subprocess

import pytest
from test_dag_files import ORCH, _Bash, _Docker, _gaps, _load_dag_files, _Out, _Param

DAG_FILE = ORCH / "dags" / "estimate_run.py"
DIGEST = "sha256:" + "ab" * 32
RUN = "0123456789abcdef0123456789abcdef"
PLAN = {"run_id": RUN, "model_uri": "models:/substation-load-candidates/3", "model_version": "3", "image_digest": DIGEST,
        "areas": ["TEPCO", "KANSAI"]}


def _load(monkeypatch):
    tasks, pins = _load_dag_files(monkeypatch, [DAG_FILE])
    return {name.split(".", 1)[1]: t for name, t in tasks.items()}, pins


def _module(monkeypatch):
    _load(monkeypatch)                                     # the stand-ins, then the DAG file once more as a module, to call its `areas`
    spec = importlib.util.spec_from_file_location("estimate_run_areas", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _areas(module, plan, model="substation-load"):
    return module.areas(_Out(module.plan, lambda: json.dumps(plan)), model).resolve()


def test_one_triggered_dag_with_the_four_params(monkeypatch):
    from substation_load.config import AREAS

    tasks, pins = _load(monkeypatch)
    kw = tasks["plan"].dag.kw
    assert kw["dag_id"] == "estimate_run" and kw["schedule"] is None and kw["catchup"] is False and kw["max_active_runs"] == 1
    assert kw["default_args"] == {"owner": pins.OWNER}
    params = kw["params"]
    assert set(params) == {"model", "alias", "areas", "kpi_run"} and all(isinstance(p, _Param) for p in params.values())
    assert params["model"].kw["enum"] == ["substation-load"] and params["model"].default == "substation-load"
    assert params["alias"].kw["enum"] == ["challenger", "champion"] and params["alias"].default == "challenger"
    assert params["areas"].kw["type"] == "array" and params["areas"].kw["items"]["enum"] == list(AREAS)
    assert params["areas"].default == list(AREAS)
    assert params["kpi_run"].default == "" and params["kpi_run"].kw["type"] == "string"


def test_the_tasks_and_their_order(monkeypatch):
    tasks, _ = _load(monkeypatch)
    assert set(tasks) == {"plan", "areas", "score_area", "check_outputs", "record", "fail"}
    assert tasks["areas"].upstream == ["plan"]
    assert tasks["score_area"].upstream == ["areas"]
    assert tasks["check_outputs"].upstream == ["score_area"]  # before record, which empties the scratch folder the tests read
    assert tasks["record"].upstream == ["check_outputs"]
    assert sorted(tasks["fail"].upstream) == ["check_outputs", "plan", "record", "score_area"]
    assert tasks["fail"].kw["trigger_rule"] == "one_failed"
    assert "trigger_rule" not in tasks["check_outputs"].kw     # all_success: a failed area is never tested, and a failed test fails the run
    assert "trigger_rule" not in tasks["record"].kw            # all_success: recorded only after the tests passed
    assert all("outlets" not in t.kw for t in tasks.values())   # nothing consumes a shadow run


# Airflow's trigger rules the DAG uses, over the states of a task's upstream tasks: "run", "skipped" or "upstream_failed".
def _trigger(rule, upstream):
    if rule == "all_success":
        if "failed" in upstream or "upstream_failed" in upstream:
            return "upstream_failed"
        return "skipped" if "skipped" in upstream else "run"
    if rule == "one_failed":
        return "run" if {"failed", "upstream_failed"} & set(upstream) else "skipped"
    raise AssertionError(rule)


@pytest.mark.parametrize("score_area", ["skipped", "failed", "success"])
def test_record_runs_only_after_the_output_tests_passed(monkeypatch, score_area):
    """#1389: a skipped or failed area never reaches record without check_outputs having run and passed, so no run is tagged
    `estimate_outputs=complete` untested."""
    tasks, _ = _load(monkeypatch)
    state = {"plan": "success", "areas": "success", "score_area": score_area}
    for name in ("check_outputs", "record"):
        rule = tasks[name].kw.get("trigger_rule", "all_success")
        verdict = _trigger(rule, [state[u] for u in tasks[name].upstream])
        state[name] = "success" if verdict == "run" else verdict
    assert (state["record"] == "success") == (state["check_outputs"] == "success")
    assert state["record"] == ("success" if score_area == "success" else {"skipped": "skipped", "failed": "upstream_failed"}[score_area])
    fail = _trigger(tasks["fail"].kw["trigger_rule"], [state[u] for u in tasks["fail"].upstream])
    assert fail == ("run" if score_area == "failed" else "skipped")


def test_check_outputs_builds_the_output_tests_on_the_estimate_target_with_no_password_and_no_lock(monkeypatch):
    """#1389: dbt's tests of the run's output, on the DuckDB file of the state folder; nothing of the warehouse's password or lock."""
    tasks, pins = _load(monkeypatch)
    t = tasks["check_outputs"]
    assert isinstance(t, _Bash) and _gaps(t, pins) == ()
    cmd = t.kw["bash_command"]
    assert cmd.endswith('/dbt/.venv/bin/dbt" build --select tag:estimate_outputs package:elementary --target estimate')
    assert '/dbt/.venv/bin/dbt" deps && ' in cmd and "--target prod" not in cmd
    assert pins.DBT_PASSWORD_FILE not in cmd and "dt.db.lock" not in cmd and "PWF=" not in cmd
    env = t.kw["env"]
    assert env["PGDT_STATE_DIR"] == "/srv/pgdt_state" and env["DBT_ENV_SECRET_PASSWORD"] == "" and env["DBT_PROFILES_DIR"].endswith("/dbt")
    assert t.kw["pool"] == pins.POOL and t.kw["execution_timeout"] > datetime.timedelta(0)


def test_the_dbt_task_refuses_a_target_a_dag_may_not_run(monkeypatch):
    _, pins = _load(monkeypatch)
    for target in ("dev", "ci", "ci_read", "pub"):         # lake is scenario_run's (test_scenario_run_dag.py)
        with pytest.raises(ValueError, match="a DAG runs dbt on the target"):
            pins.dbt_task("x", "build", 5, target=target)


def test_the_checkout_steps_take_the_params_and_the_run_from_their_environment_only(monkeypatch):
    tasks, pins = _load(monkeypatch)
    for name in ("plan", "record", "fail"):              # check_outputs runs dbt, not the checkout's code (above)
        t = tasks[name]
        assert isinstance(t, _Bash) and _gaps(t, pins) == (), name
        cmd = t.kw["bash_command"]
        assert f"from dt.registry.estimate_job import {name}_main; sys.exit({name}_main())" in cmd, name
        assert "{{" not in cmd, name                       # no template in the shell source
    plan_cmd, plan_env = tasks["plan"].kw["bash_command"], tasks["plan"].kw["env"]
    assert plan_cmd.endswith('--model "$PGDT_ESTIMATE_MODEL" --alias "$PGDT_ESTIMATE_ALIAS" --areas "$PGDT_ESTIMATE_AREAS" '
                             '${PGDT_ESTIMATE_KPI_RUN:+--kpi-run "$PGDT_ESTIMATE_KPI_RUN"}')
    assert plan_env["PGDT_DAG_RUN_ID"] == "{{ run_id }}" and plan_env["PGDT_LINEAGE_RUN_ID"] == pins.LINEAGE_RUN_ID
    assert plan_env["PGDT_ESTIMATE_AREAS"] == "{{ params.areas | join(',') }}"
    for name in ("record", "fail"):
        env = tasks[name].kw["env"]
        assert env["PGDT_ESTIMATE_PLAN"] == "{{ ti.xcom_pull(task_ids='plan') or '' }}" and env["PGDT_DAG_RUN_ID"] == ""
        assert tasks[name].kw["bash_command"].endswith('_main())\' --run "$run"')
        assert set(env["WSLENV"].split(":")) >= {"PGDT_ESTIMATE_PLAN", "PGDT_DAG_RUN_ID", "PGDT_ESTIMATE_MODEL"}


@pytest.mark.parametrize("line, want", [
    (json.dumps(PLAN), RUN),
    ("None", None),
    (json.dumps({**PLAN, "run_id": "$(id)"}), None),
])
def test_record_takes_the_mlflow_run_id_from_plans_line_and_nothing_else(monkeypatch, line, want):
    tasks, _ = _load(monkeypatch)
    cmd = tasks["record"].kw["bash_command"]
    start = cmd.index("[[ ")
    head = cmd[start:cmd.index('; "', start)]             # the extraction and its answer, without the checkout's python
    out = subprocess.run(["bash", "-c", head + '; echo "run=$run"'], env={"PGDT_ESTIMATE_PLAN": line}, capture_output=True, text=True)
    if want:
        assert out.returncode == 0 and out.stdout.strip() == f"run={want}"
    else:
        assert out.returncode == 1 and "plan printed no run id" in out.stderr


def test_score_area_runs_the_image_one_area_at_a_time_with_no_privilege(monkeypatch):
    tasks, pins = _load(monkeypatch)
    t = tasks["score_area"]
    assert isinstance(t, _Docker) and t.mapped == ("kwargs",) and _gaps(t, pins) == ()
    kw = t.kw
    assert kw["user"] == "0:0" and kw["network_mode"] == "pgdt-mlflow" and kw["mount_tmp_dir"] is False
    assert kw["auto_remove"] == "success" and kw["force_pull"] is False and kw["max_active_tis_per_dagrun"] == 1
    assert kw["execution_timeout"] > datetime.timedelta(0)
    assert not {"privileged", "cap_add", "entrypoint", "image", "command"} & set(kw)
    assert kw["environment"] == {"MLFLOW_TRACKING_URI": "http://mlflow:5000", "HOME": "/root"}   # no password, no token
    mounts = {m.target: m for m in kw["mounts"]}
    assert set(mounts) == {"/data/inputs", "/data/truth", "/out", "/root/.mlflow/credentials"}
    assert {t for t, m in mounts.items() if m.read_only} == {"/data/inputs", "/data/truth", "/root/.mlflow/credentials"}
    assert mounts["/data/inputs"].source == "/srv/pgdt_state/estimate_run/current/inputs"
    assert mounts["/out"].source == "/srv/pgdt_state/estimate_run/current/out" and mounts["/data/truth"].source == "/srv/truth"


def test_the_areas_task_imports_nothing_of_the_repository_and_only_parses_json():
    source = DAG_FILE.read_text(encoding="utf-8")
    body = source[source.index("def areas("):source.index("score_area =")]
    assert "import" not in body and "json.loads(planned)" in body


def test_the_areas_task_gives_one_image_by_digest_and_one_argument_list_per_area(monkeypatch):
    module = _module(monkeypatch)
    got = _areas(module, PLAN)
    image = f"ghcr.io/zetrach-solution/pgdt-substation-load@{DIGEST}"
    assert got == [{"image": image, "command": ["--area", a, "--truth", "/data/truth", "--out", "/out", "--model-uri",
                                                 PLAN["model_uri"], "--run-id", RUN, "--model-version", "3"]} for a in ("TEPCO", "KANSAI")]


@pytest.mark.parametrize("digest", ["latest", "sha256:" + "ab" * 31, DIGEST + "@sha256:x", DIGEST + "\n", DIGEST + ";id",
                                    "sha256:" + "AB" * 32, None])
def test_the_areas_task_refuses_anything_but_a_sha256_digest(monkeypatch, digest):
    module = _module(monkeypatch)
    with pytest.raises(ValueError, match="sha256"):
        _areas(module, {**PLAN, "image_digest": digest})


def test_no_task_reaches_the_publication_database_or_a_dbt_target(monkeypatch):
    """A shadow run is never served (decision 0034, the glossary's "challenger"): no command or environment names the publication
    database, its DSNs or a dbt target. check_outputs alone runs dbt (#1389), on the estimate target only, a DuckDB file of the state folder,
    with every dbt secret pinned empty."""
    tasks, _ = _load(monkeypatch)
    for name, t in tasks.items():
        if name == "check_outputs":
            cmd = t.kw["bash_command"]
            assert re.findall(r"--target\b\s*\S*", cmd) == ["--target estimate"] and not re.search(r"PGDT_PUB_DSN|pgdt_pub|DBT_ENV_SECRET", cmd)
            assert all(v == "" for k, v in t.kw["env"].items() if k.startswith("DBT_ENV_SECRET"))
            assert not re.search(r"PGDT_PUB_DSN|pgdt_pub", json.dumps(t.kw["env"]))
            continue
        text = json.dumps({k: t.kw.get(k) for k in ("bash_command", "env", "environment", "command")}, default=str)
        assert not re.search(r"PGDT_PUB_DSN|pgdt_pub|--target\b|DBT_ENV_SECRET", text), name


def test_the_challenger_module_moves_no_alias():
    """Promotion is the project lead's approved release (decision 0080 point 4): dt/validate/challenger.py calls no alias move."""
    import ast

    tree = ast.parse((ORCH.parent / "dt" / "validate" / "challenger.py").read_text(encoding="utf-8"))
    called = {n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
              for n in ast.walk(tree) if isinstance(n, ast.Call)}
    assert not called & {"promote", "rollback", "set_registered_model_alias"}


def test_the_records_name_the_dag_as_parked():
    model = (ORCH.parent / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8")
    assert re.search(r"estimate_run:\n    name: estimate_run\n    technology: \"Airflow DAG, generic\"\n    status: parked", model)
    assert "**A shadow run: `estimate_run`**" in (ORCH.parent / "RUNBOOK.md").read_text(encoding="utf-8")
    assert "estimate_run.py" in (ORCH / "README.md").read_text(encoding="utf-8")
