"""The dbt project (dbt/, IWA-123) and its DAG, without dbt, Airflow or a database.

dbt is not in the engine's lock, so CI cannot run it. These tests read the project's files and
the DAG and check what keeps dbt harmless: each target writes its own schema only (dev dbt_dev, prod dbt_prod, the DAG's alone), takes its connection from the
environment, refuses any server but the warehouse of record before any model, and has its own pinned dependencies.
The real run (build, tests, refusals) is measured on a throwaway Postgres and
recorded in the pull request.
"""
import contextlib
import importlib.util
import os
import pathlib
import re
import sys
import types

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "dbt"))
import api_exposures as ax  # noqa: E402
import catalogue_facts as cf  # noqa: E402

# Settings from the shell that the DAG module reads when it is loaded. A test that runs the DAG's bash command must not reach the real lock, the real
# password file or the real repository through one of them, so every test starts without them and sets what it needs itself. The two host settings
# (dt/paths.py) start at stand-in values outside the repository, which no host has; the host's own env file is never read (conftest.py).
_OUTSIDE_SETTINGS = ("PGDT_REPO", "PGDT_PYTHON", "PGDT_DBT", "PGDT_DAG_STATE_DIR", "PGDT_STATE_DIR", "PGDT_DBT_PASSWORD_FILE",
                     "DBT_HOST", "DBT_PORT", "DBT_DBNAME", "DBT_PROFILES_DIR", "DBT_ENV_SECRET_PASSWORD")
STAND_IN_STATE_DIR = "/srv/pgdt_state"
STAND_IN_PASSWORD_FILE = "/srv/secrets/dbt_runner_password.txt"


@pytest.fixture(autouse=True)
def _no_settings_from_outside(monkeypatch):
    for name in _OUTSIDE_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", STAND_IN_STATE_DIR)
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", STAND_IN_PASSWORD_FILE)

REPO = pathlib.Path(__file__).resolve().parents[2]
DBT = REPO / "dbt"
DAG_FILE = REPO / "orchestration" / "dags" / "pgdt_dbt.py"
# The servers by pg_control_system().system_identifier: the warehouse of record on ESI (read 2026-12-04, to-do E13), on 127.0.0.1:15432;
# the frozen Windows warehouse (frozen at E13's T0), on 5432.
RECORD_ID, RECORD_PORT = "7715257019992313899", "15432"
WINDOWS_ID = "7652183840304943142"


def _text(path):
    return (DBT / path).read_text(encoding="utf-8")


def _model_files():
    """Every properties file under models/ that declares models: models/schema.yml and a folder's own, such as models/engine_inputs/<engine>/."""
    return [p for p in sorted((DBT / "models").rglob("*.yml")) if "models" in (yaml.safe_load(p.read_text(encoding="utf-8")) or {})]


def _models():
    """Every model entry of those files."""
    return [m for p in _model_files() for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"]]


def _build_config(model):
    """A model's config without its meta (the catalogue facts, which do not change how it is built)."""
    return {k: v for k, v in (model.get("config") or {}).items() if k != "meta"}


def test_the_profile_is_environment_only_and_has_a_dev_default_and_a_prod_target():
    prof = yaml.safe_load(_text("profiles.yml"))["pgdt"]
    assert prof["target"] == "dev"                                      # an agent's manual run, with no --target, builds dbt_dev
    assert {name: out["schema"] for name, out in prof["outputs"].items()} == {"dev": "dbt_dev", "prod": "dbt_prod", "ci": "dbt_ci", "ci_read": "dbt_ci",
                                                                              "verify_read": "dbt_verify",           # builds nothing (#1482)
                                                                              "lake": "scenario", "pub": "pub",    # lake, pub: pgdt_pub's schemas, through DuckDB (below)
                                                                              "estimate": "estimate_outputs"}   # a DuckDB file (test_estimate_outputs.py)
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    assert pins["target_schemas"] == {"dev": "dbt_dev", "prod": "dbt_prod"}       # the guard's pins say the same: the two targets that build
    assert pins["ci_target"]["schema"] == "dbt_ci"                                 # the ci target builds nothing (below)
    for name in ("dev", "prod"):
        for key in ("host", "port", "password", "dbname"):
            assert "env_var(" in str(prof["outputs"][name][key]), f"{name}: {key} must come from the environment"
    dev, prod = prof["outputs"]["dev"], prof["outputs"]["prod"]
    same = lambda out: {k: v for k, v in out.items() if k not in ("schema", "user")}   # noqa: E731
    assert same(dev) == same(prod)                                      # the same server: only the schema and the login differ
    assert "pgdt-db" not in _text("profiles.yml").replace("# ", "") and "lab_database" not in _text("profiles.yml").replace("# ", "")  # no database name written in


def test_each_target_logs_in_as_its_own_role_and_only_the_prod_targets_owns_dbt_prod():
    """#808 (db/migrate_081): the dev target's login holds nothing on dbt_prod, so the database itself refuses a dev session's write there. The roles
    are written in, as the ci target's is, and are the ones dbt/grants.yml names."""
    prof = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]
    grants = yaml.safe_load(_text("grants.yml"))
    assert prof["dev"]["user"] == "dbt_dev_runner" == grants["dev_role"]
    assert prof["prod"]["user"] == "dbt_runner" == grants["role"]
    assert grants["owns_schema_by_migration"] == {"061": prof["prod"]["schema"]} and grants["dev_schema_by_migration"] == {"081": prof["dev"]["schema"]}


def test_no_file_of_dbt_or_orchestration_reads_dbt_user():
    """Each target names its own login (above): the environment variable DBT_USER is read nowhere, and no DAG sets it."""
    for root in (DBT, REPO / "orchestration", REPO / "conf" / "deploy", REPO / "governance"):
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in (".py", ".yml", ".yaml", ".sql", ".md", ".sh", ".template") and ".venv" not in path.parts \
                    and "dbt_packages" not in path.parts and "target" not in path.parts:
                assert "DBT_USER" not in path.read_text(encoding="utf-8", errors="replace"), path


def test_the_ci_target_is_the_read_only_role_with_the_jobs_connection_and_no_password_of_its_own():
    """The gates workflow's database job: host, port and database from the environment (the step reads them from the role's DSN file), the role written in
    as the guard's pin, and an empty password, so libpq reads it from PGPASSFILE (measured with dbt 1.12.5 and psycopg2 2.9.13 against a stand-in server that
    asked for a password: `password retrieved from file`, and without an entry `fe_sendauth: no password supplied`). One thread: one connection of the role's
    eight, beside the contracts and golden."""
    ci = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]["ci"]
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["ci_target"]
    for key in ("host", "port", "dbname"):
        assert "env_var(" in str(ci[key]), f"ci: {key} must come from the environment"
    assert "127.0.0.1" not in ci["host"]                                            # no local default: the job's DSN names the server
    assert ci["user"] == pins["role"] and ci["password"] == "" and ci["threads"] == 1


def test_the_ci_targets_pins_are_the_read_only_role_and_the_copys_mark_of_their_owners():
    """dbt cannot import Python, so the pins are written in dbt_project.yml and held equal here to what defines them."""
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["ci_target"]
    spec = importlib.util.spec_from_file_location("_dev_database_for_dbt", REPO / "db" / "dev_database.py")
    dev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dev)
    from dt.db import client
    assert pins == {"schema": "dbt_ci", "role": client.READ_ONLY_ROLE, "command": "test", "copy_setting": dev.COPY_SETTING, "copy_value": dev.COPY_VALUE}
    assert pins["role"] == dev.CI_ROLE


def test_the_profile_password_has_dbts_secret_prefix_so_dbt_scrubs_it_from_its_logs():
    for name, out in yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"].items():
        if name not in ("ci", "ci_read", "lake", "pub", "estimate"):   # the read-only targets have none: libpq reads PGPASSFILE (above); lake and pub: a DSN; estimate: no server
            assert "env_var('DBT_ENV_SECRET_PASSWORD')" in out["password"]  # dbt hides DBT_ENV_SECRET_* values in its own output



def test_every_run_first_proves_its_target():
    proj = yaml.safe_load(_text("dbt_project.yml"))
    assert any("pgdt_assert_safe_target" in h for h in proj["on-run-start"])
    macro = _text("macros/guards.sql")
    for needle in ("pinned_port", "pinned_system_identifier", "pg_control_system", "target_schemas", "prod_dag_id", "AIRFLOW_CTX_DAG_ID", "127.0.0.1",
                   "generate_schema_name", "unknown means refuse"):
        assert needle in macro


def test_the_pins_name_the_warehouse_of_record_not_a_frozen_server():
    v = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    assert str(v["pinned_port"]) == RECORD_PORT                # the frozen Windows warehouse is on 5432
    assert str(v["pinned_system_identifier"]) == RECORD_ID and RECORD_ID != WINDOWS_ID
    guards = _text("macros/guards.sql")
    # the identity is compared when the run executes, and a missing answer is a refusal, not a pass
    assert "{% if execute %}" in guards and "got is none" in guards
    # the old name-match rule would let port 5432 through; it must not be the only rule again
    assert guards.count("raise_compiler_error") >= 5


def test_no_model_names_a_schema_or_writes_canonical():
    for f in list((DBT / "models").rglob("*.sql")) + list((DBT / "tests").rglob("*.sql")):   # a folder's models and tests/contracts/ too
        text = re.sub(r"--[^\n]*", "", f.read_text(encoding="utf-8"))   # comments may say CREATE
        text = text.replace("incremental_strategy='delete+insert'", "")     # dbt's own strategy name (models/pub_build/), not a statement of the model
        assert not re.search(r"\b(create|drop|alter|insert|update|delete|truncate)\b", text, re.I), f.name
        assert "schema=" not in text.replace(" ", "") and "+schema" not in text, f.name
    for f in (DBT / "models").rglob("*.sql"):
        text = f.read_text(encoding="utf-8")
        if f.relative_to(DBT / "models").parts[0] == "catalogue":                     # the catalogue reads dbt's graph, not a relation (#1172)
            assert "graph.sources" in text, f.name
            continue
        if f.name == "stg_pub__key_number.sql":                                       # the one source of published figures is a repository file (#1439)
            assert "read_text('{{ var('pub_target').key_number_file }}')" in text, f.name
            continue
        assert "{{ source(" in text or "{{ ref(" in text, f"{f.name} reads no declared relation"


def test_no_strangler_proof_is_left_and_the_build_runs_every_test():
    """migrate_070 made the last hand-built table a model was compared with, canonical.substation_pv, a view over its model: no test is tagged as a proof,
    no node is excluded from the build, and the DAG has no proof task."""
    tagged = [f.name for f in (DBT / "tests").glob("*.sql") if "tags=" in f.read_text(encoding="utf-8")]
    assert tagged == []
    assert not list((DBT / "tests").glob("strangler_*_identical.sql")) and not (DBT / "tests" / "strangler_known_differences_report.sql").exists()
    assert "strangler_known_differences" not in _text("dbt_project.yml")
    assert not (DBT / "macros" / "strangler.sql").exists() and not (DBT / "tests" / "strangler_tolerance_selftest.sql").exists()   # dbt_utils' equality compares
    assert not [f for d in ("macros", "models", "tests") for f in (DBT / d).rglob("*") if f.is_file() and b"strangler_compare" in f.read_bytes()]   # bytes: a compiled .pyc may sit there
    dag = _load_dag()
    assert "strangler_proof" not in dag
    cmd = dag["dbt_build"].kw["bash_command"]
    assert cmd.endswith('"$@" --target prod')                                                                     # either kind of run builds the prod target
    assert "set -- build;" in cmd                                                                                 # a manual run: the whole project
    assert f"set -- build --select {AFTER_LOAD};" in cmd                                                             # a run a load started: what reads the loaded sources
    assert "tag:strangler" not in cmd and "strangler" not in (REPO / "orchestration" / "dags" / "pgdt_dbt.py").read_text(encoding="utf-8")


def test_dbt_has_its_own_pinned_environment_not_the_engine_lock():
    pyproject = _text("pyproject.toml")
    # Exact pins (Dependabot moves the versions; this checks the form, not which version)
    assert re.search(r'"dbt-core==\d+\.\d+\.\d+"', pyproject) and re.search(r'"dbt-postgres==\d+\.\d+\.\d+"', pyproject)
    lock = _text("uv.lock")
    assert 'name = "dbt-core"' in lock and 'name = "dbt-postgres"' in lock
    engine_lock = (REPO / "requirements_lock.txt").read_text(encoding="utf-8")
    assert "dbt-" not in engine_lock, "dbt must not enter the engine's environment"
    assert "protobuf==7" in engine_lock                     # the reason: the engine's lock stays put
    # numpy, for the pub target's Python models (#1395, #1557): dbt's pin and lock are the engine lock's version, so a rule computes the same way
    engine_numpy = re.search(r"(?m)^numpy==(\S+)", engine_lock)[1]
    assert f'"numpy=={engine_numpy}"' in pyproject
    assert re.search(r'(?m)^name = "numpy"\nversion = "' + re.escape(engine_numpy) + '"$', lock)


# --- the DAG ---------------------------------------------------------------------------------

class _Task:
    made = []

    def __init__(self, task_id, **kw):
        self.task_id, self.kw = task_id, kw
        _Task.made.append(self)

    def __rshift__(self, other):
        _Task.edges.append((self.task_id, other.task_id))
        return other


class _Asset:
    def __init__(self, name, uri):
        self.name, self.uri = name, uri


class _AssetAny:
    def __init__(self, *assets):
        self.assets = assets


class _Dag:
    last = None

    def __init__(self, **kw):
        _Dag.last = kw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _load_dag(monkeypatch=None):
    stubs = {
        "airflow": {}, "airflow.providers": {}, "airflow.providers.standard": {},
        "airflow.providers.standard.operators": {},
        "airflow.providers.standard.operators.bash": {"BashOperator": _Task},
        "airflow.sdk": {"DAG": _Dag, "Asset": _Asset, "AssetAny": _AssetAny},
        "pendulum": {"datetime": lambda *a, **k: None},
    }
    saved = {n: sys.modules.get(n) for n in stubs}
    try:
        for name, attrs in stubs.items():
            mod = types.ModuleType(name)
            for k, v in attrs.items():
                setattr(mod, k, v)
            sys.modules[name] = mod
        _Task.made, _Task.edges = [], []
        for shared in ("pgdt_pins", "pgdt_loaders"):    # read from the environment at import: dbt_task's pins included
            sys.modules.pop(shared, None)
        spec = importlib.util.spec_from_file_location("pgdt_dbt_under_test", DAG_FILE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for n, m in saved.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m
    _load_dag.module = module
    return {t.task_id: t for t in _Task.made}


DBT_TASKS = ("dbt_build",)          # source freshness runs on pgdt_verify's clock (#1642)
ENGINE_TASKS = ("confirm_fresh",)
# What a run a load started builds (orchestration/pgdt_loaders.py DBT_FEEDS): what reads each dbt source a loader feeds.
AFTER_LOAD = ("source:public_data.flow_estimation_input+ source:public_data_fit_census.census_mesh_1km+ "
              "source:public_data_climate.climate_mesh_1km+ source:public_data.fit_area_pv+")


def test_the_dag_runs_by_hand_and_on_the_loaders_assets_and_is_ordered():
    """Issue #743: the loaders run in Airflow and declare their tables as assets, so a load starts the build (no clock, no gate); one DAG, one file."""
    tasks = _load_dag()
    schedule = _Dag.last["schedule"]
    assert isinstance(schedule, _AssetAny) and _Dag.last["catchup"] is False
    assert sorted(a.name for a in schedule.assets) == ["public_data.census_mesh_1km", "public_data.climate_mesh_1km", "public_data.fit_area_pv",
                                                       "public_data.flow_measured"]
    database = tasks["dbt_build"].kw["env"]["DBT_DBNAME"]                                              # the database dbt connects to: one dataset with dbt's source
    assert all(a.uri == f"postgres://pgdt-db:5432/{database}/{a.name.replace('.', '/')}" for a in schedule.assets)
    assert _Dag.last["max_active_runs"] == 1
    assert set(tasks) == set(DBT_TASKS + ENGINE_TASKS)
    assert _Task.edges == [("dbt_build", "confirm_fresh")]
    for name in DBT_TASKS:
        assert tasks[name].kw["pool"] == "pgdt_warehouse_write", name                                 # one at a time with the loaders
    assert "pool" not in tasks["confirm_fresh"].kw
    assert '/dbt/.venv/bin/dbt" deps && ' in tasks["dbt_build"].kw["bash_command"]                    # the locked packages before the build needs them
    assert "manual" not in _Dag.last["tags"]


def test_every_dbt_command_of_the_dag_runs_the_prod_target_and_nothing_else_names_a_target():
    """The DAG is the prod target's only caller (dbt/macros/guards.sql checks its id): the build names it, so the relations it writes are the prod
    target's, dbt_prod."""
    tasks = _load_dag()
    assert _load_dag.module.TARGET == "prod"
    for name in DBT_TASKS:
        cmd = tasks[name].kw["bash_command"]
        assert cmd.count("--target prod") == 1 and "--target dev" not in cmd, name
    for name in ENGINE_TASKS:
        assert "--target" not in tasks[name].kw["bash_command"]
    assert "dbt_prod" in _Dag.last["description"] and "dbt_dev" not in _Dag.last["description"]


def test_the_dag_pins_the_environment_and_calls_the_dbt_venv_only():
    tasks = _load_dag()
    for t in tasks.values():
        env = t.kw["env"]
        assert env["DT_DSN"] == "" and env["ALLOW_DB_WRITE"] == "" and env["BASH_ENV"] == "" and env["DT_DB_SUPERUSER"] == ""
        assert env["DT_DB_CONTAINER"] == "pgdt-db" and "DT_DB_CONTAINER" in env["WSLENV"]       # the dt/db route of due and confirm_fresh: the development database only
        assert env["DBT_PROFILES_DIR"].endswith("/dbt")
        assert ".exe" not in t.kw["bash_command"]
        assert env["DBT_PORT"] == RECORD_PORT and "DBT_USER" not in env                          # the login is the profile's
        assert env["DBT_DBNAME"] == (os.environ.get("DBT_DBNAME") or os.environ.get("PGDT_DB_NAME") or "pgdt_db")   # PGDT_DB_NAME until the rename (#1373)
    for name in DBT_TASKS:
        assert tasks[name].kw["skip_on_exit_code"] is None and "/dbt/.venv/bin/dbt" in tasks[name].kw["bash_command"]
    assert tasks["confirm_fresh"].kw["skip_on_exit_code"] is None                                       # no task skips the run
    for name in ENGINE_TASKS:
        cmd = tasks[name].kw["bash_command"]
        assert "/.venv/bin/python" in cmd and _load_dag.module.COVERAGE_CHECK in cmd and "/dbt/.venv/bin/dbt" not in cmd    # the check C15 reads


# --- lineage: dbt_build runs through dbt-ol (#1853) -------------------------------------------------------------

def test_dbt_build_runs_through_dbt_ol_with_the_locked_dbt_first_on_path_and_the_task_run_as_parent():
    tasks = _load_dag()
    pins = sys.modules["pgdt_pins"]
    cmd, env = tasks["dbt_build"].kw["bash_command"], tasks["dbt_build"].kw["env"]
    assert pins.DBT_OL == pins.DBT_BIN + "/dbt-ol" and pins.DBT == pins.DBT_BIN + "/dbt"         # beside the locked dbt
    assert f'"{pins.DBT}" deps && ' in cmd and f'"{pins.DBT_OL}" deps' not in cmd                  # the packages: plain dbt
    assert cmd.count(f'PATH="{pins.DBT_BIN}:$PATH" "{pins.DBT_OL}" "$@" --target prod') == 1       # the build: dbt-ol, which spawns `dbt` from PATH
    assert f'"{pins.DBT}" "$@"' not in cmd and f'if [ ! -x "{pins.DBT_OL}" ]' in cmd
    for name, macro in (("OPENLINEAGE_PARENT_ID", "lineage_parent_id"), ("OPENLINEAGE_ROOT_PARENT_ID", "lineage_root_parent_id")):
        assert env[name] == ("{{ macros.OpenLineageProviderPlugin." + macro + "(task_instance) "
                             "if macros is defined and macros.OpenLineageProviderPlugin is defined else '' }}"), name   # empty without the plugin
    assert {k: v for k, v in env.items() if not k.startswith("OPENLINEAGE_")} == pins.DBT_ENV


def test_every_other_dbt_task_runs_plain_dbt_and_lineage_is_for_the_prod_target_alone():
    _load_dag()
    pins = sys.modules["pgdt_pins"]
    callers = {p.relative_to(REPO).as_posix(): len(re.findall(r"\bdbt_task\([^)]*\blineage=True", p.read_text(encoding="utf-8")))
               for p in sorted((REPO / "orchestration").rglob("*.py")) if "archive" not in p.parts}
    assert {k: n for k, n in callers.items() if n} == {"orchestration/dags/pgdt_dbt.py": 1}     # pgdt_verify, estimate_run, scenario_run, the audit: plain
    for kw in ({}, {"read_only": True}, {"target": "lake"}, {"target": "estimate"}, {"scheduled": "build"}):
        t = pins.dbt_task("t", "build", 1, **kw)
        assert "dbt-ol" not in t["bash_command"] and not any(k.startswith("OPENLINEAGE_") for k in t["env"]), kw
    for target in ("lake", "estimate"):
        with pytest.raises(ValueError, match="prod target alone"):
            pins.dbt_task("t", "build", 1, target=target, lineage=True)


def test_the_dbt_dbt_ol_spawns_is_the_locked_one_whatever_the_callers_path(tmp_path, monkeypatch):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "dbt").write_bytes(b"#!/bin/bash\necho wrong dbt >&2\nexit 7\n")
    (other / "dbt").chmod(0o755)
    pw = tmp_path / "pw.txt"
    pw.write_bytes(b"pw")
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    tasks = _load_dag()
    r = _run(tasks["dbt_build"], tmp_path, bash, extra={"PATH": f"{other.as_posix()}:{os.environ['PATH']}", "AIRFLOW_CTX_DAG_RUN_ID": "manual__x"})
    assert r.returncode == 0 and "wrong dbt" not in r.stderr, r.stderr
    assert "fake dbt build --target prod" in r.stdout


# --- the password: read from a file by the task itself (IWA-123, data-platform-0.1.0) --------------------------

def test_the_password_is_pinned_empty_and_only_the_dbt_task_reads_the_file():
    tasks = _load_dag()
    for t in tasks.values():
        assert t.kw["env"]["DBT_ENV_SECRET_PASSWORD"] == "" and "DBT_ENV_SECRET_PASSWORD" in t.kw["env"]["WSLENV"]    # an inherited value is not used
    mod = _load_dag.module
    for name in DBT_TASKS:
        cmd = tasks[name].kw["bash_command"]
        assert mod.PASSWORD_FILE in cmd and "set +x" in cmd and "exit 1" in cmd
        assert cmd.index("PWF=") < cmd.index("/dbt/.venv/bin/dbt\" deps")          # read before dbt is started
    for name in ENGINE_TASKS:
        assert mod.PASSWORD_FILE not in tasks[name].kw["bash_command"]             # the engine's tasks connect as the default role: no secret
    assert mod.PASSWORD_FILE == STAND_IN_PASSWORD_FILE and not mod.PASSWORD_FILE.startswith(REPO.as_posix())  # the host setting, outside the repository
    for cmd in (c.kw["bash_command"] for c in tasks.values()):
        assert "echo $DBT_ENV_SECRET_PASSWORD" not in cmd and "printf" not in cmd              # the value is never written anywhere


def _bash_for(tmp_path):
    import shutil
    import subprocess
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("no bash")
    p = subprocess.run([bash, "-c", f'cd "{tmp_path.as_posix()}" && pwd'], capture_output=True, text=True, encoding="utf-8")
    if p.returncode != 0:
        pytest.skip("this bash does not read host paths as the DAG writes them")
    return bash


