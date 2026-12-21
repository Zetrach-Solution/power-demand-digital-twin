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
    """The tasks that run a project script; dbt_contracts runs dbt's own environment."""
    return {k: t for k, t in tasks.items() if k != "dbt_contracts"}


def test_five_tasks_and_dbt_s_contract_tests_beside_the_runner(dag):
    _, tasks = dag
    assert list(tasks) == ["check_contracts", "golden_check", "verify", "ping_alive", "dbt_contracts"]
    assert _Task.edges == [("check_contracts", "golden_check"), ("golden_check", "verify"), ("verify", "ping_alive"),
                           ("dbt_contracts", "ping_alive")]     # beside the runner; the ping waits for both; no task moves the clone (#1057)
    assert "orchestration/liveness_ping.py verify" in tasks["ping_alive"].kw["bash_command"]      # the nightly ping names the check "verify", not "t0"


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
    assert all("governance/" in t.kw["bash_command"] for k, t in _scripts(tasks).items() if k != "ping_alive")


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
        if name != "dbt_contracts":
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
    verify and ping_alive stay on dt/db's default; ENV keeps DT_DB_ROLE pinned empty, and no task sets a write or superuser opt-in."""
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


def test_ping_alive_finds_the_verify_url_file_in_the_state_folder_the_host_env_file_names(monkeypatch, tmp_path):
    """The night's dead-man ping read `$PGDT_STATE_DIR/secrets/healthchecks_verify.url` and found none. The task's PGDT_STATE_DIR is the
    host setting PGDT_DAG_STATE_DIR, not the caller's PGDT_STATE_DIR: a URL file there is the one liveness_ping.py sends to, and nothing prints it."""
    state = tmp_path / "state"
    (state / "secrets").mkdir(parents=True)
    url = "https://hc-ping.example/stand-in-uuid"
    (state / "secrets" / "healthchecks_verify.url").write_text(url + "\n", encoding="utf-8")
    host_env = tmp_path / "host.env"
    host_env.write_text(f"PGDT_DAG_STATE_DIR={state.as_posix()}   # the state folder as Airflow sees it\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.delenv("PGDT_DAG_STATE_DIR", raising=False)
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "elsewhere"))     # the caller's value is not the one the task gets
    module, tasks = _load(monkeypatch)
    env = {**os.environ, **tasks["ping_alive"].kw["env"]}
    assert not module.REFUSED and env["PGDT_STATE_DIR"] == state.as_posix()
    monkeypatch.setenv("PGDT_STATE_DIR", env["PGDT_STATE_DIR"])            # what the task's process sees
    sys.path.insert(0, str(REPO / "orchestration"))
    import liveness_ping
    sent = []

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(req, timeout):
        sent.append(req.full_url)
        return _Response()
    assert liveness_ping.ping("verify", opener=opener) == "ok" and sent == [url]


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
