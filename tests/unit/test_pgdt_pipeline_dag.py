"""The pgdt_pipeline DAG (orchestration/dags/pgdt_pipeline.py, convergence lane D), without Airflow.

CI has no Airflow, so the DAG file is loaded against small stand-ins for the names it imports, and the tasks it builds are inspected: the order, the
commands (the runbook's own, in the runbook's order), the param that skips the estimate, the run of pgdt_dbt, the environment and how each task is
judged, the claims accounts rendered from the new figures before the contracts compare them, the hand-back as the run's teardown and the
watcher after every task, so that a red task, the hand-back included, makes the run red, and the daily schedule, whose longest path ends long before the next night's DAGs. The estimate, a writing task, the
render and the hand-back are also run in bash against a stand-in Python and a throwaway git repository.
"""
import importlib.util
import itertools
import os
import pathlib
import re
import shutil
import subprocess
import sys
import types

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
DAG_FILE = REPO / "orchestration" / "dags" / "pgdt_pipeline.py"
ORDER = ["station_levels", "estimate", "sync_canonical", "publish_capture", "pgdt_dbt", "monthly_blend", "key_numbers", "claims_accounts",
         "check_contracts", "hand_back"]
LEVELS = "-m dt.training.p0_phantom_lf"      # station_levels runs a module, as a new task must (test_dag_files.py)
SCRIPTS = {                                   # RUNBOOK.md, "The pipeline": each step's command
    "estimate": "pipelines/persist_stage2_fy2024.py",
    "sync_canonical": "pipelines/sync_canonical.py",
    "publish_capture": "dt/validate/publish_capture.py",
    "monthly_blend": "dt/validate/stage2_monthly_blend.py",
    "key_numbers": "dt/publish/gen_key_numbers.py",
    "claims_accounts": "dt/publish/claims_check.py",
    "check_contracts": "governance/check_contracts.py",
}
WRITERS = ("estimate", "sync_canonical", "publish_capture")
STAND_IN_DSN_FILE = "/srv/secrets/pub_api_ro_dsn.txt"         # the host setting PGDT_PUB_DSN_RO_FILE, a path no host has
STAND_IN_ENGINE_DSN_FILE = "/srv/secrets/pgdt_engine.dsn"     # the host setting PGDT_ENGINE_DSN_FILE, a path no host has
DSN_LIKE = re.compile(r"postgres(ql)?://|\b(host|port|dbname|user|password)=", re.I)


class _Task:
    made: list = []
    edges: list = []

    def __init__(self, task_id, **kw):
        self.task_id = task_id
        self.kw = kw
        self.kind = type(self).__name__
        self.trigger_rule = kw.get("trigger_rule", "all_success")
        self.is_setup = self.is_teardown = self.on_failure_fail_dagrun = False
        _Task.made.append(self)

    def __rshift__(self, other):
        _Task.edges.append((self.task_id, other.task_id))
        return other

    def __rrshift__(self, others):                  # [a, b] >> self
        _Task.edges.extend((o.task_id, self.task_id) for o in others)
        return self

    def as_teardown(self, *, setups=None, on_failure_fail_dagrun=None):
        """What Airflow 3.3.1's as_teardown does (task-sdk, definitions/_internal/abstractoperator.py): mark, set the rule, wire each setup upstream."""
        self.is_teardown = True
        self.trigger_rule = "all_done_setup_success"
        if on_failure_fail_dagrun is not None:
            self.on_failure_fail_dagrun = on_failure_fail_dagrun
        for s in ([setups] if isinstance(setups, _Task) else setups or []):
            s.is_setup = True
            s >> self
        return self


class BashOperator(_Task):
    """The stand-in for airflow.providers.standard.operators.bash.BashOperator."""


class TriggerDagRunOperator(_Task):
    """The stand-in for airflow.providers.standard.operators.trigger_dagrun.TriggerDagRunOperator."""


class _Param:
    def __init__(self, default, **kw):
        self.default = default
        self.kw = kw