def _fake_repo(tmp_path):
    (tmp_path / "dbt" / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    dbt = tmp_path / "dbt" / ".venv" / "bin" / "dbt"
    dbt.write_bytes(b'#!/bin/bash\nprintf "%s" "$DBT_ENV_SECRET_PASSWORD" > "$FAKE_SEEN"\necho "fake dbt $*"\n')
    py = tmp_path / ".venv" / "bin" / "python"
    py.write_bytes(b"#!/bin/bash\nexit 0\n")
    ol = dbt.with_name("dbt-ol")                                                   # as dbt-ol does: the bare name dbt, from PATH
    ol.write_bytes(b'#!/bin/bash\nexec dbt "$@"\n')
    for f in (dbt, py, ol):
        f.chmod(0o755)


def _run(task, tmp_path, bash, poison="POISON-FROM-THE-SCHEDULER", extra=None):
    import os
    import subprocess
    env = {**os.environ, "DBT_ENV_SECRET_PASSWORD": poison, **task.kw["env"], "FAKE_SEEN": (tmp_path / "seen").as_posix()}
    env.pop("AIRFLOW_CTX_DAG_RUN_ID", None)                                      # the run's kind comes from `extra` alone
    env.update(extra or {})
    return subprocess.run([bash, "-c", task.kw["bash_command"]], env=env, capture_output=True, text=True, encoding="utf-8")


def test_the_task_reads_the_password_from_the_file_at_run_time_and_never_prints_it(tmp_path, monkeypatch):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    pw = tmp_path / "pw.txt"
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    tasks = _load_dag()
    secret = "s3cr3t-value-0123456789"
    for written in (secret.encode(), secret.encode() + b"\n", secret.encode() + b"\r\n",          # as PowerShell or an editor writes it
                    b"\xef\xbb\xbf" + secret.encode(), b"\xef\xbb\xbf" + secret.encode() + b"\r\n",   # with a UTF-8 BOM
                    secret.encode() + b"\r\nignored second line\r\n"):
        pw.write_bytes(written)
        (tmp_path / "seen").unlink(missing_ok=True)
        r = _run(tasks["dbt_build"], tmp_path, bash)
        assert r.returncode == 0, (written, r.stderr)
        assert (tmp_path / "seen").read_bytes() == secret.encode(), written         # exactly the value: no BOM, no CR, no LF
        assert secret not in r.stdout + r.stderr and "POISON" not in r.stdout + r.stderr
    assert secret not in tasks["dbt_build"].kw["bash_command"]                      # the logged command holds only the path


@pytest.mark.parametrize("content", [None, b"", b"\r\n", b"\xef\xbb\xbf", b"\xef\xbb\xbf\r\n"])
def test_a_missing_or_empty_password_file_stops_the_task_before_dbt_starts(tmp_path, monkeypatch, content):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    pw = tmp_path / "pw.txt"
    if content is not None:
        pw.write_bytes(content)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    tasks = _load_dag()
    for name in ("dbt_build",):
        r = _run(tasks[name], tmp_path, bash)
        assert r.returncode != 0 and "refusing to run" in r.stderr
        assert not (tmp_path / "seen").exists()                                    # dbt never ran
        assert "POISON" not in r.stdout + r.stderr



@pytest.mark.parametrize("unset", ["PGDT_DBT_PASSWORD_FILE", "PGDT_DAG_STATE_DIR"])
def test_an_unset_host_setting_stops_the_tasks_that_connect_and_names_it(tmp_path, monkeypatch, unset):
    """Zetrach-Solution/power-grid-dt-history#1841: the password file and the state folder are host settings (dt/paths.py) with no default in code."""
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_PYTHON", (tmp_path / ".venv" / "bin" / "python").as_posix())
    monkeypatch.delenv(unset)
    tasks = _load_dag()
    for name in ("dbt_build",):
        r = _run(tasks[name], tmp_path, bash)
        assert r.returncode != 0 and "refusing to run" in r.stderr and unset in r.stderr, name
        assert not (tmp_path / "seen").exists()                                    # dbt never ran


def test_the_host_settings_come_from_the_host_env_file_when_the_environment_has_none(tmp_path, monkeypatch):
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_DAG_STATE_DIR=/opt/state   # the state folder\nPGDT_DBT_PASSWORD_FILE=/opt/secrets/pw.txt\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.delenv("PGDT_DAG_STATE_DIR")
    monkeypatch.delenv("PGDT_DBT_PASSWORD_FILE")
    tasks = _load_dag()
    assert (_load_dag.module.STATE_DIR, _load_dag.module.PASSWORD_FILE) == ("/opt/state", "/opt/secrets/pw.txt")
    assert 'PWF="/opt/secrets/pw.txt"' in tasks["dbt_build"].kw["bash_command"]


def test_the_password_is_read_by_the_one_secret_file_reader_of_the_pins_with_its_messages():
    """One reader for every DAG's secret file (orchestration/pgdt_pins.py read_secret_file): pgdt_dbt's password and pgdt_pipeline's DSN."""
    tasks = _load_dag()
    mod = _load_dag.module
    assert mod.READ_PASSWORD == mod.read_secret_file("DBT_ENV_SECRET_PASSWORD", mod.PASSWORD_FILE, "the dbt_runner password")
    assert "the dbt_runner password file is missing or unreadable; refusing to run" in mod.READ_PASSWORD
    assert "the dbt_runner password file is empty; refusing to run" in mod.READ_PASSWORD
    for name in ("dbt_build",):
        assert mod.READ_PASSWORD in tasks[name].kw["bash_command"], name
    dags = REPO / "orchestration" / "dags"
    readers = {f.name: f.read_text(encoding="utf-8").count("head -n 1") for f in (*dags.glob("*.py"), REPO / "orchestration" / "pgdt_pins.py")}
    assert {name: n for name, n in readers.items() if n} == {"pgdt_pins.py": 1}       # no DAG file keeps a reader of its own
    with pytest.raises(ValueError):
        mod.read_secret_file("NOT A NAME", "/srv/secrets/x", "a secret")


# --- the grants and the declared sources -------------------------------------------------------------

def _all_sources():
    """Every declared source, from every file that declares sources: sources.yml (the catalogue) and sources_inputs.yml (internal inputs)."""
    return [s for name in ax.SOURCE_FILES for s in yaml.safe_load(_text("models/" + name))["sources"]]


def test_every_file_of_sources_under_models_is_one_the_checks_read():
    declaring = {p.name for p in (DBT / "models").glob("*.yml") if "sources:" in p.read_text(encoding="utf-8")}
    assert declaring == set(ax.SOURCE_FILES), declaring


def _granted_tables(src):
    """The tables of a source dbt reads and holds a grant on: all but those catalogue_facts.catalogue_only answers true for (#1172, #1489)."""
    return [t for t in src["tables"] if not cf.catalogue_only(src, t)]


def test_the_grants_file_equals_the_declared_sources():
    declared = {f"{src['schema']}.{t['name']}" for src in _all_sources() for t in _granted_tables(src)}
    grants = yaml.safe_load(_text("grants.yml"))
    assert grants["role"] == "dbt_runner" and grants["layer_role"] == "pgdt_transform"   # every privilege below is the layer role's (decision 0065, migrate_079)
    later = {m: set(tables) for m, tables in (grants.get("select_by_migration") or {}).items()}
    assert set(grants["select"]) | set().union(*later.values()) == declared
    assert not set(grants["select"]) & set().union(*later.values())          # a table is granted by exactly one migration
    assert grants["owns_schema"] == "dbt_dev" and grants["owns_schema_by_migration"] == {"061": "dbt_prod"}       # one schema per target of profiles.yml
    owned = {grants["owns_schema"], *grants["owns_schema_by_migration"].values()}
    assert owned == set(yaml.safe_load(_text("dbt_project.yml"))["vars"]["target_schemas"].values())
    assert "validation" in grants["no_access"]
    usage = set(grants["usage"]) | set().union(*[set(u) for u in (grants.get("usage_by_migration") or {}).values()])
    opened = grants.get("no_access_opened_by_migration") or {}
    assert not usage & (set(grants["no_access"]) - set(opened))                # a no_access schema has no USAGE, except the one a named migration opens (lab_data, 047)
    assert opened == {"lab_data": "047"} and "lab_data" in (grants["usage_by_migration"]["047"])
    assert not {"validation", "raw_data"} & (set(opened) | usage)  # validation is never opened: its bridge is reached only through the master-only view
    assert {t.split(".")[0] for t in later.get("034", ())} <= usage            # a schema with a later grant has its USAGE
    for m in later:                                                           # the source's own marker names the same migration
        for src in _all_sources():
            rels = {f"{src['schema']}.{t['name']}" for t in _granted_tables(src)}     # a catalogue-only table beside them (estimates) rides no migration
            if rels and rels <= later[m]:                                    # a source whose every table rides migration m carries its marker; a source that mixes 030's tables and a later one (public_data: 040) has none, grants.yml is the authority
                assert (src.get("meta") or {}).get("grant_migration") == m, (src["name"], m)
            elif rels & later[m]:                                            # a mixed source: public_data, 030's tables, 040's and 202612222200's (#1548)
                assert "grant_migration" not in (src.get("meta") or {}), (src["name"], m)
                assert rels - later[m] <= set(grants["select"]) | {t for k, ts in later.items() if k != m for t in ts}, (src["name"], m)


def test_a_catalogue_only_relation_is_a_catalogue_row_dbt_neither_holds_a_grant_on_nor_reads():
    """The catalogue-only relations (#1172, slice 2b), a source's or one table's (#1489): each has a catalogue row (a sensitivity), is declared
    once, is in no list of grants.yml, and carries no test and no freshness; no SQL of the project calls source() on it, so declaring it never
    makes dbt read a relation it holds no grant on (validation's among them, #1345)."""
    grants = yaml.safe_load(_text("grants.yml"))
    granted = set(grants["select"]) | {t for rels in grants["select_by_migration"].values() for t in rels}
    granted |= {v for views in grants["views_by_migration"].values() for v in views}
    only = [(s, t) for s in _all_sources() for t in s["tables"] if cf.catalogue_only(s, t)]
    assert only
    others = {f"{s['schema']}.{t['name']}" for s in _all_sources() for t in _granted_tables(s)}
    code = "\n".join(p.read_text(encoding="utf-8") for d in ("models", "tests", "macros", "snapshots", "analyses") for p in (DBT / d).rglob("*.sql"))
    by_table = [(s["name"], t["name"]) for s, t in only if not cf.catalogue_only(s, {})]          # the source itself is granted
    assert ("estimates", "estimation_run") in by_table                       # a table-level flag under a granted source (#1489)
    assert ("public_data", "fit_setsubi_pv") in by_table                     # and in the catalogue file, sources.yml (#1500; jepx_spot was, until #2082)
    assert ("public_data_audit", "flow_measured") in by_table                # and under the internal source of the flow audit (#1500)
    assert ("grid", "pv_station_weight") in by_table                         # and grid's three, in sources.yml (#1502)
    assert ("canonical", "audit_scorecard") in by_table                      # and canonical's eighteen, in sources.yml (#1320)
    assert ("metadata", "table_catalog") in by_table                         # and the metadata schema's four, in sources.yml (#1542)
    by_source = {(s["name"], t["name"]) for s, t in only if cf.catalogue_only(s, {})}
    assert {("validation", "flow_truth_rule"), ("staging", "national_holiday")} <= by_source   # a source-level flag, the source named after its schema (#1320)
    assert not [s["name"] for s in _all_sources() if s["name"].endswith("_catalogued")]          # the flag lives in meta alone, never in a name (#1320)
    assert all(s["name"] == s["schema"] for s in _all_sources() if (s.get("meta") or {}).get("catalogue_only")), "a catalogue-only source takes its schema's name"
    for src, t in only:
        rel = f"{src['schema']}.{t['name']}"
        assert not re.search(rf"""source\(\s*['"]{src['name']}['"]\s*,\s*['"]{t['name']}['"]""", code), rel
        assert rel not in granted and rel not in others, rel
        assert t["config"]["meta"]["sensitivity"] is not None, rel
        assert not {"data_tests", "tests", "freshness", "loaded_at_field"} & (set(t) | set(t["config"])), rel
        assert all(not {"data_tests", "tests"} & set(c) for c in t.get("columns") or []), rel


def test_a_table_inherits_catalogue_only_from_its_source_and_its_own_flag_wins():
    """dbt's config inheritance: a table's config.meta overrides its source's meta (#1489)."""
    flagged, plain = {"meta": {"catalogue_only": True}}, {"meta": {"grant_migration": "047"}}
    assert cf.catalogue_only(flagged, {"name": "a"}) and not cf.catalogue_only(plain, {"name": "a"})
    assert cf.catalogue_only(plain, {"name": "a", "config": {"meta": {"catalogue_only": True}}})
    assert not cf.catalogue_only(flagged, {"name": "a", "config": {"meta": {"catalogue_only": False}}})


CATALOGUE_FACTS = ("sensitivity", "usage", "owner", "update_freq", "source")


def _catalogue_facts():
    """{label: config meta} of every table dbt declares: each table of the warehouse's source files and each model (#1172)."""
    out = {f"source {s['name']}.{t['name']}": (t.get("config") or {}).get("meta") or {} for s in _all_sources() for t in s["tables"]}
    out.update({f"model {m['name']}": (m.get("config") or {}).get("meta") or {} for m in _models()})
    return out


def test_every_declared_tables_catalogue_owner_is_one_of_the_projects_owners():
    owners = yaml.safe_load(_text("dbt_project.yml"))["vars"]["owners"]
    facts = _catalogue_facts()
    assert facts and owners
    bad = {k: m.get("owner") for k, m in facts.items() if m.get("owner") is not None and m["owner"] not in owners}
    assert not bad, bad


def retired_sensitivity():
    """The stored value of metadata.table_catalog.sensitivity the naming registry retires (docs/architecture/model.yaml, names, retired; #1502)."""
    names = yaml.safe_load((REPO / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))["names"]["retired"]
    (row,) = [r for r in names if r["kind"] == "stored value" and "metadata.table_catalog.sensitivity" in r["name"]]
    assert row["target"] == "internal"
    return re.match(r"'(\w+)'", row["name"])[1]


def retired_sources():
    """The stored values of metadata.table_catalog.source the naming registry retires, and their target (docs/architecture/model.yaml; #1542)."""
    names = yaml.safe_load((REPO / "docs" / "architecture" / "model.yaml").read_text(encoding="utf-8"))["names"]["retired"]
    (row,) = [r for r in names if r["kind"] == "stored value" and "metadata.table_catalog.source" in r["name"]]
    values = re.findall(r"'(\w+)'", row["name"])
    assert len(values) == 2 and row["target"] == "platform"
    return values, row["target"]


def test_no_declared_table_carries_a_retired_catalogue_source():
    """The catalogue's provenance word for the platform's own bookkeeping is platform (#1542): a declaration that says a retired one fails, as one
    with the retired sensitivity does."""
    retired, target = retired_sources()
    facts = _catalogue_facts()
    bad = {k: m["source"] for k, m in facts.items() if m.get("source") in retired}
    assert not bad, bad
    assert [m["source"] for k, m in facts.items() if k.startswith("source ") and k.endswith(".table_catalog")] == [target]   # the catalogue's own row


def _sensitivity_check():
    """The values the sensitivity CHECK of metadata.table_catalog allows on the warehouse of record: db/init/04_metadata_catalog.sql's, as the
    newest migration that replaces it leaves it (migrate_202612221800, #1502). Until the contract step of #1320 that is the retired value beside its
    target; a declaration may name only the others. init, which builds only an empty volume, keeps the three values it had."""
    pattern = r"CHECK \(sensitivity IN \(([^)]*)\)\)"
    init = re.search(pattern, (REPO / "db" / "init" / "04_metadata_catalog.sql").read_text(encoding="utf-8"))
    assert set(re.findall(r"'([^']*)'", init[1])) == {"public", retired_sensitivity(), "proprietary"}
    check = init
    for path in sorted((REPO / "db").glob("migrate_*.sql")):
        check = re.search(r"ADD CONSTRAINT table_catalog_sensitivity_check " + pattern, path.read_text(encoding="utf-8")) or check
    allowed = set(re.findall(r"'([^']*)'", check[1]))
    assert allowed == {"public", "internal", retired_sensitivity(), "proprietary"}
    return allowed - {retired_sensitivity()}


def test_every_declared_table_carries_the_five_catalogue_facts_with_a_sensitivity_the_catalogue_allows():
    """The five facts of metadata.table_catalog, each key present; sensitivity one of the values its CHECK allows, never the retired one. A table
    the catalogue has no row for carries all five as null, never some."""
    allowed = _sensitivity_check()
    for label, meta in _catalogue_facts().items():
        assert set(CATALOGUE_FACTS) <= set(meta), (label, sorted(set(CATALOGUE_FACTS) - set(meta)))
        if meta["sensitivity"] is None:
            assert all(meta[f] is None for f in CATALOGUE_FACTS), label
        else:
            assert meta["sensitivity"] in allowed, (label, meta["sensitivity"])


def test_every_catalogue_fact_is_english_ascii_text():
    """The language rule (CLAUDE.md): a catalogue fact, and its notes, is English. The parsed value is checked, so a YAML \\u escape does not hide
    other text."""
    bad = {(k, f): m[f] for k, m in _catalogue_facts().items() for f in (*CATALOGUE_FACTS, "notes") if isinstance(m.get(f), str) and not m[f].isascii()}
    assert not bad, bad


# The DDL's types as dbt's contract names them (information_schema's names, which the reader views use too).
_CONTRACT_TYPES = {"text": "text", "timestamptz": "timestamp with time zone"}


def _table_catalog_ddl_columns():
    """[(column, type, not null)] of metadata.table_catalog as the repository's SQL declares it: the CREATE TABLE of db/init/04_metadata_catalog.sql,
    then each ADD COLUMN of a migration, in migration order (migrate_028's usage). Parsed from the text; no database."""
    ddl = (REPO / "db" / "init" / "04_metadata_catalog.sql").read_text(encoding="utf-8")
    body = re.sub(r"--[^\n]*", "", re.search(r"CREATE TABLE IF NOT EXISTS metadata\.table_catalog \((.*?)\n\);", ddl, re.S)[1])
    cols = [(name.lower(), _CONTRACT_TYPES[kind.lower()], "NOT NULL" in rest.upper())
            for name, kind, rest in re.findall(r"^\s*(\w+)\s+(\w+)([^\n]*)", body, re.M) if name.upper() not in ("PRIMARY", "CONSTRAINT", "UNIQUE")]
    for path in sorted((REPO / "db").glob("migrate_*.sql")):
        for name, kind, rest in re.findall(r"ALTER TABLE metadata\.table_catalog ADD COLUMN IF NOT EXISTS (\w+) (\w+)([^;]*);", path.read_text(encoding="utf-8")):
            cols.append((name.lower(), _CONTRACT_TYPES[kind.lower()], "NOT NULL" in rest.upper()))
    return cols


def test_the_generated_table_catalogue_has_metadata_table_catalogs_columns_in_its_order_with_its_types():
    """#1172 slice 2: the model table_catalog (models/catalogue/) is a table with an enforced contract whose columns, their order, their types and their
    NOT NULLs are those metadata.table_catalog's DDL declares, so slice 3 can make the catalogue a view over it without changing what its readers read.
    Its rows come from dbt's graph, never from a typed list or a relation."""
    ddl = _table_catalog_ddl_columns()
    assert [c for c, _t, _n in ddl] == ["schema_name", "table_name", "description", "source", "sensitivity", "update_freq", "owner", "notes",
                                        "updated_at", "usage"]                                       # the parse found the CREATE TABLE and migrate_028
    model = next(m for m in _models() if m["name"] == "table_catalog")
    assert _build_config(model) == {"materialized": "table", "contract": {"enforced": True}}
    assert [(c["name"], c["data_type"], {"type": "not_null"} in (c.get("constraints") or [])) for c in model["columns"]] == ddl
    assert model["constraints"] == [{"type": "primary_key", "columns": ["schema_name", "table_name"]}]
    sql = re.sub(r"--[^\n]*", "", _text("models/catalogue/table_catalog.sql"))
    assert "graph.sources" in sql and "graph.nodes" in sql and "source(" not in sql and "ref(" not in sql
    final = sql[sql.rindex("\nselect"):]
    final = final[:final.index("\nfrom")]
    assert re.findall(r"\bas (\w+),?$", final, re.M) == [c for c, _t, _n in ddl]                    # the query returns them in the same order


def test_every_sensitivity_the_graph_can_give_the_generated_catalogue_is_one_its_check_allows():
    """The model's sensitivity is a declaration's config meta, so its values are held here, before any build, rather than by a dbt accepted_values
    test, whose list would spell a value the retired-names hook refuses (docs/architecture/model.yaml, names). Every properties file under models/
    is read, as the graph reads them all (models/published/ too): a source's own meta, each of its tables' and each model's. The retired value,
    which the CHECK still accepts for one release, is refused (#1502)."""
    allowed = _sensitivity_check()
    found = {}
    for path in sorted((DBT / "models").rglob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for s in doc.get("sources") or []:
            found[f"{path.name}: source {s['name']}"] = ((s.get("config") or {}).get("meta") or {}).get("sensitivity")
            for t in s.get("tables") or []:
                found[f"{path.name}: source {s['name']}.{t['name']}"] = ((t.get("config") or {}).get("meta") or {}).get("sensitivity")
        for m in doc.get("models") or []:
            found[f"{path.name}: model {m['name']}"] = ((m.get("config") or {}).get("meta") or {}).get("sensitivity")
    assert any(v is not None for v in found.values())
    bad = {k: v for k, v in found.items() if v is not None and v not in allowed}
    assert not bad, bad


def test_the_published_datasets_are_sources_of_schema_pub_that_no_model_reads_and_carry_no_dbt_test():
    """dbt connects to the warehouse database only (profiles.yml), so a published dataset's source is a definition, never a relation dbt reads: it is in schema pub
    of the publication database (no warehouse schema has that name; metadata.yml alone declares schema metadata, which the warehouse database has too, so the last
    assertion is what keeps a model from reading the warehouse's), it holds no data test (a test would run against the warehouse database and fail the DAG's build),
    and no model or test names it. Its grant is the publication database's (db/pub/grants.yml), not grants.yml's."""
    files = sorted((DBT / "models" / ax.PUBLISHED_DIR).glob("*.yml"))
    assert files
    for path in files:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert set(doc) == {"version", "sources"}, path.name                                   # sources only: no model, macro or exposure here
        for src in doc["sources"]:
            assert src["name"] == "pgdt_pub" and src["meta"] == {"served_from": "pgdt_pub"}, path.name
            # metadata.yml: the API's build and check tables, and pgdt_pub's member tables, declared to be classified (#1780)
            assert src["schema"] == "pub" or (path.name, src["schema"]) in {("metadata.yml", s) for s in ("metadata", "scenario", "tenancy")}, path.name
            assert "database" not in src, path.name                                             # dbt-postgres refuses another database in docs generate
            for t in src["tables"]:
                assert "data_tests" not in t and "tests" not in t, path.name
                assert all("data_tests" not in c and "tests" not in c for c in t.get("columns") or []), path.name
    for f in list((DBT / "models").glob("*.sql")) + list((DBT / "tests").glob("*.sql")):
        assert "pgdt_pub" not in f.read_text(encoding="utf-8"), f.name


# The tables of pgdt_pub that hold a member's data (#1780), declared in models/published/metadata.yml to classify their columns; no model reads them.
MEMBER_TABLES = ("metadata.access_log", "scenario.scenario_run", "tenancy.tenant")
SERVED_SCHEMAS = ("pub", "pub_internal")


def _personal_data_classes():
    return yaml.safe_load(_text("dbt_project.yml"))["vars"]["personal_data_classes"]


def _declared_tables():
    """[(file, schema.table, the table's entry, is it a model, does it carry meta.dataset)] of every source table and model under models/. A model's
    schema is its config.schema, else its target's (pub for models/pub_build/, var pub_target), else none of pgdt_pub's."""
    out = []
    for path in sorted((DBT / "models").rglob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for s in doc.get("sources") or []:
            for t in s.get("tables") or []:
                dataset = "dataset" in {**(t.get("meta") or {}), **((t.get("config") or {}).get("meta") or {})}
                out.append((path.name, f"{s.get('schema') or s['name']}.{t['name']}", t, False, dataset))
        for m in doc.get("models") or []:
            default = "pub" if "pub_build" in path.parts else ""
            schema = (m.get("config") or {}).get("schema") or default
            dataset = "dataset" in {**(m.get("meta") or {}), **((m.get("config") or {}).get("meta") or {})}
            out.append((path.name, f"{schema}.{m['name']}", m, True, dataset))
    return out


def _class(column):
    return ((column.get("config") or {}).get("meta") or {}).get("personal_data")


def test_every_personal_data_class_is_in_the_one_vocabulary_and_every_column_of_the_member_tables_carries_one():
    """Column-level classification (#1780): a column's config.meta.personal_data names a class of var personal_data_classes, each described, and
    `none` among them. Every column of pgdt_pub's member tables carries one, with its data_type and description; a `none` that could be doubted
    (an organisation's id or name) says why in notes. Each member table carries the five catalogue facts as null (pgdt_pub's catalogue holds its row)."""
    classes = _personal_data_classes()
    assert set(classes) == {"pseudonymous_id", "member_text", "direct_identifier", "network_identifier", "none"} and all(str(v).strip() for v in classes.values())
    tables = _declared_tables()
    bad = [(f, rel, c["name"], _class(c)) for f, rel, t, _, _ in tables for c in t.get("columns") or [] if _class(c) is not None and _class(c) not in classes]
    assert not bad, bad
    member = {rel: t for f, rel, t, is_model, _ in tables if f == "metadata.yml" and not is_model and rel in MEMBER_TABLES}
    assert set(member) == set(MEMBER_TABLES)
    for rel, t in member.items():
        assert t["config"]["meta"] == {**dict.fromkeys(CATALOGUE_FACTS), "retention": t["config"]["meta"].get("retention")}, rel
        assert t["columns"], rel
        for c in t["columns"]:
            assert _class(c) in classes and c.get("data_type") and c["description"].strip(), (rel, c["name"])
            if c["name"] in ("organisation", "tenant_id", "name"):
                assert _class(c) == "none" and c["config"]["meta"]["notes"].strip(), (rel, c["name"])
    assert _class(next(c for c in member["scenario.scenario_run"]["columns"] if c["name"] == "subject")) == "pseudonymous_id"
    assert _class(next(c for c in member["metadata.access_log"]["columns"] if c["name"] == "subject")) == "pseudonymous_id"


def test_every_member_table_states_its_retention_as_configured_and_a_period_names_the_tracked_file_that_deletes_its_rows():
    """Retention as configured (#1802): each member table's config.meta.retention is {period_days, enforced_by}, both null where no code deletes
    its rows, or a whole number of days and a repository file whose text names the table, with the rule it enforces and the ruling's basis
    (#1974). A period is recorded, never chosen here."""
    member = {rel: t for f, rel, t, is_model, _ in _declared_tables() if f == "metadata.yml" and not is_model and rel in MEMBER_TABLES}
    assert set(member) == set(MEMBER_TABLES)
    for rel, t in member.items():
        r = t["config"]["meta"]["retention"]
        if r["period_days"] is None:
            assert r == {"period_days": None, "enforced_by": None}, rel
        else:
            assert set(r) == {"period_days", "enforced_by", "rule", "basis"} and r["rule"] == "age" and r["basis"].strip(), rel
            assert isinstance(r["period_days"], int) and r["period_days"] > 0 and (REPO / r["enforced_by"]).is_file(), rel
            assert rel in (REPO / r["enforced_by"]).read_text(encoding="utf-8"), rel


def test_no_model_or_test_reads_a_member_table():
    """The member tables are declared to be classified, never read: no SQL or Python under dbt/models or dbt/tests calls source() on one."""
    code = "\n".join(p.read_text(encoding="utf-8") for d in ("models", "tests", "macros") for p in (DBT / d).rglob("*") if p.suffix in (".sql", ".py"))
    for rel in MEMBER_TABLES:
        table = rel.split(".")[1]
        assert not re.search(rf"""source\(\s*['"]pgdt_pub['"]\s*,\s*['"]{table}['"]""", code), rel


def test_no_served_table_or_dataset_declares_a_column_of_a_personal_data_class():
    """Data minimisation (#1780): no relation of a served schema of pgdt_pub (pub, pub_internal), as a source or as a model of models/pub_build/,
    and no relation that carries meta.dataset, declares a column whose class is not `none`."""
    served = [(f, rel, t) for f, rel, t, _, dataset in _declared_tables() if dataset or rel.split(".")[0] in SERVED_SCHEMAS]
    assert any(rel.startswith("pub.") for _, rel, _ in served) and any(rel.startswith("pub_internal.") for _, rel, _ in served)
    bad = [(f, rel, c["name"], _class(c)) for f, rel, t in served for c in t.get("columns") or [] if _class(c) not in (None, "none")]
    assert not bad, bad


def test_the_published_dataset_descriptions_carry_no_typed_count():
    import re
    bad = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])|when it was written|(?<![\d,])\d+ (?:of|stations|cells|substations)")
    for path in sorted((DBT / "models" / ax.PUBLISHED_DIR).glob("*.yml")):
        for where, text in _descriptions(yaml.safe_load(path.read_text(encoding="utf-8"))):
            assert not bad.search(text), (path.name, where, bad.search(text).group(0))


# --- the guard, rendered (not only read) ----------------------------------------------------------

class _Refused(Exception):
    pass


class _Rows:
    def __init__(self, value):
        self.rows = [] if value is None else [(value,)]
        self.columns = [types.SimpleNamespace(values=lambda v=value: [v])]


def _render_guard(port=15432, host="127.0.0.1", schema="dbt_dev", identity=None, execute=True, pins=None, name="dev", environ=None, user="dbt_runner",
                  which="build", store_failures=False, session=None, read_only=None, full_refresh=False):
    """Render macros/guards.sql's pgdt_assert_safe_target() with jinja2 and a stand-in dbt context. `which` and `store_failures` are dbt's flags (the command and
    --store-failures); `session` is what the ci target's query answers (current_user, transaction_read_only, the copy's mark), None for no answer;
    `read_only` is what the prod target's read-only check in pgdt_verify answers (transaction_read_only), None for no answer.
    Returns None when the guard lets the target through; raises _Refused with dbt's message otherwise."""
    import jinja2

    pinned = {"pinned_port": 15432, "pinned_system_identifier": RECORD_ID,
              "target_schemas": {"dev": "dbt_dev", "prod": "dbt_prod"}, "prod_dag_id": "pgdt_dbt", "prod_test_dag_id": "pgdt_verify",
              "prod_full_refresh_run_kinds": yaml.safe_load(_text("dbt_project.yml"))["vars"]["prod_full_refresh_run_kinds"],
              "ci_target": yaml.safe_load(_text("dbt_project.yml"))["vars"]["ci_target"],
              "ci_read_target": yaml.safe_load(_text("dbt_project.yml"))["vars"]["ci_read_target"],
              "verify_read_target": yaml.safe_load(_text("dbt_project.yml"))["vars"]["verify_read_target"]}
    pinned.update(pins or {})

    def raise_compiler_error(msg):
        raise _Refused(msg)

    env = jinja2.Environment()
    template = env.from_string(_text("macros/guards.sql") + "{{ pgdt_assert_safe_target() }}")
    template.render(
        target=types.SimpleNamespace(host=host, port=port, schema=schema, dbname="lab_database", name=name, user=user),
        var=lambda key: pinned[key],
        env_var=lambda key, default=None: (environ or {}).get(key, default),
        execute=execute,
        flags=types.SimpleNamespace(WHICH=which, STORE_FAILURES=store_failures, FULL_REFRESH=full_refresh),
        run_query=lambda sql: (types.SimpleNamespace(rows=[] if session is None else [session]) if "current_user" in sql
                               else _Rows(read_only) if "transaction_read_only" in sql else _Rows(identity)),
        exceptions=types.SimpleNamespace(raise_compiler_error=raise_compiler_error),
    )


def test_the_guard_lets_the_warehouse_of_record_through():
    _render_guard(identity=RECORD_ID)


def test_the_guard_refuses_an_unexpected_port_even_with_the_records_identity():
    with pytest.raises(_Refused, match="port 15433 is not the warehouse of record's"):
        _render_guard(port=15433, identity=RECORD_ID)


def test_the_guard_refuses_a_wrong_server_identity_on_the_right_port():
    with pytest.raises(_Refused, match="not the warehouse of record's pinned value"):
        _render_guard(identity="1234567890123456789")           # another server's identifier


def test_the_guard_refuses_the_frozen_windows_warehouse_by_its_port_and_by_its_identity():
    # E13: the Windows warehouse is read-only from T0 and dbt_runner is NOLOGIN there; dbt refuses it before it connects for a model.
    with pytest.raises(_Refused, match="port 5432 is not the warehouse of record's"):
        _render_guard(port=5432, identity=WINDOWS_ID)
    with pytest.raises(_Refused, match="not the warehouse of record's pinned value"):
        _render_guard(identity=WINDOWS_ID)


def test_the_guard_refuses_a_server_that_does_not_say_who_it_is():
    with pytest.raises(_Refused, match="unknown means refuse"):
        _render_guard(identity=None)


def test_the_guard_refuses_a_non_local_host_and_another_schema():
    with pytest.raises(_Refused, match="not local"):
        _render_guard(host="10.1.2.3", identity=RECORD_ID)
    with pytest.raises(_Refused, match="writes only dbt_dev"):
        _render_guard(schema="canonical", identity=RECORD_ID)


AIRFLOW = {"AIRFLOW_CTX_DAG_ID": "pgdt_dbt"}


def test_the_guard_lets_the_prod_target_through_only_inside_the_dag():
    _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=AIRFLOW)
    for environ in (None, {"AIRFLOW_CTX_DAG_ID": ""}, {"AIRFLOW_CTX_DAG_ID": "pgdt_check_results"}):     # a manual run, an empty id, another DAG
        with pytest.raises(_Refused, match="the prod target runs only in the Airflow DAG pgdt_dbt"):
            _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=environ)
    _render_guard(name="dev", schema="dbt_dev", identity=RECORD_ID)                  # dev needs no Airflow: the agents' manual runs


