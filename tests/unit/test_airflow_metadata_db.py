"""Airflow's metadata database (backlog row 22): the connection command (orchestration/airflow_conf/pgdt_airflow_db.py), the container
that serves it (docker-compose.yml, service airflow_db) and the Airflow scripts that use them, held together. File-only: nothing starts
Airflow or Docker, and no database is reached. The command itself runs once in a subprocess, as Airflow runs it, with the host
setting pointed at a file made for the test."""
import importlib.util
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import urllib.parse

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "orchestration" / "airflow_conf" / "pgdt_airflow_db.py"
WSL = REPO / "orchestration" / "wsl"
_spec = importlib.util.spec_from_file_location("pgdt_airflow_db_for_test", SCRIPT)
db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db)

SECRET = "s3cret/Not+For:Print@"                    # every character a URL must quote


@pytest.fixture
def secret(tmp_path, monkeypatch):
    """The password file, with a byte order mark and a Windows line end as an editor on the host may leave them, named in the environment
    (conftest points PGDT_HOST_ENV at a missing file, so this host's own settings are never read)."""
    path = tmp_path / "airflow_db_password"
    path.write_bytes(b"\xef\xbb\xbf" + SECRET.encode("utf-8") + b"\r\nignored second line\r\n")
    monkeypatch.setenv(db.PASSWORD_SETTING, str(path))
    monkeypatch.delenv(db.PORT_SETTING, raising=False)
    return path


def test_the_url_is_airflows_postgres_url_with_the_password_from_the_file_quoted(secret):
    url = db.url()
    assert url == f"postgresql+psycopg2://airflow:{urllib.parse.quote(SECRET, safe='')}@127.0.0.1:55434/airflow"
    assert urllib.parse.unquote(urllib.parse.urlsplit(url).password) == SECRET
    assert db.params() == {"host": "127.0.0.1", "port": 55434, "dbname": "airflow", "user": "airflow", "password": SECRET}


