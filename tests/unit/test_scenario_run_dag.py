"""The DAG scenario_run (orchestration/dags/scenario_run.py, decision 0081 point 3), without Airflow.

The DAG file is loaded against the stand-ins of tests/unit/test_dag_files.py, and the tasks it builds are read: the run id param, the mapping of
run_area over the areas plan prints, the result tables as outlets, the failure path and the time limits.
"""
import datetime
import importlib.util
import json
import re

import pytest
from test_dag_files import ORCH, _Bash, _gaps, _load_dag_files, _Out, _Param

DAG_FILE = ORCH / "dags" / "scenario_run.py"
UUID = "0b5f8a1e-3c2d-4e6f-9a7b-1c2d3e4f5a6b"


def _load(monkeypatch):
    tasks, pins = _load_dag_files(monkeypatch, [DAG_FILE])
    return {name.split(".", 1)[1]: t for name, t in tasks.items()}, pins


def _dag_kw(t):
    return t.dag.kw


def test_one_triggered_dag_with_a_run_id_param_that_must_be_a_uuid_or_a_base_run_param(monkeypatch):
    tasks, pins = _load(monkeypatch)
    kw = _dag_kw(tasks["plan"])
    assert kw["dag_id"] == "scenario_run" and kw["schedule"] is None and kw["catchup"] is False and kw["max_active_runs"] == 1
    assert kw["default_args"] == {"owner": pins.OWNER}
    assert set(kw["params"]) == {"run_id", "base_run"}
    for param in kw["params"].values():                   # each optional; the tier task holds a trigger to exactly one of them
        assert isinstance(param, _Param) and param.default is None and param.kw["type"] == ["null", "string"]
    pattern = re.compile(kw["params"]["run_id"].kw["pattern"])
    assert pattern.match(UUID)
    for bad in ("", "x", UUID.upper(), UUID + "; rm -rf /", '"$(id)"'):
        assert not pattern.match(bad), bad
    from dt.publish import headroom
    base = re.compile(kw["params"]["base_run"].kw["pattern"])
    assert base.pattern == f"^{headroom.BASE_RUN.pattern}$"     # the step checks the same form again
    for bad in ("", "a b", "x" * 65, "r1;drop", '"$(id)"'):
        assert not base.match(bad), bad