def test_a_production_full_refresh_runs_only_in_a_run_airflow_starts_itself():
    """The project lead's condition on migrate_202612181610's approval (#1247): a --full-refresh on prod, which drops the reader views with CASCADE, runs
    only in a run of pgdt_dbt that Airflow starts itself, never by hand or from an agent job (a manual__ run, pgdt_pipeline's trigger among them)."""
    assert yaml.safe_load(_text("dbt_project.yml"))["vars"]["prod_full_refresh_run_kinds"] == ["scheduled", "asset_triggered"]
    for run_id in ("asset_triggered__2026-12-18T00:00:00+00:00", "scheduled__2026-12-18T00:00:00+00:00"):
        _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ={**AIRFLOW, "AIRFLOW_CTX_DAG_RUN_ID": run_id}, full_refresh=True)
    for run_id in (None, "", "manual__2026-12-18T00:00:00+00:00", "backfill__2026-12-18T00:00:00+00:00", "asset_triggered", "x_asset_triggered__1"):
        environ = {**AIRFLOW} if run_id is None else {**AIRFLOW, "AIRFLOW_CTX_DAG_RUN_ID": run_id}
        for execute in (False, True):                                                                   # a parse refuses it too, before it connects
            with pytest.raises(_Refused, match="in production --full-refresh runs only in a run of the Airflow DAG pgdt_dbt that Airflow starts itself"):
                _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=environ, full_refresh=True, execute=execute)
    _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ={**AIRFLOW, "AIRFLOW_CTX_DAG_RUN_ID": "manual__1"})   # a manual build: no full refresh
    _render_guard(name="dev", schema="dbt_dev", identity=RECORD_ID, full_refresh=True)                   # dev: the way to try a change


VERIFY = {"AIRFLOW_CTX_DAG_ID": "pgdt_verify"}


def test_the_nightly_check_runs_the_prod_target_for_dbt_test_and_source_freshness_alone_on_a_read_only_session():
    """pgdt_verify runs the contracts' tests (#492) and source freshness (#1642) on production: `dbt test` with no stored failure, or `dbt source
    freshness` (flags.WHICH 'freshness'), and a session the server makes read only. Every other command stays refused there."""
    for which in ("test", "freshness"):
        _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=VERIFY, which=which, read_only="on")
        _render_guard(name="prod", schema="dbt_prod", environ=VERIFY, which=which, execute=False)                 # a parse asks the server nothing
        for answer in ("off", None):                                                                              # a writable session, or no answer
            with pytest.raises(_Refused, match="the prod target's session is not read only"):
                _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=VERIFY, which=which, read_only=answer)
    for which in ("build", "run", "seed", "snapshot", "run-operation", "compile", "show"):
        for execute in (False, True):
            with pytest.raises(_Refused, match=re.escape(f"in the Airflow DAG pgdt_verify the prod target runs `dbt test`, never storing failures, "
                                                         f"or `dbt source freshness` alone, not `dbt {which}`")):
                _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=VERIFY, which=which, read_only="on", execute=execute)
    with pytest.raises(_Refused, match="not `dbt test` --store-failures"):
        _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=VERIFY, which="test", store_failures=True, read_only="on")
    with pytest.raises(_Refused, match="not the warehouse of record's pinned value"):                              # the server's pins still hold
        _render_guard(name="prod", schema="dbt_prod", identity=WINDOWS_ID, environ=VERIFY, which="test", read_only="on")
    _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=AIRFLOW, which="build")              # pgdt_dbt's build asks nothing more
    for environ in (None, {"AIRFLOW_CTX_DAG_ID": "pgdt_check_results"}):                                         # freshness on prod: pgdt_verify's alone
        with pytest.raises(_Refused, match="the prod target runs only in the Airflow DAG pgdt_dbt"):
            _render_guard(name="prod", schema="dbt_prod", identity=RECORD_ID, environ=environ, which="freshness", read_only="on")


def test_the_guard_refuses_a_target_writing_another_targets_schema_or_an_unknown_target():
    with pytest.raises(_Refused, match="the target dev writes only dbt_dev"):
        _render_guard(name="dev", schema="dbt_prod", identity=RECORD_ID)
    with pytest.raises(_Refused, match="the target prod writes only dbt_prod"):
        _render_guard(name="prod", schema="dbt_dev", identity=RECORD_ID, environ=AIRFLOW)
    with pytest.raises(_Refused, match="target 'staging' is not one of dev, prod"):
        _render_guard(name="staging", schema="dbt_staging", identity=RECORD_ID)


def _parse_env():
    """The parse placeholders of conf/deploy/build_bundle.py, which the contracts' `dbt ls` below uses too."""
    spec = importlib.util.spec_from_file_location("parse_env_build_bundle", REPO / "conf" / "deploy" / "build_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.PARSE_ENV


def test_the_parse_placeholders_meet_the_guard_in_a_parse_and_a_run_against_them_still_proves_the_server():
    """The contracts' `dbt ls` and the bundle build parse the project, which renders the on-run-start guard with execute false: its host, port and target checks run, its server check
    does not. The placeholders were port 5432 when the pin moved to 15432 (2026-12-04), and every parse was refused. The guard itself is not relaxed for a parse."""
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    env = _parse_env()
    assert env["DBT_PORT"] == str(pins["pinned_port"]) and env["DBT_HOST"] == "127.0.0.1"                # read from the pin, not typed
    _render_guard(port=int(env["DBT_PORT"]), host=env["DBT_HOST"], execute=False)                       # a parse goes through
    with pytest.raises(_Refused, match="unknown means refuse"):
        _render_guard(port=int(env["DBT_PORT"]), host=env["DBT_HOST"], execute=True, identity=None)     # a run must still prove the server
    with pytest.raises(_Refused, match="port 5432 is not the warehouse of record's"):
        _render_guard(port=5432, execute=False)                                                             # the old placeholder: the parse C43 met


def _schema_for(target_name, custom=None, resource_type="model", store_failures=None, store_failures_as=None, package="pgdt", fqn=("pgdt", "substation_pv")):
    """Render macros/guards.sql's generate_schema_name() for one node, as dbt calls it when it parses (with the node's config already built)."""
    import jinja2

    def raise_compiler_error(msg):
        raise _Refused(msg)

    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    template = jinja2.Environment().from_string(_text("macros/guards.sql") + "{{ generate_schema_name(custom, node) }}")
    return template.render(target=types.SimpleNamespace(name=target_name, schema="ignored"), var=lambda key: pins[key], custom=custom,
                           node=types.SimpleNamespace(name=fqn[-1], resource_type=resource_type, package_name=package, fqn=list(fqn),
                                                      config=types.SimpleNamespace(store_failures=store_failures, store_failures_as=store_failures_as)),
                           exceptions=types.SimpleNamespace(raise_compiler_error=raise_compiler_error)).strip()


def test_the_schema_of_every_node_is_its_targets_and_no_model_names_its_own():
    assert _schema_for("dev") == "dbt_dev" and _schema_for("prod") == "dbt_prod"
    assert _schema_for("prod", custom="dbt_test__audit", resource_type="test") == "dbt_prod"      # stored failures stay in the target's schema
    with pytest.raises(_Refused, match="a model writes only its target's schema"):
        _schema_for("prod", custom="canonical")
    with pytest.raises(_Refused, match="target 'staging' has no schema"):
        _schema_for("staging")


def test_the_one_custom_schema_is_elementarys_own_beside_the_targets():
    """#1115: the elementary package's models land in <target schema>_elementary; the name alone admits nothing for another package or a model of ours."""
    assert _schema_for("dev", custom="elementary", package="elementary") == "dbt_dev_elementary"
    assert _schema_for("prod", custom="elementary", package="elementary") == "dbt_prod_elementary"
    assert _schema_for("ci", custom="elementary", package="elementary") == "dbt_ci_elementary"       # never created: the ci target builds nothing
    assert _schema_for("prod", custom="elementary", package="elementary", resource_type="test") == "dbt_prod"
    for package in ("pgdt", "dbt_utils"):
        with pytest.raises(_Refused, match="a model writes only its target's schema"):
            _schema_for("prod", custom="elementary", package=package)
    with pytest.raises(_Refused, match="a model writes only its target's schema"):
        _schema_for("prod", custom="canonical", package="elementary")


READER = ("pgdt", "reader_views", "reader_substation_pv")


def test_a_reader_view_lands_in_its_reader_schema_and_no_other_model_may_name_one():
    """#1245: the views readers read over dbt_prod are dbt models in models/reader_views/, each in its schema of today (vars.reader_schemas); the name
    admits nothing for a model outside that folder, another package, a test, or a schema off the list."""
    schemas = yaml.safe_load(_text("dbt_project.yml"))["vars"]["reader_schemas"]
    assert schemas == ["canonical", "grid", "public_data", "staging"]
    for target in ("prod", "ci", "ci_read"):
        for schema in schemas:
            assert _schema_for(target, custom=schema, fqn=READER) == schema
    assert _schema_for("prod", custom="canonical", fqn=READER, resource_type="test") == "dbt_prod"           # a test on it stores failures at home
    for kw in ({"fqn": ("pgdt", "substation_pv")}, {"fqn": ("pgdt", "reader_views")}, {"fqn": ("pgdt", "marts", "reader_substation_pv")},
               {"fqn": READER, "package": "dbt_utils"}, {"fqn": READER, "resource_type": "seed"}):
        with pytest.raises(_Refused, match="a model writes only its target's schema"):
            _schema_for("prod", custom="canonical", **kw)
    for schema in ("dbt_prod", "metadata", "lab_data", "public"):
        with pytest.raises(_Refused, match="a model writes only its target's schema"):
            _schema_for("prod", custom=schema, fqn=READER)


def test_the_reader_views_are_contracted_documented_views_built_by_every_target_but_dev():
    """#1245: a view (never a table or a materialized view, so a build replaces only it), its contract enforced, its descriptions persisted to the
    database, and off on dev, whose login may create only in dbt_dev; ci and ci_read parse it, so C43 sees one set of declarations."""
    folder = yaml.safe_load(_text("dbt_project.yml"))["models"]["pgdt"]["reader_views"]
    assert folder["+materialized"] == "view" and folder["+contract"] == {"enforced": True}
    assert folder["+persist_docs"] == {"relation": True, "columns": True}
    assert folder["+enabled"] == "{{ (target.name != 'dev') | as_bool }}"


# --- the ci target: dbt's tests in the gates workflow's database job, on the development copy, as the read-only role --------------------------------

CI_SESSION = ("pgdt_ci_ro", "on", "development")          # current_user, transaction_read_only, the copy's mark


def _render_ci(**kw):
    return _render_guard(**{"name": "ci", "schema": "dbt_ci", "host": "pgdt-dev-db", "port": 5432, "user": "pgdt_ci_ro", "which": "test",
                            "session": CI_SESSION, "identity": None, **kw})


def test_the_ci_target_runs_dbt_test_on_the_copy_as_the_read_only_role():
    """The development copy is not local, not on the pinned port, and has its own identity: the ci target trades those pins for the session's own answers."""
    _render_ci()
    _render_ci(execute=False, session=None)                       # a parse asks the server nothing


@pytest.mark.parametrize("which", ["run", "build", "seed", "snapshot", "run-operation", "compile", "show", "generate", "freshness", "parse", "retry"])
def test_the_ci_target_refuses_every_command_but_test_even_when_it_only_parses(which):
    for execute in (False, True):
        with pytest.raises(_Refused, match=f"the ci target runs `dbt test` alone, not `dbt {which}`"):
            _render_ci(which=which, execute=execute)


def test_the_ci_target_refuses_to_store_failures_by_flag_and_by_config():
    with pytest.raises(_Refused, match=r"never stores failures \(--store-failures\)"):
        _render_ci(store_failures=True, execute=False)
    for config in ({"store_failures": True}, {"store_failures_as": "table"}, {"store_failures_as": "view"}):
        with pytest.raises(_Refused, match="store_failures on substation_pv: the ci target never stores failures"):
            _schema_for("ci", resource_type="test", **config)
    assert _schema_for("ci", resource_type="test") == "dbt_ci" and _schema_for("ci", resource_type="test", store_failures=False) == "dbt_ci"
    assert _schema_for("ci", resource_type="test", store_failures_as="ephemeral") == "dbt_ci"       # dbt's own word for "store nothing"
    assert _schema_for("ci") == "dbt_ci"                                                              # a model is named there and never built (only `test` runs)
    assert _schema_for("dev", resource_type="test", store_failures=True) == "dbt_dev"                 # the other targets keep stored failures in their own schema


@pytest.mark.parametrize("session, why", [(("pgdt_platform", "on", "development"), "the ci session is pgdt_platform, not pgdt_ci_ro"),
                                          (("pgdt_ci_ro", "off", "development"), "the ci session is not read only"),
                                          (("pgdt_ci_ro", "on", ""), "does not carry the development copy's mark"),
                                          (None, "the ci session did not say who it is; unknown means refuse")])
def test_the_ci_target_refuses_a_session_that_is_not_the_read_only_role_on_the_copy(session, why):
    """The warehouse of record and the frozen servers carry no copy's mark (db/dev_database.py sets it on the restored copy alone)."""
    with pytest.raises(_Refused, match=re.escape(why)):
        _render_ci(session=session)


def test_the_ci_target_refuses_another_user_or_schema_before_it_connects():
    with pytest.raises(_Refused, match="the ci target connects as pgdt_ci_ro alone, not dbt_runner"):
        _render_ci(user="dbt_runner", execute=False)
    with pytest.raises(_Refused, match="the target ci names only dbt_ci"):
        _render_ci(schema="dbt_prod", execute=False)


# --- the ci_read target: the tests that read labelled data (contracts C1, C33 and C34, #1230), as the read layer pgdt_read ------------------------------

CI_READ_SESSION = ("pgdt_read", "on", "development")       # current_user after the profile's SET ROLE, transaction_read_only, the copy's mark


def _render_ci_read(**kw):
    return _render_guard(**{"name": "ci_read", "schema": "dbt_ci", "host": "pgdt-dev-db", "port": 5432, "user": "pgdt_ci_ro", "which": "test",
                            "session": CI_READ_SESSION, "identity": None, **kw})


def test_the_ci_read_target_is_the_ci_login_with_the_read_layer_set_as_its_role():
    """The test identity of the label tests: the ci target's login, host, port and database, and the role pgdt_read set on every connection
    (dbt-postgres's `role`), never pgdt_transform. Its pins are the ci target's but for the login and the role the session must show."""
    outputs = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]
    ci, ci_read = outputs["ci"], outputs["ci_read"]
    assert ci_read["role"] == "pgdt_read" and "role" not in ci
    assert {k: v for k, v in ci_read.items() if k != "role"} == ci
    v = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    pins, ci_pins = v["ci_read_target"], v["ci_target"]
    assert pins == {**{k: x for k, x in ci_pins.items() if k != "role"}, "login": ci_pins["role"], "role": "pgdt_read"}
    assert pins["login"] == ci_read["user"] and pins["role"] == ci_read["role"]
    grants = yaml.safe_load(_text("grants.yml"))
    assert pins["role"] != grants["layer_role"] and pins["login"] not in (grants["role"], grants["dev_role"])


def test_the_ci_read_target_runs_dbt_test_as_pgdt_read_on_the_copy():
    _render_ci_read()
    _render_ci_read(execute=False, session=None)                   # a parse asks the server nothing


@pytest.mark.parametrize("session, why", [(("pgdt_ci_ro", "on", "development"), "the ci_read session is pgdt_ci_ro, not pgdt_read"),
                                          (("pgdt_transform", "on", "development"), "the ci_read session is pgdt_transform, not pgdt_read"),
                                          (("pgdt_read", "off", "development"), "the ci_read session is not read only"),
                                          (("pgdt_read", "on", ""), "does not carry the development copy's mark"),
                                          (None, "the ci_read session did not say who it is; unknown means refuse")])
def test_the_ci_read_target_refuses_a_session_that_is_not_the_read_layer_read_only_on_the_copy(session, why):
    """A session whose role was not set (the login itself), or that is the transform role, is refused before the first test."""
    with pytest.raises(_Refused, match=re.escape(why)):
        _render_ci_read(session=session)


def test_the_ci_read_target_refuses_another_command_user_or_schema_and_stored_failures():
    for which in ("build", "run", "seed", "compile"):
        with pytest.raises(_Refused, match=f"the ci_read target runs `dbt test` alone, not `dbt {which}`"):
            _render_ci_read(which=which, execute=False)
    with pytest.raises(_Refused, match="the ci_read target connects as pgdt_ci_ro alone, not dbt_runner"):
        _render_ci_read(user="dbt_runner", execute=False)
    with pytest.raises(_Refused, match="the target ci_read names only dbt_ci"):
        _render_ci_read(schema="dbt_prod", execute=False)
    with pytest.raises(_Refused, match=r"the ci_read target never stores failures \(--store-failures\)"):
        _render_ci_read(store_failures=True, execute=False)
    with pytest.raises(_Refused, match="store_failures on substation_pv: the ci_read target never stores failures"):
        _schema_for("ci_read", resource_type="test", store_failures=True)
    assert _schema_for("ci_read", resource_type="test") == "dbt_ci"


# --- the verify_read target: the same tests, nightly, on the warehouse of record as the nightly test identity pgdt_verify_ro (#1482) --------------------

VERIFY_READ_SESSION = ("pgdt_read", "on", RECORD_ID)       # current_user after the profile's SET ROLE, transaction_read_only, the server's system_identifier


def _render_verify_read(**kw):
    return _render_guard(**{"name": "verify_read", "schema": "dbt_verify", "user": "pgdt_verify_ro", "which": "test", "environ": VERIFY,
                            "session": VERIFY_READ_SESSION, **kw})


def test_the_verify_read_target_is_ci_read_s_twin_on_the_warehouse_as_the_nightly_test_identity():
    """The prod target's host, port and database with the login of migrate_202612241900, the role pgdt_read set on every connection, and the password
    from DBT_ENV_SECRET_PASSWORD (pgdt_pins.DBT_SECRETS reads its file); never a login of pgdt_transform."""
    outputs = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]
    prod, ci_read, verify = outputs["prod"], outputs["ci_read"], outputs["verify_read"]
    assert {k: verify[k] for k in ("host", "port", "dbname", "password")} == {k: prod[k] for k in ("host", "port", "dbname", "password")}
    assert verify["user"] == "pgdt_verify_ro" and verify["role"] == ci_read["role"] == "pgdt_read"
    assert verify["threads"] == 1 and verify["retries"] == 5
    v = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    pins = v["verify_read_target"]
    assert pins == {"schema": verify["schema"], "login": verify["user"], "role": verify["role"], "command": "test", "dag_id": v["prod_test_dag_id"]}
    grants = yaml.safe_load(_text("grants.yml"))
    assert pins["role"] != grants["layer_role"] and pins["login"] not in (grants["role"], grants["dev_role"])
    assert "pgdt_verify_ro" in (REPO / "db" / "migrate_202612241900_verify_ro_role.sql").read_text(encoding="utf-8")


def test_the_verify_read_target_runs_dbt_test_as_pgdt_read_on_the_warehouse_inside_pgdt_verify():
    _render_verify_read()
    _render_verify_read(execute=False, session=None)               # a parse asks the server nothing


@pytest.mark.parametrize("session, why", [(("pgdt_verify_ro", "on", RECORD_ID), "the verify_read session is pgdt_verify_ro, not pgdt_read"),
                                          (("pgdt_transform", "on", RECORD_ID), "the verify_read session is pgdt_transform, not pgdt_read"),
                                          (("pgdt_read", "off", RECORD_ID), "the verify_read session is not read only"),
                                          (("pgdt_read", "on", WINDOWS_ID), "is not the warehouse of record's pinned value"),
                                          (("pgdt_read", "on", None), "is not the warehouse of record's pinned value"),
                                          (None, "the verify_read session did not say who it is; unknown means refuse")])
def test_the_verify_read_target_refuses_a_session_that_is_not_the_read_layer_read_only_on_the_warehouse(session, why):
    with pytest.raises(_Refused, match=re.escape(why)):
        _render_verify_read(session=session)


def test_the_verify_read_target_refuses_another_command_dag_user_or_schema_and_stored_failures():
    for which in ("build", "run", "seed", "compile", "freshness"):
        with pytest.raises(_Refused, match=re.escape(f"the verify_read target runs `dbt test` alone, never storing failures, not `dbt {which}`")):
            _render_verify_read(which=which, execute=False)
    for environ in (None, {"AIRFLOW_CTX_DAG_ID": ""}, AIRFLOW):                       # by hand, an empty id, pgdt_dbt
        with pytest.raises(_Refused, match="the verify_read target runs only in the Airflow DAG pgdt_verify"):
            _render_verify_read(environ=environ, execute=False)
    for user in ("dbt_runner", "pgdt_ci_ro", "dbt_dev_runner"):
        with pytest.raises(_Refused, match=f"the verify_read target connects as pgdt_verify_ro alone, not {user}"):
            _render_verify_read(user=user, execute=False)
    with pytest.raises(_Refused, match="the target verify_read names only dbt_verify"):
        _render_verify_read(schema="dbt_prod", execute=False)
    with pytest.raises(_Refused, match="not `dbt test` --store-failures"):
        _render_verify_read(store_failures=True, execute=False)
    with pytest.raises(_Refused, match="store_failures on substation_pv: the verify_read target never stores failures"):
        _schema_for("verify_read", resource_type="test", store_failures=True)
    assert _schema_for("verify_read", resource_type="test") == "dbt_verify" and _schema_for("ci_read", resource_type="test") == "dbt_ci"


def test_the_label_tests_are_tagged_and_enabled_for_the_ci_read_and_verify_read_targets_alone():
    """No other target has them, so the production build, the prod target's nightly test and the ci target's selection never run them as a role that
    may not read labels. The folder holds the three contracts, each naming the one it is to replace, and reads no ref(). pgdt_verify runs them nightly
    (#1482), but no CI step runs them on the development copy yet, so the runner keeps the three contracts."""
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    cfg = yaml.safe_load(_text("dbt_project.yml"))["data_tests"]["pgdt"]["label_contracts"]
    assert cfg == {"+tags": ["label_tests"], "+enabled": "{{ (target.name in ('ci_read', 'verify_read')) | as_bool }}"}
    folder = DBT / "tests" / "label_contracts"
    tests = sorted(folder.glob("*.sql"))
    assert [p.stem.split("_", 1)[0] for p in tests] == ["c01", "c33", "c34"]
    described = {t["name"]: t["description"] for t in yaml.safe_load((folder / "_label_contracts.yml").read_text(encoding="utf-8"))["data_tests"]}
    readme = (folder / "README.md").read_text(encoding="utf-8")
    for p, cid in zip(tests, ("C1", "C33", "C34"), strict=True):
        text = p.read_text(encoding="utf-8")
        assert text.startswith(f"-- Contract {cid}:") and "ref(" not in re.sub(r"--[^\n]*", "", text), p.name
        assert described[p.stem].startswith(f"Contract {cid}, also in governance/check_contracts.py"), p.name
        assert f"\n# {cid} " in runner, cid                        # the runner keeps it until a CI step runs the test too
        assert f"| {cid} | `{p.name}` |" in readme, p.name
    assert "dbt test --target ci_read --select tag:label_tests" in readme and "dbt test --target verify_read --select tag:label_tests" in readme
    contracts = DBT / "tests" / "contracts"
    assert not [p for cid in ("c01", "c33", "c34") for p in contracts.glob(f"{cid}_*.sql")]   # not in the folder the ci and prod targets select


