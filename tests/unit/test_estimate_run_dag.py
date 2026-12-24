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
        "areas": ["TEPCO", "KANSAI"], "fiscal_year": 2024}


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


def test_scheduled_on_the_champions_estimate_or_the_daily_clock(monkeypatch):
    """#1431: the challenger runs on the champion's trigger, the `estimate` task's outlet `estimated_demand`; never `estimation_run`,
    which publish_capture writes every day, and no other task emits the asset. #2054: or on CADENCE, 21:00 Tokyo time, whichever is first."""
    tasks, _ = _load_dag_files(monkeypatch, [ORCH / "dags" / "pgdt_pipeline.py", DAG_FILE])
    schedule = tasks["estimate_run.plan"].dag.kw["schedule"]
    assert type(schedule).__name__ == "_AssetOrTime" and schedule.timetable.cron == "0 21 * * *" == _module(monkeypatch).CADENCE
    assert schedule.timetable.timezone == "Asia/Tokyo"
    estimate = [a for a in tasks["pgdt_pipeline.estimate"].kw["outlets"] if a.name.endswith(".estimated_demand")]
    assert len(estimate) == 1 and [(a.name, a.uri) for a in schedule.assets] == [(estimate[0].name, estimate[0].uri)]
    emitters = [n for n, t in tasks.items() if estimate[0].uri in {a.uri for a in t.kw.get("outlets") or ()}]
    assert emitters == ["pgdt_pipeline.estimate"]


def test_one_dag_with_the_five_params(monkeypatch):
    from substation_load.config import AREAS

    tasks, pins = _load(monkeypatch)
    kw = tasks["plan"].dag.kw
    assert kw["dag_id"] == "estimate_run" and kw["catchup"] is False and kw["max_active_runs"] == 1
    assert kw["default_args"] == {"owner": pins.OWNER}
    params = kw["params"]
    assert set(params) == {"model", "alias", "areas", "kpi_run", "fiscal_year"} and all(isinstance(p, _Param) for p in params.values())
    assert params["fiscal_year"].default is None and params["fiscal_year"].kw["type"] == ["null", "integer"]   # no default year (#1418)
    assert params["model"].kw["enum"] == ["substation-load"] and params["model"].default == "substation-load"
    assert params["alias"].kw["enum"] == ["challenger", "champion"] and params["alias"].default == "challenger"
    assert params["areas"].kw["type"] == "array" and params["areas"].kw["items"]["enum"] == list(AREAS)
    assert params["areas"].default == list(AREAS)
    assert params["kpi_run"].default == "" and params["kpi_run"].kw["type"] == "string"


def test_the_tasks_and_their_order(monkeypatch):
    tasks, _ = _load(monkeypatch)
    assert set(tasks) == {"plan", "due", "areas", "score_area", "check_outputs", "record", "score", "fail", "close_skipped"}
    assert tasks["due"].upstream == ["plan"] and tasks["due"].kw["ignore_downstream_trigger_rules"] is True
    assert sorted(tasks["areas"].upstream) == ["due", "plan"]
    assert tasks["score_area"].upstream == ["areas"]
    assert tasks["check_outputs"].upstream == ["score_area"]  # before record, which empties the scratch folder the tests read
    assert tasks["record"].upstream == ["check_outputs"]
    assert tasks["score"].upstream == ["record"] and "trigger_rule" not in tasks["score"].kw
    assert sorted(tasks["fail"].upstream) == ["check_outputs", "plan", "record", "score_area"]  # not score: a scored run stays complete
    assert not any("score" in t.upstream for t in tasks.values())   # a leaf
    assert tasks["close_skipped"].upstream == ["record"]
    assert tasks["fail"].kw["trigger_rule"] == "one_failed" and tasks["close_skipped"].kw["trigger_rule"] == "all_skipped"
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
    if rule == "all_skipped":
        return "run" if set(upstream) == {"skipped"} else "skipped"
    raise AssertionError(rule)


CLOSING = ("fail", "close_skipped")