def test_the_port_is_the_host_setting_when_set_and_the_compose_files_otherwise(secret, tmp_path, monkeypatch):
    """The data platform account pgdt-svc publishes the container at PGDT_AIRFLOW_DB_PORT (its unit pgdt-airflow-db.service); the WSL
    host leaves it unset and keeps docker-compose.yml's 55434, which stays the default."""
    assert db.PORT == 55434 and db.params()["port"] == 55434
    host_env = tmp_path / "host.env"
    host_env.write_text(f"{db.PORT_SETTING}=55500   # the account's own\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    assert db.params()["port"] == 55500 and db.url().endswith("@127.0.0.1:55500/airflow")
    monkeypatch.setenv(db.PORT_SETTING, "55501")                                   # the environment wins, as for every host setting
    assert db.params()["port"] == 55501


@pytest.mark.parametrize("bad", ["port", "0", "65536", "-1", "55434.0"])
def test_a_port_setting_that_is_not_a_port_is_a_refusal(secret, monkeypatch, capsys, bad):
    monkeypatch.setenv(db.PORT_SETTING, bad)
    with pytest.raises(db.Unavailable, match="not a TCP port"):
        db.url()
    assert db.main([]) == 1 and capsys.readouterr().out == ""


def test_the_command_prints_the_url_and_nothing_else_as_airflow_runs_it(secret):
    out = subprocess.run([sys.executable, "-I", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                         env=dict(os.environ, **{db.PASSWORD_SETTING: str(secret)}))
    assert out.returncode == 0, out.stderr
    assert out.stdout == db.url() and not out.stdout.endswith("\n") and out.stderr == ""      # no newline: the output is the URL itself


@pytest.mark.parametrize("plant, says", [
    (None, "PGDT_AIRFLOW_DB_PASSWORD_FILE is not set"),
    ("missing", "cannot be read"),
    ("", "is empty"),
    ("\r\n", "is empty"),
])
def test_no_setting_no_file_or_an_empty_file_is_a_refusal_that_names_no_value(tmp_path, monkeypatch, capsys, plant, says):
    monkeypatch.delenv(db.PASSWORD_SETTING, raising=False)
    if plant is not None:
        path = tmp_path / "airflow_db_password"
        if plant != "missing":
            path.write_text(plant, encoding="utf-8")
        monkeypatch.setenv(db.PASSWORD_SETTING, str(path))
    with pytest.raises(db.Unavailable, match=says):
        db.url()
    assert db.main([]) == 1
    out = capsys.readouterr()
    assert out.out == "" and says in out.err and out.err.startswith("pgdt_airflow_db: ")


def test_an_argument_is_refused(capsys):
    assert db.main(["--anything"]) == 2
    assert "usage" in capsys.readouterr().err


def test_the_password_setting_is_a_host_setting_with_a_meaning():
    template = (REPO / "conf" / "deploy" / "host.env.template").read_text(encoding="utf-8")
    line = next(s for s in template.splitlines() if s.startswith(db.PASSWORD_SETTING + "="))
    assert "pgdt_airflow_db" in line and "airflow_conf/pgdt_airflow_db.py" in line
    line = next(s for s in template.splitlines() if s.startswith(db.PORT_SETTING + "="))
    assert "airflow_conf/pgdt_airflow_db.py" in line and "pgdt-airflow-db.service" in line and f"empty for {db.PORT}" in line
    for name in ("PGDT_AIRFLOW_API_PORT", "PGDT_DBT_PORT", "PGDT_LINEAGE"):
        assert re.search(rf"^{name}=\s+# .*orchestration/wsl/airflow_env\.sh", template, re.M), name


# ---- the container: docker-compose.yml says what the command says ------------------------------------------------------------------

COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
SERVICE = COMPOSE["services"][db.SERVICE]


def test_the_container_serves_the_database_and_role_the_command_names_on_loopback_only():
    env = SERVICE["environment"]
    assert SERVICE["container_name"] == db.CONTAINER
    assert (env["POSTGRES_DB"], env["POSTGRES_USER"]) == (db.DATABASE, db.USER)
    assert SERVICE["ports"] == [f"{db.HOST}:{db.PORT}:5432"]
    assert db.HOST == "127.0.0.1"


def test_the_container_is_behind_its_own_profile_and_reads_the_password_from_a_secret_file_not_the_environment():
    assert SERVICE["profiles"] == ["airflow"]
    env = SERVICE["environment"]
    assert "POSTGRES_PASSWORD" not in env and env["POSTGRES_PASSWORD_FILE"] == "/run/secrets/airflow_db_password"
    assert SERVICE["secrets"] == ["airflow_db_password"]
    assert COMPOSE["secrets"]["airflow_db_password"]["file"].startswith("${" + db.PASSWORD_SETTING + ":?")
    example = (REPO / ".env.example").read_text(encoding="utf-8")
    assert re.search(rf"^{db.PASSWORD_SETTING}=<", example, re.M)


def test_the_volume_is_external_so_down_v_cannot_delete_it():
    mount = next(m for m in SERVICE["volumes"] if m.endswith(":/var/lib/postgresql/data"))
    name = mount.split(":", 1)[0]
    assert COMPOSE["volumes"][name] == {"external": True, "name": name}


# ---- the Airflow scripts ----------------------------------------------------------------------------------------------------------

ENV_SH = (WSL / "airflow_env.sh").read_text(encoding="utf-8")
START_SH = (WSL / "start_airflow.sh").read_text(encoding="utf-8")
INSTALL_SH = (WSL / "install_airflow.sh").read_text(encoding="utf-8")


def _code(text):
    return "\n".join(s for s in text.splitlines() if not s.lstrip().startswith("#"))


def test_airflow_takes_the_url_from_the_command_and_no_password_or_sqlite_setting_is_exported():
    code = _code(ENV_SH)
    assert re.search(r"^export AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD=.*orchestration/airflow_conf/pgdt_airflow_db\.py", code, re.M)
    assert not re.search(r"^export AIRFLOW__DATABASE__SQL_ALCHEMY_CONN=", code, re.M)       # the URL with its password is in no variable
    assert "sqlite" not in code.lower() and "CONNECT_ARGS" not in code and "PYTHONPATH" not in code


def test_start_checks_the_connection_and_the_database_before_it_migrates():
    code = _code(START_SH)
    check_cmd = code.index("orchestration/airflow_conf/pgdt_airflow_db.py\" > /dev/null")
    check_db = code.index("airflow db check --retry")
    no_sqlite = code.index('if [ -e "$AIRFLOW_HOME/airflow.db" ]; then')
    migrate = code.index("airflow db migrate")
    assert check_cmd < check_db < no_sqlite < migrate < code.index("start api-server")
    assert "config get-value" not in code and "config list" not in code                     # both would print the password


def test_install_brings_the_postgres_drivers_and_the_statsd_client_and_fails_without_them():
    code = _code(INSTALL_SH)
    assert '"apache-airflow[postgres,statsd]==${AIRFLOW_VERSION}" --constraint "$constraints"' in code
    assert "import psycopg2, asyncpg" in code and "import statsd" in code          # the statsd client: Airflow's metrics (#1349)


def _bash():
    if os.name == "nt":
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if os.path.exists(p):
                return p
        return None                                  # the WSL launcher (System32\bash.exe) is not a POSIX bash for these paths
    return shutil.which("bash")


BASH = _bash()


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_command_airflow_is_given_splits_into_python_and_this_file():
    env = dict(os.environ, HOME=str(REPO / "orchestration"))
    env.pop("AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD", None)
    env.pop("AIRFLOW_HOME", None)
    script = ". '" + (WSL / "airflow_env.sh").as_posix() + "'; printf %s \"$AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD\""
    out = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    argv = shlex.split(out.stdout)                   # Airflow splits the command this way and runs it with no shell
    assert len(argv) == 3 and argv[0].endswith("/airflow-pgdt/venv/bin/python") and argv[1] == "-I"
    assert argv[2].endswith("/orchestration/airflow_conf/pgdt_airflow_db.py")


# ---- the host settings of airflow_env.sh: the UI's port, the lineage switch, and every DAG paused at creation


def _sourced(tmp_path, names, host_env="", **preset):
    """{name: value} after a bash sources airflow_env.sh with this host env file; (None, stderr) when the sourcing fails."""
    env_file = tmp_path / "host.env"
    env_file.write_text(host_env, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AIRFLOW__", "PGDT_LINEAGE", "PGDT_AIRFLOW_", "PGDT_DBT_PORT", "DBT_PORT"))}
    env.update(HOME=str(REPO / "orchestration"), PGDT_HOST_ENV=env_file.as_posix(), **preset)
    script = (". '" + (WSL / "airflow_env.sh").as_posix() + "' || exit 7; "
              + "; ".join(f'printf "%s=%s\\n" {n} "${{{n}-<unset>}}"' for n in names))
    out = subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=env, timeout=60)
    if out.returncode:
        return None, out.stderr
    return dict(line.split("=", 1) for line in out.stdout.splitlines()), out.stderr


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_ui_port_is_the_host_setting_else_8080_and_an_airflow_port_already_set_wins(tmp_path):
    names = ("AIRFLOW__API__PORT", "AIRFLOW__API__HOST", "AIRFLOW__CORE__EXECUTION_API_SERVER_URL")
    got, _ = _sourced(tmp_path, names)
    assert got == {"AIRFLOW__API__PORT": "8080", "AIRFLOW__API__HOST": "127.0.0.1",
                   "AIRFLOW__CORE__EXECUTION_API_SERVER_URL": "http://127.0.0.1:8080/execution/"}
    got, _ = _sourced(tmp_path, names, "PGDT_AIRFLOW_API_PORT=18080   # ESI\n")
    assert got["AIRFLOW__API__PORT"] == "18080" and got["AIRFLOW__API__HOST"] == "127.0.0.1"
    assert got["AIRFLOW__CORE__EXECUTION_API_SERVER_URL"] == "http://127.0.0.1:18080/execution/"
    got, _ = _sourced(tmp_path, names, "PGDT_AIRFLOW_API_PORT=18080\n", AIRFLOW__API__PORT="18081")
    assert got["AIRFLOW__API__PORT"] == "18081"


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_dbts_port_is_the_host_setting_when_set_the_records_port_otherwise_and_a_dbt_port_already_set_wins(tmp_path):
    """PGDT_DBT_PORT, when set, names dbt's port; every dbt task (pgdt_pins.dbt_task) passes DBT_PORT to dbt, and keeps its own default when the scheduler's
    environment has none: the warehouse of record's port, the one db/dev_database.py's profile record publishes and dbt's pinned_port."""
    sys.path.insert(0, str(REPO / "db"))
    try:
        import dev_database as devdb
    finally:
        sys.path.remove(str(REPO / "db"))
    record_port = devdb.RECORD.publish[0].split(":")[1]
    assert record_port == "15432" and devdb.RECORD.publish[0].startswith("127.0.0.1:")
    name = ("DBT_PORT",)
    assert _sourced(tmp_path, name)[0] == {"DBT_PORT": "<unset>"}
    assert _sourced(tmp_path, name, f"PGDT_DBT_PORT={record_port}   # ESI, pgdt-svc\n")[0] == {"DBT_PORT": record_port}
    assert _sourced(tmp_path, name, f"PGDT_DBT_PORT={record_port}\n", DBT_PORT="5432")[0] == {"DBT_PORT": "5432"}
    dag = (REPO / "orchestration" / "pgdt_pins.py").read_text(encoding="utf-8")
    assert f'"DBT_PORT": os.environ.get("DBT_PORT") or "{record_port}",' in dag
    pins = yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]
    assert str(pins["pinned_port"]) == record_port                                  # the port dbt's guard holds every run to


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_lineage_off_turns_the_provider_off_and_an_unknown_value_stops_the_caller(tmp_path):
    name = ("AIRFLOW__OPENLINEAGE__DISABLED",)
    assert _sourced(tmp_path, name)[0] == {name[0]: "<unset>"}                           # unset: the provider's default, on
    assert _sourced(tmp_path, name, "PGDT_LINEAGE=on\n")[0] == {name[0]: "<unset>"}
    assert _sourced(tmp_path, name, "PGDT_LINEAGE=off\n")[0] == {name[0]: "True"}
    assert _sourced(tmp_path, name, "", PGDT_LINEAGE="off")[0] == {name[0]: "True"}     # the environment, as for every host setting
    got, err = _sourced(tmp_path, name, "PGDT_LINEAGE=Off\n")
    assert got is None and "PGDT_LINEAGE is 'Off'; it is off, on or unset" in err


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_the_airflow_units_lineage_on_wins_over_a_stale_host_env_line_off(tmp_path):
    """#1543: pgdt-airflow.service of pgdt-svc sets PGDT_LINEAGE=on in its environment, and pgdt_setting reads the environment before
    host.env, so a line PGDT_LINEAGE=off left in host.env no longer turns the provider off."""
    sys.path.insert(0, str(REPO / "governance"))
    try:
        import host_tasks as ht
    finally:
        sys.path.remove(str(REPO / "governance"))
    unit = ht.user_host_units(ht.load(ht.DECLARED), "svc")["pgdt-airflow.service"][1]
    assert "PGDT_LINEAGE" in ht.unit_environment(unit)
    preset = dict(re.findall(r"^Environment=(PGDT_LINEAGE)=(\S*)$", unit, re.M))
    assert preset == {"PGDT_LINEAGE": "on"}
    name = ("AIRFLOW__OPENLINEAGE__DISABLED",)
    assert _sourced(tmp_path, name, "PGDT_LINEAGE=off\n", **preset)[0] == {name[0]: "<unset>"}   # the provider stays on


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_every_dag_starts_paused_on_a_new_airflow(tmp_path):
    got, _ = _sourced(tmp_path, ("AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION", "AIRFLOW__CORE__LOAD_EXAMPLES"))
    assert got == {"AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION": "True", "AIRFLOW__CORE__LOAD_EXAMPLES": "False"}
    for dag in sorted((REPO / "orchestration" / "dags").glob("*.py")):
        assert "is_paused_upon_creation" not in dag.read_text(encoding="utf-8"), dag.name    # no DAG overrides the setting
    for path in (WSL / "start_airflow.sh", WSL / "install_airflow.sh"):
        assert "DAGS_ARE_PAUSED_AT_CREATION" not in path.read_text(encoding="utf-8") and "dags unpause" not in path.read_text(encoding="utf-8")


# ---- install_airflow.sh: the venv is python3's, else the uv on PATH's on Python 3.12


def _stub(folder, name, text):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("#!/usr/bin/env bash\n" + text, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)


def _install_airflow(tmp_path, with_uv):
    """install_airflow.sh against stand-ins: python3 is 3.10 with no venv module (the ESI server's), uv (when `with_uv`) makes a venv of
    stand-ins whose python is 3.12, and pip and airflow there record their calls. PATH holds the stand-ins and the shell's own tools."""
    stubs, home = tmp_path / "stubs", tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    _stub(stubs, "python3", 'case "$2" in *version_info*) echo 3.10 ;; *) exit 1 ;; esac\n')
    if with_uv:
        venv_tools = (
            'mkdir -p "$d/bin"\n'
            "printf '#!/usr/bin/env bash\\ncase \"$*\" in *version_info*) echo 3.12 ;; esac\\nexit 0\\n' > \"$d/bin/python\"\n"
            "printf '#!/usr/bin/env bash\\necho \"pip $*\" >> \"$HOME/calls\"\\n' > \"$d/bin/pip\"\n"
            "printf '#!/usr/bin/env bash\\necho \"airflow $*\" >> \"$HOME/calls\"\\n' > \"$d/bin/airflow\"\n"
            'chmod 755 "$d/bin/python" "$d/bin/pip" "$d/bin/airflow"\n')
        _stub(stubs, "uv", 'echo "uv $*" >> "$HOME/calls"\nd="${@: -1}"\n' + venv_tools)
    shell_tools = pathlib.Path(BASH).parent if os.name != "nt" else pathlib.Path(BASH).parents[1] / "usr" / "bin"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AIRFLOW", "PGDT_LINEAGE", "PGDT_AIRFLOW_"))}
    env.update(HOME=home.as_posix(), AIRFLOW_HOME=(home / "airflow-pgdt").as_posix(),
               PATH=os.pathsep.join([str(stubs), str(shell_tools)] + ([] if os.name == "nt" else ["/usr/bin", "/bin"])))
    r = subprocess.run([BASH, (WSL / "install_airflow.sh").as_posix()], capture_output=True, text=True, env=env, timeout=120)
    calls = (home / "calls").read_text(encoding="utf-8").splitlines() if (home / "calls").exists() else []
    return r, calls


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_without_python3_venv_the_uv_on_path_makes_the_venv_on_python_3_12_with_pip(tmp_path):
    r, calls = _install_airflow(tmp_path, with_uv=True)
    assert r.returncode == 0, r.stdout + r.stderr
    venv = (tmp_path / "home" / "airflow-pgdt" / "venv").as_posix()
    assert calls[0] == f"uv venv --seed --python 3.12 {venv}"
    assert calls[1] == "pip install --upgrade pip" and calls[2].startswith("pip install apache-airflow[postgres,statsd]==3.3.1 --constraint ")
    assert calls[2].endswith("/constraints-3.3.1/constraints-3.12.txt") and "airflow version" in calls


@pytest.mark.skipif(BASH is None, reason="no POSIX bash on this host")
def test_without_python3_venv_and_without_uv_the_install_stops_and_says_what_is_missing(tmp_path):
    r, calls = _install_airflow(tmp_path, with_uv=False)
    assert r.returncode == 1 and calls == [] and "no uv is on PATH" in r.stderr and "python3.12-venv" in r.stderr
    assert not (tmp_path / "home" / "airflow-pgdt" / "venv").exists()
