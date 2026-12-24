"""The read-only role's route in dt/db (DT_DB_ROLE=pgdt_ci_ro) and the session's environment variable PGDT_CI_RO_DSN_FILE.

A session that asks for the read-only role connects over the DSN in the file that variable names, and over nothing else: never DT_DSN
(which may be the superuser's), never docker exec, and no host env file is read for it. Every way the file can be wrong stops the process
before any connection. No database is touched: the driver and subprocess are replaced, and the server is some ordinary one.
"""

import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from dt.db import client  # noqa: E402

RO_DSN = "host=localhost port=5432 dbname=lab_database user=pgdt_ci_ro"
SUPER_DSN = "host=localhost port=5432 dbname=lab_database user=" + "postgres"   # the superuser's, which the route must never reach


@pytest.fixture
def session(monkeypatch, tmp_path):
    """DT_DB_ROLE=pgdt_ci_ro with the superuser's DSN in DT_DSN, a host env file that names the DSN file (never read), and a recorder in
    place of the driver; no subprocess may run."""
    seen = []

    def driver(command, options=None, **defaults):
        seen.append(client._conninfo(options=options, **defaults))
        return 0, b"1\n", b""

    def no_subprocess(cmd, **kw):
        raise AssertionError(f"the read-only route ran a subprocess: {cmd}")

    for v in ("DT_DB_SUPERUSER", "ALLOW_DB_WRITE", client.READ_ONLY_DSN_SETTING):
        monkeypatch.delenv(v, raising=False)
    host_env = tmp_path / "host.env"
    host_env.write_text(f"PGDT_CI_RO_DSN_FILE={_dsn_file(tmp_path, RO_DSN).as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    monkeypatch.setenv("DT_DB_ROLE", client.READ_ONLY_ROLE)
    monkeypatch.setenv("DT_DSN", SUPER_DSN)
    monkeypatch.setattr(client, "_driver_run", driver)
    monkeypatch.setattr(client.subprocess, "run", no_subprocess)
    return seen


def _dsn_file(tmp_path, text):
    f = tmp_path / "pgdt_ci_ro_dsn.txt"
    f.write_text(text, encoding="utf-8")
    return f


def test_the_variable_and_the_role_are_the_migrations():
    assert client.READ_ONLY_DSN_SETTING == "PGDT_CI_RO_DSN_FILE"
    leaf = (REPO / "dt" / "db" / "retired_names.py").read_text(encoding="utf-8")
    assert re.findall(r"^[ \t]*(?:import|from)[ \t].*$", leaf, re.M) == ["import importlib.util", "import pathlib"]   # the leaf: the standard library only
    sql = (REPO / "db" / "migrate_072_ci_ro_role.sql").read_text(encoding="utf-8")
    assert f"CREATE ROLE {client.READ_ONLY_ROLE} LOGIN" in sql
    assert client.READ_ONLY_ROLE not in client.ROLES            # not a docker exec role
    # migrate_078 (decision 0065): the role's reads move to the layer role pgdt_read, which it joins with INHERIT, as it is NOINHERIT; the login
    # role keeps its own attributes (read-only by default, its connection limit), which the migration does not touch
    layer = (REPO / "db" / "migrate_078_layer_roles.sql").read_text(encoding="utf-8")
    code = "\n".join(re.sub(r"--.*$", "", line) for line in layer.splitlines())
    assert f"GRANT pgdt_read TO {client.READ_ONLY_ROLE} WITH INHERIT TRUE;" in code
    assert "ALTER ROLE" not in code


def test_the_dsn_comes_from_the_file_the_environment_names_and_not_from_dt_dsn(session, monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, "﻿" + RO_DSN + "\r\nignored second line\n")))
    assert client.dsn() == RO_DSN
    assert client.text("SELECT 1") == "1"
    assert session == [RO_DSN]
    assert client.describe() == {"route": "dsn", "container": None, "role": "pgdt_ci_ro", "database": client.DEFAULT_DB}


def test_spaces_around_the_variable_are_dropped(session, monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", "  " + str(_dsn_file(tmp_path, RO_DSN + "\n")) + "  ")
    client.rows("SELECT 1")
    assert session == [RO_DSN]


@pytest.mark.parametrize("value", [None, "", "   "])
def test_an_unset_variable_stops_and_never_falls_back_to_the_host_env_file_the_superuser_dsn_or_docker(session, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", value)
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert "PGDT_CI_RO_DSN_FILE is not set" in str(e.value) and "Not falling back" in str(e.value)
    assert session == []


@pytest.mark.parametrize("content, why", [
    (None, "cannot be read"),
    ("", "no DSN"),
    ("   \nhost=localhost user=pgdt_ci_ro\n", "no DSN"),                                   # the DSN is the first line, nothing else
    (SUPER_DSN, "not pgdt_ci_ro"),
    ("host=localhost dbname=lab_database", "not pgdt_ci_ro"),                               # no user: libpq would take the account's name
    ("postgresql://" + "postgres" + "@localhost:5432/lab_database", "not pgdt_ci_ro"),
    (RO_DSN + " password=stand-in", "carries a password"),
    ("postgresql://pgdt_ci_ro:stand-in@localhost:5432/lab_database", "carries a password"),
    ("host=localhost user='unterminated", "not a libpq connection string"),
])
def test_a_file_that_is_wrong_stops_before_any_connection(session, monkeypatch, tmp_path, content, why):
    f = tmp_path / "absent_dsn.txt" if content is None else _dsn_file(tmp_path, content)
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(f))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert why in str(e.value) and "stand-in" not in str(e.value)                          # the reason, never the secret
    assert session == []


@pytest.mark.parametrize("opt_in", ["ALLOW_DB_WRITE", "DT_DB_SUPERUSER"])
def test_a_write_opt_in_is_refused_for_the_read_only_role(session, monkeypatch, tmp_path, opt_in):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, RO_DSN)))
    monkeypatch.setenv(opt_in, "1")
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert "read-only role" in str(e.value) and session == []