@pytest.mark.parametrize("plan, score_area, check_outputs", [
    ("failed", None, None),
    ("success", "skipped", None),
    ("success", "failed", None),
    ("success", "success", "failed"),
    ("success", "success", "success"),
])
def test_every_run_is_recorded_after_its_tests_passed_or_closed_failed_with_the_dag_run_red(monkeypatch, plan, score_area, check_outputs):
    """#1389: a skipped or failed area never reaches record without check_outputs having run and passed, so no run is tagged
    `estimate_outputs=complete` untested; and a run that is not recorded is closed by exactly one closing task (tagged failed and ended,
    a skipped area too), whose failure fails the DAG run, so the DAG-failure alert fires."""
    tasks, _ = _load(monkeypatch)
    given = {"plan": plan, "score_area": score_area, "check_outputs": check_outputs, "record": "success"}
    state = {}
    for name in ("plan", "due", "areas", "score_area", "check_outputs", "record", "score", *CLOSING):
        rule = tasks[name].kw.get("trigger_rule", "all_success")
        verdict = _trigger(rule, [state[u] for u in tasks[name].upstream]) if tasks[name].upstream else "run"
        state[name] = (given.get(name) or "success") if verdict == "run" else verdict
        if name in CLOSING and verdict == "run":
            state[name] = "failed"                          # tags the run failed and ends it, then fails the task
    recorded = state["record"] == "success"
    assert recorded == (score_area == check_outputs == "success") and (not recorded or state["check_outputs"] == "success")
    closed = [name for name in CLOSING if state[name] == "failed"]
    assert closed == ([] if recorded else ["close_skipped" if score_area == "skipped" else "fail"])
    leaves = {name for name in tasks if not any(name in t.upstream for t in tasks.values())}
    assert leaves == {*CLOSING, "score"}                    # Airflow judges the DAG run by its leaves
    assert (state["score"] == "success") == recorded        # only a recorded run is scored
    assert any(state[name] in {"failed", "upstream_failed"} for name in leaves) == (not recorded)


def test_every_task_but_plan_follows_due(monkeypatch):
    """#2054: `due` short-circuits everything after it, the closing tasks included, so a run with nothing to do is green."""
    tasks, _ = _load(monkeypatch)

    def before(name):
        return {u for up in tasks[name].upstream for u in (up, *before(up))}

    assert {name for name in tasks if name != "plan" and "due" not in before(name)} == {"due"}


@pytest.mark.parametrize("line, want", [(json.dumps({"due": False, "reason": "nothing new"}), False), (json.dumps(PLAN), True)])
def test_due_is_false_only_for_plans_due_false(monkeypatch, line, want):
    module = _module(monkeypatch)
    assert module.due(_Out(module.plan, lambda: line)).resolve() is want


def test_the_closing_tasks_fail_after_closing_the_run(monkeypatch):
    tasks, _ = _load(monkeypatch)
    for name in CLOSING:
        cmd = tasks[name].kw["bash_command"]
        assert cmd.endswith('fail_main())\' --run "$run"; exit 1'), name
        assert '{ echo "plan opened no run: nothing to mark failed" >&2; exit 1; }' in cmd, name
        assert tasks[name].kw["execution_timeout"] == tasks["fail"].kw["execution_timeout"]


def test_score_runs_the_shadow_scorer_on_plans_run_alone(monkeypatch):
    """#1431: the challenger's shadow scoring, from the shadow run's id alone (the baseline is the newest pinned); 99, shadow_main's
    answer for alias=champion, reads as skipped; any other non-zero exit fails the task."""
    tasks, pins = _load(monkeypatch)
    t = tasks["score"]
    assert isinstance(t, _Bash) and _gaps(t, pins) == () and t.kw["skip_on_exit_code"] == 99
    cmd = t.kw["bash_command"]
    assert cmd.endswith("from dt.validate.challenger import shadow_main; sys.exit(shadow_main())' --estimate-run \"$run\"")
    assert "--baseline" not in cmd and "{{" not in cmd and '{ echo "plan printed no run id" >&2; exit 1; }' in cmd
    assert t.kw["env"] == tasks["record"].kw["env"] and t.kw["execution_timeout"] == datetime.timedelta(minutes=30)


def test_check_outputs_builds_the_output_tests_on_the_estimate_target_with_no_password_and_no_lock(monkeypatch):
    """#1389: dbt's tests of the run's output, on the DuckDB file of the state folder; nothing of the warehouse's password or lock."""
    tasks, pins = _load(monkeypatch)
    t = tasks["check_outputs"]
    assert isinstance(t, _Bash) and _gaps(t, pins) == ()
    cmd = t.kw["bash_command"]
    assert ('/dbt/.venv/bin/dbt" build --select tag:estimate_outputs package:elementary --target-path "/srv/pgdt_state/estimate_run/dbt" '
            '--target estimate; rc=$?;') in cmd
    assert '/dbt/.venv/bin/dbt" deps && ' in cmd and "--target prod" not in cmd
    assert pins.DBT_PASSWORD_FILE not in cmd and "dt.db.lock" not in cmd and "PWF=" not in cmd
    env = t.kw["env"]
    assert env["PGDT_STATE_DIR"] == "/srv/pgdt_state" and env["DBT_ENV_SECRET_PASSWORD"] == "" and env["DBT_PROFILES_DIR"].endswith("/dbt")
    assert t.kw["pool"] == pins.POOL and t.kw["execution_timeout"] > datetime.timedelta(0)


