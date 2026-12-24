"""The pgdt_check_results DAG (orchestration/dags/pgdt_check_results.py, backlog row 30), without Airflow.

CI has no Airflow, so the DAG file is loaded against small stand-ins for the names it imports, and the tasks it builds are inspected: what each runs, the
environment it gets, and how it is judged. The producer task's command is also run in bash against a stand-in Python, to show that its rows reach the landing
folder whole (a temporary name, then a rename) whatever the producer's exit code, and that nothing here writes the publication database.
"""
import ast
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
DAG_FILE = REPO / "orchestration" / "dags" / "pgdt_check_results.py"


class _Task:
    made: list = []
    edges: list = []

    def __init__(self, task_id, **kw):
        self.task_id = task_id
        self.kw = kw
        _Task.made.append(self)

    def __rshift__(self, other):
        _Task.edges.append((self.task_id, other.task_id))
        return other


class _Dag:
    seen: dict = {}

    def __init__(self, **kw):
        _Dag.seen = kw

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
    spec = importlib.util.spec_from_file_location("pgdt_check_results_under_test", DAG_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, {t.task_id: t for t in _Task.made}


@pytest.fixture(autouse=True)
def _state_dir_stand_in(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", "/srv/pgdt_state")
    (tmp_path / "landing").mkdir()
    monkeypatch.setenv("PGDT_CHECK_LANDING_DIR", (tmp_path / "landing").as_posix())
    for name in ("PGDT_REPO", "PGDT_PYTHON"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def dag(monkeypatch):
    return _load(monkeypatch)


def test_the_one_producer_is_the_one_task(dag):
    _, tasks = dag
    assert list(tasks) == ["freshness"]                               # the restore check runs in pgdt-prd, the database's own account
    assert _Task.edges == []                                          # no ping: the run's state is the signal (decision 0086); no task moves the clone (#1057)
    assert "liveness_ping" not in tasks["freshness"].kw["bash_command"]


def test_the_schedule_is_daily_at_0400_and_a_missed_night_is_not_caught_up(dag):
    module, _ = dag
    assert _Dag.seen["schedule"] == "0 4 * * *" == module.SCHEDULE and _Dag.seen["dag_id"] == "pgdt_check_results"
    assert _Dag.seen["catchup"] is False and _Dag.seen["max_active_runs"] == 1


def _start_minute(schedule):
    minute, hour = schedule.split()[:2]
    return int(hour) * 60 + int(minute)


def test_the_longest_path_ends_before_pgdt_verify_starts(dag):
    """Every task here ends before pgdt_verify starts: its limits along the longest path, summed."""
    module, tasks = dag
    limit = {t: tasks[t].kw["execution_timeout"].total_seconds() / 60 for t in tasks}
    longest = max(limit[t] for t, _, _ in module.PRODUCERS)
    verify = re.search(r'^HEARTBEAT = "([^"]+)"', (DAG_FILE.parent / "pgdt_verify.py").read_text(encoding="utf-8"), re.M).group(1)
    assert longest == 10 and _start_minute(module.SCHEDULE) + longest + 15 <= _start_minute(verify)   # 04:10 at the latest, at least 15 minutes before 05:00


def test_the_producers_are_the_ones_check_result_lists(dag):
    from dt.publish import check_result as cr

    module, tasks = dag
    mine = {s for s in cr.producers() if cr.schedule_of(s, {}, cr.read_dags())[1] == "pgdt_check_results"}   # the hand-back's row is pgdt_pipeline's
    assert {script for _, script, _ in module.PRODUCERS} == mine == {"dt/publish/freshness_rows.py"}
    for task_id, script, _ in module.PRODUCERS:
        cmd = tasks[task_id].kw["bash_command"]
        assert f'{script} {cr.RESULTS_FLAG} "$landing"' in cmd and "load_check_results" not in cmd and "--apply" not in cmd, task_id
    assert module.RESULTS_FLAG == cr.RESULTS_FLAG


def test_the_producer_reads_as_the_read_layers_docker_exec_login(dag):
    """#479 slice 3: the producer runs as pgdt_ops_ro (db/migrate_202612181620), on its command line alone, and never with the write opt-in."""
    from dt.db import client

    module, tasks = dag
    import pgdt_pins  # the one read-layer constant (#1363)
    assert pgdt_pins.READ_ROLE == "pgdt_ops_ro" and pgdt_pins.READ_ROLE in client.ROLES and pgdt_pins.READ_ROLE not in client.DSN_FILE_ROLES
    assert module.READ_ROLE is pgdt_pins.READ_ROLE
    for task_id, script, _ in module.PRODUCERS:
        cmd = tasks[task_id].kw["bash_command"]
        assert cmd.count("DT_DB_ROLE=pgdt_ops_ro") == 1 and f'DT_DB_ROLE=pgdt_ops_ro "{module.PYTHON}" {script}' in cmd, task_id
        assert "ALLOW_DB_WRITE=1" not in cmd, task_id
    how = module.__doc__[module.__doc__.index("**How it runs.**"):]
    assert "`DT_DB_ROLE=pgdt_ops_ro`" in how and "migrate_202612181620" in how


def test_the_targets_are_pinned_and_no_task_writes_the_publication_database(dag, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    module, tasks = _load(monkeypatch)
    for t in tasks.values():
        merged = {**os.environ, **t.kw["env"]}                    # what append_env=True hands the task
        assert merged["ALLOW_DB_WRITE"] == "" and merged["DT_DSN"] == "" and merged["DT_DB_SUPERUSER"] == "", t.task_id
        assert merged["DT_DB_CONTAINER"] == "pgdt-db" and "DT_PUB_CONTAINER" not in t.kw["env"], t.task_id
        assert {"ALLOW_DB_WRITE", "DT_DSN"} <= set(merged["WSLENV"].split(":")) and "DT_PUB_CONTAINER" not in merged["WSLENV"], t.task_id
        assert t.kw["skip_on_exit_code"] is None and t.kw["append_env"] is True and t.kw["execution_timeout"].total_seconds() > 0, t.task_id
        cmd = t.kw["bash_command"]
        assert "ALLOW_DB_WRITE=1" not in cmd and "docker exec" not in cmd and "pgdt_pub" not in cmd, t.task_id


def _code(text):
    """A DAG file's code without its docstrings and comments: prose may name the publication database (an asset name it documents), code may not."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            if isinstance(body[0].value.value, str):
                node.body = body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_no_dag_file_names_the_publication_database_or_its_loader():
    for path in DAG_FILE.parent.glob("*.py"):
        code = _code(path.read_text(encoding="utf-8"))
        assert not re.search(r"pgdt_pub\b|DT_PUB_CONTAINER|load_check_results", code), path.name


def test_the_code_check_sees_code_and_skips_prose():
    prose = '"""Assets are pgdt_pub.<schema>.<table>."""\n# pgdt_pub here too\ndef f():\n    """DT_PUB_CONTAINER."""\n    return 1\n'
    assert not re.search(r"pgdt_pub\b|DT_PUB_CONTAINER", _code(prose))
    assert re.search(r"pgdt_pub\b", _code('"""Doc."""\nDB = "pgdt_pub"\n'))
    assert re.search(r"load_check_results", _code("from x import load_check_results\n"))


def test_an_unset_landing_folder_makes_the_producer_refuse_and_name_it(monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CHECK_LANDING_DIR", "")
    monkeypatch.setenv("PGDT_HOST_ENV", str(REPO / "no_such_host.env"))
    module, tasks = _load(monkeypatch)
    assert not module.REFUSED
    cmd = tasks["freshness"].kw["bash_command"]
    assert "PGDT_CHECK_LANDING_DIR" in cmd and cmd.index("PGDT_CHECK_LANDING_DIR") < cmd.index("freshness_rows.py")
    if BASH:
        r, calls = _run(monkeypatch, tmp_path, "freshness")
        assert r.returncode == 1 and "PGDT_CHECK_LANDING_DIR" in r.stderr and calls == []


def test_an_override_into_windows_or_an_unset_state_dir_makes_every_task_refuse(monkeypatch):
    monkeypatch.setenv("PGDT_PYTHON", "/home/someone/bin/python.exe")
    module, tasks = _load(monkeypatch)
    assert module.REFUSED and all("refusing to run" in t.kw["bash_command"] and "freshness_rows" not in t.kw["bash_command"] for t in tasks.values())
    monkeypatch.delenv("PGDT_PYTHON")
    monkeypatch.delenv("PGDT_DAG_STATE_DIR")
    monkeypatch.setenv("PGDT_HOST_ENV", str(REPO / "no_such_host.env"))
    module, tasks = _load(monkeypatch)
    assert "PGDT_DAG_STATE_DIR" in module.REFUSED and all("refusing to run" in t.kw["bash_command"] for t in tasks.values())


def _bash():
    if os.name == "nt":
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if os.path.exists(p):
                return p
        return None
    return shutil.which("bash")


BASH = _bash()
STAND_IN = """#!/usr/bin/env bash
# a stand-in for the Linux project Python: the producer logs its call, writes rows (unless ROWS=0) and exits PRODUCER_RC
echo "produce ALLOW_DB_WRITE=${{ALLOW_DB_WRITE:-}} DT_DB_ROLE=${{DT_DB_ROLE:-}} $*" >> "{log}"
while [ $# -gt 0 ]; do
  if [ "$1" = "--results-jsonl" ] && [ "${{ROWS:-1}}" = "1" ]; then echo '{{"row": 1}}' > "$2"; fi
  shift
done
exit "${{PRODUCER_RC:-0}}"
"""


def _run(monkeypatch, tmp_path, task_id, **env):
    log = tmp_path / "calls.log"
    python = tmp_path / "python"
    python.write_text(STAND_IN.format(log=log.as_posix()), encoding="utf-8", newline="\n")
    python.chmod(0o755)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_PYTHON", python.as_posix())
    module, tasks = _load(monkeypatch)
    assert not module.REFUSED
    r = subprocess.run([BASH, "-c", tasks[task_id].kw["bash_command"]], capture_output=True, text=True, timeout=60,
                       env={**os.environ, **tasks[task_id].kw["env"], **env})
    return r, log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _landed(tmp_path):
    return sorted(p.name for p in (tmp_path / "landing").iterdir())


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
@pytest.mark.parametrize("rc", ["0", "1"])
def test_the_rows_land_whole_under_their_final_name_and_the_exit_code_is_the_producers(monkeypatch, tmp_path, rc):
    r, calls = _run(monkeypatch, tmp_path, "freshness", PRODUCER_RC=rc, DT_DB_ROLE="pgdt_platform")   # an inherited role is not used
    assert r.returncode == int(rc), r.stderr
    [call] = calls
    # never the write opt-in; the read layer's login (db/migrate_202612181620)
    assert call.startswith("produce ALLOW_DB_WRITE= DT_DB_ROLE=pgdt_ops_ro dt/publish/freshness_rows.py --results-jsonl ")
    written = pathlib.Path(call.split("--results-jsonl ", 1)[1])
    assert written.parent == tmp_path / "landing" and written.name.startswith(".") and written.name.endswith(".jsonl.tmp")   # a name the intake never reads
    [name] = _landed(tmp_path)
    assert name == written.name[1:-len(".tmp")] and re.fullmatch(r"freshness_\d{8}T\d{6}Z_[A-Za-z0-9_.-]+\.jsonl", name)   # then renamed
    assert (tmp_path / "landing" / name).read_text(encoding="utf-8") == '{"row": 1}\n'


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_a_producer_that_wrote_no_rows_is_red_and_leaves_nothing(monkeypatch, tmp_path):
    r, calls = _run(monkeypatch, tmp_path, "freshness", ROWS="0")
    assert r.returncode == 1 and "wrote no rows" in r.stderr and len(calls) == 1 and _landed(tmp_path) == []