def test_each_retirement_check_is_a_label_test_described_and_mapped():
    """retirement/ sits under label_contracts/, so it inherits the tag and the ci_read-only enablement; each check is described, in the README's
    table, reads no ref() and names no contract it would replace (#1249)."""
    folder = DBT / "tests" / "label_contracts" / "retirement"
    checks = sorted(folder.glob("*.sql"))
    described = {t["name"]: t["description"] for t in yaml.safe_load((folder / "_retirement.yml").read_text(encoding="utf-8"))["data_tests"]}
    readme = (folder.parent / "README.md").read_text(encoding="utf-8")
    assert checks and set(described) == {p.stem for p in checks}
    for p in checks:
        text = p.read_text(encoding="utf-8")
        assert text.startswith("-- Retirement check for validation.") and "ref(" not in re.sub(r"--[^\n]*", "", text), p.name
        assert described[p.stem].startswith("Retirement check for ") and "Contract C" not in described[p.stem], p.name
        assert f"`retirement/{p.name}`" in readme, p.name


def test_the_ci_branch_leaves_the_other_targets_pins_as_they_were():
    """dev and prod still meet every pin; a dev or prod run in the job (any host but local) is refused as before."""
    _render_guard(identity=RECORD_ID, which="build")
    with pytest.raises(_Refused, match="not local"):
        _render_guard(host="pgdt-dev-db", port=5432, identity=RECORD_ID, which="test")


def test_the_identity_is_not_read_when_dbt_only_parses():
    _render_guard(execute=False, identity=None)                   # parse does not execute on-run-start queries


def test_the_rendered_pins_are_the_ones_in_dbt_project_yml():
    v = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    _render_guard(pins=v, identity=str(v["pinned_system_identifier"]))


# --- the lake target: dbt-duckdb serving one scenario run's KPIs into pgdt_pub (#1400) ----------------------------------------------------------------

LAKE_RUN = "0b7c3a52-4d1e-4f7a-9c2b-1e5f6a7b8c9d"
LAKE_ENV = {"AIRFLOW_CTX_DAG_ID": "scenario_run", "PGDT_SCENARIO_RUN_ID": LAKE_RUN}
LAKE_MODEL = "model.pgdt.scenario_result_kpi"


def _render_lake(which="build", full_refresh=False, environ=LAKE_ENV, database="pgdt_pub", schema="scenario", selected=(LAKE_MODEL,),
                 session="pub_scenario_runner", execute=True):
    """Render pgdt_assert_safe_target() for the lake target with jinja2 and a stand-in dbt context: `selected` is dbt's selected_resources, `session`
    what the attached publication database answers for current_user (None for no answer)."""
    import jinja2

    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    asked = []

    def raise_compiler_error(msg):
        raise _Refused(msg)

    def run_query(sql):
        asked.append(sql)
        return _Rows(session)

    jinja2.Environment().from_string(_text("macros/guards.sql") + "{{ pgdt_assert_safe_target() }}").render(
        target=types.SimpleNamespace(name="lake", database=database, schema=schema, host=None, port=None, user=None),
        var=lambda key: pins[key], env_var=lambda key, default=None: environ.get(key, default), execute=execute, modules=types.SimpleNamespace(re=re),
        flags=types.SimpleNamespace(WHICH=which, STORE_FAILURES=False, FULL_REFRESH=full_refresh), run_query=run_query, selected_resources=list(selected),
        graph={"nodes": {LAKE_MODEL: {"tags": ["scenario_lake"]}, "model.pgdt.substation_pv": {"tags": []}}},
        exceptions=types.SimpleNamespace(raise_compiler_error=raise_compiler_error))
    return asked


def test_the_lake_target_is_duckdb_attaching_the_catalog_read_only_and_pgdt_pub_as_its_target():
    lake = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]["lake"]
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["lake_target"]
    assert lake["type"] == "duckdb" and lake["path"] == ":memory:" and (lake["database"], lake["schema"]) == (pins["database"], pins["schema"])
    attach = {a["alias"]: a for a in lake["attach"]}
    assert attach["lakehouse"]["type"] == "iceberg" and attach["lakehouse"]["read_only"] is True and "PYICEBERG_CATALOG__DEFAULT__URI" in attach["lakehouse"]["options"]["endpoint"]
    assert attach[pins["database"]]["type"] == "postgres" and "DBT_ENV_SECRET_PUB_DSN_RUNNER" in attach[pins["database"]]["path"]     # dbt scrubs it
    assert "read_only" not in attach[pins["database"]] and set(lake["extensions"]) == {"iceberg", "postgres"}
    assert "PYICEBERG_CATALOG__DEFAULT__CREDENTIAL" in lake["secrets"][0]["client_id"] and "password" not in lake
    # INSERT ... VALUES, never COPY: the served table is under row-level security, where PostgreSQL refuses COPY FROM; a remote temp schema would need a CREATE
    assert lake["settings"] == {"pg_query_mode": "PLAIN_QUERY_TEXT"} and "uses_remote_temp_schema" not in lake
    others = {n: t for n, t in yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"].items() if n != "lake"}
    assert others and all("settings" not in t and "pg_query_mode" not in str(t) for t in others.values())
    # the DAG's own run id pattern and variable
    source = (REPO / "orchestration" / "dags" / "scenario_run.py").read_text(encoding="utf-8")
    assert f'RUN_ID_PATTERN = "{pins["run_id_pattern"]}"' in source and f'"{pins["run_id_var"]}"' in source and f'DAG_ID = "{pins["dag_id"]}"' in source


def test_the_lake_target_builds_its_tag_inside_the_dag_as_the_runner_and_asks_who_it_is():
    asked = _render_lake()
    assert asked == ["select * from postgres_query('pgdt_pub', 'select current_user::text')"]
    assert _render_lake(execute=False, session=None) == []                                                 # a parse asks nothing


@pytest.mark.parametrize("kw, refusal", [
    ({"which": "run"}, "the lake target runs `dbt build` alone"), ({"which": "test"}, "the lake target runs `dbt build` alone"),
    ({"full_refresh": True}, "never --full-refresh"),
    ({"environ": {"PGDT_SCENARIO_RUN_ID": LAKE_RUN}}, "runs only in the Airflow DAG scenario_run"),
    ({"environ": {**LAKE_ENV, "AIRFLOW_CTX_DAG_ID": "pgdt_dbt"}}, "runs only in the Airflow DAG scenario_run"),
    ({"environ": {**LAKE_ENV, "PGDT_SCENARIO_RUN_ID": "x'; drop table scenario.scenario_run; --"}}, "is not a scenario run id"),
    ({"environ": {"AIRFLOW_CTX_DAG_ID": "scenario_run"}}, "is not a scenario run id"),
    ({"schema": "pub"}, "writes only pgdt_pub.scenario"), ({"database": "lakehouse"}, "writes only pgdt_pub.scenario"),
    ({"selected": (LAKE_MODEL, "model.pgdt.substation_pv")}, "builds only tag:scenario_lake, not model.pgdt.substation_pv"),
    ({"selected": ("seed.pgdt.area_aggregates",)}, "builds only tag:scenario_lake"),
    ({"session": "pub_owner"}, "session is pub_owner, not pub_scenario_runner"), ({"session": None}, "not pub_scenario_runner"),
])
def test_the_lake_target_refuses_anything_but_its_one_build(kw, refusal):
    with pytest.raises(_Refused, match=re.escape(refusal)):
        _render_lake(**kw)


def test_the_lake_target_names_its_own_schema_and_its_models_are_off_on_every_other_target():
    assert _schema_for("lake") == "scenario" and _schema_for("lake", custom="dbt_test__audit", resource_type="test") == "scenario"
    folder = yaml.safe_load(_text("dbt_project.yml"))["models"]["pgdt"]["scenario"]
    assert folder == {"+tags": ["scenario_lake"], "+enabled": "{{ (target.name == 'lake') | as_bool }}"}
    source = yaml.safe_load(_text("models/scenario/scenario.yml"))["sources"][0]
    # the source is the lake's and the pub target's, which reads base_case_headroom (#1671); the models stay the lake target's
    assert source["config"]["enabled"] == "{{ (target.name in ['lake', 'pub']) | as_bool }}" and source["database"] == "lakehouse"
    assert "base_case_headroom" in [t["name"] for t in source["tables"]]
    assert 'dbt.source("scenario_lake", "base_case_headroom")' in _text("models/pub_build/stg_pub__headroom.py")
    for model in ("scenario_result_kpi", "scenario_result_hourly"):                                         # #1564: the hourly delta beside the KPIs
        sql = _text(f"models/scenario/{model}.sql")
        assert "materialized='incremental', incremental_strategy='append', full_refresh=false" in sql      # appends; dbt never replaces it
        assert f"source('scenario_lake', '{model}')" in sql and model in [t["name"] for t in source["tables"]]
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["lake_target"]
    assert pins["hourly_stations_max"] == 10 and "lake.hourly_stations_max | int" in _text("models/scenario/scenario_result_hourly.sql")


# --- the pub target: dbt-duckdb building pgdt_pub's read models for one unsealed run (#1439) ---------------------------------------------------------

PUB_MODEL, PUB_STAGE = "model.pgdt.pub_key_number", "model.pgdt.stg_pub__key_number"
PUB_RECORD, PUB_RECORD_STAGE, PUB_RECORD_TEST = "model.pgdt.pub_build_info", "model.pgdt.stg_pub__build_info", "test.pgdt.pub_build_info_is_the_stage"
RECORD = (PUB_RECORD_STAGE, PUB_RECORD, PUB_RECORD_TEST)                                       # tag:pub_record, the build record's own step


def _render_pub(which="build", full_refresh=False, run="r1", database="pgdt_pub", schema="pub", selected=(PUB_STAGE, PUB_MODEL),
                session=("pub_build_w", 1, 0), execute=True):
    """Render pgdt_assert_safe_target() for the pub target: `session` is what pgdt_pub answers (current_user, the run's build_info rows, its seal rows)."""
    import jinja2

    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]
    asked = []

    def raise_compiler_error(msg):
        raise _Refused(msg)

    def run_query(sql):
        asked.append(sql)
        return types.SimpleNamespace(rows=[] if session is None else [session])

    jinja2.Environment().from_string(_text("macros/guards.sql") + "{{ pgdt_assert_safe_target() }}").render(
        target=types.SimpleNamespace(name="pub", database=database, schema=schema, host=None, port=None, user=None),
        var=lambda key: pins[key], env_var=lambda key, default=None: {"PGDT_PUB_RUN_ID": run}.get(key, default), execute=execute,
        modules=types.SimpleNamespace(re=re), flags=types.SimpleNamespace(WHICH=which, STORE_FAILURES=False, FULL_REFRESH=full_refresh),
        run_query=run_query, selected_resources=list(selected),
        graph={"nodes": {PUB_MODEL: {"tags": ["pub_build"], "resource_type": "model", "database": "pgdt_pub"},
                         PUB_STAGE: {"tags": ["pub_build"], "resource_type": "model", "database": "memory"},
                         PUB_RECORD: {"tags": ["pub_build", "pub_record"], "resource_type": "model", "database": "pgdt_pub"},
                         PUB_RECORD_STAGE: {"tags": ["pub_build", "pub_record"], "resource_type": "model", "database": "memory"},
                         PUB_RECORD_TEST: {"tags": ["pub_build", "pub_record"], "resource_type": "test", "database": "memory"},
                         LAKE_MODEL: {"tags": ["scenario_lake"], "resource_type": "model", "database": "pgdt_pub"}}},
        exceptions=types.SimpleNamespace(raise_compiler_error=raise_compiler_error))
    return asked


def test_the_pub_target_is_duckdb_attaching_the_lake_read_only_and_pgdt_pub_and_builds_its_tag_for_a_recorded_unsealed_run():
    outputs = yaml.safe_load(_text("profiles.yml"))["pgdt"]["outputs"]
    pub, lake = outputs["pub"], outputs["lake"]
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["pub_target"]
    assert pub["type"] == "duckdb" and pub["path"] == ":memory:" and (pub["database"], pub["schema"]) == (pins["database"], pins["schema"])
    assert [(a["alias"], a["type"]) for a in pub["attach"]] == [("lakehouse", "iceberg"), ("pgdt_pub", "postgres")]
    assert "DBT_ENV_SECRET_PUB_DSN_BUILD" in pub["attach"][1]["path"] and "read_only" not in pub["attach"][1]
    # the lake as the lake target attaches it (#1671): the same catalog, read only, the same secret from PyIceberg's settings; no second credential
    assert pub["attach"][0] == lake["attach"][0] and pub["attach"][0]["read_only"] is True and pub["secrets"] == lake["secrets"]
    assert pub["extensions"] == ["iceberg", "postgres"] and "password" not in pub and "settings" not in pub
    (asked,) = _render_pub()
    assert asked.startswith("select * from postgres_query('pgdt_pub', 'select current_user::text, ") and "''run_sealed''" in asked and "''r1''" in asked
    assert _render_pub(execute=False, session=None) == []                                                     # a parse asks nothing
    assert _render_pub(selected=(PUB_STAGE,), session=("pub_build_w", 1, 1))                                 # the stage alone writes nothing: a sealed run may be read
    assert _schema_for("pub") == "pub" and yaml.safe_load(_text("dbt_project.yml"))["models"]["pgdt"]["pub_build"] == {
        "+tags": ["pub_build"], "+enabled": "{{ (target.name == 'pub') | as_bool }}"}


def test_every_runbook_build_on_the_pub_target_sets_the_lake_settings_its_every_connection_attaches():
    # the pub target creates the lake's secret and attaches `lakehouse` on every connection, so a step that reads no lake opens it too
    lines = (REPO / "RUNBOOK.md").read_text(encoding="utf-8").splitlines()
    builds = [i for i, line in enumerate(lines) if "dbt build --target pub" in line]
    assert len(builds) >= 4                                                                     # steps 2, 4, 5 and 6 of the publication fill
    for i in builds:
        start = max(j for j in range(i + 1) if lines[j].lstrip().startswith("cd dbt && "))
        command = "\n".join(lines[start:i + 1])
        assert "PYICEBERG_CATALOG__DEFAULT__URI=" in command and "PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=" in command, lines[i]


@pytest.mark.parametrize("kw, refusal", [
    ({"which": "run"}, "the pub target runs `dbt build` alone"), ({"full_refresh": True}, "never --full-refresh"),
    ({"run": "x'; drop table pub.key_number; --"}, "is not a publication run id"), ({"run": ""}, "is not a publication run id"),
    ({"schema": "scenario"}, "writes only pgdt_pub.pub"),
    ({"selected": (PUB_MODEL, LAKE_MODEL)}, "builds only tag:pub_build, not " + LAKE_MODEL),
    ({"session": ("pub_owner", 1, 0)}, "session is pub_owner, not pub_build_w"), ({"session": None}, "session is unknown"),
    ({"session": ("pub_build_w", 0, 0)}, "is not in metadata.build_info"), ({"session": ("pub_build_w", 1, 1)}, "is sealed"),
    ({"selected": (*RECORD, PUB_MODEL)}, "the build record (tag:pub_record) is its own step"),                  # the record beside the run's build
    ({"selected": (PUB_RECORD, PUB_MODEL), "session": ("pub_build_w", 0, 0)}, "the build record (tag:pub_record) is its own step"),
    ({"selected": RECORD, "session": ("pub_build_w", 1, 1)}, "is sealed"),                                      # nor is a sealed run recorded
    ({"selected": RECORD, "session": ("pub_build_w", 0, 1)}, "is sealed"),
    ({"selected": RECORD, "session": ("pub_owner", 0, 0)}, "session is pub_owner, not pub_build_w"),
])
def test_the_pub_target_refuses_anything_but_one_unsealed_runs_build(kw, refusal):
    with pytest.raises(_Refused, match=re.escape(refusal)):
        _render_pub(**kw)


def test_the_build_record_alone_runs_without_a_record_of_the_run_and_the_run_needs_it():
    # tag:pub_record writes metadata.build_info first: alone, it runs for an unsealed run not recorded yet (or recorded: the merge leaves it, and
    # pub_build_info_is_the_stage judges it); every other model that writes pgdt_pub still needs the record
    for session in (("pub_build_w", 0, 0), ("pub_build_w", 1, 0)):
        (asked,) = _render_pub(selected=RECORD, session=session)
        assert "metadata.build_info" in asked and "''run_sealed''" in asked
    assert _render_pub(selected=(PUB_RECORD_STAGE,), session=("pub_build_w", 0, 1))                         # the stage alone writes nothing
    with pytest.raises(_Refused, match="is not in metadata.build_info: load the build record first"):
        _render_pub(selected=(PUB_STAGE, PUB_MODEL), session=("pub_build_w", 0, 0))
    pins = yaml.safe_load(_text("dbt_project.yml"))["vars"]["pub_target"]
    assert pins["record_tag"] == "pub_record" and "pub.record_tag in node.tags" in _text("macros/guards.sql")


def test_every_column_the_model_selects_is_declared_in_schema_yml_so_the_docs_describe_all_of_them():
    """The catalogue showed 6 columns for substation_pv while schema.yml declared 5 (Validator, 10-15): n_com_mesh was missing."""
    sql = re.sub(r"--[^\n]*", "", _text("models/substation_pv.sql"))
    picked = re.findall(r"\bas\s+(\w+)\s*,?\s*$|^\s*(?:a\.)?(\w+)\s*,\s*$", sql, re.M)
    selected = {first or second for first, second in picked}
    declared = {c["name"] for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "substation_pv" for c in m["columns"]}
    assert selected == {"utility", "station_id", "pv_res_kw", "pv_com_kw", "pv_total_kw", "n_com_mesh"}
    assert selected == declared, (selected, declared)


def _descriptions(node, path=""):
    """Every `description` text in a dbt properties file, with where it was found."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "description" and isinstance(v, str):
                yield f"{path}/{k}", v
            else:
                yield from _descriptions(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _descriptions(v, f"{path}[{i}]")


def test_no_description_the_docs_site_shows_carries_a_typed_count():
    """The dbt docs site is reader-visible (data-platform-0.1.0 consistency audit, B1 and S4). A station or cell count typed into a
    description is a number nobody produced and, for the station-count ladder's internal rungs, a number that must not be printed at all.
    The basis is described in words ("the substations that have a service-area polygon"), never by its size."""
    import re
    bad = re.compile(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])|when it was written|(?<![\d,])\d+ (?:of|stations|cells|substations)")
    for path in [DBT / "models" / "sources.yml", *_model_files()]:
        for where, text in _descriptions(yaml.safe_load(path.read_text(encoding="utf-8"))):
            assert not bad.search(text), (path.name, where, bad.search(text).group(0))
    assert list(_descriptions({"a": [{"description": "581,339 cells when it was written"}]}))        # the walker finds nested ones
    assert bad.search("the 57 stations with no counterpart") and bad.search("6,095 stations when it was written")


def test_the_eight_pv_descriptions_say_certified_and_the_overview_replaces_dbts_welcome():
    """data-platform-0.1.3 (docs/product/copy/data-platform.md): the PV sources are FIT certified capacity, and the catalogue home says what it is."""
    sources = yaml.safe_load(_text("models/sources.yml"))["sources"]
    tables = {t["name"]: t for src in sources for t in src.get("tables", [])}
    described = [tables[n]["description"].split("\n\n{{ doc(")[0] for n in ("pv_mesh_1km", "pv_com_mesh_1km", "pv_capacity_cell", "substation_pv_area_weighted")]      # the readable inputs table (#252) follows the PM's wording
    model = next(m for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "substation_pv")
    described += [model["description"]] + [c["description"] for c in model["columns"] if c["name"] in ("pv_res_kw", "pv_com_kw", "pv_total_kw")]
    assert len(described) == 8 and all(d.startswith("Certified ") for d in described), described
    assert "Strangler of" not in model["description"]
    overview = _text("models/overview.md")
    assert "{% docs __overview__ %}" in overview and "{% enddocs %}" in overview
    assert "Nothing in it is a published figure." in overview and "internal preview: not for publication" in overview
    # the wording is the PM's, placed as given: every description and the overview text are in docs/product/copy/data-platform.md
    copy = (REPO / "docs" / "product" / "copy" / "data-platform.md").read_text(encoding="utf-8")
    for d in described:
        assert d in copy, d
    body = overview.split("{% docs __overview__ %}")[1].split("{% enddocs %}")[0]
    assert [l for l in body.splitlines() if l.strip() and not l.startswith("#")][0].strip() in copy



# --- the scaffold (macros/scaffold.sql), rendered: what it prints is what this project's own rules accept ------------------------------------

def _scaffold(call, guard=lambda: ""):
    """Render one scaffold macro with jinja2 and a stand-in dbt context; returns {file: block} from its `==> file <==` headers."""
    import jinja2

    printed = []

    def raise_compiler_error(msg):
        raise _Refused(msg)

    jinja2.Environment().from_string(_text("macros/scaffold.sql") + "{{ " + call + " }}").render(
        print=lambda s: printed.append(s) or "", pgdt_assert_safe_target=guard, modules=types.SimpleNamespace(re=re),
        exceptions=types.SimpleNamespace(raise_compiler_error=raise_compiler_error))
    assert len(printed) == 1
    return dict(re.findall(r"^==> (\S+) <==\n(.*?)(?=\n==> |\Z)", printed[0], re.S | re.M))


_COLS = "[{'name': 'utility', 'description': 'The utility area.'}, {'name': 'station_id', 'description': 'The station, \"as\" the register names it.'}, "\
        "{'name': 'peak_mw', 'description': 'Highest net flow, in MW.'}]"


def test_the_scaffold_prints_a_model_its_entry_and_its_key_tests_as_the_project_writes_them():
    out = _scaffold(f"scaffold_model('station_peak', 'The peak of each station.', ['estimates', 'estimated_demand_fy2024'], {_COLS}, ['utility', 'station_id'])")
    assert set(out) == {"models/station_peak.sql", "models/schema.yml"}                                   # no test file: the tests are in the entry
    sql = out["models/station_peak.sql"]
    assert "{{ source('estimates', 'estimated_demand_fy2024') }}" in sql                                 # the rules a model is held to
    assert not re.search(r"\b(create|drop|alter|insert|update|delete|truncate)\b", re.sub(r"--[^\n]*", "", sql), re.I) and "schema=" not in sql
    entry = yaml.safe_load("models:\n" + out["models/schema.yml"])["models"]
    assert [m["name"] for m in entry] == ["station_peak"] and entry[0]["description"] == "The peak of each station."
    cols = {c["name"]: c for c in entry[0]["columns"]}
    assert cols["station_id"]["description"] == 'The station, "as" the register names it.' and all(c["description"] for c in cols.values())
    assert cols["utility"]["data_tests"] == ["not_null", {"dbt_utils.at_least_one": {                     # the first key column: not empty
        "description": "Fails when the model built no rows: an empty build passes every not_null test."}}]
    assert cols["station_id"]["data_tests"] == ["not_null"] and "data_tests" not in cols["peak_mw"]
    assert entry[0]["data_tests"] == [{"dbt_utils.unique_combination_of_columns": {                     # a two-column key: dbt_utils' test on the model
        "arguments": {"combination_of_columns": ["utility", "station_id"]},
        "description": "(utility, station_id) is the key; any row returned is a key held by more than one row."}}]
    assert list(entry[0]) == ["name", "description", "data_tests", "columns"]                            # where the project's entries carry it


def test_a_one_column_key_is_unique_in_the_entry_and_needs_no_singular_test():
    out = _scaffold("scaffold_model('mesh_peak', 'The peak of each mesh.', ['canonical', 'mesh_substation_allocation'], "
                    "[{'name': 'mesh_code', 'description': 'The mesh.'}], ['mesh_code'])")
    assert set(out) == {"models/mesh_peak.sql", "models/schema.yml"}
    entry = yaml.safe_load("models:\n" + out["models/schema.yml"])["models"][0]
    tests = entry["columns"][0]["data_tests"]
    assert tests[:2] == ["not_null", "unique"] and list(tests[2]) == ["dbt_utils.at_least_one"] and "data_tests" not in entry


# The models whose emptiness a singular test checks instead of dbt_utils.at_least_one: station_features, per product
# (tests/station_features_not_empty.sql), and substation_pv, which never had a not-empty test (its dbt_utils.equality test against the
# allocation, substation_pv_covers_allocation, fails on an empty build while the allocation has rows).
NOT_EMPTY_ELSEWHERE = {"station_features", "substation_pv"}


def test_each_model_is_held_not_empty_by_dbt_utils_on_its_first_key_column():
    """#493: dbt_utils.at_least_one, with a description, on the first column of each model's key test; one singular not-empty test left."""
    held = {}
    for m in _models():
        for c in m["columns"]:
            for t in c.get("data_tests") or []:
                if isinstance(t, dict) and "dbt_utils.at_least_one" in t:
                    assert "not_null" in c["data_tests"] and t["dbt_utils.at_least_one"]["description"].strip(), m["name"]
                    held.setdefault(m["name"], []).append(c["name"])
    assert held == {m: [k[0]] for m, k in PACKAGE_KEYS.items() if m not in NOT_EMPTY_ELSEWHERE} | {m: [k] for m, k in ONE_COLUMN_KEYS.items()}
    assert sorted(p.name for p in (DBT / "tests").glob("*_not_empty.sql")) == ["station_features_not_empty.sql"]