def test_check_outputs_reports_its_own_warned_tests_and_still_fails_on_a_blocking_one(monkeypatch):
    """#2019: after dbt reports its results (exit 0 or 1), the reporter reads this task's run_results.json, under its own target path, and its
    exit is the task's: a warn is a gauge and a green task, a fail or error a red one (freshness_rows.report_warnings)."""
    tasks, pins = _load(monkeypatch)
    cmd = tasks["check_outputs"].kw["bash_command"]
    then = pins.call("dt.publish.freshness_rows:main",
                     '--report-warnings "/srv/pgdt_state/estimate_run/dbt/run_results.json" --dag estimate_run')
    assert cmd.endswith(f"{then}; }}") and 'if [ "$rc" -ge 2 ]; then echo "dbt itself failed' in cmd


def test_the_dbt_task_refuses_a_target_a_dag_may_not_run(monkeypatch):
    _, pins = _load(monkeypatch)
    for target in ("dev", "ci", "ci_read", "pub"):         # lake is scenario_run's (test_scenario_run_dag.py)
        with pytest.raises(ValueError, match="a DAG runs dbt on the target"):
            pins.dbt_task("x", "build", 5, target=target)


def test_the_checkout_steps_take_the_params_and_the_run_from_their_environment_only(monkeypatch):
    tasks, pins = _load(monkeypatch)
    for name in ("plan", "record", *CLOSING):            # check_outputs runs dbt, not the checkout's code (above)
        t = tasks[name]
        assert isinstance(t, _Bash) and _gaps(t, pins) == (), name
        cmd = t.kw["bash_command"]
        step = "fail" if name in CLOSING else name
        assert f"from dt.registry.estimate_job import {step}_main; sys.exit({step}_main())" in cmd, name
        assert "{{" not in cmd, name                       # no template in the shell source
    plan_cmd, plan_env = tasks["plan"].kw["bash_command"], tasks["plan"].kw["env"]
    assert plan_cmd.endswith('--model "$PGDT_ESTIMATE_MODEL" --alias "$PGDT_ESTIMATE_ALIAS" --areas "$PGDT_ESTIMATE_AREAS" '
                             '${PGDT_ESTIMATE_KPI_RUN:+--kpi-run "$PGDT_ESTIMATE_KPI_RUN"} '
                             '${PGDT_ESTIMATE_FISCAL_YEAR:+--fiscal-year "$PGDT_ESTIMATE_FISCAL_YEAR"}')
    assert plan_env["PGDT_DAG_RUN_ID"] == "{{ run_id }}" and plan_env["PGDT_LINEAGE_RUN_ID"] == pins.LINEAGE_RUN_ID
    assert plan_env["PGDT_ESTIMATE_AREAS"] == "{{ params.areas | join(',') }}"
    for name in ("record", *CLOSING):
        env = tasks[name].kw["env"]
        assert env["PGDT_ESTIMATE_PLAN"] == "{{ ti.xcom_pull(task_ids='plan') or '' }}" and env["PGDT_DAG_RUN_ID"] == ""
        assert '_main())\' --run "$run"' in tasks[name].kw["bash_command"]
        assert set(env["WSLENV"].split(":")) >= {"PGDT_ESTIMATE_PLAN", "PGDT_DAG_RUN_ID", "PGDT_ESTIMATE_MODEL"}


ENGINE_DSN = "/srv/secrets/pgdt_engine.dsn"                # test_dag_files' stand-in for the host setting PGDT_ENGINE_DSN_FILE