class _Dag:
    seen: dict = {}

    def __init__(self, **kw):
        _Dag.seen = kw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _load(monkeypatch, path=DAG_FILE):
    """A DAG file of orchestration/dags loaded against the stand-ins: (module, {task id: task}); _Dag.seen holds its DAG(...) arguments."""
    stubs = {
        "airflow": {},
        "airflow.providers": {},
        "airflow.providers.standard": {},
        "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": BashOperator},
        "airflow.providers.standard.operators.trigger_dagrun": {"TriggerDagRunOperator": TriggerDagRunOperator},
        "airflow.sdk": {"DAG": _Dag, "Param": _Param, "Asset": lambda name, uri: types.SimpleNamespace(name=name, uri=uri)},
        "pendulum": {"datetime": lambda *a, **k: (a, k)},
    }
    for name, attrs in stubs.items():
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "pgdt_pins", raising=False)    # the pins are read from the environment at import
    _Task.made, _Task.edges = [], []
    spec = importlib.util.spec_from_file_location(f"{path.stem}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, {t.task_id: t for t in _Task.made}


@pytest.fixture(autouse=True)
def _state_dir_stand_in(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    monkeypatch.setenv("PGDT_PUB_DSN_RO_FILE", STAND_IN_DSN_FILE)
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", STAND_IN_ENGINE_DSN_FILE)
    (tmp_path / "landing").mkdir()
    monkeypatch.setenv("PGDT_CHECK_LANDING_DIR", (tmp_path / "landing").as_posix())    # the landing folder of check results
    for name in ("PGDT_REPO", "PGDT_PYTHON", "PGDT_PUB_DSN_RO"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def dag(monkeypatch):
    return _load(monkeypatch)


def test_the_tasks_run_in_the_runbooks_order_one_after_another(dag):
    _, tasks = dag
    assert list(tasks) == [*ORDER, "watcher"]
    chain = [e for e in _Task.edges if e[1] != "watcher"]
    assert chain == list(itertools.pairwise(ORDER))                                     # the chain alone: no task moves the clone (#1057)
    assert not any("sync_clone" in str(t.kw.get("bash_command", "")) for t in tasks.values())


def test_each_task_runs_the_runbooks_command_and_the_runbook_lists_them_in_the_same_order(dag):
    module, tasks = dag
    for task_id, script in SCRIPTS.items():
        assert f'"{module.PYTHON}" {script}' in tasks[task_id].kw["bash_command"], task_id
    block = re.search(r"^## The pipeline\n.*?```bash\n(.*?)```", (REPO / "RUNBOOK.md").read_text(encoding="utf-8"), re.S | re.M).group(1)
    listed = re.findall(r"python ([\w/]+\.py)", block)
    assert listed == list(SCRIPTS.values())                       # the fallback commands are the DAG's, in its order
    assert f'"{module.PYTHON}" {LEVELS}' in tasks["station_levels"].kw["bash_command"]
    assert block.index(f"python {LEVELS}") < block.index(SCRIPTS["estimate"])       # the level file first, in the fallback too
    dbt_line = block.index("pgdt_dbt")
    assert block.index("publish_capture.py") < dbt_line < block.index("stage2_monthly_blend.py")


def test_the_claims_accounts_are_rendered_after_the_figures_and_before_the_contracts(dag):
    """The run of 2026-11-28 ended red at check_contracts alone: key_numbers wrote a new docs/key_numbers.json, and the claims test found the
    validation account still rendered from the old one. claims_accounts re-renders it in between, with the check's own render(), no database;
    the claims test itself runs in the hand-back pull request's unit job."""
    module, tasks = dag
    assert ORDER.index("key_numbers") + 1 == ORDER.index("claims_accounts") == ORDER.index("check_contracts") - 1
    assert ("key_numbers", "claims_accounts") in _Task.edges and ("claims_accounts", "check_contracts") in _Task.edges
    cmd = tasks["claims_accounts"].kw["bash_command"]
    assert f'"{module.PYTHON}" dt/publish/claims_check.py --render' in cmd and "--check" not in cmd
    assert "dt.db.lock" not in cmd and "PGDT_PUB_DSN_RO" not in cmd and tasks["claims_accounts"].trigger_rule == "all_success"
    cli = (REPO / "dt" / "publish" / "claims_check.py").read_text(encoding="utf-8")
    assert '"--render"' in cli and "write_accounts(a.claims, kn)" in cli                       # the flag writes through write_accounts, which calls render()


def _night(monkeypatch, name):
    """A DAG of orchestration/dags as its code builds it: (start, in minutes after midnight Tokyo time, of its daily schedule; its longest path
    in minutes, the largest sum of task limits along its edges; the module; the DAG(...) arguments)."""
    module, tasks = _load(monkeypatch, REPO / "orchestration" / "dags" / f"{name}.py")
    seen = _Dag.seen
    assert seen["start_date"][1] == {"tz": "Asia/Tokyo"}, name                          # the cron reads in Tokyo time
    m = re.fullmatch(r"(\d+) (\d+) \* \* \*", seen["schedule"])
    assert m, f"{name} does not run once a day: {seen['schedule']!r}"
    limit = {t: int(task.kw["execution_timeout"].total_seconds()) // 60 for t, task in tasks.items()}
    ends = {}

    def end(t):                                                                         # the latest end of t: its limit after its latest upstream end
        if t not in ends:
            ends[t] = limit[t] + max((end(a) for a, b in _Task.edges if b == t), default=0)
        return ends[t]

    return int(m.group(2)) * 60 + int(m.group(1)), max(map(end, tasks)), module, seen


def _clock(minutes):
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def test_it_runs_daily_after_pgdt_verify_can_have_ended_and_ends_before_the_next_nights_dags(monkeypatch):
    check_results, _, _, _ = _night(monkeypatch, "pgdt_check_results")
    verify, verify_longest, _, _ = _night(monkeypatch, "pgdt_verify")
    start, longest, module, seen = _night(monkeypatch, "pgdt_pipeline")
    assert seen["dag_id"] == "pgdt_pipeline" == module.DAG_ID
    assert seen["schedule"] == "0 7 * * *" == module.SCHEDULE                           # the form pgdt_check_results and pgdt_verify use
    assert seen["catchup"] is False and seen["max_active_runs"] == 1
    assert check_results < verify
    assert verify + verify_longest <= start                                             # pgdt_verify's latest end, at or before this start
    assert start + longest + 15 <= 24 * 60 + check_results                              # ends 15 minutes before the next 04:00 run at the latest
    for said in (f"{verify_longest} minutes", _clock(verify + verify_longest), f"{longest} minutes", _clock(start + longest)):
        assert said in module.__doc__, said                                             # the docstring's "Why 07:00" says what the code does


def test_the_estimate_is_a_param_that_defaults_to_skipped(dag):
    module, tasks = dag
    param = _Dag.seen["params"]["estimate"]
    assert param.default is False and param.kw["type"] == "boolean" and "restore point" in param.kw["description"]
    assert tasks["estimate"].kw["skip_on_exit_code"] == module.SKIPPED == 99
    assert tasks["sync_canonical"].kw["trigger_rule"] == "none_failed"     # runs after a skipped estimate, never after a failed one
    for task_id in ["station_levels", "estimate", *ORDER[ORDER.index("sync_canonical") + 1:-1]]:
        assert tasks[task_id].trigger_rule == "all_success", task_id


def test_the_level_file_is_built_before_the_estimate_and_skipped_with_it(dag):
    """#846: the estimate's level file is not tracked, so the run builds it on its own host, before the estimate reads it."""
    module, tasks = dag
    assert ORDER[0] == "station_levels" and ("station_levels", "estimate") in _Task.edges
    assert [b for a, b in _Task.edges if a == "station_levels"] == ["estimate", "watcher"]   # nothing bypasses it on the way to the estimate
    assert [a for a, b in _Task.edges if b == "estimate"] == ["station_levels"]
    t = tasks["station_levels"]
    assert t.kw["skip_on_exit_code"] == module.SKIPPED and t.trigger_rule == "all_success"   # a red build stops the estimate
    cmd = t.kw["bash_command"]
    assert cmd.index(f"exit {module.SKIPPED}") < cmd.index(LEVELS) and "--check" not in cmd
    assert '"artifacts/out/station_levels_v6.csv"' in (REPO / "pipelines" / "persist_stage2_fy2024.py").read_text(encoding="utf-8")
    assert (REPO / "dt" / "training" / "p0_phantom_lf.py").is_file() and (REPO / "dt" / "training" / "__init__.py").is_file()   # -m finds it


def test_the_hand_back_is_the_runs_teardown_and_no_task_runs_after_a_failure_as_all_done(dag):
    _, tasks = dag
    hand_back = tasks["hand_back"]
    assert hand_back.is_teardown and hand_back.trigger_rule == "all_done_setup_success" and hand_back.on_failure_fail_dagrun is False
    assert [t.task_id for t in tasks.values() if t.is_setup] == []                # a teardown with no setup: it runs once every task has ended
    assert [t.task_id for t in tasks.values() if t.is_teardown] == ["hand_back"]
    for t in tasks.values():                      # a task that runs after a failure and is a leaf decides the run's state: the masking of the first run
        assert t.trigger_rule != "all_done" and t.kw.get("trigger_rule") != "all_done", t.task_id


def _effective_leaves(tasks):
    """The leaves Airflow 3.3.1 judges a run by (airflow-core, models/dagrun.py, DagRun._tis_for_dagrun_state), transcribed: a teardown is left
    out unless on_failure_fail_dagrun, and a task whose only downstream tasks are left out is a leaf."""
    down = {t: [b for a, b in _Task.edges if a == t] for t in tasks}

    def ignorable(task):
        return task.is_teardown and not task.on_failure_fail_dagrun

    return {t for t, task in tasks.items() if all(ignorable(tasks[d]) for d in down[t]) and not ignorable(task)}


def test_the_watcher_is_a_one_failed_leaf_downstream_of_every_task(dag):
    """Airflow's watcher pattern ("Trigger Rules"; the house precedent is the `fail` task of estimate_run and scenario_run)."""
    _, tasks = dag
    w = tasks["watcher"]
    assert w.trigger_rule == "one_failed" and not w.is_teardown and not w.is_setup and w.kind == "BashOperator"
    assert sorted(a for a, b in _Task.edges if b == "watcher") == sorted(ORDER)       # hand_back included, each directly
    assert [b for a, b in _Task.edges if a == "watcher"] == []
    assert "exit 1" in w.kw["bash_command"] and w.kw["skip_on_exit_code"] is None and "retries" not in w.kw


def test_the_run_is_judged_by_the_watcher(dag):
    _, tasks = dag
    assert _effective_leaves(tasks) == {"watcher"}           # check_contracts and the teardown hand_back are upstream of it, so not leaves


def _one_failed(upstream_states):
    """Airflow 3.3.1's one_failed for a task (airflow-core, ti_deps/deps/trigger_rule_dep.py, TriggerRuleDep, TriggerRule.ONE_FAILED),
    transcribed: it runs as soon as a direct upstream task is failed or upstream_failed, whether a teardown or not; once every upstream task
    is done with none of those, it is skipped."""
    return "run" if {"failed", "upstream_failed"} & set(upstream_states) else "skipped"


def _run_state(leaf_states):
    """Airflow 3.3.1's state of a finished run (airflow-core, models/dagrun.py, DagRun.update_state over _tis_for_dagrun_state), transcribed:
    failed when a judged leaf is failed or upstream_failed, success when every judged leaf is success or skipped."""
    if {"failed", "upstream_failed"} & set(leaf_states):
        return "failed"
    assert set(leaf_states) <= {"success", "skipped"}, leaf_states
    return "success"


@pytest.mark.parametrize("red, skipped, expected", [
    ((), (), "success"),                                                   # all green: the watcher is skipped
    ((), ("station_levels", "estimate"), "success"),                       # the scheduled run: a skipped estimate is not a failure
    (("hand_back",), (), "failed"),                                        # the gap this closes: a red hand_back alone
    (("check_contracts",), (), "failed"),                                  # a green hand_back does not mask a red check_contracts
    (("check_contracts", "hand_back"), (), "failed"),
])
def test_a_red_task_hand_back_included_makes_the_run_red_and_a_skipped_estimate_does_not(dag, red, skipped, expected):
    _, tasks = dag
    states = {t: "failed" if t in red else "skipped" if t in skipped else "success" for t in ORDER}
    upstream = [states[a] for a, b in _Task.edges if b == "watcher"]
    # the watcher runs its body, which exits 1, when one_failed fires
    states["watcher"] = "failed" if _one_failed(upstream) == "run" else "skipped"
    assert _run_state([states[t] for t in _effective_leaves(tasks)]) == expected


def test_pgdt_dbt_is_triggered_as_a_manual_run_and_waited_for(dag):
    module, tasks = dag
    t = tasks["pgdt_dbt"]
    assert t.kind == "TriggerDagRunOperator"
    assert t.kw["trigger_dag_id"] == "pgdt_dbt" and t.kw["wait_for_completion"] is True
    assert t.kw["allowed_states"] == ["success"] and t.kw["failed_states"] == ["failed"] and t.kw["reset_dag_run"] is True
    assert t.kw["trigger_run_id"].startswith("manual__") and "{{ run_id }}" in t.kw["trigger_run_id"]
    dbt = (REPO / "orchestration" / "dags" / "pgdt_dbt.py").read_text(encoding="utf-8")
    pins = (REPO / "orchestration" / "pgdt_pins.py").read_text(encoding="utf-8")
    assert 'dag_id="pgdt_dbt"' in dbt and "scheduled=" in dbt and "manual__*) manual=1" in pins     # what pgdt_dbt reads as a manual run: the whole project
    assert t.kw["execution_timeout"].total_seconds() > 35 * 60                  # pgdt_dbt's four task limits add up to 35 minutes


def test_the_targets_are_pinned_and_only_the_estimate_is_given_the_write_opt_in(dag, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setenv("DT_DSN", "host=localhost port=15432")
    module, tasks = _load(monkeypatch)
    writes = {"estimate": 1}
    for t in tasks.values():
        if t.kind == "TriggerDagRunOperator":
            continue
        merged = {**os.environ, **t.kw["env"]}                    # what append_env=True hands the task
        assert merged["ALLOW_DB_WRITE"] == "" and merged["DT_DSN"] == "" and merged["DT_DB_SUPERUSER"] == "", t.task_id
        assert merged["DT_DB_CONTAINER"] == "pgdt-db" and merged["PGDT_STATE_DIR"] == "/srv/pgdt_state", t.task_id
        assert "DT_PUB_CONTAINER" not in t.kw["env"] and "DT_PUB_CONTAINER" not in t.kw["env"]["WSLENV"].split(":"), t.task_id
        assert t.kw["append_env"] is True and t.kw["execution_timeout"].total_seconds() > 0, t.task_id
        if t.task_id not in ("station_levels", "estimate"):
            assert t.kw["skip_on_exit_code"] is None, t.task_id
        cmd = t.kw["bash_command"]
        assert cmd.count("ALLOW_DB_WRITE=1") == writes.get(t.task_id, 0), t.task_id
    cmd = tasks["estimate"].kw["bash_command"]
    assert f'ALLOW_DB_WRITE=1 "{module.PYTHON}" pipelines/persist_stage2_fy2024.py' in cmd
    cmd = tasks["hand_back"].kw["bash_command"]                  # the row goes to the landing folder; pgdt-prd loads it
    assert "load_check_results" not in cmd and "pgdt_pub" not in cmd and not hasattr(module, "LOADER")


def test_the_hand_back_row_is_the_producer_check_result_lists_and_is_expected_daily_from_this_dag(dag):
    from dt.publish import check_result as cr

    module, tasks = dag
    assert module.HAND_BACK_ROW == cr.HAND_BACK_PRODUCER and module.RESULTS_FLAG == cr.RESULTS_FLAG
    assert f"from dt.publish.check_result import write_hand_back; sys.exit(write_hand_back())' {cr.RESULTS_FLAG} " in tasks["hand_back"].kw["bash_command"]
    [entry] = [e for e in cr.expected() if e["check_id"] == cr.HAND_BACK_CHECK]
    assert (entry["subject"], entry["source"], entry["audience"]) == ("pipeline", "probe", "internal")
    assert (entry["expected_every"], entry["scheduled_by"]) == ("P1D", "pgdt_pipeline")


def test_a_task_that_writes_the_database_reads_the_lock_first(dag):
    module, tasks = dag
    for task_id in ORDER:
        cmd = tasks[task_id].kw.get("bash_command", "")
        if task_id in WRITERS:
            assert cmd.index("-m dt.db.lock --status") < cmd.index(SCRIPTS[task_id]), task_id
        else:
            assert "dt.db.lock" not in cmd, task_id


def test_an_override_into_windows_or_an_unset_state_dir_makes_every_task_refuse(monkeypatch):
    monkeypatch.setenv("PGDT_PYTHON", "/home/someone/bin/python.exe")
    module, tasks = _load(monkeypatch)
    assert module.REFUSED and list(tasks) == [*ORDER, "watcher"]
    for t in tasks.values():
        assert t.kind == "BashOperator" and "refusing to run" in t.kw["bash_command"], t.task_id      # pgdt_dbt is not triggered either
        assert not any(s in t.kw["bash_command"] for s in SCRIPTS.values()), t.task_id
    monkeypatch.delenv("PGDT_PYTHON")
    monkeypatch.delenv("PGDT_DAG_STATE_DIR")
    monkeypatch.setenv("PGDT_HOST_ENV", str(REPO / "no_such_host.env"))
    module, tasks = _load(monkeypatch)
    assert "PGDT_DAG_STATE_DIR" in module.REFUSED and all("refusing to run" in t.kw["bash_command"] for t in tasks.values())


# --- the publication database's DSN: read from a file by the key_numbers task alone ---------------------------------------------------

def test_only_key_numbers_reads_the_dsn_file_before_its_script_and_no_command_holds_a_dsn(dag):
    module, tasks = dag
    cmd = tasks["key_numbers"].kw["bash_command"]
    assert module.PUB_DSN_FILE == STAND_IN_DSN_FILE and not STAND_IN_DSN_FILE.startswith(REPO.as_posix())    # the host setting, outside the repository
    assert f'set +x; PWF="{STAND_IN_DSN_FILE}"; ' in cmd and "export PGDT_PUB_DSN_RO" in cmd
    assert cmd.index("set +x") < cmd.index("PWF=") < cmd.index("dt/publish/gen_key_numbers.py")            # read, untraced, before the script starts
    for t in tasks.values():
        other = t.kw.get("bash_command", "")
        assert not DSN_LIKE.search(other), t.task_id                                                       # only the path, never a value
        assert "echo $PGDT_PUB_DSN_RO" not in other and "printf" not in other, t.task_id
        if t.task_id != "key_numbers":
            assert STAND_IN_DSN_FILE not in other and "PWF" not in other and "PGDT_PUB_DSN_RO" not in other, t.task_id


def test_the_dsn_is_pinned_empty_so_an_inherited_value_is_not_used(dag, monkeypatch):
    monkeypatch.setenv("PGDT_PUB_DSN_RO", "host=elsewhere user=someone")
    module, tasks = _load(monkeypatch)
    assert "PGDT_PUB_DSN_RO" in module.PINNED
    for t in tasks.values():
        if t.kind == "TriggerDagRunOperator":
            continue
        merged = {**os.environ, **t.kw["env"]}                    # what append_env=True hands the task
        assert merged["PGDT_PUB_DSN_RO"] == "", t.task_id
        assert "PGDT_PUB_DSN_RO" in t.kw["env"]["WSLENV"].split(":"), t.task_id


def test_an_unset_dsn_setting_makes_key_numbers_alone_refuse_and_name_it(monkeypatch):
    monkeypatch.delenv("PGDT_PUB_DSN_RO_FILE")
    module, tasks = _load(monkeypatch)
    assert not module.REFUSED and module.PUB_DSN_FILE == ""
    cmd = tasks["key_numbers"].kw["bash_command"]
    assert "refusing to run" in cmd and "PGDT_PUB_DSN_RO_FILE" in cmd and "exit 1" in cmd
    assert cmd.index("exit 1") < cmd.index("dt/publish/gen_key_numbers.py")
    for task_id, t in tasks.items():
        if task_id != "key_numbers":
            assert "PGDT_PUB_DSN_RO_FILE" not in t.kw.get("bash_command", ""), task_id     # the other tasks do not need it


# --- the estimate's login: pgdt_engine over the DSN in a file (db/migrate_080, dt/db/client.py DSN_FILE_ROLES) ---------------------------

ROLE_PINS = ("DT_DB_ROLE", "PGDT_ENGINE_DSN_FILE")


def test_only_the_estimate_runs_as_pgdt_engine_and_every_task_pins_the_role_empty(dag, monkeypatch):
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_engine")                                    # inherited from whoever started Airflow: never used
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", STAND_IN_ENGINE_DSN_FILE)
    module, tasks = _load(monkeypatch)
    assert module.ENGINE_DSN_FILE == STAND_IN_ENGINE_DSN_FILE and not STAND_IN_ENGINE_DSN_FILE.startswith(REPO.as_posix())
    assert set(ROLE_PINS) <= set(module.PINNED)
    for t in tasks.values():
        if t.kind == "TriggerDagRunOperator":
            continue
        merged = {**os.environ, **t.kw["env"]}                    # what append_env=True hands the task
        for name in ROLE_PINS:
            assert merged[name] == "" and name in t.kw["env"]["WSLENV"].split(":"), (t.task_id, name)
        cmd = t.kw["bash_command"]
        assert cmd.count("DT_DB_ROLE=") == (1 if t.task_id in ("estimate", *PROJECTION_TASKS, *READ_TASKS) else 0), t.task_id
        if t.task_id != "estimate":
            assert "pgdt_engine" not in cmd and STAND_IN_ENGINE_DSN_FILE not in cmd, t.task_id
    cmd = tasks["estimate"].kw["bash_command"]
    assert (f'DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="{STAND_IN_ENGINE_DSN_FILE}" ALLOW_DB_WRITE=1 "{module.PYTHON}" '
            "pipelines/persist_stage2_fy2024.py") in cmd
    assert cmd.index("-m dt.db.lock --status") < cmd.index("DT_DB_ROLE=pgdt_engine")
    assert not DSN_LIKE.search(cmd)                                                    # the path alone; dt/db reads the file


# --- the canonical projection's login: pgdt_projection through docker exec (db/migrate_202612181600, decision 0083) ----------------------

PROJECTION_TASKS = ("sync_canonical", "publish_capture")


def test_exactly_the_two_projection_tasks_run_as_pgdt_projection_after_the_lock_check(dag):
    module, tasks = dag
    assert module.PROJECTION_ROLE == "pgdt_projection"
    as_projection = [t.task_id for t in tasks.values() if "DT_DB_ROLE=pgdt_projection" in t.kw.get("bash_command", "")]
    assert as_projection == list(PROJECTION_TASKS)
    for task_id in PROJECTION_TASKS:
        cmd = tasks[task_id].kw["bash_command"]
        assert cmd.count("DT_DB_ROLE=pgdt_projection") == 1 and f'DT_DB_ROLE=pgdt_projection "{module.PYTHON}" {SCRIPTS[task_id]}' in cmd
        assert cmd.index("-m dt.db.lock --status") < cmd.index("DT_DB_ROLE=pgdt_projection")       # the gate stays, as the pinned session
        assert "ALLOW_DB_WRITE=1" not in cmd and "DSN_FILE" not in cmd and tasks[task_id].kw["env"]["DT_DB_ROLE"] == ""
    from dt.db import client
    assert module.PROJECTION_ROLE in client.ROLES and module.PROJECTION_ROLE not in client.DSN_FILE_ROLES     # docker exec, no DSN file


@pytest.mark.parametrize("task_id", PROJECTION_TASKS)
def test_a_projection_task_runs_its_script_as_pgdt_projection_and_the_lock_check_as_the_pinned_session(monkeypatch, tmp_path, task_id):
    if BASH is None:
        pytest.skip("no POSIX bash on this host")
    stand_in = STAND_IN.replace('echo "ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*"', 'echo "DT_DB_ROLE=${{DT_DB_ROLE:-}} $*"')
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_ci_ro")                                    # the scheduler's environment: the task's pins win over it
    r, calls = _run(monkeypatch, tmp_path, task_id, stand_in=stand_in)
    assert r.returncode == 0, r.stderr
    assert calls == ["DT_DB_ROLE= -m dt.db.lock --status", f"DT_DB_ROLE=pgdt_projection {SCRIPTS[task_id]}"]


# --- the read layer's docker exec login: pgdt_ops_ro for the tasks that write no database (db/migrate_202612181620, #479 slice 3) ---------

READ_TASKS = ("monthly_blend", "key_numbers", "check_contracts")
READ_ARGS = {"key_numbers": " --fiscal-year current"}      # the current year: the nightly refresh never moves the published year


def test_exactly_the_read_tasks_run_as_pgdt_ops_ro_and_none_writes(dag):
    module, tasks = dag
    import pgdt_pins  # the one read-layer constant (#1363)
    assert pgdt_pins.READ_ROLE == "pgdt_ops_ro" and module.READ_ROLE is pgdt_pins.READ_ROLE
    as_read = [t.task_id for t in tasks.values() if "DT_DB_ROLE=pgdt_ops_ro" in t.kw.get("bash_command", "")]
    assert as_read == list(READ_TASKS)
    for task_id in READ_TASKS:
        cmd = tasks[task_id].kw["bash_command"]
        assert cmd.count("DT_DB_ROLE=pgdt_ops_ro") == 1 and f'DT_DB_ROLE=pgdt_ops_ro "{module.PYTHON}" {SCRIPTS[task_id]}' in cmd
        assert "dt.db.lock" not in cmd and "DSN_FILE" not in cmd and tasks[task_id].kw["env"]["DT_DB_ROLE"] == ""
    for t in tasks.values():                                                           # no task that sets the read login opts in to a write
        assert not ("DT_DB_ROLE=pgdt_ops_ro" in t.kw.get("bash_command", "") and "ALLOW_DB_WRITE=1" in t.kw["bash_command"]), t.task_id
    from dt.db import client
    assert pgdt_pins.READ_ROLE in client.ROLES and pgdt_pins.READ_ROLE not in client.DSN_FILE_ROLES     # docker exec, no DSN file
    doc = module.__doc__
    assert "`dt/validate/stage2_monthly_blend.py` as pgdt_ops_ro" in doc and "`governance/check_contracts.py` as pgdt_ops_ro" in doc
    assert "`dt/publish/gen_key_numbers.py --fiscal-year current` as pgdt_ops_ro" in doc and "publication database as `pub_api_ro`, as before" in doc


@pytest.mark.parametrize("task_id", READ_TASKS)
def test_a_read_task_runs_its_script_as_pgdt_ops_ro(monkeypatch, tmp_path, task_id):
    if BASH is None:
        pytest.skip("no POSIX bash on this host")
    stand_in = STAND_IN.replace('echo "ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*"', 'echo "DT_DB_ROLE=${{DT_DB_ROLE:-}} $*"')
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_ci_ro")                                    # the scheduler's environment: the task's pins win over it
    dsn = tmp_path / "dsn.txt"                                                         # key_numbers reads the pub_api_ro DSN file first
    dsn.write_bytes(b"x\n")
    monkeypatch.setenv("PGDT_PUB_DSN_RO_FILE", dsn.as_posix())
    r, calls = _run(monkeypatch, tmp_path, task_id, stand_in=stand_in)
    assert r.returncode == 0, r.stderr
    assert calls == [f"DT_DB_ROLE=pgdt_ops_ro {SCRIPTS[task_id]}{READ_ARGS.get(task_id, '')}"]


def test_an_unset_engine_setting_makes_the_estimate_alone_refuse_before_the_lock_and_name_it(monkeypatch):
    monkeypatch.delenv("PGDT_ENGINE_DSN_FILE")
    module, tasks = _load(monkeypatch)
    assert not module.REFUSED and module.ENGINE_DSN_FILE == ""
    cmd = tasks["estimate"].kw["bash_command"]
    assert "refusing to run" in cmd and "PGDT_ENGINE_DSN_FILE" in cmd and "exit 1" in cmd
    assert "dt.db.lock" not in cmd and "persist_stage2_fy2024.py" not in cmd
    assert cmd.index(f"exit {module.SKIPPED}") < cmd.index("refusing to run")       # a skipped estimate is still skipped
    for task_id, t in tasks.items():
        if task_id != "estimate":
            assert "PGDT_ENGINE_DSN_FILE" not in t.kw.get("bash_command", ""), task_id


def test_the_estimate_runs_persist_as_pgdt_engine_and_the_lock_check_as_the_pinned_session(monkeypatch, tmp_path):
    if BASH is None:
        pytest.skip("no POSIX bash on this host")
    # the stand-in Python of the run tests below, logging the role and its DSN-file setting as well
    ENGINE_STAND_IN = STAND_IN.replace(
        'echo "ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*"',
        'echo "DT_DB_ROLE=${{DT_DB_ROLE:-}} PGDT_ENGINE_DSN_FILE=${{PGDT_ENGINE_DSN_FILE:-}} ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*"')
    assert ENGINE_STAND_IN != STAND_IN
    module, _ = _load(monkeypatch)                                                    # the setting, as the DAG file read it when parsed
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_ci_ro")                                    # the scheduler's environment: the task's pins win over it
    r, calls = _run(monkeypatch, tmp_path, "estimate", estimate=True, stand_in=ENGINE_STAND_IN)
    assert r.returncode == 0 and module.ENGINE_DSN_FILE == STAND_IN_ENGINE_DSN_FILE, r.stderr
    assert calls == ["DT_DB_ROLE= PGDT_ENGINE_DSN_FILE= ALLOW_DB_WRITE= -m dt.db.lock --status",
                     f"DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE={STAND_IN_ENGINE_DSN_FILE} ALLOW_DB_WRITE=1 pipelines/persist_stage2_fy2024.py"]
    monkeypatch.delenv("PGDT_ENGINE_DSN_FILE")
    r, calls = _run(monkeypatch, tmp_path, "estimate", estimate=True, stand_in=ENGINE_STAND_IN)
    assert r.returncode == 1 and "PGDT_ENGINE_DSN_FILE" in r.stderr and "is not set" in r.stderr and calls == []
    r, calls = _run(monkeypatch, tmp_path, "estimate", stand_in=ENGINE_STAND_IN)
    assert r.returncode == 99 and calls == [], r.stderr                               # estimate false: skipped as before


# --- the run's ids: the DAG run id and the OpenLineage run id, the estimate's alone (decision 0082 point 2, #1241) --------------------------------

HOSTILE = """it's "moved"; $(touch pwned) `touch pwned2`; echo injected ${HOME} \\"""     # a manual run id is free text


def test_the_estimate_is_given_the_dag_run_id_and_the_openlineage_run_id_in_its_env(dag):
    module, tasks = dag
    env = tasks["estimate"].kw["env"]
    assert env["PGDT_DAG_RUN_ID"] == "{{ run_id }}"
    assert "macros.OpenLineageProviderPlugin.lineage_run_id(task_instance)" in env["PGDT_LINEAGE_RUN_ID"]
    cmd = tasks["estimate"].kw["bash_command"]
    assert "{{ run_id }}" not in cmd and "lineage_run_id" not in cmd and "PGDT_DAG_RUN_ID" not in cmd    # the env, never the command


def test_the_ids_render_and_the_lineage_id_is_empty_where_the_provider_is_off(dag):
    jinja2 = pytest.importorskip("jinja2")
    _, tasks = dag
    env = tasks["estimate"].kw["env"]
    plugin = types.SimpleNamespace(lineage_run_id=lambda ti: f"lineage-of-{ti}")
    on = {k: jinja2.Template(v).render(run_id="manual__x", task_instance="ti", macros=types.SimpleNamespace(OpenLineageProviderPlugin=plugin))
          for k, v in env.items()}
    assert on["PGDT_DAG_RUN_ID"] == "manual__x" and on["PGDT_LINEAGE_RUN_ID"] == "lineage-of-ti"
    off = jinja2.Template(env["PGDT_LINEAGE_RUN_ID"]).render(task_instance="ti", macros=types.SimpleNamespace())
    assert off == ""


def test_no_other_task_is_given_the_ids_and_a_hostile_run_id_never_reaches_the_shell_source(dag):
    _, tasks = dag
    for t in tasks.values():
        if t.kind == "TriggerDagRunOperator":
            continue
        if t.task_id != "estimate":
            assert "PGDT_DAG_RUN_ID" not in t.kw["env"] and "PGDT_LINEAGE_RUN_ID" not in t.kw["env"], t.task_id
    jinja2 = pytest.importorskip("jinja2")
    cmd = tasks["estimate"].kw["bash_command"]
    assert jinja2.Template(cmd).render(params={"estimate": True}, run_id=HOSTILE) == jinja2.Template(cmd).render(params={"estimate": True}, run_id="x")


def test_the_registration_reason_is_gone_with_the_registration(dag):
    module, tasks = dag
    assert "accept_input_change" not in _Dag.seen["params"] and "DT_ACCEPT_INPUT_CHANGE" not in module.PINNED
    assert not any("ACCEPT_INPUT_CHANGE" in t.kw.get("bash_command", "") for t in tasks.values())


def test_the_dag_is_in_the_airflow_runbook():
    text = (REPO / "docs" / "runbook" / "airflow_wsl.md").read_text(encoding="utf-8")
    assert "## Run `pgdt_pipeline`" in text and "airflow dags trigger pgdt_pipeline" in text


def _bash():
    if os.name == "nt":
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if os.path.exists(p):
                return p
        return None
    return shutil.which("bash")


BASH = _bash()
STAND_IN = """#!/usr/bin/env bash
# a stand-in for the Linux project Python: logs each call with its write opt-in; the lock's --status exits LOCK_RC, a script SCRIPT_RC
echo "ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*" >> "{log}"
if [ -n "${{SEEN:-}}" ]; then printf %s "${{PGDT_PUB_DSN_RO-<unset>}}" > "$SEEN"; fi
if [ "$1" = "-m" ] && [ "$2" = "dt.db.lock" ]; then exit "${{LOCK_RC:-0}}"; fi
while [ $# -gt 0 ]; do if [ "$1" = "--results-jsonl" ]; then echo '{{"row": 1}}' > "$2"; fi; shift; done
exit "${{SCRIPT_RC:-0}}"
"""


def _render(command, estimate):
    """What Airflow renders a templated field into: the bash command, or a value of the task's env."""
    jinja2 = pytest.importorskip("jinja2")
    return jinja2.Template(command).render(params={"estimate": estimate}, run_id="manual__test", task_instance="ti", macros=types.SimpleNamespace())


def _run(monkeypatch, tmp_path, task_id, estimate=False, state=None, stand_in=STAND_IN, **env):
    log = tmp_path / "calls.log"
    log.unlink(missing_ok=True)                                   # the calls of this run alone
    python = tmp_path / "python"
    python.write_text(stand_in.format(log=log.as_posix()), encoding="utf-8", newline="\n")
    python.chmod(0o755)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_PYTHON", python.as_posix())
    if state:
        monkeypatch.setenv("PGDT_DAG_STATE_DIR", state)
    module, tasks = _load(monkeypatch)
    assert not module.REFUSED
    task_env = {k: _render(v, estimate) for k, v in tasks[task_id].kw["env"].items()}          # env is a templated field too
    r = subprocess.run([BASH, "-c", _render(tasks[task_id].kw["bash_command"], estimate)], capture_output=True, text=True, timeout=60,
                       env={**os.environ, **task_env, **env})
    return r, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_estimate_is_skipped_by_default_and_run_with_the_opt_in_when_asked(monkeypatch, tmp_path):
    r, calls = _run(monkeypatch, tmp_path, "estimate")
    assert r.returncode == 99 and calls == [] and "estimate is false" in r.stdout, r.stderr      # skipped: nothing runs
    r, calls = _run(monkeypatch, tmp_path, "estimate", estimate=True)
    assert r.returncode == 0, r.stderr
    assert calls == ["ALLOW_DB_WRITE= -m dt.db.lock --status", "ALLOW_DB_WRITE=1 pipelines/persist_stage2_fy2024.py"]


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_level_file_is_skipped_by_default_and_built_without_the_write_opt_in_when_asked(monkeypatch, tmp_path):
    r, calls = _run(monkeypatch, tmp_path, "station_levels")
    assert r.returncode == 99 and calls == [] and "the level file is not rebuilt" in r.stdout, r.stderr
    r, calls = _run(monkeypatch, tmp_path, "station_levels", estimate=True)
    assert r.returncode == 0 and calls == [f"ALLOW_DB_WRITE= {LEVELS}"], r.stderr
    r, calls = _run(monkeypatch, tmp_path, "station_levels", estimate=True, SCRIPT_RC="1")
    assert r.returncode == 1 and calls == [f"ALLOW_DB_WRITE= {LEVELS}"]          # a failed build fails the task


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
@pytest.mark.parametrize("task_id", WRITERS)
def test_a_held_lock_stops_a_writing_task_before_its_script(monkeypatch, tmp_path, task_id):
    r, calls = _run(monkeypatch, tmp_path, task_id, estimate=True, LOCK_RC="1")
    assert r.returncode == 1 and "not FREE" in r.stderr
    assert calls == ["ALLOW_DB_WRITE= -m dt.db.lock --status"]


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_claims_accounts_task_runs_the_render_alone_and_a_failed_render_fails_it(monkeypatch, tmp_path):
    r, calls = _run(monkeypatch, tmp_path, "claims_accounts")
    assert r.returncode == 0 and calls == ["ALLOW_DB_WRITE= dt/publish/claims_check.py --render"], r.stderr
    r, _ = _run(monkeypatch, tmp_path, "claims_accounts", SCRIPT_RC="1")
    assert r.returncode == 1


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_a_failed_script_fails_its_task(monkeypatch, tmp_path):
    r, calls = _run(monkeypatch, tmp_path, "monthly_blend", SCRIPT_RC="3")
    assert r.returncode == 3 and calls == ["ALLOW_DB_WRITE= dt/validate/stage2_monthly_blend.py"]


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
# b"x\r": Git for Windows' sed drops a CR before an LF itself, so only a CR with no LF after it shows there that the reader strips it
@pytest.mark.parametrize("content", [b"x\r\n", b"x\r", b"\xef\xbb\xbfx\r\n", b"x\r\nsecond line\r\n"])
def test_key_numbers_reads_the_first_line_of_the_dsn_file_and_hands_it_to_the_script(monkeypatch, tmp_path, content):
    dsn = tmp_path / "dsn.txt"
    dsn.write_bytes(content)
    seen = tmp_path / "seen"
    monkeypatch.setenv("PGDT_PUB_DSN_RO_FILE", dsn.as_posix())
    r, calls = _run(monkeypatch, tmp_path, "key_numbers", SEEN=seen.as_posix(), PGDT_PUB_DSN_RO="POISON-FROM-THE-SCHEDULER")
    assert r.returncode == 0, r.stderr
    assert calls == ["ALLOW_DB_WRITE= dt/publish/gen_key_numbers.py --fiscal-year current"]   # the current year: the nightly refresh never moves the published year
    assert seen.read_bytes() == b"x"                                                    # exported, the BOM and CR/LF stripped
    assert "POISON" not in r.stdout + r.stderr


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
@pytest.mark.parametrize("content", [None, b"", b"\r\n", b"\xef\xbb\xbf\r\n"])
def test_a_missing_or_empty_dsn_file_stops_key_numbers_before_its_script(monkeypatch, tmp_path, content):
    dsn = tmp_path / "dsn.txt"
    if content is not None:
        dsn.write_bytes(content)
    seen = tmp_path / "seen"
    monkeypatch.setenv("PGDT_PUB_DSN_RO_FILE", dsn.as_posix())
    r, calls = _run(monkeypatch, tmp_path, "key_numbers", SEEN=seen.as_posix())
    said = "is missing or unreadable" if content is None else "is empty"
    assert r.returncode == 1 and f"the pub_api_ro DSN file {said}; refusing to run" in r.stderr, r.stderr
    assert calls == [] and not seen.exists()                                            # the script never ran


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_an_unset_dsn_setting_stops_key_numbers_at_run_time(monkeypatch, tmp_path):
    monkeypatch.delenv("PGDT_PUB_DSN_RO_FILE")
    r, calls = _run(monkeypatch, tmp_path, "key_numbers")
    assert r.returncode == 1 and "PGDT_PUB_DSN_RO_FILE is not set" in r.stderr and calls == []
    r, calls = _run(monkeypatch, tmp_path, "monthly_blend")                            # a task that does not need it runs
    assert r.returncode == 0 and calls == ["ALLOW_DB_WRITE= dt/validate/stage2_monthly_blend.py"], r.stderr


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
def test_the_hand_back_saves_the_clones_tracked_changes_and_restores_them(monkeypatch, tmp_path):
    clone = tmp_path / "clone"
    (clone / "docs" / "product" / "claims").mkdir(parents=True)
    _git(clone, "init", "-q")
    figures = clone / "docs" / "key_numbers.json"
    figures.write_text('{"stations": 1}\n', encoding="utf-8", newline="\n")
    account = clone / "docs" / "product" / "claims" / "x.md"
    account.write_text("1 station\n", encoding="utf-8", newline="\n")
    (clone / "untracked.log").write_text("kept\n", encoding="utf-8")
    _git(clone, "add", "docs/key_numbers.json", "docs/product/claims/x.md")
    _git(clone, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "base")
    state = (tmp_path / "state").as_posix()

    r, calls = _run(monkeypatch, clone, "hand_back", state=state)
    assert r.returncode == 0 and "nothing to hand back" in r.stdout, r.stderr
    assert not (tmp_path / "state" / "pgdt_pipeline").exists()
    assert _recorded(calls) == ("clean", "0", None)

    figures.write_text('{"stations": 2}\n', encoding="utf-8", newline="\n")
    account.write_text("2 stations\n", encoding="utf-8", newline="\n")             # what claims_accounts rewrites from the new figures
    r, calls = _run(monkeypatch, clone, "hand_back", state=state)
    assert r.returncode == 0, r.stderr
    patches = list((tmp_path / "state" / "pgdt_pipeline").glob("*.patch"))
    assert len(patches) == 1 and _recorded(calls) == ("kept", "2", f"pgdt_pipeline/{patches[0].name}")   # the patch named in the row
    saved = patches[0].read_text(encoding="utf-8") if len(patches) == 1 else ""
    assert '+{"stations": 2}' in saved and "+2 stations" in saved                  # the figures and the account they render, in one patch
    assert figures.read_text(encoding="utf-8") == '{"stations": 1}\n'             # back at the commit, so the next deploy can move the clone
    assert account.read_text(encoding="utf-8") == "1 station\n"
    assert (clone / "untracked.log").exists()                                     # only tracked files are restored


def _stamped_clone(tmp_path):
    """A throwaway clone whose figures carry the generation stamp, repeated by a claims account, as gen_key_numbers.py and the render write them."""
    clone = tmp_path / "clone"
    (clone / "docs" / "product" / "claims").mkdir(parents=True)
    _git(clone, "init", "-q")
    figures = clone / "docs" / "key_numbers.json"
    figures.write_text('{\n  "_provenance": {\n    "generated": "2026-11-28 20:23"\n  },\n  "stations": 1\n}', encoding="utf-8", newline="\n")
    account = clone / "docs" / "product" / "claims" / "x.md"
    account.write_text("1 station, generated 2026-11-28 20:23\n", encoding="utf-8", newline="\n")
    _git(clone, "add", "docs/key_numbers.json", "docs/product/claims/x.md")
    _git(clone, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "base")
    return clone, figures, account


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
def test_a_hand_back_of_the_generation_stamp_alone_writes_no_patch_and_restores_the_clone(monkeypatch, tmp_path):
    """The manual runs of 2026-11-30 and 2026-12-01 each handed back a patch of the stamp alone; a daily run would make one a day."""
    clone, figures, account = _stamped_clone(tmp_path)
    state = (tmp_path / "state").as_posix()
    base_figures, base_account = figures.read_text(encoding="utf-8"), account.read_text(encoding="utf-8")
    figures.write_text(base_figures.replace("2026-11-28 20:23", "2026-12-02 06:41"), encoding="utf-8", newline="\n")
    account.write_text(base_account.replace("2026-11-28 20:23", "2026-12-02 06:41"), encoding="utf-8", newline="\n")
    r, calls = _run(monkeypatch, clone, "hand_back", state=state)
    assert r.returncode == 0, r.stderr
    assert _recorded(calls) == ("stamp", "2", None)
    assert "generation stamp alone (2026-11-28 20:23 to 2026-12-02 06:41): no patch is written" in r.stdout
    assert "key_numbers.json" in r.stdout and "x.md" in r.stdout                   # the files it set aside, in the log
    assert not (tmp_path / "state" / "pgdt_pipeline").exists()
    assert figures.read_text(encoding="utf-8") == base_figures and account.read_text(encoding="utf-8") == base_account


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
@pytest.mark.parametrize("other", ["figure", "account", "untouched stamp"])
def test_a_hand_back_with_any_change_beside_the_stamp_writes_the_patch(monkeypatch, tmp_path, other):
    clone, figures, account = _stamped_clone(tmp_path)
    state = (tmp_path / "state").as_posix()
    new = "2026-11-28 20:23" if other == "untouched stamp" else "2026-12-02 06:41"
    text = figures.read_text(encoding="utf-8").replace("2026-11-28 20:23", new)
    figures.write_text(text.replace('"stations": 1', '"stations": 2') if other != "account" else text, encoding="utf-8", newline="\n")
    line = account.read_text(encoding="utf-8").replace("2026-11-28 20:23", new)
    account.write_text(line.replace("1 station", "2 stations") if other == "account" else line, encoding="utf-8", newline="\n")
    r, calls = _run(monkeypatch, clone, "hand_back", state=state)
    assert r.returncode == 0 and "stamp alone" not in r.stdout, r.stderr
    patches = list((tmp_path / "state" / "pgdt_pipeline").glob("*.patch"))
    assert len(patches) == 1 and ("+  \"stations\": 2" in patches[0].read_text(encoding="utf-8")) == (other != "account")
    changed = "1" if other == "untouched stamp" else "2"                         # with the stamp untouched, the account does not change
    assert _recorded(calls) == ("kept", changed, f"pgdt_pipeline/{patches[0].name}")
    assert _git_clean(clone)


def _recorded(calls):
    """(outcome, changed files, patch) of the hand-back's record, from the stand-in's log: the callable, with no write opt-in, writes the row with
    the run's id to a temporary name in the landing folder, which is then renamed to hand_back_<stamp>_<run id>.jsonl; no loader runs."""
    assert len(calls) == 1, calls
    [row] = calls
    assert row.startswith("ALLOW_DB_WRITE= -c import sys; from dt.publish.check_result import write_hand_back; ") and " --run-id manual__test " in row
    landing = pathlib.Path(os.environ["PGDT_CHECK_LANDING_DIR"])
    tmp = pathlib.Path(re.search(r"--results-jsonl (\S+) ", row).group(1))
    assert tmp.parent == landing and re.fullmatch(r"\.hand_back_\d{8}T\d{6}Z_manual__test\.jsonl\.tmp", tmp.name) and not tmp.exists()
    assert (landing / tmp.name[1:-len(".tmp")]).is_file()                         # renamed, never read half-written
    args = dict(re.findall(r"--(outcome|files|patch) (\S+)", row))
    return args.get("outcome"), args.get("files"), args.get("patch")


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
def test_a_hand_back_whose_check_result_is_not_recorded_is_red_after_it_saved_the_patch_and_restored_the_clone(monkeypatch, tmp_path):
    clone, figures, account = _stamped_clone(tmp_path)
    state = (tmp_path / "state").as_posix()
    figures.write_text(figures.read_text(encoding="utf-8").replace('"stations": 1', '"stations": 2'), encoding="utf-8", newline="\n")
    r, calls = _run(monkeypatch, clone, "hand_back", state=state, SCRIPT_RC="1")
    assert r.returncode == 1 and "the check result of the hand-back could not be recorded (exit 1)" in r.stderr
    assert len(calls) == 1 and "--outcome kept --files 1 --patch pgdt_pipeline/" in calls[0]
    assert list((tmp_path / "landing").iterdir()) == []                          # the row was not written, so nothing is left to load
    assert len(list((tmp_path / "state" / "pgdt_pipeline").glob("*.patch"))) == 1 and _git_clean(clone)


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
def test_an_unset_landing_folder_makes_the_hand_back_red_after_it_restored_the_clone(monkeypatch, tmp_path):
    clone, figures, _ = _stamped_clone(tmp_path)
    figures.write_text(figures.read_text(encoding="utf-8").replace('"stations": 1', '"stations": 2'), encoding="utf-8", newline="\n")
    monkeypatch.setenv("PGDT_CHECK_LANDING_DIR", "")
    monkeypatch.setenv("PGDT_HOST_ENV", str(REPO / "no_such_host.env"))
    r, calls = _run(monkeypatch, clone, "hand_back", state=(tmp_path / "state").as_posix())
    assert r.returncode == 1 and "PGDT_CHECK_LANDING_DIR" in r.stderr and calls == [] and _git_clean(clone)


# A stand-in that runs the row's callable in this interpreter.
REAL_ROW = """#!/usr/bin/env bash
echo "ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} $*" >> "{log}"
if [ "$1" = "-c" ]; then exec "$REAL_PYTHON" "$@"; fi
"""


@pytest.mark.skipif(BASH is None or shutil.which("git") is None, reason="needs bash and git")
def test_a_kept_patch_is_recorded_as_a_warning_that_names_the_patch_and_counts_the_changed_files(monkeypatch, tmp_path):
    from dt.publish import check_result as cr

    clone, figures, account = _stamped_clone(tmp_path)
    state = (tmp_path / "state").as_posix()
    figures.write_text(figures.read_text(encoding="utf-8").replace('"stations": 1', '"stations": 2'), encoding="utf-8", newline="\n")
    account.write_text("2 stations, generated 2026-11-28 20:23\n", encoding="utf-8", newline="\n")
    r, _ = _run(monkeypatch, clone, "hand_back", state=state, stand_in=REAL_ROW, REAL_PYTHON=sys.executable, PYTHONPATH=str(REPO))
    assert r.returncode == 0, r.stderr
    [patch] = (tmp_path / "state" / "pgdt_pipeline").glob("*.patch")
    [landed] = (tmp_path / "landing").iterdir()                                   # the one file pgdt-prd's intake loads
    assert landed.name.startswith("hand_back_") and landed.name.endswith("_manual__test.jsonl")
    [row] = cr.loads(landed.read_text(encoding="utf-8"))
    assert (row["check_id"], row["subject"], row["source"], row["status"], row["audience"]) == ("pipeline.hand_back", "pipeline", "probe", "warn", "internal")
    assert row["measured"] == "changed files: 2" and row["run_id"] == "manual__test"
    assert row["detail"].startswith(f"pgdt_pipeline/{patch.name} in the state folder holds changes main lacks")
    assert row["producer"].split("@")[0] == "pgdt_pipeline.hand_back"


def _git_clean(repo):
    return subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True,
                          check=True).stdout == ""