# The models whose key is dbt_utils.unique_combination_of_columns, each on the key the table it replaced declared (the singular tests
# tests/<model>_key_unique.sql it took over grouped by the same columns).
PACKAGE_KEYS = {
    "crosswalk_utility_area": ["mesh_code"], "fit_pv_city_solar": ["city_key"], "input_coverage": ["utility", "fiscal_year"],
    "mesh_city_map": ["mesh_1km"], "pv_cell_weight": ["utility_area", "mesh_code"], "pv_mesh_1km": ["mesh_1km"], "pv_rollup_movement": ["class"],
    "pv_rollup_report": ["item"], "station_features": ["node_id", "product"], "substation_mesh": ["utility", "station_id"],
    "substation_pv_area_weighted": ["utility", "station_id"], "substation_pv": ["utility", "station_id"],
    "substation_load_substation_locations": ["utility", "station_id"], "substation_load_line_flows": ["utility", "equipment_id", "hour"],
    "substation_load_capacity_tables": ["utility", "official_code"], "substation_load_area_pv_potential": ["utility", "hour"],
    "substation_load_area_pv_curtailment": ["utility", "hour"], "dim_substation": ["utility", "register_station_id"],
    "substation_load_tokyo_circuit_members": ["busbar", "circuit", "substation"], "substation_load_tokyo_circuit_grades": ["busbar", "circuit"],
    "substation_load_tokyo_circuit_connections": ["busbar", "circuit", "direct_customers", "generators"],
    "substation_load_tokyo_duplicate_line_series": ["equipment_id", "fiscal_year"],
    "table_catalog": ["schema_name", "table_name"],
    "estimate_run_hourly": ["utility", "substation", "hour"], "estimate_run_area_totals": ["run_id", "utility"],
    "fit_pv_installed_capacity": ["fiscal_year", "area_label_ja"],                  # FIT capacity for every fiscal year (#1548)
    "substation_load_pv_registry_size_bands": ["fiscal_year", "utility"],           # the size bands of every fiscal year (#1641)
    "substation_load_pv_capacity_commercial_cells": ["fiscal_year", "mesh_code"],   # the commercial cells of every fiscal year (#1963)
}
# The models whose key is one column, held by dbt's own unique test beside not_null (the scaffold's form for a key of one column).
ONE_COLUMN_KEYS = {
    "pv_capacity_cell": "mesh_code", "substation_load_grid_cells": "mesh_code", "substation_load_population_census_cells": "mesh_code",
    "substation_load_pv_capacity_residential_cells": "mesh_code",
    "substation_load_economic_census_cells": "mesh_code", "substation_load_tokyo_line_endpoints": "equipment_id",
    "substation_load_area_aggregates": "utility",
    "stg_ksj__railway_station": "station_group_code",
    "stg_estat__econ_census_2021_mesh500": "mesh_code",
    "stg_estat__census_2020_mesh500": "mesh_code",
    "evaluation_set": "node_id",
    "champion_run": "utility",                                                      # one row per area (#1715)
}


def _dbt_lock_hash(pinned):
    """package-lock.yml's sha1_hash as dbt-core 1.12 computes it (dbt/task/deps.py, _create_sha1_hash) for hub packages: the sorted JSON of each
    package's spec, with its defaults and the entry as written. Measured against the lock `dbt deps` wrote for dbt_utils alone (#753)."""
    import hashlib
    import json
    specs = sorted(json.dumps({"package": p["package"], "version": str(p["version"]), "install_prerelease": False,
                               "unrendered": {"package": p["package"], "version": str(p["version"])}}, sort_keys=True) for p in pinned)
    return hashlib.sha1("\n".join(specs).encode("utf-8")).hexdigest()


def test_the_lock_hash_is_the_one_dbt_deps_wrote_for_dbt_utils_alone():
    """The hash function above, against the lock of commit d6260ab, which `dbt deps` wrote (#753)."""
    assert _dbt_lock_hash([{"package": "dbt-labs/dbt_utils", "version": "1.3.0"}]) == "226ae69cdfbc9367e2aa2c472b01f99dbce11de0"


def _elementary_tests():
    """(model, test name, body) of every elementary test on a model."""
    return [(m["name"], name, body) for m in _models() for t in m.get("data_tests") or [] for name, body in t.items() if name.startswith("elementary.")]


ESTIMATE_SWITCH = "{{ (target.name == 'estimate') | as_bool }}"
ESTIMATE_MODELS = {"estimate_run_hourly", "estimate_run_area_totals"}


def test_elementary_is_on_for_the_estimate_target_alone_and_each_test_names_its_harm():
    """#1115, #1389: elementary's models in their own schema, and at most six of its tests, each with the harm it prevents in a comment above it.
    Its models are on for the estimate target alone, a DuckDB file dbt may write; its tests on warehouse models stay off until a migration creates
    dbt_dev_elementary and dbt_prod_elementary (neither dbt login may create a schema), and its test on the estimate run's totals carries the switch.
    Its test materialization is adopted for DuckDB alone (macros/elementary.sql), never by the project-wide flag, so Postgres tests run on dbt's own."""
    project = yaml.safe_load(_text("dbt_project.yml"))
    assert project["models"]["elementary"] == {"+schema": "elementary", "+enabled": ESTIMATE_SWITCH}
    assert project["models"]["pgdt"]["estimate_outputs"]["+enabled"] == ESTIMATE_SWITCH
    assert "require_explicit_package_overrides_for_builtin_materializations" not in project["flags"]
    adopted = re.sub(r"\{#.*?#\}", "", _text("macros/elementary.sql"), flags=re.S)
    assert re.findall(r"\{%-?\s*materialization\s+(\w+),\s*adapter='(\w+)'", adopted) == [("test", "duckdb")]
    tests = _elementary_tests()
    assert 0 < len(tests) <= 6
    assert {name for _m, name, _b in tests} == {"elementary.schema_changes", "elementary.volume_anomalies", "elementary.all_columns_anomalies"}
    for model, name, body in tests:
        switch = ESTIMATE_SWITCH if model in ESTIMATE_MODELS else False
        assert body["config"] == {"enabled": switch, "severity": "warn"}, (model, name)
        assert body["description"].strip(), (model, name)
    for path in _model_files():
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if line.strip().startswith("- elementary."):
                assert "Harm prevented:" in "\n".join(lines[max(0, i - 3):i]), (path.name, i + 1)


def test_dbt_utils_is_locked_and_holds_each_model_key_that_a_singular_test_held():
    """decision 0059: dbt_utils at one exact version, the lock naming the same one; its key test on each model, with a description; no singular key test left."""
    pinned = yaml.safe_load(_text("packages.yml"))["packages"]
    locked = yaml.safe_load(_text("package-lock.yml"))
    assert [p["package"] for p in pinned] == ["dbt-labs/dbt_utils", "elementary-data/elementary"]
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", str(p["version"])) for p in pinned)
    assert [(p["package"], str(p["version"])) for p in locked["packages"]] == [(p["package"], str(p["version"])) for p in pinned]
    assert locked["sha1_hash"] == _dbt_lock_hash(pinned)                 # what `dbt deps` compares: a stale hash makes it resolve again and rewrite the lock
    assert "dbt_packages/" in _text(".gitignore").splitlines()
    keys = {}
    for m in _models():
        for t in m.get("data_tests") or []:
            (name, body), = t.items()
            assert body["description"].strip(), m["name"]
            if name == "dbt_utils.unique_combination_of_columns":
                keys[m["name"]] = body["arguments"]["combination_of_columns"]
    assert keys == PACKAGE_KEYS
    assert not list((DBT / "tests").glob("*_key_unique.sql"))


