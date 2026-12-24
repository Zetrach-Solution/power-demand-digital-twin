"""The pgdt_verify DAG (orchestration/dags/pgdt_verify.py, IWA-120), without Airflow.

CI has no Airflow, so the DAG file is loaded against small stand-ins for the three
names it imports, and the tasks it builds are inspected: the environment each task
gets, what it runs, and how it is judged.

The environment matters because BashOperator with append_env=True starts from the
environment of whoever started Airflow and lays the task's own `env` over it. Whatever
the DAG does not pin, the caller decides.
"""
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import types

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
DAG_FILE = REPO / "orchestration" / "dags" / "pgdt_verify.py"


class _Task:
    def __init__(self, task_id, **kw):
        self.task_id = task_id
        self.kw = kw
        _Task.made.append(self)

    def __rshift__(self, other):
        _Task.edges.append((self.task_id, other.task_id))
        return other


class _Dag:
    def __init__(self, **kw):
        self.kw = kw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _load(monkeypatch):
    stubs = {
        "airflow": {},
        "airflow.providers": {},
        "airflow.providers.standard": {},
        "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": _Task},
        "airflow.sdk": {"DAG": _Dag, "Asset": lambda name, uri: types.SimpleNamespace(name=name, uri=uri)},
        "pendulum": {"datetime": lambda *a, **k: None},
    }
    for name, attrs in stubs.items():
        mod = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(mod, k, v)
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "pgdt_pins", raising=False)    # the pins are read from the environment at import
    _Task.made, _Task.edges = [], []
    spec = importlib.util.spec_from_file_location("pgdt_verify_under_test", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, {t.task_id: t for t in _Task.made}


STAND_IN_STATE_DIR = "/srv/pgdt_state"     # the host setting PGDT_DAG_STATE_DIR in these tests; the host's own env file is never read (conftest.py)
STAND_IN_PASSWORD_FILE = "/srv/secrets/dbt.txt"     # the host setting PGDT_DBT_PASSWORD_FILE, which dbt_contracts reads


@pytest.fixture(autouse=True)
def _state_dir_stand_in(monkeypatch):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", STAND_IN_STATE_DIR)
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", STAND_IN_PASSWORD_FILE)


@pytest.fixture
def dag(monkeypatch):
    for name in ("PGDT_REPO", "PGDT_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    return _load(monkeypatch)


def _scripts(tasks):
    """The tasks that run a governance script; dbt_contracts, dbt_label_contracts and source_freshness run dbt's own environment, host_drift the
    installer's shell, dag_states a callable of dt, migration_state db/flyway/migrate.py."""
    return {k: t for k, t in tasks.items()
            if k not in ("dbt_contracts", "dbt_label_contracts", "source_freshness", "host_drift", "dag_states", "migration_state")}


def test_nine_tasks_with_dbt_s_contract_and_label_tests_source_freshness_and_the_host_dag_and_migration_drift_checks_beside_the_runner(dag):
    _, tasks = dag
    assert list(tasks) == ["check_contracts", "golden_check", "verify", "dbt_contracts", "dbt_label_contracts", "source_freshness", "host_drift",
                           "dag_states", "migration_state"]
    # dbt_contracts, dbt_label_contracts, source_freshness, host_drift, dag_states and migration_state beside them; no task moves the clone (#1057)
    assert _Task.edges == [("check_contracts", "golden_check"), ("golden_check", "verify")]
    assert not any("liveness_ping" in t.kw["bash_command"] for t in tasks.values())          # the run's state is the signal (decision 0086)


def test_host_drift_runs_the_installers_check_for_the_role_svc_judged_by_its_exit_code(dag):
    """#1390: the installer's --check, which changes nothing and exits 1 on any difference, daily; a red run opens an issue through the
    Airflow rule PgdtAirflowDagRunFailed (decision 0086), nothing of its own."""
    module, tasks = dag
    t = tasks["host_drift"]
    cmd = t.kw["bash_command"]
    assert cmd.startswith(f'cd "{module.REPO}" && ') and 'echo "checking $(git rev-parse' in cmd
    assert cmd.endswith(" && bash orchestration/host/install_user_env.sh --role svc --check")
    assert t.kw["execution_timeout"].total_seconds() == 15 * 60 and t.kw["skip_on_exit_code"] is None
    assert not any(t.task_id in edge for edge in _Task.edges)                                # no upstream, no downstream
    assert "DT_DB_ROLE=" not in cmd and "inlets" not in t.kw


def test_dag_states_reads_the_live_dags_against_git_beside_the_chain_and_never_pauses_or_unpauses(dag):
    """#1892: dt/publish/dag_states.py, in the Linux environment, judged by its exit code (red only when it cannot read); its gauges open the
    issues. No task of the DAG, and no line of the reader, pauses or unpauses a DAG."""
    module, tasks = dag
    t = tasks["dag_states"]
    cmd = t.kw["bash_command"]
    assert cmd.startswith(f'cd "{module.REPO}" && ') and 'echo "checking $(git rev-parse' in cmd
    assert cmd.endswith(f""" && "{module.PYTHON}" -c 'import sys; from dt.publish.dag_states import main; sys.exit(main())'""")
    assert t.kw["execution_timeout"].total_seconds() == 5 * 60 and t.kw["skip_on_exit_code"] is None
    assert not any(t.task_id in edge for edge in _Task.edges)
    assert "DT_DB_ROLE=" not in cmd and "inlets" not in t.kw
    reader = (REPO / "dt" / "publish" / "dag_states.py").read_text(encoding="utf-8")
    for text in [reader] + [t.kw["bash_command"] for t in tasks.values()]:
        assert not re.search(r"dags (un)?pause|PATCH|is_paused\s*[\"']?\s*:\s*(True|False)", text)


def test_migration_state_reports_each_targets_flyway_drift_beside_the_chain_through_the_release_launcher(dag):
    """#2061: migrate.py --report info for the warehouse, then pub, through the launcher text of governance/host_tasks.py (copied, not imported);
    judged by its exit code, red only for a fault of the pipeline. It never migrates, validates or baselines."""
    module, tasks = dag
    t = tasks["migration_state"]
    cmd = t.kw["bash_command"]
    launcher = "import sys; sys.path.insert(0, sys.argv.pop(1)); import migrate; sys.exit(migrate.main(sys.argv[1:]))"
    assert module.MIGRATE_LAUNCHER == launcher
    assert f'MIGRATE_LAUNCHER = "{launcher}"' in (REPO / "governance" / "host_tasks.py").read_text(encoding="utf-8")
    run = [f'"{module.PYTHON}" -I -c "{launcher}" db/flyway --target {target} --report info' for target in ("warehouse", "pub")]
    assert cmd.startswith(f'cd "{module.REPO}" && ') and cmd.endswith(f" && {{ {run[0]}; w=$?; {run[1]} && exit $w; }}")
    assert t.kw["execution_timeout"].total_seconds() == 5 * 60 and t.kw["skip_on_exit_code"] is None
    assert not any(t.task_id in edge for edge in _Task.edges)
    assert "DT_DB_ROLE=" not in cmd and "inlets" not in t.kw
    assert not re.search(r"\b(migrate|validate|baseline)$|--release", cmd.replace("import migrate", ""))


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a Linux bash")
@pytest.mark.parametrize(("warehouse", "pub", "want"), [(0, 0, 0), (1, 0, 1), (0, 1, 1), (1, 1, 1)])
def test_migration_state_runs_both_targets_and_is_red_when_either_fails(tmp_path, monkeypatch, warehouse, pub, want):
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    python = tmp_path / ".venv" / "bin" / "python"
    python.write_bytes(f'#!/bin/bash\necho "target $6"\n[ "$6" = warehouse ] && exit {warehouse}\nexit {pub}\n'.encode())
    python.chmod(0o755)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    _, tasks = _load(monkeypatch)
    t = tasks["migration_state"]
    r = subprocess.run(["bash", "-c", t.kw["bash_command"]], env={**os.environ, **t.kw["env"]}, capture_output=True, text=True, cwd=tmp_path)
    assert r.stdout.strip().splitlines()[-2:] == ["target warehouse", "target pub"], r.stdout + r.stderr
    assert r.returncode == want


def test_it_is_the_daily_heartbeat_at_0500_tokyo_time(monkeypatch):
    monkeypatch.delenv("PGDT_REPO", raising=False)
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    holder = {}
    orig = _Dag.__init__

    def keep(self, **kw):
        orig(self, **kw)
        holder["kw"] = kw
    monkeypatch.setattr(_Dag, "__init__", keep)
    module, _ = _load(monkeypatch)
    assert holder["kw"]["schedule"] == "0 5 * * *" == module.HEARTBEAT
    assert holder["kw"]["catchup"] is False and holder["kw"]["max_active_runs"] == 1


def test_the_target_is_pinned_and_nothing_can_unlock_writes(dag):
    _, tasks = dag
    for t in tasks.values():
        env = t.kw["env"]
        assert env["DT_DB_CONTAINER"] == "pgdt-db", t.task_id
        # empty, so a DSN or a write flag in the caller's environment is overridden
        assert env["DT_DSN"] == "", t.task_id
        assert env["ALLOW_DB_WRITE"] == "", t.task_id
        listed = env["WSLENV"].split(":")
        for name in ("DT_DB_CONTAINER", "DT_DSN", "ALLOW_DB_WRITE"):
            assert name in listed, (t.task_id, name)
        assert t.kw["append_env"] is True, t.task_id


def test_the_callers_environment_does_not_reach_the_pins(monkeypatch):
    monkeypatch.delenv("PGDT_REPO", raising=False)
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    monkeypatch.setenv("DT_DSN", "host=localhost port=15432 dbname=lab_database")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setenv("DT_DB_CONTAINER", "another_container")
    # a file bash would run before each task, where DT_DSN could be exported again
    monkeypatch.setenv("BASH_ENV", "/home/someone/.re_export_dsn.sh")
    _, tasks = _load(monkeypatch)
    for t in tasks.values():
        merged = {**os.environ, **t.kw["env"]}      # what append_env=True hands the task
        assert merged["DT_DSN"] == ""
        assert merged["ALLOW_DB_WRITE"] == ""
        assert merged["DT_DB_CONTAINER"] == "pgdt-db"
        assert merged["BASH_ENV"] == ""


_WINDOWS_DRIVE = "/mnt/" + "c"       # a Windows drive as WSL mounts it, assembled so that the hook no-host-path reads no path of this host


@pytest.mark.parametrize("var,value", [
    ("PGDT_REPO", f"{_WINDOWS_DRIVE}/work/power-grid-dt"),
    ("PGDT_PYTHON", f"{_WINDOWS_DRIVE}/work/power-grid-dt/.venv/Scripts/python.exe"),
    ("PGDT_PYTHON", "/home/someone/bin/python.exe"),
])
def test_an_override_into_windows_is_refused(monkeypatch, var, value):
    monkeypatch.delenv("PGDT_REPO", raising=False)
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    monkeypatch.setenv(var, value)
    module, tasks = _load(monkeypatch)
    assert module.REFUSED
    for t in tasks.values():
        cmd = t.kw["bash_command"]
        assert "refusing to run" in cmd and cmd.rstrip().endswith("exit 1"), t.task_id
        assert "governance/" not in cmd, t.task_id    # nothing is started
        assert t.kw["skip_on_exit_code"] is None, t.task_id


def test_a_linux_override_is_not_refused(monkeypatch):
    monkeypatch.setenv("PGDT_REPO", "/home/someone/pgdt/repo")
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    module, tasks = _load(monkeypatch)
    assert module.REFUSED is None
    assert all("governance/" in t.kw["bash_command"] for t in _scripts(tasks).values())


def test_every_nonzero_exit_fails(dag):
    _, tasks = dag
    for t in tasks.values():
        assert t.kw["skip_on_exit_code"] is None, t.task_id
        assert t.kw["execution_timeout"].total_seconds() > 0, t.task_id


def test_tasks_run_the_linux_environment_only(dag):
    module, tasks = dag
    assert module.PYTHON == f"{module.REPO}/.venv/bin/python"
    for t in _scripts(tasks).values():
        cmd = t.kw["bash_command"]
        assert "python.exe" not in cmd and "Scripts" not in cmd, t.task_id
        assert f'"{module.PYTHON}"' in cmd, t.task_id


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a Linux bash")
def test_a_missing_linux_environment_fails_the_task(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_REPO", str(tmp_path))
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    _, tasks = _load(monkeypatch)
    cmd = tasks["check_contracts"].kw["bash_command"]
    r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True)
    assert r.returncode == 1
    assert "no Linux project environment" in r.stderr


# ---- dbt_contracts: the contracts dbt's tests hold, read only, on production (#492) ---------------------------

def test_dbt_contracts_runs_the_contract_tests_on_the_prod_target_through_the_one_dbt_task(dag):
    """The contracts that left the runner for dbt (C10, C2, ...) have their nightly check here: the folder by its path selector, never a list of
    files, so a contract that moves into it is checked the next night. Built by pgdt_pins.dbt_task, as pgdt_dbt's tasks are, in the same pool."""
    module, tasks = dag
    import pgdt_pins
    t = tasks["dbt_contracts"]
    cmd = t.kw["bash_command"]
    assert cmd.endswith('/dbt/.venv/bin/dbt" test --select path:tests/contracts --target prod')
    assert '/dbt/.venv/bin/dbt" deps && ' in cmd                                     # the locked packages the project parses with
    assert {"task_id": t.task_id, **t.kw} == pgdt_pins.dbt_task("dbt_contracts", "test --select path:tests/contracts", 30, read_only=True)
    assert t.kw["pool"] == "pgdt_warehouse_write"                                    # never beside a dbt build: dbt_runner's connection limit is 2
    assert t.kw["skip_on_exit_code"] is None and t.kw["append_env"] is True           # a failed test fails the task, and the night


def test_dbt_contracts_is_read_only_and_takes_no_lock(dag):
    """The session is read only at the server (PGOPTIONS), which dbt/macros/guards.sql asks for before the first test; read-only work neither
    takes nor checks the development database's lock (dt/db/lock.py), so a gate holding it does not turn the night red."""
    _, tasks = dag
    t = tasks["dbt_contracts"]
    assert "default_transaction_read_only=on" in t.kw["env"]["PGOPTIONS"] and "PGOPTIONS" in t.kw["env"]["WSLENV"].split(":")
    assert "dt.db.lock" not in t.kw["bash_command"]
    assert "--store-failures" not in t.kw["bash_command"]
    for name, other in tasks.items():
        if name not in ("dbt_contracts", "dbt_label_contracts", "source_freshness"):
            assert other.kw["env"].get("PGOPTIONS", "") == "", name                   # no other task gets a server option


def test_dbt_contracts_reads_the_dbt_runner_password_from_its_file_and_refuses_without_it(monkeypatch):
    for name in ("PGDT_REPO", "PGDT_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    _, tasks = _load(monkeypatch)
    cmd = tasks["dbt_contracts"].kw["bash_command"]
    assert f'PWF="{STAND_IN_PASSWORD_FILE}"' in cmd and "set +x" in cmd and cmd.index("PWF=") < cmd.index('dbt" deps')
    assert tasks["dbt_contracts"].kw["env"]["DBT_ENV_SECRET_PASSWORD"] == ""          # an inherited value is never used
    monkeypatch.delenv("PGDT_DBT_PASSWORD_FILE")
    _, tasks = _load(monkeypatch)
    cmd = tasks["dbt_contracts"].kw["bash_command"]
    assert "refusing to run" in cmd and "PGDT_DBT_PASSWORD_FILE" in cmd and cmd.rstrip().endswith("exit 1") and "dbt\" test" not in cmd


# ---- dbt_label_contracts: C1, C33 and C34, the tests that read labelled data, as the nightly test identity (#1482) --------------------

def test_dbt_label_contracts_runs_the_label_tests_on_verify_read_read_only_with_pgdt_verify_ro_s_password(monkeypatch, tmp_path):
    """The tag's tests on the target verify_read (dbt/profiles.yml: pgdt_verify_ro, SET ROLE pgdt_read), read only, beside the runner; the password is
    the file the release step makes (dt/db/logins.py), never dbt_runner's."""
    for name in ("PGDT_REPO", "PGDT_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    password = tmp_path / "verify_ro" / "password"
    monkeypatch.setenv("PGDT_VERIFY_RO_PASSWORD_FILE", str(password))
    _, tasks = _load(monkeypatch)
    import pgdt_pins
    t = tasks["dbt_label_contracts"]
    cmd = t.kw["bash_command"]
    assert cmd.endswith('/dbt/.venv/bin/dbt" test --select tag:label_tests --target verify_read')
    assert {"task_id": t.task_id, **t.kw} == pgdt_pins.dbt_task("dbt_label_contracts", "test --select tag:label_tests", 30, read_only=True,
                                                                  target="verify_read")
    assert f'PWF="{password}"' in cmd and STAND_IN_PASSWORD_FILE not in cmd and cmd.index("PWF=") < cmd.index('dbt" deps')
    assert "default_transaction_read_only=on" in t.kw["env"]["PGOPTIONS"] and "dt.db.lock" not in cmd and "--store-failures" not in cmd
    assert t.kw["env"]["DBT_ENV_SECRET_PASSWORD"] == "" and t.kw["pool"] == "pgdt_warehouse_write" and t.kw["skip_on_exit_code"] is None
    assert not any(t.task_id in edge for edge in _Task.edges)
    monkeypatch.delenv("PGDT_VERIFY_RO_PASSWORD_FILE")
    _, tasks = _load(monkeypatch)
    assert f'PWF="{pathlib.Path("~/.config/pgdt/verify_ro/password").expanduser()}"' in tasks["dbt_label_contracts"].kw["bash_command"]   # logins.py's default


def test_dbt_task_refuses_the_verify_read_target_unless_read_only(dag):
    import pgdt_pins
    with pytest.raises(ValueError, match="verify_read target runs read only"):
        pgdt_pins.dbt_task("x", "test --select tag:label_tests", 30, target="verify_read")
    assert pgdt_pins.dbt_task("x", "test", 30, read_only=True, target="verify_read")["task_id"] == "x"


# ---- source_freshness: every source's age, daily, read only (#1642) ---------------------------------------------

def test_source_freshness_runs_dbt_source_freshness_on_the_prod_target_read_only_into_the_state_folder(dag):
    """Moved from pgdt_dbt, whose runs a load starts: a source that stops loading starts none, so the check is on this clock. No edge: a late source
    never hides another task's result. It writes nothing but its results file, overwritten each day."""
    module, tasks = dag
    import pgdt_pins
    t = tasks["source_freshness"]
    sources = f"{STAND_IN_STATE_DIR}/dbt/sources.json"
    args = f'source freshness --output "{sources}"'
    report = pgdt_pins.call("dt.publish.freshness_rows:main", f'--report-sources "{sources}" --dbt-target prod')
    assert f'/dbt/.venv/bin/dbt" {args} --target prod; rc=$?; ' in t.kw["bash_command"]
    assert t.kw["bash_command"].endswith(f'cd "{module.REPO}" && {report}; }}')                # #1816: the reporter judges dbt's results
    assert {"task_id": t.task_id, **t.kw} == pgdt_pins.dbt_task("source_freshness", args, 10, read_only=True, then=report)
    assert "default_transaction_read_only=on" in t.kw["env"]["PGOPTIONS"] and "dt.db.lock" not in t.kw["bash_command"]
    assert t.kw["pool"] == "pgdt_warehouse_write" and t.kw["skip_on_exit_code"] is None
    assert not any(t.task_id in edge for edge in _Task.edges)


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a Linux bash")
@pytest.mark.parametrize(("dbt_exit", "report_exit", "want", "reported"), [
    (0, 0, 0, True),        # pass or warn: reported, green
    (1, 0, 0, True),        # a source past its error threshold: reported to the store, still green (#1816)
    (1, 1, 1, True),        # a runtime error or an unreadable sources.json: the reporter's exit 1 is red
    (2, 0, 1, False),       # dbt itself failed: red, and nothing is reported
])
def test_source_freshness_is_red_only_for_a_fault_of_the_pipeline(tmp_path, monkeypatch, dbt_exit, report_exit, want, reported):
    """dbt source freshness exits 0 on pass or warn, 1 on an error or a runtime error and 2 when dbt itself fails; the reporter then judges the
    results, so a data verdict leaves the run green and the store's PgdtSourceStale opens the issue."""
    (tmp_path / "dbt" / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    dbt = tmp_path / "dbt" / ".venv" / "bin" / "dbt"
    dbt.write_bytes(f'#!/bin/bash\necho "fake dbt $*"\ncase "$*" in "source freshness"*) exit {dbt_exit} ;; esac\n'.encode())
    python = tmp_path / ".venv" / "bin" / "python"
    python.write_bytes(f'#!/bin/bash\necho "fake reporter in $PWD: ${{@: -4}}"\nexit {report_exit}\n'.encode())
    for f in (dbt, python):
        f.chmod(0o755)
    pw = tmp_path / "pw.txt"
    pw.write_bytes(b"a-password\n")
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.delenv("PGDT_PYTHON", raising=False)
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    _, tasks = _load(monkeypatch)
    t = tasks["source_freshness"]
    r = subprocess.run(["bash", "-c", t.kw["bash_command"]], env={**os.environ, **t.kw["env"]}, capture_output=True, text=True)
    lines = r.stdout.strip().splitlines()
    assert f"fake dbt source freshness --output {STAND_IN_STATE_DIR}/dbt/sources.json --target prod" in lines
    reporter = f"fake reporter in {tmp_path.as_posix()}: --report-sources {STAND_IN_STATE_DIR}/dbt/sources.json --dbt-target prod"
    assert (lines[-1] == reporter) is reported and (reporter in lines) is reported
    assert r.returncode == want, r.stderr


# ---- orchestration/wsl/install_linux_env.sh, the one build of the environments ---------------------------
INSTALL = REPO / "orchestration" / "wsl" / "install_linux_env.sh"


def _build_env_body():
    text = INSTALL.read_text(encoding="utf-8")
    return text[text.index("build_env() {"):text.index("\n}\n", text.index("build_env() {"))]


def test_the_installer_writes_the_record_last_and_only_after_a_full_build():
    """The guarantees the automatic rebuild rests on, read from install_linux_env.sh: the old record goes before the
    sync, the record is the last thing written, and the script stops on any failed step."""
    text = INSTALL.read_text(encoding="utf-8")
    body = _build_env_body()
    assert "set -euo pipefail" in text
    steps = [line.strip() for line in body.splitlines() if line.strip() and not line.strip().startswith("#")]
    rm = next(i for i, s in enumerate(steps) if s.startswith("rm -f .venv/.lock_sha256"))
    sync = next(i for i, s in enumerate(steps) if "pip sync" in s and "requirements_lock.txt" in s)
    write = next(i for i, s in enumerate(steps) if "> .venv/.lock_sha256" in s)
    assert rm < sync < write and steps[write + 1].startswith("echo ") and write + 2 == len(steps)
    assert "-e . --no-deps --no-build-isolation" in body
    # dbt's own environment, in the same build: its old record goes with the project's, and its new one follows its sync
    assert steps[rm].startswith("rm -f .venv/.lock_sha256 dbt/.venv/.lock_sha256")
    dbt = next(i for i, s in enumerate(steps) if "sync --frozen --project dbt" in s)
    dbt_write = next(i for i, s in enumerate(steps) if s == "sha256sum dbt/uv.lock | cut -d' ' -f1 > dbt/.venv/.lock_sha256")
    assert rm < dbt < dbt_write < write


def _code(path):
    """A shell script's lines that are not comments."""
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))


def test_the_clone_move_and_full_install_share_one_build_of_the_environment():
    """One mechanism: both modes call build_env, and the deploy's move of the clone calls the installer's --env mode, never uv itself."""
    code = _code(INSTALL)
    assert code.count("build_env() {") == 1 and code.count("pip sync") == 1 and code.count("sync --frozen --project dbt") == 1
    assert 'build_env "$target"' in code and 'build_env "$PGDT_HOME/repo"' in code
    assert '["bash", "orchestration/wsl/install_linux_env.sh", "--env"]' in (REPO / "governance" / "host_tasks.py").read_text(encoding="utf-8")


def _without_dev_block(code):
    """The installer without its --dev block: --dev clones from GitHub by design; the rebuild (--env, sync, full) never does."""
    start = code.index('if [ "$mode" = dev ]; then')
    end = code.index("\nfi\n", start) + len("\nfi\n")
    return code[:start] + code[end:]


def test_the_rebuild_fetches_nothing_from_github_and_needs_no_sudo():
    code = _without_dev_block(_code(INSTALL))
    assert "github.com" not in code and "sudo" not in code.replace("needs sudo", "")


def test_exactly_the_two_read_only_checks_run_as_the_read_layer_and_no_task_opts_in_to_a_write(dag):
    """#1363: check_contracts and golden_check only read, so they run as pgdt_ops_ro (pgdt_pins.READ_ROLE), on their command lines alone.
    verify stays on dt/db's default; ENV keeps DT_DB_ROLE pinned empty, and no task sets a write or superuser opt-in."""
    module, tasks = dag
    import pgdt_pins
    assert pgdt_pins.READ_ROLE == "pgdt_ops_ro"
    as_read = [k for k, t in tasks.items() if "DT_DB_ROLE=pgdt_ops_ro" in t.kw["bash_command"]]
    assert as_read == ["check_contracts", "golden_check"]
    for task_id, script in (("check_contracts", "governance/check_contracts.py"), ("golden_check", "governance/golden.py --check")):
        cmd = tasks[task_id].kw["bash_command"]
        assert cmd.count("DT_DB_ROLE=") == 1 and cmd.endswith(f'DT_DB_ROLE=pgdt_ops_ro "{module.PYTHON}" {script}'), task_id
    for t in tasks.values():
        cmd = t.kw["bash_command"]
        assert "ALLOW_DB_WRITE=1" not in cmd and "DT_DB_SUPERUSER=1" not in cmd, t.task_id
        assert t.kw["env"].get("DT_DB_ROLE", "") == "", t.task_id
    assert module.ENV["DT_DB_ROLE"] == ""


def test_every_task_has_the_state_dir_the_superuser_log_needs_and_cannot_unlock_the_superuser(monkeypatch, tmp_path):
    """Zetrach-Solution/power-grid-dt-history#183 makes dt/db default to pgdt_platform; check_role_grants.py (run by verify.py) asks for the superuser and
    refuses with [FATAL] unless PGDT_STATE_DIR names where its log goes. The DAG's tasks must carry it: the host setting
    PGDT_DAG_STATE_DIR, here from the host env file (Zetrach-Solution/power-grid-dt-history#1841)."""
    host_env = tmp_path / "host.env"
    host_env.write_text("# this host\nPGDT_DAG_STATE_DIR=/opt/pgdt_state   # the state folder as Airflow sees it\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.delenv("PGDT_DAG_STATE_DIR", raising=False)
    monkeypatch.setenv("PGDT_STATE_DIR", "/tmp/elsewhere")            # the caller's value must not redirect the log
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    module, tasks = _load(monkeypatch)
    assert module.STATE_DIR == "/opt/pgdt_state" and not module.REFUSED
    for t in tasks.values():
        merged = {**os.environ, **t.kw["env"]}
        assert merged["PGDT_STATE_DIR"] == module.STATE_DIR, t.task_id
        assert merged["DT_DB_SUPERUSER"] == "", t.task_id


def test_the_state_dir_can_be_overridden_for_another_host(monkeypatch):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/other_state")
    module, _ = _load(monkeypatch)
    assert module.STATE_DIR == "/srv/other_state"


def test_an_unset_state_dir_makes_every_task_refuse_naming_the_setting(monkeypatch):
    monkeypatch.delenv("PGDT_DAG_STATE_DIR", raising=False)
    module, tasks = _load(monkeypatch)
    assert module.STATE_DIR == "" and "PGDT_DAG_STATE_DIR" in module.REFUSED
    for t in tasks.values():
        cmd = t.kw["bash_command"]
        assert "refusing to run" in cmd and "PGDT_DAG_STATE_DIR" in cmd and cmd.rstrip().endswith("exit 1"), t.task_id
        assert "governance/" not in cmd, t.task_id    # nothing is started