def test_the_tier_task_follows_the_one_param_given_and_refuses_both_or_neither(monkeypatch):
    _load(monkeypatch)
    spec = importlib.util.spec_from_file_location("scenario_run_tier", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.tier_of(UUID, None) == "plan" and module.tier_of(None, "fill1") == "base_case_headroom" and module.tier_of(UUID, "") == "plan"
    for both_or_neither in ((UUID, "fill1"), (None, None), ("", "")):
        with pytest.raises(ValueError, match="exactly one"):
            module.tier_of(*both_or_neither)
    source = DAG_FILE.read_text(encoding="utf-8")
    assert "import" not in source[source.index("def tier("):source.index("chosen = tier()")]


def test_tier_one_is_one_task_that_writes_the_base_case_headroom_and_declares_it(monkeypatch):
    tasks, pins = _load(monkeypatch)
    t = tasks["base_case_headroom"]
    cmd, env = t.kw["bash_command"], t.kw["env"]
    assert "from dt.publish.base_case_headroom import main; sys.exit(main())" in cmd and cmd.endswith('--base-run "$PGDT_SCENARIO_BASE_RUN"')
    assert "{{" not in cmd and env["PGDT_SCENARIO_BASE_RUN"] == "{{ params.base_run }}" and "PGDT_SCENARIO_BASE_RUN" in env["WSLENV"].split(":")
    assert env["PGDT_PUB_DSN_RUNNER_FILE"] == "/srv/secrets/pub_runner.dsn" and _gaps(t, pins) == ()
    assert [(a.name, a.uri) for a in t.kw["outlets"]] == [("scenario.base_case_headroom", "iceberg://scenario/base_case_headroom")]
    assert "trigger_rule" not in t.kw


def test_the_tasks_and_their_order(monkeypatch):
    tasks, _ = _load(monkeypatch)
    assert set(tasks) == {"tier", "base_case_headroom", "plan", "areas", "run_area", "kpi_snapshot", "serve", "succeed", "fail", "maintain_lake"}
    assert tasks["plan"].upstream == ["tier"] and tasks["base_case_headroom"].upstream == ["tier"] and tasks["tier"].upstream == []
    assert tasks["areas"].upstream == ["plan"]
    assert tasks["run_area"].upstream == ["areas"]
    # serve sits between run_area and succeed, after the snapshot it reads at: it appends while the row is still running. kpi_snapshot follows
    # plan too, so that a run whose areas were all skipped still has one upstream success, and a tier-1 run (plan skipped) has none
    assert sorted(tasks["kpi_snapshot"].upstream) == ["plan", "run_area"] and tasks["serve"].upstream == ["kpi_snapshot"]
    assert tasks["succeed"].upstream == ["serve"]
    # succeed too: a succeed stopped at its time limit or by a lost worker records nothing, and fail then marks the running row
    assert sorted(tasks["fail"].upstream) == ["kpi_snapshot", "plan", "run_area", "serve", "succeed"]
    assert sorted(tasks["maintain_lake"].upstream) == ["base_case_headroom", "fail", "succeed"]


def test_maintain_lake_expires_snapshots_last_after_either_tier_and_never_reaches_a_run_row(monkeypatch):
    tasks, pins = _load(monkeypatch)
    t = tasks["maintain_lake"]
    assert t.is_teardown and t.on_failure_fail_dagrun is False and t.kw["trigger_rule"] == "all_done_setup_success" and _gaps(t, pins) == ()
    assert [name for name, other in tasks.items() if other.is_teardown] == ["maintain_lake"]
    assert all(other.kw.get("trigger_rule") != "all_done" for other in tasks.values())   # a leaf that runs after a failure would decide the run
    assert "from pddt_scenarios.job import maintain_main; sys.exit(maintain_main())" in t.kw["bash_command"]
    assert "--run-id" not in t.kw["bash_command"] and "inlets" not in t.kw and "outlets" not in t.kw
    assert all("maintain_lake" not in other.upstream for other in tasks.values())    # the last task: fail is not downstream of it


def _run_state(tasks, states):
    """The DAG run's state as Airflow 3.3.1 derives it (airflow-core, models/dagrun.py, DagRun._tis_for_dagrun_state, transcribed): from the
    leaves, a teardown left out unless on_failure_fail_dagrun and a task whose only downstream tasks are left out counted as a leaf; failed when
    one of them failed or was upstream_failed, else success. `states` maps each task to its end state."""
    def ignorable(name):
        return tasks[name].is_teardown and not tasks[name].on_failure_fail_dagrun

    down = {name: [d for d, other in tasks.items() if name in other.upstream] for name in tasks}
    leaves = {name for name in tasks if not ignorable(name) and all(ignorable(d) for d in down[name])}
    return "failed" if any(states[name] in ("failed", "upstream_failed") for name in leaves) else "success"


def test_a_failed_step_still_fails_the_run_though_maintain_lake_runs_after_it(monkeypatch):
    tasks, _ = _load(monkeypatch)
    tier_zero = ("plan", "areas", "run_area", "kpi_snapshot", "serve", "succeed", "fail")
    # tier 1: base_case_headroom failed (a build already written, say); tier 0's path is skipped, and maintain_lake still runs and succeeds
    headroom_failed = {"tier": "success", "base_case_headroom": "failed", "maintain_lake": "success", **dict.fromkeys(tier_zero, "skipped")}
    assert _run_state(tasks, headroom_failed) == "failed"
    assert _run_state(tasks, {**headroom_failed, "maintain_lake": "failed"}) == "failed"
    assert _run_state(tasks, {**headroom_failed, "base_case_headroom": "success"}) == "success"
    # tier 0: plan failed, fail marked the row, and maintain_lake ran
    plan_failed = {"tier": "success", "base_case_headroom": "skipped", "plan": "failed", "fail": "success", "maintain_lake": "success",
                   **dict.fromkeys(("areas", "run_area", "kpi_snapshot", "serve", "succeed"), "upstream_failed")}
    assert _run_state(tasks, plan_failed) == "failed"
    # a failed expiry alone does not fail a run whose steps all succeeded
    done = {"tier": "success", "base_case_headroom": "skipped", "fail": "skipped", "maintain_lake": "failed",
            **dict.fromkeys(("plan", "areas", "run_area", "kpi_snapshot", "serve", "succeed"), "success")}
    assert _run_state(tasks, done) == "success"


def test_serve_builds_the_lake_target_through_the_one_dbt_task_with_no_dsn_in_any_task(monkeypatch):
    tasks, pins = _load(monkeypatch)
    serve = tasks["serve"]
    cmd, env = serve.kw["bash_command"], serve.kw["env"]
    assert cmd.endswith(f'"{pins.DBT}" build --select tag:scenario_lake --target lake') and cmd.count("--target") == 1
    assert {k: v for k, v in serve.kw.items() if k not in ("env", "trigger_rule", "inlets", "outlets")} == {
        k: v for k, v in pins.dbt_task("serve", "build --select tag:scenario_lake", 15, target="lake").items() if k not in ("env", "task_id")}
    assert serve.kw["trigger_rule"] == "none_failed_min_one_success" and serve.kw["pool"] == pins.POOL and _gaps(serve, pins) == ()
    # the DSN is read from its file inside the task's shell, before dbt starts; the warehouse's lock and password are not the lake's
    assert 'PWF="/srv/secrets/pub_runner.dsn"' in cmd and "export DBT_ENV_SECRET_PUB_DSN_RUNNER" in cmd and "set +x" in cmd
    assert cmd.index("PWF=") < cmd.index('dbt" deps') and "dt.db.lock" not in cmd and "DBT_ENV_SECRET_PASSWORD" not in cmd
    assert env["DBT_ENV_SECRET_PUB_DSN_RUNNER"] == "" and env["PGDT_SCENARIO_RUN_ID"] == "{{ params.run_id }}"
    assert env["PGDT_SCENARIO_KPI_SNAPSHOT"] == "{{ ti.xcom_pull(task_ids='kpi_snapshot') or '' }}" and env["PGOPTIONS"] == ""
    assert {"DBT_ENV_SECRET_PUB_DSN_RUNNER", "PGDT_SCENARIO_RUN_ID", "PGDT_SCENARIO_KPI_SNAPSHOT"} <= set(env["WSLENV"].split(":"))
    for name, t in tasks.items():                         # no DSN in any command or environment literal: the file's path at most
        for text in [t.kw.get("bash_command", "")] + [str(v) for v in (t.kw.get("env") or {}).values()]:
            assert "postgresql://" not in text and "user=" not in text and "password=" not in text, name


def test_the_dbt_task_builds_the_lake_target_and_nothing_else_and_the_prod_target_as_before(monkeypatch):
    _, pins = _load(monkeypatch)
    assert pins.dbt_task("t", "build", 1) == pins.dbt_task("t", "build", 1, target="prod")
    assert "dt.db.lock" in pins.dbt_task("t", "build", 1)["bash_command"]
    for kw in ({"target": "dev"}, {"target": "lake", "read_only": True}, {"target": "lake", "scheduled": "build"}):
        with pytest.raises(ValueError):
            pins.dbt_task("t", "build", 1, **kw)
    monkeypatch.setattr(pins, "DBT_SECRETS", {**pins.DBT_SECRETS, "lake": ("PGDT_PUB_DSN_RUNNER_FILE", "", "")})
    assert "PGDT_PUB_DSN_RUNNER_FILE is not set" in pins.dbt_task("t", "build", 1, target="lake")["bash_command"]


def test_each_step_runs_its_function_of_the_job_with_the_run_id_from_the_environment(monkeypatch):
    tasks, pins = _load(monkeypatch)
    for name in ("plan", "run_area", "kpi_snapshot", "succeed", "fail"):
        cmd = tasks[name].kw["bash_command"]
        assert f"from pddt_scenarios.job import {name}_main; sys.exit({name}_main())" in cmd, name
        assert cmd.startswith(f'cd "{pins.REPO}"') and '--run-id "$PGDT_SCENARIO_RUN_ID"' in cmd, name
        assert "{{" not in cmd, name                       # no template in the shell source: the param reaches the command as a variable only
    assert tasks["run_area"].kw["bash_command"].endswith('--run-id "$PGDT_SCENARIO_RUN_ID" --area "$PGDT_SCENARIO_AREA"')
    for name in ("plan", "kpi_snapshot", "succeed", "fail"):
        env = tasks[name].kw["env"]
        assert env["PGDT_SCENARIO_RUN_ID"] == "{{ params.run_id }}" and env["PGDT_SCENARIO_AREA"] == ""
        assert env["PGDT_PUB_DSN_RUNNER_FILE"] == "/srv/secrets/pub_runner.dsn"     # the path from the host setting, never a DSN
        assert {"PGDT_SCENARIO_RUN_ID", "PGDT_SCENARIO_AREA", "PGDT_PUB_DSN_RUNNER_FILE"} <= set(env["WSLENV"].split(":"))


def test_run_area_is_mapped_over_one_environment_per_area_one_at_a_time(monkeypatch):
    tasks, pins = _load(monkeypatch)
    run_area = tasks["run_area"]
    assert isinstance(run_area, _Bash) and run_area.mapped == ("env",)
    assert run_area.kw["max_active_tis_per_dagrun"] == 1
    assert run_area.kw["skip_on_exit_code"] == 99
    assert _gaps(run_area, pins) == ()                    # held to the conventions through its partial arguments and a mapped environment
    # the areas task parses plan's last line and gives each area the pinned environment, the rendered run id and the area
    areas = tasks["areas"]
    assert set(areas.kw) == {"execution_timeout"}         # a TaskFlow task with a time limit, its owner from the DAG's default_args
    env = run_area.kw["env"]
    assert env["PGDT_SCENARIO_AREA"] == "stand-in-area" and env["PGDT_SCENARIO_RUN_ID"] == "{{ params.run_id }}"
    assert all(env[k] == pins.ENV[k] for k in ("DT_DB_CONTAINER", "DT_DSN", "ALLOW_DB_WRITE", "DT_DB_SUPERUSER", "PYTHONUTF8", "BASH_ENV"))


def test_the_areas_task_imports_nothing_of_the_repository_and_only_parses_json():
    source = DAG_FILE.read_text(encoding="utf-8")
    body = source[source.index("def areas("):source.index("run_kw =")]
    assert "import" not in body and "json.loads(planned)" in body


def test_the_areas_task_gives_one_environment_per_area_in_plans_order(monkeypatch):
    _load(monkeypatch)                                     # the stand-ins, then the DAG file once more as a module, to call its `areas`
    spec = importlib.util.spec_from_file_location("scenario_run_areas", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    planned = json.dumps(["chubu", "kanto", 'a"; rm -rf /'])
    envs = module.areas(_Out(module.plan, lambda: planned), UUID).resolve()
    # the area is a value of the environment, never shell source: the command quotes the variable
    assert [e["PGDT_SCENARIO_AREA"] for e in envs] == ["chubu", "kanto", 'a"; rm -rf /']
    assert all(e["PGDT_SCENARIO_RUN_ID"] == UUID and e["DT_DSN"] == "" for e in envs)
    assert module.areas(_Out(module.plan, lambda: "[]"), UUID).resolve() == []     # no station: nothing to map, run_area is skipped


def test_succeed_declares_the_two_result_tables_and_runs_when_no_area_failed(monkeypatch):
    tasks, _ = _load(monkeypatch)
    succeed = tasks["succeed"]
    assert succeed.kw["trigger_rule"] == "none_failed_min_one_success"     # a spec with no station: run_area is skipped, and the run still succeeds
    assert [(a.name, a.uri) for a in succeed.kw["outlets"] if a.uri.startswith("iceberg://")] == [
        ("scenario.scenario_result_hourly", "iceberg://scenario/scenario_result_hourly"),
        ("scenario.scenario_result_kpi", "iceberg://scenario/scenario_result_kpi"),
    ]
    # an event of an Iceberg result means a whole run: succeed and base_case_headroom alone write one
    assert all(not any(a.uri.startswith("iceberg://") for a in t.kw.get("outlets", ())) for name, t in tasks.items()
               if name not in ("succeed", "base_case_headroom"))


PUB = "postgres://pgdt_pub:5432/pgdt_pub"
ICEBERG = {"kpi": ("scenario.scenario_result_kpi", "iceberg://scenario/scenario_result_kpi"),
           "hourly": ("scenario.scenario_result_hourly", "iceberg://scenario/scenario_result_hourly")}


def _pub(*tables):
    return [(f"pgdt_pub.{t}", f"{PUB}/{t.replace('.', '/')}") for t in tables]


def test_each_task_declares_the_publication_database_tables_it_reads_and_writes(monkeypatch):
    """#2049: a served result traces in Marquez through serve and the Iceberg results to run_area and the published build it read."""
    tasks, _ = _load(monkeypatch)
    run = _pub("scenario.scenario_run")
    expected = {
        "plan": (run + _pub("metadata.build_info"), run),     # PubBaseCaseSource.build: the base case's published build
        "run_area": (_pub("pub.station_series", "pub.station", "metadata.build_info"), []),
        "base_case_headroom": (_pub("metadata.build_info", "metadata.build_definition", "pub.station", "pub_internal.station_internal",
                                    "pub.station_series"),
                               [("scenario.base_case_headroom", "iceberg://scenario/base_case_headroom")]),
        "serve": ([ICEBERG["hourly"], ICEBERG["kpi"]], _pub("scenario.scenario_result_kpi", "scenario.scenario_result_hourly")),
        "succeed": ([], run + [ICEBERG["hourly"], ICEBERG["kpi"]]),
        "fail": ([], run),
        "tier": ([], []), "areas": ([], []), "kpi_snapshot": ([], []), "maintain_lake": ([], []),
    }
    found = {name: ([(a.name, a.uri) for a in t.kw.get("inlets", ())], [(a.name, a.uri) for a in t.kw.get("outlets", ())])
             for name, t in tasks.items()}
    assert found == expected


def test_fail_runs_when_any_step_failed(monkeypatch):
    tasks, _ = _load(monkeypatch)
    assert tasks["fail"].kw["trigger_rule"] == "one_failed" and tasks["kpi_snapshot"].kw["trigger_rule"] == "none_failed_min_one_success"
    assert "trigger_rule" not in tasks["plan"].kw and "trigger_rule" not in tasks["run_area"].kw


def test_every_task_has_its_time_limit(monkeypatch):
    tasks, _ = _load(monkeypatch)
    minutes = {name: t.kw["execution_timeout"] for name, t in tasks.items()}
    assert minutes == {name: datetime.timedelta(minutes=m) for name, m in
                       {"tier": 2, "base_case_headroom": 30, "plan": 15, "areas": 2, "run_area": 60, "kpi_snapshot": 5, "serve": 15, "succeed": 5, "fail": 5,
                        "maintain_lake": 10}.items()}


def test_the_readme_lists_the_dag():
    readme = (ORCH / "README.md").read_text(encoding="utf-8")
    assert "scenario_run.py" in readme