def test_every_engine_input_is_a_view_with_an_enforced_contract_that_names_the_file_it_stands_for():
    """models/engine_inputs/<engine>/ (docs/proposals/2026-12-15_engine_input_contracts.md): views with an enforced contract, set once for the folder
    in dbt_project.yml; each column carries a description and the data_type the contract checks, in the order the query returns the columns; each
    model names the engine's file it stands for (meta.engine_input), and no two name the same file."""
    folder = yaml.safe_load(_text("dbt_project.yml"))["models"]["pgdt"]["engine_inputs"]
    assert {k: v for k, v in folder.items() if k.startswith("+")} == {"+materialized": "view", "+contract": {"enforced": True}}
    root = DBT / "models" / "engine_inputs"
    entries = {m["name"]: m for p in _model_files() if root in p.parents for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"]}
    queries = {p.stem: re.sub(r"--[^\n]*", "", p.read_text(encoding="utf-8")) for p in root.rglob("*.sql")}
    assert queries and set(queries) == set(entries)
    files = [m["config"]["meta"]["engine_input"] for m in entries.values()]
    assert len(files) == len(set(files))
    for name, m in entries.items():
        assert not {"materialized", "contract"} & set(m["config"]), name                                   # the folder's setting holds
        assert m["description"].strip() and all(c["description"].strip() and c.get("data_type") for c in m["columns"]), name
        assert re.findall(r"\bas (\w+),?\s*$", queries[name], re.M) == [c["name"] for c in m["columns"]], name


ENGINE_GRANT = "{{ (['pgdt_engine'] if target.name == 'prod' else []) | as_native }}"


def _render(text, target_name, seen=None):
    """Render dbt Jinja with a stand-in target and relation; as_native records the native value it is handed."""
    import jinja2

    env = jinja2.Environment()
    env.filters["as_native"] = lambda v: (seen.append(v) if seen is not None else None) or v
    return env.from_string(text).render(target=types.SimpleNamespace(name=target_name), this=types.SimpleNamespace(schema="dbt_prod"))


def test_the_engines_inputs_are_granted_to_the_engines_login_alone_on_prod_by_the_folder():
    """#1725: one grant for models/engine_inputs/substation_load/, SELECT to pgdt_engine by dbt's grants and USAGE on the schema by a post-hook,
    on the prod target only; no model of the folder sets grants or a hook itself."""
    folder = yaml.safe_load(_text("dbt_project.yml"))["models"]["pgdt"]["engine_inputs"]
    assert {k for k in folder if not k.startswith("+")} == {"substation_load"}
    assert folder["substation_load"] == {"+grants": {"select": ENGINE_GRANT}, "+post-hook": "{{ pgdt_engine_input_usage() }}"}
    for name, expected in (("prod", ["pgdt_engine"]), ("dev", []), ("ci", []), ("ci_read", []), ("estimate", [])):
        seen: list = []
        _render(ENGINE_GRANT, name, seen)
        assert seen == [expected], name
    root = DBT / "models" / "engine_inputs" / "substation_load"
    models = [m for p in _model_files() if root in p.parents for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"]]
    assert models and {m["name"] for m in models} == {p.stem for p in root.glob("*.sql")}           # every model of the folder takes the folder's grant
    assert not [m["name"] for m in models if {"grants", "post-hook", "post_hook"} & set(m.get("config") or {})]
    assert not [p.name for p in root.glob("*.sql") if re.search(r"\bconfig\s*\(", re.sub(r"--[^\n]*", "", p.read_text(encoding="utf-8")))]


def test_the_usage_macro_grants_the_schema_on_prod_and_is_empty_elsewhere():
    macro = _text("macros/engine_inputs.sql") + "{{ pgdt_engine_input_usage() }}"
    assert _render(macro, "prod").strip() == "grant usage on schema dbt_prod to pgdt_engine"
    for name in ("dev", "ci", "ci_read"):
        assert _render(macro, name).strip() == "", name
    assert "on-run-end" not in _text("dbt_project.yml")                                                # it would run under dbt test too


# The four keys every column of a conformed model carries in meta (decision 0082 point 7, #1263): the unit of its values, its grain, the concept
# it names (a row of docs/GLOSSARY.md) and the schema.table.column it is read from.
CONFORMED_META = {"unit", "grain", "concept", "system_of_record"}


def test_every_conformed_model_is_silver_contracted_and_each_column_names_its_unit_grain_concept_and_system_of_record():
    """models/conformed/ (#1263): an enforced contract and meta.layer silver on each model; each column a description, the data_type the contract
    checks, in the order the final select returns them, and the four meta keys, its concept a term of the glossary named in its description, its
    system of record a schema.table.column. A capacity column is named <meaning>_mw and its unit is MW. The match rule never joins on a name."""
    root = DBT / "models" / "conformed"
    entries = {m["name"]: m for p in _model_files() if root in p.parents for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"]}
    queries = {p.stem: re.sub(r"--[^\n]*", "", p.read_text(encoding="utf-8")) for p in root.glob("*.sql")}
    assert set(entries) == set(queries) == {"dim_substation", "dim_substation_match_exception"}
    glossary = (REPO / "docs" / "GLOSSARY.md").read_text(encoding="utf-8")
    for name, m in entries.items():
        assert m["config"]["contract"] == {"enforced": True} and m["config"]["meta"]["layer"] == "silver", name
        assert m["description"].strip(), name
        final = re.split(r"^select\s*$", queries[name], flags=re.M)[-1].split("\nfrom")[0]
        assert re.findall(r"\bas (\w+),?\s*$", final, re.M) == [c["name"] for c in m["columns"]], name
        assert not re.search(r"\b(name|name_norm|norm2|station_name)\b", queries[name]), name
        for c in m["columns"]:
            where = f"{name}.{c['name']}"
            assert c["description"].strip() and c.get("data_type"), where
            meta = c.get("meta") or {}
            assert set(meta) == CONFORMED_META and all(str(meta[k]).strip() for k in CONFORMED_META), where
            assert f"| {meta['concept']}" in glossary and meta["concept"].lower() in c["description"].lower(), where
            assert re.fullmatch(r"[a-z_]+\.[a-z_]+\.[a-z_]+", meta["system_of_record"]), where
            if "capacity" in c["name"] and c["data_type"] == "numeric":
                assert c["name"].endswith("_mw") and meta["unit"] == "MW" and "in MW" in c["description"], where
    capacities = [c["name"] for c in entries["dim_substation"]["columns"] if c["name"].endswith("_capacity_mw")]
    assert capacities == ["operating_capacity_mw", "equipment_capacity_mw", "available_capacity_mw"]       # each concept once
    # The location and its coordinate source (#1756): the register's point, and the source-catalogue id of the document it was read from, held
    # to source_catalog as the capacities' source ids are; a located station without one is a coordinate_not_traced exception.
    columns = {c["name"]: c for c in entries["dim_substation"]["columns"]}
    assert {k: columns[k]["meta"]["system_of_record"] for k in ("longitude", "latitude", "coordinate_source_id")} == {
        "longitude": "estimates.substation_master.lon",
        "latitude": "estimates.substation_master.lat",
        "coordinate_source_id": "canonical.haihen_roster.src_coord",
    }
    for k in ("equipment_capacity_source_id", "available_capacity_source_id", "coordinate_source_id"):
        assert {"relationships": {"arguments": {"to": "ref('source_catalog')", "field": "source_id"}}} in columns[k]["data_tests"], k
    reasons = next(c for c in entries["dim_substation_match_exception"]["columns"] if c["name"] == "reason")["data_tests"][1]
    assert "coordinate_not_traced" in reasons["accepted_values"]["arguments"]["values"]
    assert "'coordinate_not_traced'" in queries["dim_substation_match_exception"]
    assert (DBT / "tests" / "dim_substation_every_location_is_traced_or_an_exception.sql").is_file()


# Every copy of a conformed column outside models/conformed/, as docs/DATA_CONTRACT.md §1 ("Capacity concepts") lists it: <table>.<column> -> its
# authoritative column. Pinned, so the next copy is added on purpose (#1268).
AUTHORITATIVE_COPIES = {
    "indicative_headroom.capacity_mw": "dbt_prod.dim_substation.operating_capacity_mw",
    "indicative_headroom.operating_capacity_mw": "dbt_prod.dim_substation.operating_capacity_mw",
    "station_register.operating_capacity_mw": "dbt_prod.dim_substation.operating_capacity_mw",
    "headroom_load.operating_capacity_mw": "dbt_prod.dim_substation.operating_capacity_mw",
    "substation_load_substation_locations.opcap_mva": "dbt_prod.dim_substation.operating_capacity_mw",
    "substation_load_capacity_tables.opcap_mw": "dbt_prod.dim_substation.operating_capacity_mw",
    "substation_load_capacity_tables.equip_mw": "dbt_prod.dim_substation.equipment_capacity_mw",
}


def test_each_copy_names_an_existing_authoritative_column_and_a_deprecated_column_its_replacement():
    """docs/DATA_CONTRACT.md §1 (decision 0082 point 7, #1268): meta.authoritative_column names dbt_prod.<model>.<column> of a conformed model, and
    that column exists; meta.deprecated names in replaced_by a column of the same table, and the description starts `Deprecated: use <replaced_by>.`"""
    conformed = DBT / "models" / "conformed"
    targets = {f"dbt_prod.{m['name']}.{c['name']}" for p in _model_files() if conformed in p.parents
               for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"] for c in m["columns"]}
    tables = []
    for p in sorted((DBT / "models").rglob("*.yml")):
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        tables += doc.get("models") or []
        tables += [t for s in doc.get("sources") or [] for t in s["tables"]]
    found = {}
    for t in tables:
        names = [c["name"] for c in t.get("columns") or []]
        for c in t.get("columns") or []:
            where, meta = f"{t['name']}.{c['name']}", c.get("meta") or {}
            if "authoritative_column" in meta:
                assert meta["authoritative_column"] in targets, where
                found[where] = meta["authoritative_column"]
            if meta.get("deprecated"):
                assert meta["deprecated"] is True and meta.get("replaced_by") in names and meta["replaced_by"] != c["name"], where
                assert c["description"].startswith(f"Deprecated: use {meta['replaced_by']}."), where
            else:
                assert "deprecated" not in meta and "replaced_by" not in meta, where
    assert found == AUTHORITATIVE_COPIES


def test_the_curtailment_input_never_carries_the_actual_output():
    """Decision 0006: the engine reads the curtailment column of the utilities' area supply-demand files and never pv_actual_mw. The model's contract
    has no such column, its query names none, it reads the view of dbt/grants.yml that leaves the column out, and the table itself is granted to no one
    of dbt; the curtailment stays at the warehouse's grain (no aggregate): the engine keeps the hour-start rows itself (#1330)."""
    root = DBT / "models" / "engine_inputs"
    entries = {m["name"]: m for p in _model_files() if root in p.parents for m in yaml.safe_load(p.read_text(encoding="utf-8"))["models"]}
    model = entries["substation_load_area_pv_curtailment"]
    assert [c["name"] for c in model["columns"]] == ["utility", "hour", "pv_curtail_mw", "fiscal_year"]   # the year derived from hour (#1510)
    assert not any("actual" in c["name"] for m in entries.values() for c in m["columns"])
    query = re.sub(r"--[^\n]*", "", (root / "substation_load" / "substation_load_area_pv_curtailment.sql").read_text(encoding="utf-8"))
    assert "pv_actual_mw" not in query and "*" not in query
    assert "source('canonical_engine_inputs', 'v_pv_curtailment')" in query and not re.search(r"\b(group by|avg|sum|date_trunc)\b", query, re.I)
    grants = yaml.safe_load(_text("grants.yml"))
    (view,) = [v for views in grants["views_by_migration"].values() for name, v in views.items() if name == "canonical.v_pv_curtailment"]
    assert view == {"from": "public_data.pv_curtailment", "columns": ["utility", "ts", "pv_curtail_mw"]}
    granted = set(grants["select"]).union(*grants["select_by_migration"].values())
    assert "canonical.v_pv_curtailment" in granted and "public_data.pv_curtailment" not in granted
    declared = {t["name"]: [c["name"] for c in t["columns"]] for s in _all_sources() if s["name"] == "canonical_engine_inputs" for t in s["tables"]}
    assert declared["v_pv_curtailment"] == ["utility", "ts", "pv_curtail_mw"]


def test_the_tokyo_line_endpoints_seed_is_the_tracked_edge_table_and_builds_the_engines_equipment_id():
    """#1101, slice 3: the seed tepco_edges_raw is artifacts/out/tepco_edges_raw.csv itself, which the production engine reads and
    dt/foundation/tepco_amatrix_build.py writes: dbt reads it from there (a second seed path), and .dbtignore keeps every other file of that folder
    out of the project, so no copy is kept under seeds/. The model builds equipment_id as the engine does from the same columns, and the seed reads
    every column as text, so no value is retyped on load."""
    import subprocess

    import pathspec

    seed = REPO / "artifacts" / "out" / "tepco_edges_raw.csv"
    assert yaml.safe_load(_text("dbt_project.yml"))["seed-paths"] == ["seeds", "../artifacts/out", "../artifacts/fit"]
    assert not (DBT / "seeds" / "tepco_edges_raw.csv").exists()
    ignore = pathspec.PathSpec.from_lines("gitwildmatch", _text(".dbtignore").splitlines())
    tracked = subprocess.run(["git", "ls-files", "artifacts/out", "artifacts/fit"], cwd=REPO, capture_output=True, text=True, check=True).stdout.split()
    assert sorted(f for f in tracked if not ignore.match_file("../" + f)) == [                  # slice 2c's PV size bands beside this one
        "artifacts/fit/fit_regional_capacity_202409.csv", "artifacts/out/tepco_edges_raw.csv"]
    assert ignore.match_file("../artifacts/out/untracked.csv") and ignore.match_file("../artifacts/out/sub/x.yml")
    assert ignore.match_file("../artifacts/fit/untracked.csv")
    assert not any(ignore.match_file(f) for f in ("seeds/source_catalog.csv", "models/substation_pv.sql", "macros/guards.sql"))
    header = seed.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
    (entry,) = [s for s in yaml.safe_load(_text("seeds/tepco_edges_raw.yml"))["seeds"] if s["name"] == "tepco_edges_raw"]
    assert [c["name"] for c in entry["columns"]] == header and all(c["description"].strip() for c in entry["columns"])
    assert entry["config"]["column_types"] == dict.fromkeys(header, "text")
    engine = (REPO / "dt" / "engine" / "estimate" / "v6_5" / "engine.py").read_text(encoding="utf-8")
    assert 'ed["eid"] = ed.dirn + "/" + ed.stem + "_line#" + ed.colidx.astype(str)' in engine
    query = _text("models/engine_inputs/substation_load/substation_load_tokyo_line_endpoints.sql")
    assert "(dirn || '/' || stem || '_line#' || colidx)::text              as equipment_id," in query
    assert "{{ ref('tepco_edges_raw') }}" in query and "where is_line::boolean" in query


# #1101, slice 2c: each seed of an engine file, the file dbt loads it from, its model, and the renames the model makes (file column -> engine
# column). The area aggregates are a seed of their own (the next test says why). The PV size bands left the seed fit_regional_capacity_202409 for
# fit_pv_installed_capacity (#1641); the seed stays for the reconciliation test and the production engine.
ENGINE_FILE_SEEDS = {
    "area_aggregates": ("dbt/seeds/area_aggregates.csv", "substation_load_area_aggregates",
                        {"u": "utility", "manu_share": "manufacturing_share", "hh_per_cap": "households_per_mw"}),
}


@pytest.mark.parametrize("seed", sorted(ENGINE_FILE_SEEDS))
def test_each_engine_file_seed_is_read_as_text_and_its_model_only_renames(seed):
    """#1101, slice 2c: the seed's columns are its file's header, every one text; its model returns exactly the renamed columns, each cast, over
    ref() of the seed and no filter. A seed loaded in place from artifacts/ has no copy under seeds/."""
    path, model, renames = ENGINE_FILE_SEEDS[seed]
    assert path == f"dbt/seeds/{seed}.csv" or not (DBT / "seeds" / f"{seed}.csv").exists()
    header = (REPO / path).read_text(encoding="utf-8-sig").splitlines()[0].split(",")
    (entry,) = [s for s in yaml.safe_load(_text("seeds/engine_input_files.yml"))["seeds"] if s["name"] == seed]
    assert [c["name"] for c in entry["columns"]] == header and all(c["description"].strip() for c in entry["columns"])
    assert entry["config"]["column_types"] == dict.fromkeys(header, "text") and entry["config"]["meta"]["inputs"]
    query = re.sub(r"--[^\n]*", "", _text(f"models/engine_inputs/substation_load/{model}.sql"))
    assert re.findall(r"^\s*(\w+)::[\w ]+?\s+as (\w+),?\s*$", query, re.M) == list(renames.items())
    assert "{{ ref('" + seed + "') }}" in query and "where" not in query


def test_the_area_aggregates_seed_holds_the_engine_files_values_and_no_version_in_a_name():
    """#1101, slice 2c: dbt names a seed after its file, and the engine's file is named with a version, which decision 0026 keeps out of every new
    name (table and column alike); C16b admits no renamed tracked data file. So the seed is a file of its own: the engine file's engine columns,
    row for row and value for value, as text. The engine file is frozen, its sha256 pinned in the golden reference, so the two cannot drift
    unnoticed: a change to either fails here."""
    import csv
    import hashlib
    import json

    engine_file = "artifacts/out/national_verdict_v5.csv"
    pinned = json.loads((REPO / "artifacts" / "golden" / "fy2024.json").read_text(encoding="utf-8"))["inputs_sha256"][engine_file]
    assert hashlib.sha256((REPO / engine_file).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pinned   # the pin's "lf" rule
    with (REPO / engine_file).open(encoding="utf-8-sig", newline="") as f:
        engine_rows = list(csv.DictReader(f))
    with (DBT / "seeds" / "area_aggregates.csv").open(encoding="utf-8", newline="") as f:
        seed = csv.DictReader(f)
        seed_rows = list(seed)
        columns = list(seed.fieldnames or [])
    assert columns == ["u", "manu_share", "hh_per_cap"]
    assert seed_rows == [{c: r[c] for c in columns} for r in engine_rows]
    assert not any(re.search(r"(^|_)v\d", c) for c in columns + ["area_aggregates"])


def test_the_duplicate_line_series_reads_only_the_two_line_models_and_only_tepco():
    """#1101, slice 2c: row 25's rule over the two contracted line models, TEPCO's lines only, the first of a group in byte order kept."""
    query = re.sub(r"--[^\n]*", "", _text("models/engine_inputs/substation_load/substation_load_tokyo_duplicate_line_series.sql"))
    assert set(re.findall(r"\{\{\s*(\w+)\(([^)]*)\)\s*\}\}", query)) == {
        ("ref", "'substation_load_line_flows'"), ("ref", "'substation_load_tokyo_line_endpoints'")}
    assert "utility = 'TEPCO'" in query and 'collate "C"' in query


@pytest.mark.parametrize("call, refusal", [
    ("scaffold_model('peak_v2', 'P.', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], ['k'])", "versions live in tags"),
    ("scaffold_model('peak_new', 'P.', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], ['k'])", "versions live in tags"),
    ("scaffold_model('Peak', 'P.', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], ['k'])", "not lower snake case"),
    ("scaffold_model('peak', ' ', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], ['k'])", "has no description"),
    ("scaffold_model('peak', 'P.', ['a', 'b'], [{'name': 'k'}], ['k'])", "needs a name and a description"),
    ("scaffold_model('peak', 'P.', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], ['j'])", "key column j is not one of the columns"),
    ("scaffold_model('peak', 'P.', ['a', 'b'], [{'name': 'k', 'description': 'K.'}], [])", "key is the list"),
    ("scaffold_model('peak', 'P.', 'a.b', [{'name': 'k', 'description': 'K.'}], ['k'])", "source is"),
    ("scaffold_source('lab_data', 'loads', 'L.', [{'name': 'k', 'description': 'K.'}], loaded_at_field='ts')", "loaded_at_field ts"),
])
def test_the_scaffold_refuses_what_the_project_would_refuse_later(call, refusal):
    with pytest.raises(_Refused, match=refusal):
        _scaffold(call)


def test_the_scaffold_proves_its_target_first_as_every_run_does():
    def refuse():
        raise _Refused("refusing to run")
    for call in (f"scaffold_model('peak', 'P.', ['a', 'b'], {_COLS}, ['utility'])", f"scaffold_source('lab_data', 'loads', 'L.', {_COLS})"):
        with pytest.raises(_Refused, match="refusing to run"):
            _scaffold(call, guard=refuse)


def test_a_source_gets_freshness_on_its_timestamp_its_grant_line_and_in_the_catalogue_its_markers():

    stamped = "[{'name': 'utility', 'description': 'U.'}, {'name': 'ingested_at', 'description': 'When the row was loaded.', 'data_type': 'timestamp with time zone'}]"
    out = _scaffold(f"scaffold_source('lab_data', 'loads', 'The loads.', {stamped})")
    assert set(out) == {"models/sources_inputs.yml", "grants.yml"} and out["grants.yml"].strip() == "- lab_data.loads"
    table = yaml.safe_load("tables:\n" + out["models/sources_inputs.yml"])["tables"][0]
    assert table["loaded_at_field"] == "ingested_at" and table["freshness"] == {"warn_after": {"count": 7, "period": "day"}, "error_after": {"count": 30, "period": "day"}}
    plain = yaml.safe_load("tables:\n" + _scaffold(f"scaffold_source('lab_data', 'loads', 'L.', {_COLS})")["models/sources_inputs.yml"])["tables"][0]
    assert "freshness" not in plain and "loaded_at_field" not in plain                                    # no timestamp, no freshness block
    served = _scaffold(f"scaffold_source('lab_data', 'loads', 'The loads.', {stamped}, catalogue=true)")["models/sources.yml"]
    lines = served.splitlines()
    assert cf.BEGIN.match(lines[1])["table"] == "lab_data.loads" and cf.END.match(lines[2])                # catalogue_facts.py --write fills the block
    assert cf.description_refers_to_doc("sources:\n  - name: lab_data\n    tables:\n" + served, "lab_data.loads")              # the check --check runs
    assert yaml.safe_load("tables:\n" + served)["tables"][0]["description"].startswith("The loads.\n\n")


def test_the_readme_gives_the_scaffolds_commands():
    readme = _text("README.md")
    assert "dbt run-operation scaffold_model --args" in readme and "dbt run-operation scaffold_source --args" in readme


# --- the lock: a run that connects does not start while the development database's lock is held -------------------

@pytest.mark.parametrize("status", [1, 2, 3])
def test_a_dbt_task_that_connects_refuses_unless_the_database_lock_is_free(tmp_path, monkeypatch, status):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    (tmp_path / ".venv" / "bin" / "python").write_bytes(f"#!/bin/bash\nexit {status}\n".encode())      # dt.db.lock --status: held, stale, unusable
    pw = tmp_path / "pw.txt"
    pw.write_bytes(b"a-password\n")
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    tasks = _load_dag()
    for name in DBT_TASKS:
        r = _run(tasks[name], tmp_path, bash)
        assert r.returncode != 0 and "lock is not FREE" in r.stderr
        assert not (tmp_path / "seen").exists()                                    # dbt never started


def test_a_free_lock_lets_the_task_start(tmp_path, monkeypatch):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)                                                           # its python exits 0: FREE
    pw = tmp_path / "pw.txt"
    pw.write_bytes(b"a-password\n")
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    tasks = _load_dag()
    assert _run(tasks["dbt_build"], tmp_path, bash).returncode == 0
    assert "dt.db.lock" in tasks["dbt_build"].kw["bash_command"]


# --- after a load: the run's kind and the check after the build (migrate_058, issue #743) ------------------

def _fake_python(tmp_path, lock, coverage):
    """The engine's Python as the tasks see it: `-m dt.db.lock --status` exits `lock`, `coverage_refresh.py --check` exits `coverage` and leaves a mark."""
    py = tmp_path / ".venv" / "bin" / "python"
    py.write_bytes((f'#!/bin/bash\ncase "$*" in *dt.db.lock*) exit {lock} ;; *coverage_refresh.py*) echo checked >> "$FAKE_SEEN.check"; exit {coverage} ;; esac\n'
                    'exit 0\n').encode())
    py.chmod(0o755)


def test_every_selected_source_is_a_declared_dbt_source():
    declared = set()
    for name in ("sources.yml", "sources_inputs.yml"):
        for src in yaml.safe_load(_text(f"models/{name}"))["sources"]:
            declared |= {f"source:{src['name']}.{t['name']}+" for t in src["tables"]}
    assert set(AFTER_LOAD.split()) <= declared


def test_a_fit_area_load_builds_the_capacity_model_and_its_reconciliation_and_reloads_no_seed():
    """#1397: `source:public_data.fit_area_pv+` selects the model that reads the FIT area table and, by eager indirect selection, the test that refs it;
    the seeds the model refs are its parents, outside the selection, so a load never reloads one."""
    assert "source:public_data.fit_area_pv+" in AFTER_LOAD.split()
    model = _text("models/fit_pv_installed_capacity.sql")
    assert "{{ source('public_data', 'fit_area_pv') }}" in model
    assert "ref('fit_pv_installed_capacity')" in _text("tests/fit_pv_installed_capacity_reconciles_with_the_fy2024_seed.sql")
    seeds = set(re.findall(r"ref\('(\w+)'\)", model))
    assert seeds == {"utility_area_of_place"} and all((DBT / "seeds" / f"{s}.csv").exists() for s in seeds)
    assert not any(f"source:{s}" in AFTER_LOAD or f"+{s}" in AFTER_LOAD for s in seeds)


@pytest.mark.parametrize("run_id, selected", [
    ("manual__2026-11-28T00:20:00+00:00", "build"),
    ("asset_triggered__2026-12-11T06:30:00+00:00", f"build --select {AFTER_LOAD}"),
    ("scheduled__2026-11-28T00:15:00+00:00", f"build --select {AFTER_LOAD}"),
    ("", f"build --select {AFTER_LOAD}"),
])
def test_a_build_a_load_started_selects_what_reads_the_loaded_sources_and_a_manual_one_the_whole_project(tmp_path, monkeypatch, run_id, selected):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    pw = tmp_path / "pw.txt"
    pw.write_bytes(b"a-password\n")
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.setenv("PGDT_DBT_PASSWORD_FILE", pw.as_posix())
    r = _run(_load_dag()["dbt_build"], tmp_path, bash, extra={"AIRFLOW_CTX_DAG_RUN_ID": run_id} if run_id else None)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == f"fake dbt {selected} --target prod"        # either kind of run builds the prod target, dbt_prod


@pytest.mark.parametrize("coverage, code", [(0, 0), (1, 1), (2, 1)])
def test_the_run_ends_red_unless_the_coverage_is_fresh_after_the_build(tmp_path, monkeypatch, coverage, code):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    _fake_python(tmp_path, 0, coverage)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    r = _run(_load_dag()["confirm_fresh"], tmp_path, bash)
    assert (r.returncode == 0) is (code == 0), (r.stdout, r.stderr)


# --- source freshness (#493, slice 3) -------------------------------------------------------------------------------

# The rule of dbt/models/sources_inputs.yml: warn after two periods of the catalogue's cadence and error after three, in days; irregular takes yearly's.
PERIOD_DAYS = {"daily": 1, "monthly": 31, "quarterly": 92, "yearly": 366, "irregular": 366}
# Each source with a load time, and the table whose cadence it follows (the table its loader writes); None: the table's own update_freq (a dlt table).
DLT_IRREGULAR = ("ksj_railway.ksj_railway_line", "ksj_railway.ksj_railway_station", "ksj_railway.ksj_railway_class", "ksj_railway.ksj_institution_type",
                 "ksj_station_ridership.ksj_station_ridership", "ksj_station_ridership.ksj_ridership_duplicate_code",
                 "ksj_station_ridership.ksj_ridership_data_code", "ksj_zoning.ksj_zoning", "ksj_zoning.ksj_zoning_youto",
                 "plateau.plateau_building_mesh500", "plateau.plateau_building_usage", "plateau.plateau_municipality")
FRESHNESS_FEEDS = {"public_data_coverage.input_coverage": "public_data.flow_measured", "public_data.fit_area_pv": "public_data.fit_area_pv",
                   "canonical_engine_inputs.v_pv_curtailment": "public_data.pv_curtailment", "public_data.jepx_spot": "public_data.jepx_spot",
                   **dict.fromkeys(DLT_IRREGULAR)}
# The completeness blocks (#1397): a loaded_at_query over {{ this }}, the period after the slowest area's newest, with the cadence's thresholds.
# jepx_spot (#2082) is keyed by JEPX's price area and delivery date: its block names the area utility, as the reporter reads it.
COMPLETENESS = {"public_data_coverage.input_coverage", "canonical_engine_inputs.v_pv_curtailment", "public_data.jepx_spot"}
COMPLETENESS_COLUMNS = {"public_data.jepx_spot": {"area", "delivery_date"}}
_YEAR_AFTER = "make_timestamptz((min(newest) + 2)::int, 4, 1, 0, 0, 0, 'Asia/Tokyo')"
COMPLETENESS_SHAPE = {"monthly": "(date_trunc('month', min(newest)) + interval '2 months') at time zone 'Asia/Tokyo'",
                      "yearly": _YEAR_AFTER, "irregular": _YEAR_AFTER}
DLT_LOADED_AT = "to_timestamp(_dlt_load_id::double precision)"         # dlt's load id is the load's start in epoch seconds


def _cadence(table):
    """The cadence migrate_076 writes for `table`, `yearly in <Month>` read as yearly; else the update_freq the table's declaration carries."""
    sql = (REPO / "db" / "migrate_076_loader_cadence.sql").read_text(encoding="utf-8")
    schema, name = table.split(".")
    m = re.search(rf"\('{schema}',\s*'{name}',\s*'([a-z]+)", sql)
    if m:
        return m.group(1)
    declared = [t["config"]["meta"]["update_freq"] for src in _all_sources() if src.get("schema", src["name"]) == schema
                for t in src["tables"] if t["name"] == name]
    assert declared and declared[0], table
    return declared[0]


def test_every_source_with_a_load_time_has_both_thresholds_by_the_cadence_rule():
    import sqlglot

    from dt.publish.freshness_rows import MONTHLY, area_query

    stamped, src_of = {}, {}
    for src in _all_sources():
        for t in src["tables"]:
            if {"loaded_at_field", "loaded_at_query", "freshness"} & (set(t) | set(t.get("config", {}))):
                stamped[f"{src['name']}.{t['name']}"] = t
                src_of[f"{src['name']}.{t['name']}"] = src.get("schema", src["name"])
    assert set(stamped) == set(FRESHNESS_FEEDS)                                        # a new block names its feed here, and follows the rule
    for name, t in stamped.items():
        columns = {c["name"] for c in t["columns"]}
        assert ("loaded_at_field" in t) != ("loaded_at_query" in t), name              # one kind of time: load time or completeness, never both
        if name in COMPLETENESS:
            query = " ".join(t["loaded_at_query"].split())
            cadence = _cadence(FRESHNESS_FEEDS[name])
            assert "from {{ this }} group by utility" in query and COMPLETENESS_SHAPE[cadence] in query, name    # the period is the cadence's
            assert not re.search(r"(19|20)\d\d|'[A-Z]{4,}'", query), name             # no year and no utility typed
            assert COMPLETENESS_COLUMNS.get(name, {"utility", "ts" if cadence == "monthly" else "fiscal_year"}) <= columns, name
            # #1816: the per-area rendering the freshness reporter runs is the block's own text, one row per area, and still Postgres with no literal
            per_area = area_query(t["loaded_at_query"])
            assert per_area.startswith("select utility, ") and "min(" not in per_area.split(" from ")[0], name
            assert (MONTHLY in per_area) == (cadence == "monthly"), name                 # the reporter's period follows the cadence
            sqlglot.parse_one(per_area.replace("{{ this }}", f"{src_of[name]}.{name.split('.')[1]}"), read="postgres")
            assert not re.search(r"(19|20)\d\d|'[A-Z]{4,}'", per_area), name
            days = PERIOD_DAYS[cadence]
            assert t["freshness"] == {"warn_after": {"count": 2 * days, "period": "day"}, "error_after": {"count": 3 * days, "period": "day"}}, name
            continue
        if FRESHNESS_FEEDS[name] is None:
            assert t["loaded_at_field"] == DLT_LOADED_AT and "_dlt_load_id" in columns, name
            days = PERIOD_DAYS[t["config"]["meta"]["update_freq"]]
            assert t["freshness"] == {"warn_after": {"count": 2 * days, "period": "day"}, "error_after": {"count": 3 * days, "period": "day"}}, name
            continue
        assert t["loaded_at_field"] == "loaded_at" and "loaded_at" in columns, name
        days = PERIOD_DAYS[_cadence(FRESHNESS_FEEDS[name])]
        assert t["freshness"] == {"warn_after": {"count": 2 * days, "period": "day"}, "error_after": {"count": 3 * days, "period": "day"}}, name
    assert "Source freshness (#493, slice 3), the one rule" in _text("models/sources_inputs.yml")


def test_the_gate_and_the_check_refuse_without_their_host_setting_and_never_run_through_interop(tmp_path, monkeypatch):
    bash = _bash_for(tmp_path)
    _fake_repo(tmp_path)
    monkeypatch.setenv("PGDT_REPO", tmp_path.as_posix())
    monkeypatch.delenv("PGDT_DAG_STATE_DIR")
    tasks = _load_dag()
    for name in ENGINE_TASKS:
        r = _run(tasks[name], tmp_path, bash)
        assert r.returncode == 1 and "PGDT_DAG_STATE_DIR" in r.stderr, name
    monkeypatch.setenv("PGDT_DAG_STATE_DIR", STAND_IN_STATE_DIR)
    monkeypatch.setenv("PGDT_PYTHON", (tmp_path / "python.exe").as_posix())            # a Windows program: interop, without a host path literal (the hook no-host-path)
    for name in ENGINE_TASKS:
        r = _run(_load_dag()[name], tmp_path, bash)
        assert r.returncode == 1 and "interop" in r.stderr, name


def test_the_peak_hour_and_the_bridged_key_are_chosen_by_a_rule_in_the_model():
    # The earliest hour among those that share the maximum, and the smaller of two engine keys that bridge to one station: two builds of the same rows agree.
    # The model is the one writer of the rows (migrate_063 made canonical.station_features a view over it), so the rule lives here alone.
    model = _text("models/station_features.sql")
    assert "    order by product, utility, station_id, demand_net_mw desc, ts\n" in model
    assert "row_number() over (partition by m.utility || ':' || m.station_id, a.product order by a.station_id) as rn" in model and "where rn = 1" in model
    assert not (REPO / "dt" / "foundation" / "build_station_features.py").exists()      # the second writer is retired


def test_the_dags_state_directory_is_the_one_the_other_dags_pin():
    import importlib.util
    spec = importlib.util.spec_from_file_location("pgdt_pins_for_test", REPO / "orchestration" / "pgdt_pins.py")
    pins = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pins)
    _load_dag()
    assert _load_dag.module.STATE_DIR == pins.STATE_DIR


def test_the_cell_weight_model_is_the_insert_of_migrate_033():
    """The model ports step 1 of db/migrate_033_pv_weights.sql. Nothing else ties the two texts together: the sums, the share and the labels written by the
    model must be the migration's, because grid.pv_cell_weight serves the model's rows under the name migrate_033 created (migrate_069), and its readers
    were proven against the migration's definition."""
    sum_expr = re.compile(r"sum\(([^()]*(?:\([^()]*\)[^()]*)*)\)")

    def norm(text):
        body = re.sub(r"--[^\n]*", "", text)
        body = re.sub(r"\{\{\s*(?:source\('grid',\s*'(\w+)'\)|ref\('(\w+)'\))\s*\}\}", lambda m: "grid." + (m.group(1) or m.group(2)), body)
        return re.sub(r"\s+", " ", body)
    model = norm(_text("models/pv_cell_weight.sql"))
    mig = (REPO / "db" / "migrate_033_pv_weights.sql").read_text(encoding="utf-8")
    insert = norm(mig[mig.index("INSERT INTO grid.pv_cell_weight"):mig.index("-- 2. station shares")])
    assert sorted(re.sub(r"\s+", "", s) for s in sum_expr.findall(model)) == sorted(re.sub(r"\s+", "", s) for s in sum_expr.findall(insert))
    assert len(sum_expr.findall(model)) == 3
    for literal in ("'1km'", "'equal_split'", "'undefined_zero_weight'",
                    "'public_data.pv_mesh_1km + pv_com_mesh_1km (FIT capacity), grid.pv_capacity_cell'"):
        assert literal in model and literal in insert, literal
    assert "case when t.total > 0 then i.cap_kw / t.total end" in model.lower()
    assert "CASE WHEN t.total > 0 THEN i.cap_kw / t.total END" in insert


def test_the_utility_area_model_is_the_insert_of_migrate_027():
    """The model ports the last INSERT of db/migrate_027_grid_crosswalks.sql. Nothing else ties the two texts together: the share, the order that picks
    the largest one and the tie to the lower name must be the migration's, because grid.crosswalk_utility_area serves the model's rows under the name
    migrate_027 created (migrate_069), and its readers were proven against the migration's definition."""
    def norm(text):
        body = re.sub(r"--[^\n]*", "", text)
        body = re.sub(r"\{\{\s*source\('grid',\s*'(\w+)'\)\s*\}\}", r"grid.\1", body)
        body = re.sub(r"\s+", " ", body.lower()).strip().rstrip(";").strip()
        return re.sub(r"\s*([(),])\s*", r"\1", body)
    model = norm(_text("models/crosswalk_utility_area.sql"))
    mig = (REPO / "db" / "migrate_027_grid_crosswalks.sql").read_text(encoding="utf-8")
    insert = mig[mig.index("INSERT INTO grid.crosswalk_utility_area"):mig.index("CREATE INDEX crosswalk_utility_area_mesh_idx")]
    head = "INSERT INTO grid.crosswalk_utility_area (mesh_code, utility_area)"
    assert insert.startswith(head)                                                    # the migration writes the two columns in this order
    assert model.replace("s.utility as utility_area", "s.utility", 1) == norm(insert[len(head):])
    assert "order by s.mesh_code,s.share desc,s.utility" in model                    # largest share first, a tie to the lower name


def test_the_roll_up_report_model_is_the_insert_of_migrate_031():
    """The model ports the seven INSERTs of step 3 of db/migrate_031_grid_pv_capacity.sql. Nothing else ties the two texts together: the names, the notes,
    the sums, the two exclusions and the subtraction must be the migration's, because grid.pv_rollup_report serves the model's rows under the name
    migrate_031 created (migrate_067), and its readers were proven against the migration's definition."""
    sum_expr = re.compile(r"sum\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
    literal = re.compile(r"'((?:[^']|'')*)'")

    def norm(text):
        body = re.sub(r"--[^\n]*", "", text)
        body = re.sub(r"\{\{\s*source\('(\w+)',\s*'(\w+)'\)\s*\}\}", r"\1.\2", body)
        body = re.sub(r"\{\{\s*ref\('(\w+)'\)\s*\}\}", r"grid.\1", body)           # the dbt-built cells and roll-up stand where the grid tables stood
        body = body.replace("_kids", "kids").replace("_cov", "cov")                 # the migration's temp tables are the model's two CTEs
        return re.sub(r"\s+", " ", body.lower())
    model = norm(_text("models/pv_rollup_report.sql"))
    mig = (REPO / "db" / "migrate_031_grid_pv_capacity.sql").read_text(encoding="utf-8")
    raw_step3 = mig[mig.index("INSERT INTO grid.pv_rollup_report"):mig.index("-- 4. the movement")]
    step3 = norm(raw_step3)
    kids = norm(mig[mig.index("CREATE TEMP TABLE _kids"):mig.index("ALTER TABLE _kids")])
    cov = norm(mig[mig.index("CREATE TEMP TABLE _cov"):mig.index("ALTER TABLE _cov")])
    assert sorted(literal.findall(model)) == sorted(literal.findall(step3))       # the seven names, the seven notes and the two rows the loss subtracts
    assert sorted(re.sub(r"\s+", "", s) for s in sum_expr.findall(model)) == sorted(
        re.sub(r"\s+", "", s) for s in sum_expr.findall(step3 + cov))
    assert len(sum_expr.findall(model)) == 13                                        # twelve in the totals, one in cov
    for clause in ("not exists (select 1 from kids k where k.parent = r.mesh_1km)", "not exists (select 1 from kids k where k.parent = m.mesh_1km)",
                   "not exists (select 1 from cov c where c.mesh_code = v.mesh_code)",
                   "from grid.crosswalk_substation s join grid.pv_capacity_cell v using (mesh_code) join grid.cell_500m c using (mesh_code)",
                   "n.pv_res_kw - r.pv_res_kw, n.pv_com_kw - r.pv_com_kw",
                   "n.item = 'normalised_rollup' and r.item = 'raw_area_rollup'"):
        assert clause in model and clause in step3, clause
    assert "left(mesh_code, 8) as parent, count(*)::bigint as n from grid.cell_500m group by 1" in model and \
        "left(mesh_code, 8) as parent, count(*)::bigint as n from grid.cell_500m group by 1" in kids
    items = re.findall(r"SELECT '(\w+)'", raw_step3)
    declared = next(c for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "pv_rollup_report" for c in m["columns"]
                    if c["name"] == "item")["data_tests"][2]["accepted_values"]["arguments"]["values"]
    assert items == declared and len(items) == 7, (items, declared)                  # the names the migration writes, in its order
    assert "totals as materialized" in model                                          # computed once, so the loss row is exactly its two rows' difference


def _cte_body(text, name):
    """The body of the common table expression `name` in normalised SQL, and where it ends: the text inside the parenthesis that follows `name as`."""
    start = re.search(rf"\b{name} as\s*(?:materialized\s*)?\(", text).end()
    depth, i = 1, start
    while depth:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
    return text[start:i - 1].strip(), i


def test_the_movement_model_is_the_insert_of_migrate_031_with_the_correlated_share_as_a_join():
    """The model ports step 4 of db/migrate_031_grid_pv_capacity.sql. Nothing else ties the two texts together: the six temp tables, the mesh rows, the
    five class labels and the sums must be the migration's, because grid.pv_rollup_movement serves the model's rows under the name migrate_031 created
    (migrate_067), and its readers were proven against the migration's definition. One change of form is
    allowed and pinned here: the correlated sum over _parent_share becomes a left join on the same three columns, which is the same value because those
    columns are _parent_share's primary key (the correlated form ran for over 16 minutes on pgdt-db)."""
    temps = ("kids", "cov", "cell_main", "cell_nsub", "parent_class", "parent_share")

    def norm(text):
        body = re.sub(r"--[^\n]*", "", text)
        body = re.sub(r"\{\{\s*source\('(\w+)',\s*'(\w+)'\)\s*\}\}", r"\1.\2", body)
        body = re.sub(r"\{\{\s*ref\('pv_mesh_1km'\)\s*\}\}", "public_data.pv_mesh_1km", body)   # since migrate_066 that name is a view over the model
        body = re.sub(r"\b_(" + "|".join(temps) + r")\b", r"\1", body)               # the migration's temp tables are the model's CTEs
        body = re.sub(r"\s+", " ", body.lower()).strip()
        return re.sub(r"\s*([(),])\s*", r"\1", body)
    model = norm(_text("models/pv_rollup_movement.sql"))
    raw = (REPO / "db" / "migrate_031_grid_pv_capacity.sql").read_text(encoding="utf-8")
    mig = norm(raw)
    assert "ALTER TABLE _parent_share ADD PRIMARY KEY (parent, utility, station_id);" in raw   # why the join finds at most one row
    for name in temps:
        found = re.search(rf"create temp table {name} on commit drop as (.*?);", mig)
        assert found and _cte_body(model, name)[0] == found.group(1).strip(), name

    head = mig.index("insert into grid.pv_rollup_movement")
    insert = mig[head:mig.index(";", mig.index("from m group by 1", head)) + 1]
    columns = re.match(r"insert into grid\.pv_rollup_movement\(([^)]*)\)", insert).group(1).split(",")
    mig_m, mig_end = _cte_body(insert, "m")
    model_m, model_end = _cte_body(model, "m")
    on = "ps.parent = u.mesh_1km and ps.utility = a.utility and ps.station_id = a.station_id"
    correlated = f"coalesce((select sum(ps.share)from parent_share ps where {on}),0)as stay"
    assert correlated in mig_m and mig_m.count(" where exists") == 1
    assert model_m == mig_m.replace(correlated, "coalesce(ps.share,0)as stay").replace(
        " where exists", f" left join parent_share ps on {on} where exists")

    tail = model[model_end:].strip()
    assert re.findall(r"\bas (class|meshes|pv_\w+)\b", tail) == columns == [
        "class", "meshes", "pv_res_kw", "pv_res_moved", "pv_com_kw", "pv_com_moved"]   # the stored table's columns, in the INSERT's order
    unaliased = re.sub(r"\s*\bas (?:" + "|".join(columns) + r")\b\s*", " ", tail)    # the INSERT names the columns, the model aliases them
    assert re.sub(r"\s*([(),])\s*", r"\1", unaliased).strip() == insert[mig_end:].strip().rstrip(";").strip()

    literal = re.compile(r"'((?:[^']|'')*)'")
    labels = literal.findall(tail)
    named = re.sub(r"--[^\n]*|\{\{.*?\}\}", "", _text("tests/pv_rollup_movement_class_is_named.sql"))
    assert len(labels) == 5 and sorted(labels) == sorted(literal.findall(named))     # the singular test admits exactly the five the model writes
    guard = "class = 'not straddling: every child cell lies wholly in the old station'"
    moves = next(t["dbt_utils.expression_is_true"] for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "pv_rollup_movement"
                 for t in m["data_tests"] if "dbt_utils.expression_is_true" in t)
    assert moves["config"]["where"] == guard and guard in re.sub(r"\s+", " ", raw.lower())


# migrate_067: the four relations migrate_031 created on the grid, the readers' names, and their columns in order.
GRID_ROLLUP_RELATIONS = {
    "pv_capacity_cell": ("grid.pv_capacity_cell", ["mesh_code", "pv_res_kw", "pv_com_kw"]),
    "substation_pv_area_weighted": ("grid.substation_pv_area_weighted", ["utility", "station_id", "station_key", "pv_res_kw", "pv_com_kw", "pv_total_kw"]),
    "pv_rollup_report": ("grid.pv_rollup_report", ["item", "pv_res_kw", "pv_com_kw", "note"]),
    "pv_rollup_movement": ("grid.pv_rollup_movement", ["class", "meshes", "pv_res_kw", "pv_res_moved", "pv_com_kw", "pv_com_moved"]),
}


def test_the_grid_rollup_models_are_materialized_views_dbt_never_replaces_with_one_writer_and_no_proof():
    """migrate_067: grid.pv_capacity_cell, grid.substation_pv_area_weighted, grid.pv_rollup_report and grid.pv_rollup_movement are views over the four
    models in dbt_prod, so each follows input_coverage's two rules (a materialized view a build refreshes in place; a change ships by --full-refresh -s <model>+), returns the stored
    table's columns in its order, and is the only definition: the four strangler proofs and the report of the roll-up's proof are gone, and no model or
    test reads the four names. The sources stay declared for C43 (dbt_runner's SELECT of migrate_034)."""
    models = {m["name"]: m for m in yaml.safe_load(_text("models/schema.yml"))["models"]}
    for name, (stored, columns) in GRID_ROLLUP_RELATIONS.items():
        assert _build_config(models[name]) == {"materialized": "materialized_view"}, name
        assert [c["name"] for c in models[name]["columns"]] == columns, name
        assert "migrate_067" in models[name]["description"] and stored in models[name]["description"], name
        assert not (DBT / "tests" / f"strangler_{name}_identical.sql").exists(), name
    assert not (DBT / "tests" / "strangler_substation_pv_area_weighted_report.sql").exists()
    readers = [f.name for f in list((DBT / "models").glob("*.sql")) + list((DBT / "tests").glob("*.sql"))
               if re.search(r"source\(\s*'grid'\s*,\s*'(?:" + "|".join(GRID_ROLLUP_RELATIONS) + r")'", f.read_text(encoding="utf-8"))]
    assert readers == []
    declared = {t["name"] for s in yaml.safe_load(_text("models/sources.yml"))["sources"] if s["name"] == "grid" for t in s["tables"]}
    assert set(GRID_ROLLUP_RELATIONS) <= declared
    assert set(f"grid.{n}" for n in GRID_ROLLUP_RELATIONS) <= set(yaml.safe_load(_text("grants.yml"))["select_by_migration"]["034"])


def test_a_change_of_the_grid_rollup_sql_is_seen_because_a_build_does_not_apply_it():
    """As for station_features: an edit of the four models never reaches dbt_prod by a build, so the views of migrate_067 would go on showing the old
    rows. The SQL, comments and spacing aside, is pinned here: a change ships with dbt run --full-refresh -s <model>+, which rebuilds the model and the
    reader view dbt builds over it (#1245); then these digests move with it."""
    import hashlib
    pins = {"models/pv_capacity_cell.sql": "5a95043bbdaa31f7", "models/substation_pv_area_weighted.sql": "c324f926f7d94b89",
            "models/pv_rollup_report.sql": "50a8929320a2a40e", "models/pv_rollup_movement.sql": "e8c19137e116ddef"}
    for path, digest in pins.items():
        body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text(path))).strip()
        assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == digest, path


# migrate_069: the two relations migrate_027 and migrate_033 created on the grid, the readers' names, and their columns in order.
GRID_AREA_RELATIONS = {
    "crosswalk_utility_area": ("grid.crosswalk_utility_area", ["mesh_code", "utility_area"]),
    "pv_cell_weight": ("grid.pv_cell_weight", ["utility_area", "mesh_code", "cap_kw", "w_cell", "native_resolution", "derivation", "basis_source"]),
}


def test_the_utility_area_and_cell_weight_models_are_materialized_views_dbt_never_replaces_with_one_writer_and_no_proof():
    """migrate_069: grid.crosswalk_utility_area and grid.pv_cell_weight are views over the two models in dbt_prod, so each follows input_coverage's two
    rules (a materialized view a build refreshes in place; a change ships by --full-refresh -s <model>+), returns the stored table's columns in its order, and is the only
    definition: the two strangler proofs are gone, and no model or test reads the two names. The test of a near tie reads the model and stays. The
    sources stay declared for C43 (dbt_runner's SELECT of migrate_034)."""
    models = {m["name"]: m for m in yaml.safe_load(_text("models/schema.yml"))["models"]}
    for name, (stored, columns) in GRID_AREA_RELATIONS.items():
        assert _build_config(models[name]) == {"materialized": "materialized_view"}, name
        assert [c["name"] for c in models[name]["columns"]] == columns, name
        assert "migrate_069" in models[name]["description"] and stored in models[name]["description"], name
        assert not (DBT / "tests" / f"strangler_{name}_identical.sql").exists(), name
    readers = [f.name for f in list((DBT / "models").glob("*.sql")) + list((DBT / "tests").glob("*.sql"))
               if re.search(r"source\(\s*'grid'\s*,\s*'(?:" + "|".join(GRID_AREA_RELATIONS) + r")'", f.read_text(encoding="utf-8"))]
    assert readers == []
    assert "ref('crosswalk_utility_area')" in _text("tests/crosswalk_utility_area_has_no_near_tie.sql")
    declared = {t["name"] for s in yaml.safe_load(_text("models/sources.yml"))["sources"] if s["name"] == "grid" for t in s["tables"]}
    assert set(GRID_AREA_RELATIONS) <= declared
    assert set(f"grid.{n}" for n in GRID_AREA_RELATIONS) <= set(yaml.safe_load(_text("grants.yml"))["select_by_migration"]["034"])
    assert [f.name for f in (DBT / "tests").glob("strangler_*_identical.sql")] == []                                    # the engine's input followed (migrate_070)


def test_a_change_of_the_utility_area_or_cell_weight_sql_is_seen_because_a_build_does_not_apply_it():
    """As for the grid roll-up: an edit of the two models never reaches dbt_prod by a build, so the views of migrate_069 would go on showing the old rows.
    The SQL, comments and spacing aside, is pinned here: a change ships with dbt run --full-refresh -s <model>+, which rebuilds the model and the reader
    view dbt builds over it (#1245); then these digests move with it."""
    import hashlib
    pins = {"models/crosswalk_utility_area.sql": "a49bb1469302f437", "models/pv_cell_weight.sql": "c3bd3799eddfa4b3"}
    for path, digest in pins.items():
        body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text(path))).strip()
        assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == digest, path