def test_plan_alone_runs_as_the_engines_login_and_every_other_task_keeps_the_pinned_empty_role(monkeypatch):
    """#1725: plan reads the engine's inputs in dbt_prod, which only pgdt_engine may read: DT_DB_ROLE and the DSN file on its own command line,
    before the checkout's code, the definition pgdt_pipeline's estimate shares (pgdt_pins.AS_ENGINE); no ALLOW_DB_WRITE, as plan writes nothing to the
    warehouse. Every other task names neither, and its environment pins both empty."""
    tasks, pins = _load(monkeypatch)
    assert pins.ENGINE_DSN_FILE == ENGINE_DSN and pins.AS_ENGINE == f'DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="{ENGINE_DSN}"'
    cmd = tasks["plan"].kw["bash_command"]
    assert f'{pins.AS_ENGINE} "{pins.PYTHON}" -c \'import sys; from dt.registry.estimate_job import plan_main' in cmd
    assert "ALLOW_DB_WRITE" not in cmd
    for name, t in tasks.items():
        env = t.kw.get("env") or t.kw.get("environment") or {}
        assert env.get("DT_DB_ROLE", "") == "" and env.get("PGDT_ENGINE_DSN_FILE", "") == "", name
        if name != "plan":
            text = json.dumps({k: t.kw.get(k) for k in ("bash_command", "command")}, default=str)
            assert "pgdt_engine" not in text and ENGINE_DSN not in text, name


def test_plan_refuses_without_the_engines_dsn_file(monkeypatch):
    """With the host setting unset, plan runs pgdt_pipeline's refusal, the same message (pgdt_pins.NO_ENGINE_DSN), and the checkout's code never."""
    orig = monkeypatch.setenv

    def setenv(name, value, prepend=None):                 # the loader's stand-ins, all but the engine's DSN file
        if name != "PGDT_ENGINE_DSN_FILE":
            orig(name, value, prepend)

    monkeypatch.setattr(monkeypatch, "setenv", setenv)
    monkeypatch.delenv("PGDT_ENGINE_DSN_FILE", raising=False)
    tasks, pins = _load(monkeypatch)
    cmd = tasks["plan"].kw["bash_command"]
    assert pins.ENGINE_DSN_FILE == "" and cmd.endswith(pins.NO_ENGINE_DSN) and "plan_main" not in cmd
    out = subprocess.run(["bash", "-c", pins.NO_ENGINE_DSN], capture_output=True, text=True)
    assert out.returncode == 1 and "PGDT_ENGINE_DSN_FILE" in out.stderr and "is not set" in out.stderr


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
    assert got == [{"image": image, "command": ["--area", a, "--fiscal-year", "2024", "--truth", "/data/truth", "--out", "/out", "--model-uri",
                                                 PLAN["model_uri"], "--run-id", RUN, "--model-version", "3"]} for a in ("TEPCO", "KANSAI")]


@pytest.mark.parametrize("year, flag", [(2025, ["--fiscal-year", "2025"]), (None, [])])
def test_the_fiscal_year_param_reaches_plan_and_plans_year_every_container(monkeypatch, year, flag):
    """#1510: the Param reaches plan as its environment, and plan's command takes it as --fiscal-year only when it is set (null: plan
    resolves the newest complete year itself); the year plan printed is in every area's container arguments."""
    jinja2 = pytest.importorskip("jinja2")
    tasks, _ = _load(monkeypatch)
    env = tasks["plan"].kw["env"]
    value = jinja2.Template(env["PGDT_ESTIMATE_FISCAL_YEAR"]).render(params={"fiscal_year": year})
    assert value == ("" if year is None else str(year)) and "PGDT_ESTIMATE_FISCAL_YEAR" in env["WSLENV"].split(":")
    cmd = tasks["plan"].kw["bash_command"]
    tail = cmd[cmd.index("${PGDT_ESTIMATE_FISCAL_YEAR"):]
    out = subprocess.run(["bash", "-c", f'printf "%s\\n" {tail}'], env={"PGDT_ESTIMATE_FISCAL_YEAR": value}, capture_output=True, text=True)
    assert out.stdout.split() == flag
    module = _module(monkeypatch)
    for kw in _areas(module, {**PLAN, "fiscal_year": 2025}):
        assert kw["command"][2:4] == ["--fiscal-year", "2025"]


@pytest.mark.parametrize("year", [None, "2025", "2025; id", 2025.0, True])
def test_the_areas_task_refuses_a_fiscal_year_that_is_not_an_integer(monkeypatch, year):
    module = _module(monkeypatch)
    with pytest.raises(ValueError, match="fiscal year"):
        _areas(module, {**PLAN, "fiscal_year": year})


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
            assert re.findall(r"--target\s+\w+", cmd) == ["--target estimate"] and not re.search(r"PGDT_PUB_DSN|pgdt_pub|DBT_ENV_SECRET", cmd)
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