def test_the_read_only_role_never_takes_the_docker_route(session, monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, RO_DSN)))
    with pytest.raises(SystemExit) as e:
        client.user()                                                                       # what a docker exec session would connect as
    assert "never through docker exec" in str(e.value)


def test_without_the_role_the_routes_are_as_before(session, monkeypatch):
    monkeypatch.delenv("DT_DB_ROLE")
    assert client.dsn() == SUPER_DSN and not client.read_only()
    monkeypatch.delenv("DT_DSN")
    assert client.dsn() is None


# ---- pgdt_engine, the estimate's writer (db/migrate_080_engine_role.sql): the same route, its own file, and it may write

ENGINE_DSN = "host=127.0.0.1 port=15432 dbname=warehouse user=pgdt_engine"


@pytest.fixture
def engine(session, monkeypatch):
    """The session fixture, asking for pgdt_engine instead; its DSN-file variable unset until a test sets it."""
    monkeypatch.setenv("DT_DB_ROLE", client.ENGINE_ROLE)
    monkeypatch.delenv(client.ENGINE_DSN_SETTING, raising=False)
    return session


def test_the_dsn_file_roles_are_the_read_only_role_the_engine_and_retention_and_none_is_a_docker_role():
    assert client.DSN_FILE_ROLES == {"pgdt_ci_ro": "PGDT_CI_RO_DSN_FILE", "pgdt_engine": "PGDT_ENGINE_DSN_FILE",
                                     "pub_retention": "PGDT_PUB_RETENTION_DSN_FILE"}
    assert not set(client.DSN_FILE_ROLES) & set(client.ROLES)
    sql = (REPO / "db" / "migrate_080_engine_role.sql").read_text(encoding="utf-8")
    assert f"CREATE ROLE {client.ENGINE_ROLE} LOGIN" in sql
    pub = (REPO / "db" / "pub" / "migrate_pub_202612242000_retention_role.sql").read_text(encoding="utf-8")
    assert f"CREATE ROLE {client.RETENTION_ROLE} LOGIN NOINHERIT;" in pub


def test_the_engine_connects_over_its_own_file_and_never_dt_dsn_or_the_read_only_file(engine, monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, RO_DSN)))       # the read-only role's file is not the engine's
    f = tmp_path / "pgdt_engine.dsn"
    f.write_text(ENGINE_DSN + "\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", str(f))
    assert client.dsn() == ENGINE_DSN
    assert client.text("SELECT 1") == "1" and engine == [ENGINE_DSN]
    assert client.describe() == {"route": "dsn", "container": None, "role": "pgdt_engine", "database": client.DEFAULT_DB}


def test_the_engine_with_its_file_unset_stops_naming_the_setting_and_never_falls_back(engine, monkeypatch, tmp_path):
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, RO_DSN)))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert "DT_DB_ROLE=pgdt_engine" in str(e.value) and "PGDT_ENGINE_DSN_FILE is not set" in str(e.value)
    assert engine == []


@pytest.mark.parametrize("content, why", [
    (ENGINE_DSN + " password=stand-in", "carries a password"),
    ("postgresql://pgdt_engine:stand-in@127.0.0.1:15432/warehouse", "carries a password"),
    (RO_DSN, "not pgdt_engine"),
    (SUPER_DSN, "not pgdt_engine"),
])
def test_the_engine_refuses_a_dsn_with_a_password_or_another_user(engine, monkeypatch, tmp_path, content, why):
    f = tmp_path / "pgdt_engine.dsn"
    f.write_text(content, encoding="utf-8")
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", str(f))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert why in str(e.value) and "stand-in" not in str(e.value) and engine == []


def test_the_engine_may_write_where_the_read_only_role_may_not(engine, monkeypatch, tmp_path):
    f = tmp_path / "pgdt_engine.dsn"
    f.write_text(ENGINE_DSN, encoding="utf-8")
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", str(f))
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")                                               # the estimate task sets it beside DT_DB_ROLE
    assert client.text("SELECT 1") == "1" and engine == [ENGINE_DSN]
    monkeypatch.setenv("DT_DB_ROLE", client.READ_ONLY_ROLE)
    monkeypatch.setenv("PGDT_CI_RO_DSN_FILE", str(_dsn_file(tmp_path, RO_DSN)))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert "read-only role" in str(e.value)


def test_the_engine_never_takes_the_docker_route(engine):
    with pytest.raises(SystemExit) as e:
        client.user()
    assert "DT_DB_ROLE=pgdt_engine" in str(e.value) and "PGDT_ENGINE_DSN_FILE" in str(e.value) and "never through docker exec" in str(e.value)