# migrate_070: the columns of canonical.substation_pv as dt/foundation/build_substation_pv.py created them, in order: the view keeps them.
SUBSTATION_PV_COLUMNS = ["utility", "station_id", "pv_res_kw", "pv_com_kw", "pv_total_kw", "n_com_mesh"]


def test_the_substation_pv_model_is_a_materialized_view_dbt_never_replaces_with_one_writer_and_no_proof():
    """migrate_070: canonical.substation_pv, the engine's PV input, is a view over dbt_prod.substation_pv, so the model follows input_coverage's two rules
    (a materialized view a build refreshes in place; a change ships by --full-refresh -s <model>+), returns the builder's six columns in its order, and is the only writer: the
    hand-run builder, the strangler proof and its report of known differences are gone. The model's own tests read the model; the source keeps the view
    declared for C43 (dbt_runner's SELECT of migrate_030), and no model or test reads it."""
    model = next(m for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "substation_pv")
    assert _build_config(model) == {"materialized": "materialized_view"}
    assert [c["name"] for c in model["columns"]] == SUBSTATION_PV_COLUMNS
    assert not (REPO / "dt" / "foundation" / "build_substation_pv.py").exists()
    assert not (REPO / "tests" / "unit" / "test_build_substation_pv_sums.py").exists()           # its D49 guard reads the model now (test_substation_pv_sums.py)
    assert not [f.name for f in (DBT / "tests").glob("*.sql") if "substation_pv'" in f.read_text(encoding="utf-8") and "strangler" in f.name]
    assert "{{ ref('substation_pv') }}" in _text("tests/substation_pv_conserves_mesh_total.sql")
    assert model["data_tests"][0] == {"dbt_utils.unique_combination_of_columns": {           # the key the dropped table's primary key held
        "arguments": {"combination_of_columns": ["utility", "station_id"]},
        "description": "(utility, station_id) is the primary key the hand-built table declares; any row returned is a duplicate."}}
    covers = model["data_tests"][1]["dbt_utils.equality"]                                    # the same stations as the allocation, both ways
    assert list(model["data_tests"][2]) == ["elementary.volume_anomalies"]                      # the row count over builds (#1115)
    assert len(model["data_tests"]) == 3 and covers["name"] == "substation_pv_covers_allocation"
    assert covers["arguments"] == {"compare_model": "source('canonical', 'mesh_substation_allocation')", "compare_columns": ["utility", "station_id"]}
    declared = next(t for s in yaml.safe_load(_text("models/sources.yml"))["sources"] if s["name"] == "canonical"
                    for t in s["tables"] if t["name"] == "substation_pv")
    assert "migrate_070" in declared["description"] and "no model reads it" in declared["description"]
    assert [c["name"] for c in declared["columns"]] == SUBSTATION_PV_COLUMNS
    assert "canonical.substation_pv" in yaml.safe_load(_text("grants.yml"))["select"]
    assert not [f.name for f in list((DBT / "models").glob("*.sql")) + list((DBT / "tests").glob("*.sql"))
                if re.search(r"source\(\s*'canonical'\s*,\s*'substation_pv'", f.read_text(encoding="utf-8"))]


def test_a_change_of_the_substation_pv_sql_is_seen_because_a_build_does_not_apply_it():
    """As for station_features: an edit of models/substation_pv.sql never reaches dbt_prod by a build, so canonical.substation_pv, which the engine reads,
    would go on showing the old rows. The SQL, comments and spacing aside, is pinned here: a change of it ships with dbt run --full-refresh -s
    substation_pv+, which rebuilds the model and the reader view dbt builds over it (#1245); then this digest moves with it."""
    import hashlib
    body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text("models/substation_pv.sql"))).strip()
    assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == "5c56f3e237574634"


INPUT_COVERAGE_COLUMNS = ["utility", "fiscal_year", "n_rows", "n_devices", "min_ts", "max_ts", "loaded_at", "refreshed_at"]


def test_the_input_coverage_is_a_materialized_view_dbt_never_replaces_and_its_proof_is_retired():
    """migrate_058 and 062: public_data.input_coverage is a view over dbt_prod.input_coverage. dbt-postgres replaces a relation with DROP ... CASCADE, which would drop
    that view, so the model is a materialized view that a build refreshes in place; a change ships with --full-refresh -s input_coverage+, which rebuilds the reader view too. The strangler proof compared the
    model with the stored copy that migrate_058 removes (its last run is inside the migration), so it is gone; the source keeps the view declared for C43."""
    model = next(m for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "input_coverage")
    assert _build_config(model) == {"materialized": "materialized_view"}
    assert [c["name"] for c in model["columns"]] == INPUT_COVERAGE_COLUMNS
    assert all(c.get("data_tests")[0] == "not_null" and c["data_tests"][1:] in ([], [{"dbt_utils.at_least_one": {
        "description": "Fails when the model built no rows: an empty build passes every not_null test."}}]) for c in model["columns"])
    assert not (DBT / "tests" / "strangler_input_coverage_identical.sql").exists()
    assert not [f.name for f in (DBT / "tests").glob("*.sql") if "input_coverage" in f.read_text(encoding="utf-8") and "strangler" in f.name]
    declared = next(t for s in yaml.safe_load(_text("models/sources_inputs.yml"))["sources"] if s["name"] == "public_data_coverage"
                    for t in s["tables"] if t["name"] == "input_coverage")
    assert [c["name"] for c in declared["columns"]] == INPUT_COVERAGE_COLUMNS
    assert "migrate_058" in declared["description"] and "migrate_062" in declared["description"] and "no model reads it" in declared["description"]
    assert not [f.name for f in (DBT / "models").glob("*.sql") if "public_data_coverage" in f.read_text(encoding="utf-8")]


# The columns of canonical.station_features as migrate_006 created them, in order: the view of migrate_063 keeps them, so the model returns them.
STATION_FEATURES_COLUMNS = ["node_id", "utility", "station_key", "fiscal_year", "product", "run_id", "mean_mw", "peak_mw", "peak_ts", "min_mw", "load_factor",
                            "summer_peak_mw", "winter_peak_mw", "peak_month", "min_day_load_mw", "gross_peak_mw", "pv_mean_mw", "pv_peak_mw", "reverse_hours",
                            "reverse_max_mw", "src", "confidence", "n_hours", "computed_at"]


def test_the_station_features_are_a_materialized_view_dbt_never_replaces_with_one_writer_and_no_proof():
    """migrate_063: canonical.station_features is a view over dbt_prod.station_features, so the model follows input_coverage's two rules (a materialized view a
    build refreshes in place; a change ships by --full-refresh -s <model>+), returns the table's 24 columns in its order, and is the only writer: the hand-run builder and the strangler
    proof that compared the two are gone. The source keeps the view declared for C43, and no model reads it."""
    model = next(m for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "station_features")
    assert _build_config(model) == {"materialized": "materialized_view"}
    assert [c["name"] for c in model["columns"]] == STATION_FEATURES_COLUMNS
    body = re.sub(r"--[^\n]*", "", _text("models/station_features.sql"))
    final = body[body.rindex("\nselect "):]
    assert re.findall(r"\bas (\w+)", final) == STATION_FEATURES_COLUMNS                 # the final select names the 24 columns, in the table's order
    assert "now() as computed_at" in final
    assert not (REPO / "dt" / "foundation" / "build_station_features.py").exists()
    assert not [f.name for f in (DBT / "tests").glob("*.sql") if "station_features" in f.read_text(encoding="utf-8") and "strangler" in f.name]
    declared = next(t for s in yaml.safe_load(_text("models/sources_inputs.yml"))["sources"] if s["name"] == "canonical_inputs"
                    for t in s["tables"] if t["name"] == "station_features")
    assert "migrate_063" in declared["description"] and "no model reads it" in declared["description"]
    assert not [f.name for f in list((DBT / "models").glob("*.sql")) + list((DBT / "tests").glob("*.sql"))
                if re.search(r"source\(\s*'canonical_inputs'\s*,\s*'station_features'", f.read_text(encoding="utf-8"))]


def test_a_change_of_the_station_features_sql_is_seen_because_a_build_does_not_apply_it():
    """A materialized view is refreshed with its stored definition, so an edit of models/station_features.sql never reaches dbt_prod by a build, and
    canonical.station_features would go on showing the old rows without a word. The SQL, comments and spacing aside, is pinned here: a change of it ships
    with dbt run --full-refresh -s station_features+, which rebuilds the model and the reader view dbt builds over it (#1245); then this digest moves with it."""
    import hashlib
    body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text("models/station_features.sql"))).strip()
    assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == "f4a80ed0c7b1fc13"


# The columns of the station mesh codes as dt/foundation/build_mesh_foundation.py created them, in order: the model keeps them.
SUBSTATION_MESH_COLUMNS = ["utility", "station_id", "mesh_1km", "mesh_500m"]


def test_the_substation_mesh_is_a_materialized_view_dbt_never_replaces_with_one_writer_and_no_proof():
    """The model follows input_coverage's two rules (a materialized view a build refreshes in place; a change ships by --full-refresh -s <model>+), returns
    the table's four columns in its order, and is the only writer: the hand-run builder, its unit test and the strangler proof that compared the two are
    gone. One name per concept (#1998): the reader view canonical.substation_mesh, its reader model and the source canonical_mesh that declared it are
    gone too, so the codes are read as dbt_prod.substation_mesh alone."""
    model = next(m for m in yaml.safe_load(_text("models/schema.yml"))["models"] if m["name"] == "substation_mesh")
    assert _build_config(model) == {"materialized": "materialized_view"}
    assert [c["name"] for c in model["columns"]] == SUBSTATION_MESH_COLUMNS
    body = re.sub(r"--[^\n]*", "", _text("models/substation_mesh.sql"))
    assert re.findall(r"\b(utility|station_id|as \w+)\b", body[:body.index("\nfrom")]) == ["utility", "station_id", "as mesh_1km", "as mesh_500m"]
    assert not (REPO / "dt" / "foundation" / "build_mesh_foundation.py").exists()
    assert not (REPO / "tests" / "unit" / "test_build_mesh_foundation.py").exists()
    assert not [f.name for f in (DBT / "tests").glob("*.sql") if "substation_mesh" in f.read_text(encoding="utf-8") and "strangler" in f.name]
    sources = yaml.safe_load(_text("models/sources_inputs.yml"))["sources"]
    assert not [s["name"] for s in sources if s["name"] == "canonical_mesh" or (s["schema"] == "canonical" and any(t["name"] == "substation_mesh" for t in s["tables"]))]
    assert not (DBT / "models" / "reader_views" / "reader_substation_mesh.sql").exists()
    assert "substation_mesh" not in _text("models/reader_views/_reader_views__models.yml")
    assert not [f.name for f in list((DBT / "models").rglob("*.sql")) + list((DBT / "tests").rglob("*.sql"))
                if re.search(r"source\(\s*'canonical_mesh'", f.read_text(encoding="utf-8"))]


def test_a_change_of_the_substation_mesh_sql_is_seen_because_a_build_does_not_apply_it():
    """As for station_features: an edit of models/substation_mesh.sql never reaches dbt_prod by a build, so dbt_prod.substation_mesh would go on showing the
    old rows. The SQL, comments and spacing aside, is pinned here: a change of it ships with dbt run --full-refresh -s substation_mesh+, which rebuilds
    the model; then this digest moves with it."""
    import hashlib
    body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text("models/substation_mesh.sql"))).strip()
    assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == "b16a2a4eca9660fa"


# migrate_066: the three relations dt/foundation/build_pv_mesh_dasymetric.py wrote, the names readers had for them then, and their columns in order.
# staging.fit_pv_city_solar is that name no more: migrate_202612242000 dropped it, and readers read dbt_prod.fit_pv_city_solar (#1965).
PV_MESH_RELATIONS = {
    "mesh_city_map": ("canonical.mesh_city_map", ["mesh_1km", "city_code", "city_key", "method"]),
    "fit_pv_city_solar": ("staging.fit_pv_city_solar", ["city_key", "res_kw", "com_kw", "res_cnt", "com_cnt"]),
    "pv_mesh_1km": ("public_data.pv_mesh_1km", ["mesh_1km", "pv_res_kw", "city_key", "method"]),
}


def test_the_pv_mesh_models_are_materialized_views_dbt_never_replaces_with_one_writer_and_no_proof():
    """migrate_066: canonical.mesh_city_map, staging.fit_pv_city_solar (dropped since by migrate_202612242000) and public_data.pv_mesh_1km are views over the three models in dbt_prod, so each follows
    input_coverage's two rules (a materialized view a build refreshes in place; a change ships by --full-refresh -s <model>+), returns the stored table's columns in its order, and is the
    only writer: the hand-run builder and the three strangler proofs that compared the two are gone. The models that read the residential PV name the model
    by ref, so dbt orders them after it; canonical.v_fit_pv_city_solar, which only a proof read, is declared nowhere."""
    models = {m["name"]: m for m in yaml.safe_load(_text("models/schema.yml"))["models"]}
    for name, (_stored, columns) in PV_MESH_RELATIONS.items():
        assert _build_config(models[name]) == {"materialized": "materialized_view"}, name
        assert [c["name"] for c in models[name]["columns"]] == columns, name
        assert not (DBT / "tests" / f"strangler_{name}_identical.sql").exists(), name
    final = re.sub(r"--[^\n]*", "", _text("models/pv_mesh_1km.sql"))
    final = final[final.rindex("select a.mesh_1km"):]
    assert re.findall(r"\bas (\w+)\b", final[:final.index("\nfrom")]) == ["pv_res_kw", "method"]
    assert "{{ fit_label('pv_mesh_1km_method') }}::text as method" in final
    assert "'pv_mesh_1km_method':" in _text("macros/fit_labels.sql")
    assert not (REPO / "dt" / "foundation" / "build_pv_mesh_dasymetric.py").exists()
    for name in ("substation_pv", "pv_capacity_cell", "pv_rollup_movement", "pv_rollup_report"):
        assert "source('public_data', 'pv_mesh_1km')" not in _text(f"models/{name}.sql"), name
    assert "v_fit_pv_city_solar" not in _text("models/sources_inputs.yml") + _text("grants.yml")


def test_a_change_of_the_pv_mesh_sql_is_seen_because_a_build_does_not_apply_it():
    """As for station_features: an edit of the three models or of the label pv_mesh_1km writes never reaches dbt_prod by a build, so the views of migrate_066
    would go on showing the old rows. The SQL, comments and spacing aside, is pinned here: a change ships with dbt run --full-refresh -s <model>+, which
    rebuilds the model and the reader view dbt builds over it (#1245); then these digests move with it. fit_pv_city_solar reads Table B from
    public_data.fit_area_pv (#2093), so the labels macro holds the method text alone."""
    import hashlib
    pins = {"models/mesh_city_map.sql": "7b2064b79d71a395", "models/fit_pv_city_solar.sql": "2270a00817513b34", "models/pv_mesh_1km.sql": "16a0c15c0113ac7d"}
    for path, digest in pins.items():
        body = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", _text(path))).strip()
        assert hashlib.sha256(body.encode("utf-8")).hexdigest()[:16] == digest, path
    labels = re.sub(r"\s+", " ", re.sub(r"\{#.*?#\}", "", _text("macros/fit_labels.sql"), flags=re.S)).strip()
    assert hashlib.sha256(labels.encode("utf-8")).hexdigest()[:16] == "1646f8678b0a293e"


def test_the_input_coverage_model_is_the_defining_query_of_migrate_054():
    """The model is the defining query of the materialized view in db/migrate_054_input_coverage_stored.sql, refreshed_at included, and its readers read it
    through migrate_058's view. The grouping, the two counts, the first and last hour, loaded_at as max(ingested_at) and refreshed_at as now() must stay the
    migration's: they are what the readers and C15 were proven against. A change of this SQL is not applied by a build (a materialized view is refreshed with
    its stored definition) and ships with dbt run --full-refresh -s input_coverage+; this test is where such a change is seen. migrate_035's view, which 054 replaced, is the same query
    without refreshed_at."""
    def norm(text):
        body = re.sub(r"--[^\n]*", "", text)
        body = re.sub(r"\{\{\s*source\('(\w+)',\s*'(\w+)'\)\s*\}\}", r"\1.\2", body)
        body = re.sub(r"\s+", " ", body.lower()).strip()
        return re.sub(r"\s*([(),])\s*", r"\1", body)

    def query(path, head, end):
        text = (REPO / "db" / path).read_text(encoding="utf-8")
        start = text.index(head) + len(head)
        return text, norm(text[start:text.index(end, start)])
    model = norm(_text("models/input_coverage.sql"))
    mig, stored = query("migrate_054_input_coverage_stored.sql", "CREATE MATERIALIZED VIEW public_data.input_coverage AS", "WITH DATA;")
    refresh = ",now()as refreshed_at"
    assert model == stored and model.count(refresh) == 1 and model.index(refresh) < model.index(" from ")    # the build time is a selected column of the rows
    assert "from public_data.flow_estimation_input group by utility,fiscal_year" in model
    assert "max(ingested_at)as loaded_at" in model                                             # the newest row's load time, as in the migration
    assert "'utility,fiscal_year,n_rows,n_devices,min_ts,max_ts,loaded_at,refreshed_at'" in mig    # the migration's own column check, in this order
    assert re.findall(r"\bas (\w+)", model) == INPUT_COVERAGE_COLUMNS[2:]
    _, view = query("migrate_035_input_coverage.sql", "CREATE OR REPLACE VIEW public_data.input_coverage AS", ";")
    assert view == model.replace(refresh, "", 1)


# The checks of the decision layer that moved here from governance/check_contracts.py (C3, C5, C6, C7, C9, C11) and the drift test of Zetrach-Solution/power-grid-dt-history#1945.
DECISION_LAYER_TESTS = {
    "demand_is_one_generation.sql": "C3",
    "station_features_products_have_equal_counts.sql": "C6",
    "estimate_names_are_views.sql": "C7 and C11",
    "hosting_capacity_covers_the_station_features.sql": "C9",
    "demand_equals_the_estimate.sql": "#1945",
}


def test_the_moved_contracts_are_dbt_tests_now_and_left_the_runner():
    """A check of a dataset is a dbt test (decision 0049). Each moved contract is one test file that names where it came from, and its section is gone from the
    runner. C4 left last (#926): it counts the stations of canonical.demand's valid_tier, which dbt reads only through the view canonical.v_demand_tier (migrate_083)."""
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    heads = set(re.findall(r"^# (C\d+)[  ]", runner, re.M))
    assert not heads & {"C3", "C4", "C5", "C6", "C7", "C8", "C9", "C11", "C28", "C30", "C32"} and "C4 " not in runner
    assert "metadata.table_catalog" not in runner                                            # C28 and C32 read it through canonical.v_table_classification (migrate_084)
    assert "voltage_kv_sec" not in runner                                                    # C30 reads it through canonical.v_flow_secondary_voltage (migrate_085)
    for name, origin in DECISION_LAYER_TESTS.items():
        text = _text(f"tests/{name}")
        assert (f"formerly contract {origin}" in text or f"formerly contracts {origin}" in text) if origin.startswith("C") else origin in text, name
        assert "tags=" not in text, name                                                     # not a strangler proof: the build task runs it
    published = next(t for s in yaml.safe_load(_text("models/sources_inputs.yml"))["sources"] if s["name"] == "canonical_checks"
                     for t in s["tables"] if t["name"] == "v_estimation_run_published")
    (c5,) = (t["dbt_utils.expression_is_true"] for t in published["data_tests"])           # C5 is a generic test on its source
    assert "formerly contract C5" in c5["description"] and c5["config"] == {"where": "is_published"}
    sql = {f: f.read_text(encoding="utf-8") for f in DBT.rglob("*.sql") if not {".venv", "target", "dbt_packages"} & set(f.parts)}
    reading = sorted(f.name for f, text in sql.items() if "valid_tier" in text)
    assert reading == ["c04_t1_stations_are_no_more_than_the_station_features.sql", "c14_register_holds_the_estimate_holds_the_decision_layer.sql",
                       "evaluation_set_calibration_area_measured_fy2024.sql"]   # the two contract tests and the evaluation set's rule (#1254) alone read the tier
    for f, text in sql.items():
        assert "canonical.demand" not in re.sub(r"--[^\n]*", "", text), f.name                # and only through the views of 065 and 083


def test_the_drift_test_reads_the_champion_runs_from_the_one_champion_pointer():
    """demand_equals_the_estimate.sql takes its champion runs from the model champion_run (#1715), the warehouse's reading of lab_data.champion, which
    sync_canonical.py projects from; the model's areas are conf/run/fy2024.yaml's regions, or an area drops out of the comparison without a word."""
    conf = yaml.safe_load((REPO / "conf" / "run" / "fy2024.yaml").read_text(encoding="utf-8"))
    body = re.sub(r"--[^\n]*", "", _text("tests/demand_equals_the_estimate.sql"))
    assert re.search(r"with champion as \(\s*select utility, run_id from \{\{ ref\('champion_run'\) \}\}\s*\)", body)
    assert re.findall(r"ref\(\s*'(\w+)'\s*\)", body) == ["champion_run"] and "lower(utility)" not in body
    (model,) = [m for m in _models() if m["name"] == "champion_run"]
    cols = {c["name"]: c for c in model["columns"]}
    (accepted,) = [t["accepted_values"] for t in cols["utility"]["data_tests"] if isinstance(t, dict) and "accepted_values" in t]
    assert accepted["arguments"]["values"] == conf["regions"]
    (rel,) = [t["dbt_utils.relationships_where"] for t in cols["run_id"]["data_tests"] if isinstance(t, dict) and "dbt_utils.relationships_where" in t]
    assert rel["arguments"] == {"to": "source('canonical_checks', 'v_estimation_run_published')", "field": "run_id", "to_condition": "is_published"}
    for key in ("utility", "run_id"):
        assert {"not_null", "unique"} <= {t for t in cols[key]["data_tests"] if isinstance(t, str)}, key
    assert model["config"]["contract"] == {"enforced": True} and model["config"]["materialized"] == "view"
    assert re.findall(r"\{\{\s*(\w+\([^)]*\))\s*\}\}", _text("models/champion_run.sql")) == ["source('canonical_champion', 'v_champion_run')"]
    assert "source('canonical_checks', 'v_demand_values')" in body and "canonical.demand" not in body       # the decision layer only through the view without the tier


# ---- no dbt file builds a run id from a literal prefix (#1715, #236): an area's run is the model champion_run's -----------------------------------
LITERAL_RUN_ID = re.compile(r"stage2_pvaware_fy2024_|v5r_reconciled_fy2024_")
# {file under dbt/: (the most occurrences it may keep, why)}. A count may only fall; an entry whose file no longer has one is taken off.
LITERAL_RUN_ID_ALLOWED = {
    "models/station_features.sql": (4, "its change ships only with a host --full-refresh of the materialized view; the next slice of #1101"),
    "models/sources_inputs.yml": (4, "the C5 test of the published flag: the generations a published run may belong to, not a run"),
    "dbt_project.yml": (20, "the C21 var c21_published_run_commits: the committed list of published runs and their commits"),
}


def _literal_run_id_counts(files):
    """{rel: occurrences} of the literal run-id prefixes in each file: SQL without its -- comments, YAML as written."""
    out = {}
    for rel, path in files:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".sql":
            text = re.sub(r"--[^\n]*", "", text)
        n = len(LITERAL_RUN_ID.findall(text))
        if n:
            out[rel] = n
    return out


def _dbt_run_id_files():
    found = [p for d in ("models", "tests", "macros") for p in sorted((DBT / d).rglob("*")) if p.suffix in (".sql", ".yml") and p.is_file()]
    return [(p.relative_to(DBT).as_posix(), p) for p in [*found, DBT / "dbt_project.yml"]]


def test_no_dbt_file_builds_a_run_id_from_a_literal_prefix_but_the_named_ones():
    counts = _literal_run_id_counts(_dbt_run_id_files())
    assert "tests/demand_equals_the_estimate.sql" not in counts
    assert set(counts) == set(LITERAL_RUN_ID_ALLOWED), {k: v for k, v in counts.items() if k not in LITERAL_RUN_ID_ALLOWED}
    for rel, (most, why) in LITERAL_RUN_ID_ALLOWED.items():
        assert counts[rel] <= most and why, (rel, counts[rel], most)


def test_a_literal_run_id_prefix_in_a_dbt_file_is_found(tmp_path):
    cases = {
        "rule.sql": "select 'stage2_pvaware_fy2024_' || lower(utility) as run_id from u",
        "literal.sql": "select * from e where run_id = 'v5r_reconciled_fy2024_tepco'",
        "fixture.yml": "rows:\n  - {run_id: stage2_pvaware_fy2024_kansai}\n",
        "comment.sql": "-- named by stage2_pvaware_fy2024_ once\nselect run_id from {{ ref('champion_run') }}",
        "pointer.sql": "select utility, run_id from {{ ref('champion_run') }}",
    }
    for name, text in cases.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    got = _literal_run_id_counts([(name, tmp_path / name) for name in cases])
    assert got == {"rule.sql": 1, "literal.sql": 1, "fixture.yml": 1}


# Contract C35 as dbt tests on sources (E29 slice 2): one test per predicate, each named in the folder README's table by what it holds. The tests are C35's only form.
C35_TESTS = {
    "c35_report_has_the_totals_it_is_judged_by": "the four report totals C35 is judged by are there, once each",
    "c35_split_conserves_capacity": "the equal split conserves capacity",
    "c35_rollup_conserves_capacity": "the normalised roll-up conserves capacity",
    "c35_movement_classes_are_the_whole": "the movement classes are the whole",
    "c35_no_station_with_pv_is_lost": "no station with PV is lost",
    "c35_inside_allocated_station_class_is_not_empty": "the class wholly inside the allocated station is not empty",
    "c35_inside_allocated_station_moves_nothing": "that class moves nothing",
}
GRID_031 = ("pv_capacity_cell", "substation_pv_area_weighted", "pv_rollup_report", "pv_rollup_movement")


def test_c35s_tests_are_in_the_contracts_folder_on_sources_behind_the_migrate_031_gate_with_c35s_thresholds():
    folder = DBT / "tests" / "contracts"
    assert {f.stem for f in folder.glob("c35_*.sql")} == set(C35_TESTS)
    readme = (folder / "README.md").read_text(encoding="utf-8")
    rows = {ln.split("|")[2].strip(" `"): ln.split("|")[1].strip() for ln in readme.splitlines() if ln.startswith("| ") and "`c35_" in ln}
    for stem, holds in C35_TESTS.items():
        text = (folder / f"{stem}.sql").read_text(encoding="utf-8")
        body = re.sub(r"--[^\n]*", "", text)
        assert text.startswith("-- Contract C35") and "check_contracts" not in text, stem              # names its contract, and no runner section
        assert body.lstrip().startswith("{% call pgdt_pending_until('031', pgdt_migrate_031_relations()) %}"), stem   # PENDING until migrate_031
        assert body.rstrip().endswith("{% endcall %}"), stem
        assert "source(" in body and "ref(" not in body, stem                                         # the ci target builds nothing: sources only
        assert rows.get(f"{stem}.sql") == holds, stem                                                 # the mapping a reviewer reads: one row per test
    # the thresholds the README states are the constants the tests apply
    assert "1e-6 of the larger side and of 1 kW at least for the three conservations, and 1e-3 kW absolute" in readme
    moved = re.sub(r"--[^\n]*", "", (folder / "c35_inside_allocated_station_moves_nothing.sql").read_text(encoding="utf-8"))
    assert re.search(r"> 1e-3\s*\n", moved) and "greatest(" not in moved                             # absolute kW, never relative to the total
    for stem in ("c35_split_conserves_capacity", "c35_rollup_conserves_capacity", "c35_movement_classes_are_the_whole"):
        body = re.sub(r"--[^\n]*", "", (folder / f"{stem}.sql").read_text(encoding="utf-8"))
        assert len(re.findall(r"> 1e-6 \* greatest\(abs\(\w+\), abs\(\w+\), 1\)", body)) == 1, stem  # 1e-6 of the larger side, of 1 kW at least
    gate = _text("macros/contract_gates.sql")
    assert "adapter.get_relation" in gate and "{%- if not execute -%}" in gate                    # the catalogue decides; a parse renders the body, so depends_on is whole
    for rel in GRID_031:
        assert f"source('grid', '{rel}')" in gate


def test_the_contract_runner_no_longer_defines_c35():
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert "C35" not in re.findall(r"^# (C\d+[a-z]?)(?=[  ])", runner, re.M)                    # no section (contract_scope.HEADING)
    assert "C35" not in runner                                                                    # no name, no check() of it
    scope = (REPO / "governance" / "contract_scope.py").read_text(encoding="utf-8")
    assert '"C35"' not in scope.split("DB_CONTRACTS = frozenset(", 1)[1].split(")", 1)[0]       # not a database contract either


NEEDS_DBT = pytest.mark.skipif(not ((DBT / ".venv" / "Scripts" / "dbt.exe").is_file() or (DBT / ".venv" / "bin" / "dbt").is_file()),
                               reason="dbt/.venv holds no dbt here (uv sync --frozen --project dbt)")


def _dbt_exe(root):
    folder = pathlib.Path(root) / "dbt" / ".venv"
    return next((p for p in (folder / "Scripts" / "dbt.exe", folder / "bin" / "dbt") if p.is_file()), None)


def _system_temp():
    """The host's temporary folder, as the environment names it: tests/unit/conftest.py points tempfile at each test's own tmp_path, where a lock
    would serialise nothing across pytest workers."""
    import tempfile
    saved = tempfile.tempdir
    tempfile.tempdir = None                                                       # read TMPDIR/TEMP/TMP again
    try:
        return tempfile.gettempdir()                                              # a lock folder, shared across processes by design
    finally:
        tempfile.tempdir = saved


def _lock_path(root):
    """The checkout's dbt lock: in the host's temporary folder, keyed by the checkout, so it is never a file of the tree and every worker sees it."""
    import hashlib
    return pathlib.Path(_system_temp()) / f"pgdt_dbt_{hashlib.sha256(str(pathlib.Path(root).resolve()).encode('utf-8')).hexdigest()[:16]}.lock"


@contextlib.contextmanager
def _packages_installed(root, timeout=600):
    """dbt's executable, with the packages of dbt/package-lock.yml installed by `dbt deps`, and the checkout's dbt lock (py-filelock) held until the
    block ends. `dbt deps` deletes dbt/dbt_packages/<package> before it unpacks it again, so an `ls` beside it in another pytest worker could find no
    dbt_utils and fail (pgdt_verify, manual run of 2026-12-10)."""
    import os
    import subprocess
    import tempfile

    from filelock import FileLock
    exe = _dbt_exe(root)
    assert exe is not None, "dbt/.venv holds no dbt: run `uv sync --frozen` in dbt/ once (it installs dbt/uv.lock)"
    with FileLock(_lock_path(root)), tempfile.TemporaryDirectory(prefix="pgdt_dbt_deps_") as log:
        p = subprocess.run([str(exe), "deps"], cwd=str(pathlib.Path(root) / "dbt"), env={**os.environ, **_parse_env(), "DBT_LOG_PATH": log},
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        assert p.returncode == 0, f"dbt deps failed (exit {p.returncode}): {(p.stdout + p.stderr).strip()[-400:]}"
        yield exe


def _stand_in_dbt(tmp_path, monkeypatch, fail=None):
    """A checkout whose dbt/.venv holds a dbt that exits 1 on the command `fail`; returns the commands run."""
    import subprocess
    exe = tmp_path / "dbt" / ".venv" / "bin" / "dbt"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    ran = []

    def fake_run(cmd, cwd, env, **kw):
        ran.append(cmd[1:])
        assert cwd == str(tmp_path / "dbt") and env["DBT_DBNAME"] == "parse_only" and env["DBT_LOG_PATH"]
        return subprocess.CompletedProcess(cmd, 1 if cmd[1] == fail else 0, "", "no package")

    monkeypatch.setattr(subprocess, "run", fake_run)
    return ran


def test_a_failed_dbt_deps_or_a_missing_dbt_stops_the_command(tmp_path, monkeypatch):
    with pytest.raises(AssertionError, match="uv sync --frozen"), _packages_installed(tmp_path):
        pass
    ran = _stand_in_dbt(tmp_path, monkeypatch, fail="deps")
    with pytest.raises(AssertionError, match="dbt deps failed"), _packages_installed(tmp_path):
        pass
    assert ran == [["deps"]]


def test_no_other_dbt_deps_can_run_while_the_packages_are_in_use(tmp_path, monkeypatch):
    from filelock import FileLock, Timeout
    ran = _stand_in_dbt(tmp_path, monkeypatch)

    def free():
        try:
            with FileLock(_lock_path(tmp_path), timeout=0):
                return True
        except Timeout:
            return False

    with _packages_installed(tmp_path) as exe:
        assert exe == _dbt_exe(tmp_path) and ran == [["deps"]]
        assert not free()
    assert free()
    assert _lock_path(tmp_path) != _lock_path(tmp_path / "other") and not _lock_path(REPO).is_relative_to(REPO)
    assert not _lock_path(REPO).is_relative_to(tmp_path)                           # not this test's own temporary folder: other workers see it (#1733)


def _ci_selected(tmp_path, select="path:tests/contracts", command="ls", target=(), env=None):
    """The nodes of `select` (by default `path:tests/contracts`, the selector the gates workflow runs), through dbt itself (`dbt ls` reads no database),
    with the bundle's parse placeholders, the locked packages installed and held in place while it runs (_packages_installed). `target` and `env` are
    extra arguments and environment for a target other than the default."""
    import json
    import os
    import subprocess
    with _packages_installed(REPO) as exe:
        p = subprocess.run([str(exe), command, "--no-partial-parse", "--select", select, "--output", "json", *target,
                            "--output-keys", "name resource_type depends_on", "--target-path", str(tmp_path), "--log-path", str(tmp_path), "--quiet"],
                           cwd=str(DBT), env={**os.environ, **_parse_env(), **(env or {})}, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert p.returncode == 0, (p.stdout + p.stderr)[-800:]
    return [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]


@NEEDS_DBT
def test_parsed_with_verify_read_the_label_tag_selects_the_three_contracts_and_the_retirement_check_and_prod_selects_none(tmp_path):
    """#1482: what pgdt_verify's dbt_label_contracts runs. The guard admits verify_read for `dbt test` alone, so this parse lists with `dbt list` and the
    target's pins as given but the command; the enablement under test is dbt_project.yml's, which the override does not touch."""
    import json
    pins = {**yaml.safe_load(_text("dbt_project.yml"))["vars"]["verify_read_target"], "command": "list"}
    verify = _ci_selected(tmp_path / "verify", "tag:label_tests", "list", ("--target", "verify_read", "--vars", json.dumps({"verify_read_target": pins})),
                          {"AIRFLOW_CTX_DAG_ID": "pgdt_verify"})
    folder = DBT / "tests" / "label_contracts"
    assert sorted(n["name"] for n in verify) == sorted(p.stem for p in [*folder.glob("c*.sql"), *(folder / "retirement").glob("*.sql")])
    assert len(verify) == 4 and all(n["resource_type"] == "test" for n in verify)
    prod = _ci_selected(tmp_path / "prod", "tag:label_tests", "list", ("--target", "prod"), {"AIRFLOW_CTX_DAG_ID": "pgdt_dbt"})
    assert prod == []


@NEEDS_DBT
def test_the_ci_selector_selects_c35s_tests_and_they_read_the_grid_and_the_pv_allocation_alone(tmp_path):
    nodes = _ci_selected(tmp_path)
    c35 = {n["name"]: n for n in nodes if n["name"].startswith("c35_")}
    assert set(c35) == set(C35_TESTS) and all(n["resource_type"] == "test" for n in c35.values())
    grid = {f"source.pgdt.grid.{r}" for r in GRID_031}
    for name, n in c35.items():
        deps = set(n["depends_on"]["nodes"])
        assert grid <= deps <= grid | {"source.pgdt.canonical.substation_pv"}, name


# Contract C36 as dbt tests on sources (E29 slice 3): one test per predicate, each named in the folder README's table by what it holds. The tests are C36's only form.
C36_TESTS = {
    "c36_feature_tables_carry_their_provenance": "every table holds the provenance pair its source implies",
    "c36_no_undefined_weighted_mean": "no weighted mean is undefined",
    "c36_census_conserves_the_1km_totals": "the census conserves the 1 km totals",
    "c36_climate_copies_the_parent": "the climate copies the parent",
    "c36_landuse_is_not_doubled": "land use is not doubled",
    "c36_dwelling_has_at_most_four_source_cells": "a dwelling cell has at most four source cells",
    "c36_loader_report_equals_the_tables": "the loader's report equals the tables",
}
GRID_FEATURES_032 = ("feature_dwelling_500m", "feature_landuse_500m", "feature_census_500m", "feature_climate_500m", "feature_report")
C36_GATE = "{% call pgdt_pending_until('032', pgdt_migrate_032_relations(), pgdt_migrate_032_ready()) %}"


def test_c36s_tests_are_in_the_contracts_folder_on_sources_behind_the_migrate_032_gate():
    folder = DBT / "tests" / "contracts"
    assert {f.stem for f in folder.glob("c36_*.sql")} == set(C36_TESTS)
    readme = (folder / "README.md").read_text(encoding="utf-8")
    rows = {ln.split("|")[2].strip(" `"): ln.split("|")[1].strip() for ln in readme.splitlines() if ln.startswith("| ") and "`c36_" in ln}
    for stem, holds in C36_TESTS.items():
        text = (folder / f"{stem}.sql").read_text(encoding="utf-8")
        body = re.sub(r"--[^\n]*", "", text)
        assert text.startswith("-- Contract C36") and "check_contracts" not in text, stem              # names its contract, and no runner section
        assert body.lstrip().startswith(C36_GATE), stem                                               # PENDING until migrate_032 and the load
        assert body.rstrip().endswith("{% endcall %}"), stem
        assert "source(" in body and "ref(" not in body, stem                                         # the ci target builds nothing: sources only
        assert rows.get(f"{stem}.sql") == holds, stem                                                 # the mapping a reviewer reads: one row per test


def test_the_gate_waits_for_the_load_with_a_readiness_query_and_one_macro():
    gate = _text("macros/contract_gates.sql")
    assert gate.count("{% macro pgdt_pending_until(") == 1                                        # no second gate macro
    assert "{% macro pgdt_pending_until(migration, relations, ready=none) -%}" in gate
    assert "run_query(ready)" in gate and "PENDING" in gate
    assert "adapter.get_relation" in gate and "{%- if not execute -%}" in gate
    relations = gate.split("{% macro pgdt_migrate_032_relations() -%}")[1].split("{%- endmacro %}")[0]
    assert re.findall(r"source\('grid_features', '(\w+)'\)", relations) == list(GRID_FEATURES_032)
    ready = gate.split("{% macro pgdt_migrate_032_ready() -%}")[1].split("{%- endmacro %}")[0]
    assert "source('grid_features', 'feature_report')" in ready and "where item = 'loaded' having count(*) = 1" in ready


def test_c36s_thresholds_are_the_ones_the_readme_states():
    folder = DBT / "tests" / "contracts"

    def sql(stem):
        return re.sub(r"--[^\n]*", "", (folder / f"{stem}.sql").read_text(encoding="utf-8"))

    readme = (folder / "README.md").read_text(encoding="utf-8")
    assert "1e-6 of the 1 km sum and of 1\nat least for the census totals, 1e-9 for the land-use classes" in readme
    census = sql("c36_census_conserves_the_1km_totals")
    assert len(re.findall(r"abs\(sum_500m - sum_1km\) > 1e-6 \* greatest\(sum_1km, 1\)", census)) == 1
    assert "left(g.mesh_code, 8) = c.mesh_1km" in census and "'population'" in census and "'households'" in census
    undefined = sql("c36_no_undefined_weighted_mean")
    assert undefined.count("derivation = 'undefined_zero_weight'") == 4 and "n_undefined > bound" in undefined and "0 as bound" in undefined
    landuse = sql("c36_landuse_is_not_doubled")
    assert "n100 > 25" in landuse and "n100 <> n_source_cells" in landuse and "> 1e-9" in landuse
    assert len(re.findall(r"\b(paddy|agri|forest|waste|building|road|rail|other|water|beach|sea|golf)\b", landuse.split("where")[1])) == 12
    assert "n_source_cells > 4" in sql("c36_dwelling_has_at_most_four_source_cells")
    climate = sql("c36_climate_copies_the_parent")
    assert len(re.findall(r"is distinct from c\.\w+::float8", climate)) == 5 and "left(f.mesh_code, 8)" in climate
    provenance = sql("c36_feature_tables_carry_their_provenance")
    for res, deriv in (("250m", "nested_sum"), ("100m", "nested_sum"), ("1km", "equal_split"), ("1km", "replicated")):
        assert f"native_resolution <> '{res}' or derivation <> '{deriv}'" in provenance
    report = sql("c36_loader_report_equals_the_tables")
    assert "'rows_' || t.kind" in report and "trunc(r.value) <> t.n_rows" in report and "r.item is null" in report
    for kind in ("dwelling", "landuse", "census", "climate"):
        assert f"'{kind}'" in report


def test_the_contract_runner_no_longer_defines_c36():
    runner = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
    assert "C36" not in re.findall(r"^# (C\d+[a-z]?)(?=[  ])", runner, re.M)                    # no section (contract_scope.HEADING)
    assert "C36" not in runner                                                                    # no name, no check() of it
    scope = (REPO / "governance" / "contract_scope.py").read_text(encoding="utf-8")
    assert '"C36"' not in scope.split("DB_CONTRACTS = frozenset(", 1)[1].split(")", 1)[0]       # not a database contract either
    assert "C36" not in scope.split('"""', 2)[1]                                                  # nor in the docstring that lists them


@NEEDS_DBT
def test_the_ci_selector_selects_c36s_tests_and_they_read_the_feature_tables_and_their_parents_alone(tmp_path):
    nodes = _ci_selected(tmp_path)
    c36 = {n["name"]: n for n in nodes if n["name"].startswith("c36_")}
    assert set(c36) == set(C36_TESTS) and all(n["resource_type"] == "test" for n in c36.values())
    assert {n["name"] for n in nodes if n["name"].startswith("c35_")} == set(C35_TESTS)             # beside C35's
    features = {f"source.pgdt.grid_features.{r}" for r in GRID_FEATURES_032}
    parents = {"source.pgdt.public_data_fit_census.census_mesh_1km", "source.pgdt.grid.cell_500m", "source.pgdt.public_data_climate.climate_mesh_1km"}
    for name, n in c36.items():
        deps = set(n["depends_on"]["nodes"])
        assert features <= deps <= features | parents, name
    assert {"source.pgdt.public_data_fit_census.census_mesh_1km", "source.pgdt.grid.cell_500m"} <= set(c36["c36_census_conserves_the_1km_totals"]["depends_on"]["nodes"])
    assert "source.pgdt.public_data_climate.climate_mesh_1km" in c36["c36_climate_copies_the_parent"]["depends_on"]["nodes"]


# ---- every reader of the measured flows is year-scoped (#1473; docs/DATA_CONTRACT.md section 1) -------------------------------------------------
# A year added to public_data.flow_measured constrains every consumer, so each SQL text under these folders that reads the table, or the estimation
# input view over it, names fiscal_year in a predicate or groups by it. A reader that cannot is listed below with its reason.
FLOW_READER_DIRS = ("dbt/models", "dbt/tests", "dt/engine", "dt/foundation", "dt/publish")
FLOW_READ = re.compile(r"\b(?:from|join)\s+(?:public_data\.(?:flow_measured|flow_estimation_input)"
                       r"|\{\{\s*source\(\s*'public_data'\s*,\s*'(?:flow_measured|flow_estimation_input)'\s*\)\s*\}\})(?![\w.])", re.I)
YEAR_SCOPED = re.compile(r"\bfiscal_year\s*(?:=|<|>|in\b|between\b)|group\s+by[^;]*?\bfiscal_year\b", re.I | re.S)
FLOW_READER_ALLOWED = {
    "dbt/tests/label_contracts/retirement/legacy_lt_truth_ts_is_covered_by_flow_measured.sql":
        "a retirement check: every hour of the legacy TEPCO series, of whatever year, must be in flow_measured",
    "dbt/models/engine_inputs/substation_load/substation_load_line_flows.sql":
        "the export binds the year",   # it exposes fiscal_year; `dt model-inputs export --fiscal-year N` selects one (#1510)
}


def _sql_texts(path):
    """The SQL a file holds: a .sql file without its -- comments; a .py file's string literals that are not docstrings, an f-string joined
    with {} for each value it formats."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".sql":
        return [re.sub(r"--[^\n]*", "", text)]
    import ast
    tree, skip, out = ast.parse(text), set(), []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.JoinedStr):
            skip.update(id(v) for v in node.values)
            out.append("".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values))
    out += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]
    return out


def _unscoped_flow_readers(files):
    """{path: the first unscoped read} of the files that read the measured flows in a SQL text with no fiscal_year predicate or group by."""
    out = {}
    for rel, path in files:
        for text in _sql_texts(path):
            m = FLOW_READ.search(text)
            if m and not YEAR_SCOPED.search(text):
                out.setdefault(rel, m.group(0))
    return out


def _flow_reader_files():
    return [(p.relative_to(REPO).as_posix(), p) for d in FLOW_READER_DIRS for p in sorted((REPO / d).rglob("*"))
            if p.suffix in (".sql", ".py") and p.is_file() and "dbt_packages" not in p.parts]


def test_every_reader_of_the_measured_flows_is_year_scoped_or_listed_with_its_reason():
    files = _flow_reader_files()
    readers = {rel for rel, path in files for text in _sql_texts(path) if FLOW_READ.search(text)}
    # the readers the hold on new years waited for (#885, #887): the engine's inputs, the coverage the freshness rows read, the contracts
    for rel in ("dbt/models/engine_inputs/substation_load/substation_load_line_flows.sql", "dbt/models/input_coverage.sql",
                "dt/engine/estimate/v6_5/engine.py", "dt/foundation/tepco_amatrix_kcl.py",
                "dbt/tests/contracts/c02_fy2024_fill_rate_is_at_least_99_5_in_ten_areas.sql"):
        assert rel in readers, rel                                                       # the scan sees them: it is not looking at nothing
    assert set(FLOW_READER_ALLOWED) <= readers                                           # a listed reader that went is taken off the list
    unscoped = _unscoped_flow_readers(files)
    assert set(unscoped) == set(FLOW_READER_ALLOWED), {k: v for k, v in unscoped.items() if k not in FLOW_READER_ALLOWED}


def test_the_engine_inputs_carry_the_year_and_type_none():
    """#1510: the year-bearing engine input models expose fiscal_year (an integer, in their contract) for the export to bind, and no
    engine input model types a year."""
    folder = DBT / "models" / "engine_inputs" / "substation_load"
    spec = {m["name"]: m for m in yaml.safe_load((folder / "_substation_load__models.yml").read_text(encoding="utf-8"))["models"]}
    for name in ("line_flows", "area_pv_potential", "area_pv_curtailment", "tokyo_duplicate_line_series", "pv_registry_size_bands"):
        columns = {c["name"]: c.get("data_type") for c in spec[f"substation_load_{name}"]["columns"]}
        assert columns.get("fiscal_year") == "integer", name
    assert "group by f.fiscal_year" in (folder / "substation_load_tokyo_duplicate_line_series.sql").read_text(encoding="utf-8")
    for path in folder.glob("*.sql"):
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
        assert not re.search(r"fiscal_year\s*=\s*\d|'FY\d{4}'|\d{4}-04-01", text), path.name


def test_a_reader_of_the_measured_flows_with_no_year_predicate_is_named(tmp_path):
    cases = {
        "unscoped.sql": "select utility, flow_mw from public_data.flow_measured where utility = 'CHUBU'",
        "unscoped_source.sql": "select * from {{ source('public_data', 'flow_estimation_input') }} -- where fiscal_year = 2024",
        "unscoped.py": 'Q = f"SELECT flow_mw FROM public_data.flow_estimation_input WHERE utility=\'{U}\'"\n',
        "scoped.sql": "select * from public_data.flow_measured f where f.fiscal_year = 2024",
        "grouped.sql": "select utility, fiscal_year, count(*) from {{ source('public_data', 'flow_estimation_input') }} group by utility, fiscal_year",
        "scoped.py": 'Q = f"SELECT flow_mw FROM public_data.flow_estimation_input WHERE utility=\'{U}\' AND fiscal_year=2024"\n',
        "audit.sql": "select * from public_data.flow_measured_audit",                               # another table
        "prose.py": '"""Read from public_data.flow_measured, whole."""\nX = 1\n',                    # a docstring is not SQL
    }
    for name, text in cases.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    got = _unscoped_flow_readers([(name, tmp_path / name) for name in cases])
    assert set(got) == {"unscoped.sql", "unscoped_source.sql", "unscoped.py"}, got
