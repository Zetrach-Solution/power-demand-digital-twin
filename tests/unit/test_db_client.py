"""Tests that dt/db sends every call to the database it was told to use.

The ingest and publish modules reach the database only through this layer, so
DT_DB_CONTAINER protects them only if the layer honours it. These tests record
the command instead of running it, so no database is touched.
"""
import pathlib
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from dt.db import client  # noqa: E402

PREFIX = ["docker", "exec", "-i", "pgdt-db", "psql", "-U", "pgdt_platform", "-d", client.DEFAULT_DB]   # the host's PGDT_DB_NAME, or pgdt_db


@pytest.fixture(autouse=True)
def _an_ordinary_session(monkeypatch):
    """The whole-suite job runs with DT_DB_ROLE=pgdt_ci_ro (and its DSN file) in its environment, which sends dt/db down the
    read-only route: the psql argv differs there. These tests are about the ordinary routes, so they start from a clean
    environment; a test that wants one of these sets it itself."""
    for v in ("DT_DB_ROLE", "PGDT_CI_RO_DSN_FILE", "PGDT_ENGINE_DSN_FILE", "DT_DSN", "DT_DB_SUPERUSER", "ALLOW_DB_WRITE"):
        monkeypatch.delenv(v, raising=False)


@pytest.fixture
def recorded(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(client.subprocess, "run", fake_run)
    for v in ("DT_DSN", "DT_DB_SUPERUSER", "DT_DB_ROLE", "ALLOW_DB_WRITE"):
        monkeypatch.delenv(v, raising=False)
    return calls


def test_psql_targets_the_container_in_the_environment(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt_elsewhere")
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    cmd, _ = recorded[0]
    assert cmd[3] == "pgdt_elsewhere"
    assert "pgdt-db" not in cmd


def test_the_pgdt_name_reaches_the_container_by_the_name_it_carries_today_and_that_name_still_works(recorded, monkeypatch):
    from dt.db import retired_names
    today = retired_names.live("pgdt-db")
    for named in ("pgdt-db", today, None):                                   # the pgdt name, the retired one, and the default
        if named:
            monkeypatch.setenv("DT_DB_CONTAINER", named)
        else:
            monkeypatch.delenv("DT_DB_CONTAINER", raising=False)
        assert client.container() == today
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert recorded[-1][0][3] == today and recorded[-1][0][8] == retired_names.live("pgdt_db") == client.DEFAULT_DB
    assert client.DEFAULT_CONTAINER == "pgdt-db" and retired_names.names_of(today) == retired_names.names_of("pgdt-db") == {"pgdt-db", today}
    assert retired_names.live("pgdt_elsewhere") == "pgdt_elsewhere" and retired_names.names_of("pgdt_x") == {"pgdt_x"}


def test_the_deploy_configuration_names_the_pgdt_names_and_gives_the_names_of_today(monkeypatch):
    import yaml

    from dt import config
    from dt.db import retired_names
    raw = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / "conf" / "deploy" / "default.yaml").read_text(encoding="utf-8"))
    assert (raw["database"]["container"], raw["database"]["name"]) == ("pgdt-db", "pgdt_db")
    for v in ("DT_DB_CONTAINER", "DT_DSN"):
        monkeypatch.delenv(v, raising=False)
    config.deploy.cache_clear()
    try:
        db = config.deploy()["database"]
        assert (db["container"], db["name"]) == (retired_names.live("pgdt-db"), retired_names.live("pgdt_db"))
        config.deploy.cache_clear()
        monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
        assert config.deploy()["database"]["container"] == retired_names.live("pgdt-db")
    finally:
        config.deploy.cache_clear()


def test_psql_rebuilds_the_command_the_scripts_used_to_spell_out(recorded, monkeypatch, tmp_path):
    # The literal prefix the ingest scripts carried before they moved onto dt/db, which was the
    # superuser: now only with the opt-in (the rest of this file is the least-privilege default).
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path))
    args = ["-v", "ON_ERROR_STOP=1", "-c", "COPY t FROM STDIN WITH (FORMAT text)"]
    client.psql(args, input=b"x\n", capture_output=True)
    su_prefix = PREFIX[:6] + ["postgres"] + PREFIX[7:]
    assert recorded[0] == (su_prefix + args, {"input": b"x\n", "capture_output": True})


def test_psql_with_no_arguments_reads_a_script_on_stdin(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.psql([], input=b"SELECT 1;", capture_output=True)
    assert recorded[0][0] == PREFIX


def test_options_become_pgoptions(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    opt = "-c max_parallel_workers_per_gather=0"
    client.psql(["-tA", "-F", "|", "-c", "SELECT 1"], options=opt, capture_output=True)
    assert recorded[0][0] == (["docker", "exec", "-e", f"PGOPTIONS={opt}", "-i", "pgdt-db",
                               "psql", "-U", "pgdt_platform", "-d", client.DEFAULT_DB,
                               "-tA", "-F", "|", "-c", "SELECT 1"])


def test_dsn_goes_to_a_local_client_not_to_docker(recorded, monkeypatch):
    monkeypatch.setenv("DT_DSN", "postgresql://u@h/db")
    monkeypatch.setattr(client.shutil, "which", lambda name: "/usr/bin/psql")
    client.psql(["-tAc", "SELECT 1"], options="-c work_mem=64MB", capture_output=True)
    cmd, kw = recorded[0]
    assert cmd == ["/usr/bin/psql", "-d", "postgresql://u@h/db", "-tAc", "SELECT 1"]
    assert kw["env"]["PGOPTIONS"] == "-c work_mem=64MB"


def test_dsn_without_a_client_stops_rather_than_falling_back(recorded, monkeypatch):
    monkeypatch.setenv("DT_DSN", "postgresql://u@h/db")
    monkeypatch.setattr(client.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"])
    assert recorded == []


def test_text_targets_the_container_in_the_environment(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt_elsewhere")
    client.text("SELECT 1")
    assert recorded[0][0][3] == "pgdt_elsewhere"


def test_strict_stops_on_a_failed_statement_and_says_why(monkeypatch):
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, b"", b'ERROR:  syntax error at or near "SELEC"'))
    with pytest.raises(SystemExit) as e:
        client.psql(["-tAc", "SELEC 1"], strict=True, capture_output=True)
    assert "SELEC" in str(e.value.code)


def test_strict_catches_what_a_search_for_ERROR_misses(monkeypatch):
    # A missing container prints "Error response from daemon", and a helper that
    # looked for "ERROR" in stderr carried on with an empty result.
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt_no_such_container")
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, b"", b"Error response from daemon: No such container: pgdt_no_such_container"))
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"], strict=True, capture_output=True)


def test_without_strict_the_caller_keeps_the_failure(monkeypatch):
    monkeypatch.delenv("DT_DSN", raising=False)
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, b"", b"ERROR: x"))
    assert client.psql(["-tAc", "SELEC 1"], capture_output=True).returncode == 1


def test_a_frozen_bundle_refuses_to_guess(recorded, monkeypatch, tmp_path):
    monkeypatch.delenv("DT_DB_CONTAINER", raising=False)
    (tmp_path / "FREEZE.marker").touch()
    monkeypatch.setattr(client, "__file__", str(tmp_path / "dt" / "db" / "client.py"))
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"])
    assert recorded == []


# IWA-84 and #345: on the DSN route, text(), rows() and frame() go through the driver, with no subprocess, and still
# print what psql prints: every value is the server's own text (libpq's result, no type loader), so a boolean is `t`
# and json is the server's json, never a Python value. psycopg's Python values once leaked through: True for t.

DSN = "host=localhost port=5432 dbname=lab_database user=pgdt_platform"
HAIHEN = "配変"                                    # the register's word for a distribution substation; cjk-ok: source-term
JA = f"SELECT '{HAIHEN}'::text"


class FakeResult:
    """A libpq result as psycopg.pq returns it: the server's bytes, None for NULL."""

    def __init__(self, status, rows=(), tag=b"", error=b"", data=()):
        self.status, self._rows, self.command_status, self.error_message, self.data = status, [list(r) for r in rows], tag, error, list(data)
        self.ntuples = len(self._rows)
        self.nfields = len(self._rows[0]) if self._rows else 0

    def get_value(self, i, j):
        return self._rows[i][j]


def _ok(*rows, tag=b"SELECT"):
    return FakeResult(client_pq().ExecStatus.TUPLES_OK, rows, tag=tag + (b" %d" % len(rows) if tag == b"SELECT" else b""))


def client_pq():
    from psycopg import pq
    return pq


class FakeConn:
    def __init__(self, results, status=None, error=b""):
        self.results, self.copy, self.sent, self.copy_end, self.finished = list(results), [], [], [], False
        self.copied = []                                                    # what put_copy_data was given, chunk by chunk
        self.status = client_pq().ConnStatus.OK if status is None else status
        self.error_message = error

    def send_query(self, command):
        self.sent.append(command)

    def get_result(self):
        if not self.results:
            return None
        r = self.results.pop(0)
        if r.status == client_pq().ExecStatus.COPY_OUT:
            self.copy = list(r.data)
        return r

    def get_copy_data(self, async_):
        assert async_ == 0
        return (len(self.copy[0]), memoryview(self.copy.pop(0))) if self.copy else (-1, b"")

    def put_copy_data(self, data):
        self.copied.append(bytes(data))
        return 1

    def put_copy_end(self, error=None):
        self.copy_end.append(error)
        if error is not None:                                               # libpq ends the copy with an error; the server answers with one
            self.results.insert(0, FakeResult(client_pq().ExecStatus.FATAL_ERROR, error=b"ERROR:  COPY from stdin failed: " + error + b"\n"))
        return 1

    def finish(self):
        self.finished = True


def _driver_session(monkeypatch, *results, dsn=DSN):
    """The DSN route with a fake driver: every connection gets `results`; no subprocess may run and no psql client is needed."""
    seen = []

    def connect(conninfo):
        conn = FakeConn(results)
        seen.append((conninfo, conn))
        return conn

    def no_subprocess(cmd, **kw):
        raise AssertionError(f"the DSN route ran a subprocess: {cmd}")

    monkeypatch.setattr(client, "_connect", connect)
    monkeypatch.setattr(client.subprocess, "run", no_subprocess)
    monkeypatch.setattr(client.shutil, "which", lambda name: None)            # no psql client on PATH, and none is needed
    for v in ("DT_DB_SUPERUSER", "DT_DB_ROLE", "ALLOW_DB_WRITE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("DT_DSN", dsn)
    return seen


def test_text_on_the_dsn_route_goes_through_the_driver_with_no_psql_client(monkeypatch):
    seen = _driver_session(monkeypatch, _ok([b"t"]))
    assert client.text("SELECT true") == "t"
    (conninfo, conn), = seen
    assert conninfo == DSN and conn.sent == [b"SELECT true"] and conn.finished


def test_rows_on_the_dsn_route_split_the_servers_own_text(monkeypatch):
    _driver_session(monkeypatch, _ok([b'{"a":1}', b"t"]))
    assert client.rows("SELECT '{\"a\":1}'::json, true") == [['{"a":1}', "t"]]


def test_frame_on_the_dsn_route_parses_the_servers_copy_csv(monkeypatch):
    pq = client_pq()
    seen = _driver_session(monkeypatch, FakeResult(pq.ExecStatus.COPY_OUT, data=[b"0101,1.5\n", b"0102,\n"]),
                           FakeResult(pq.ExecStatus.COMMAND_OK, tag=b"COPY 2"))
    df = client.frame("SELECT k, v FROM t", ["k", "v"], num=["v"])
    assert list(df["k"]) == ["0101", "0102"]            # leading zeros kept
    assert df["v"].iloc[0] == 1.5 and df["v"].isna().iloc[1]
    assert seen[0][1].sent == [b"COPY (SELECT k, v FROM t) TO STDOUT WITH CSV"]


def test_options_on_the_dsn_route_reach_the_server_as_libpq_options(monkeypatch):
    seen = _driver_session(monkeypatch, _ok([b"1"]))
    client.text("SELECT 1", options="-c max_parallel_workers_per_gather=0")
    assert "options='-c max_parallel_workers_per_gather=0'" in seen[0][0] and "host=localhost" in seen[0][0]


def test_options_do_not_override_options_the_dsn_names_itself(monkeypatch):
    # As PGOPTIONS was to the psql client: libpq used it only when the connection string named no options.
    seen = _driver_session(monkeypatch, _ok([b"1"]), dsn=DSN + " options='-c work_mem=1GB'")
    client.text("SELECT 1", options="-c max_parallel_workers_per_gather=0")
    assert seen[0][0] == DSN + " options='-c work_mem=1GB'"


def test_a_non_ascii_command_on_the_dsn_route_reaches_the_server_as_utf8(monkeypatch):
    # IWA-84, 2026-09-11: the psql client's command line arrived in cp932 on Windows. The driver sends UTF-8 bytes.
    seen = _driver_session(monkeypatch, _ok([HAIHEN.encode()]))
    assert client.text(JA) == HAIHEN
    assert seen[0][1].sent == [JA.encode("utf-8")]


def test_frame_with_non_ascii_sql_on_the_dsn_route(monkeypatch):
    pq = client_pq()
    seen = _driver_session(monkeypatch, FakeResult(pq.ExecStatus.COPY_OUT, data=[f"{HAIHEN},1\n".encode()]), FakeResult(pq.ExecStatus.COMMAND_OK, tag=b"COPY 1"))
    df = client.frame(f"SELECT name, n FROM t WHERE name = '{HAIHEN}'", ["name", "n"], num=["n"])
    assert df["name"].iloc[0] == HAIHEN and df["n"].iloc[0] == 1
    assert seen[0][1].sent[0].decode("utf-8").startswith("COPY (SELECT name")


def test_a_failed_statement_on_the_dsn_route_stops_with_the_servers_message(monkeypatch):
    pq = client_pq()
    _driver_session(monkeypatch, FakeResult(pq.ExecStatus.FATAL_ERROR, error=b'ERROR:  relation "x" does not exist\nLINE 1: SELECT * FROM x\n'))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT * FROM x")
    assert 'relation "x" does not exist' in str(e.value.code) and "sql: SELECT * FROM x" in str(e.value.code)


def test_a_connection_that_fails_on_the_dsn_route_stops_and_says_why(monkeypatch):
    pq = client_pq()
    _driver_session(monkeypatch)
    monkeypatch.setattr(client, "_connect", lambda conninfo: FakeConn([], status=pq.ConnStatus.BAD, error=b"connection to server failed: refused"))
    with pytest.raises(SystemExit) as e:
        client.text("SELECT 1")
    assert "connection to server failed" in str(e.value.code)


# What `psql -tA -c` prints, reproduced from libpq results (psql 15 and later print every result of a multi-statement command).

def test_rows_are_joined_by_bar_with_null_as_empty_and_a_newline_after_each():
    pq = client_pq()
    conn = FakeConn([_ok([b"a", None, b""], [b"x|y", b"2", b"line\nbreak"])])
    assert client._render(conn) == (0, b"a||\nx|y|2|line\nbreak\n", b"")
    assert client._render(FakeConn([FakeResult(pq.ExecStatus.TUPLES_OK, rows=[], tag=b"SELECT 0")])) == (0, b"", b"")


def test_command_tags_are_printed_where_psql_prints_them():
    pq = client_pq()
    st = pq.ExecStatus
    conn = FakeConn([FakeResult(st.COMMAND_OK, tag=b"SET"), _ok([b"1"]), FakeResult(st.EMPTY_QUERY),
                     FakeResult(st.TUPLES_OK, rows=[[b"7"]], tag=b"INSERT 0 1"), FakeResult(st.COMMAND_OK, tag=b"DELETE 3")])
    assert client._render(conn) == (0, b"SET\n1\n7\nINSERT 0 1\nDELETE 3\n", b"")


def test_copy_to_stdout_prints_its_data_and_no_tag_and_copy_from_stdin_is_refused():
    st = client_pq().ExecStatus
    out = client._render(FakeConn([FakeResult(st.COPY_OUT, data=[b"1,a\n", b"2,b\n"]), FakeResult(st.COMMAND_OK, tag=b"COPY 2")]))
    assert out == (0, b"1,a\n2,b\n", b"")
    conn = FakeConn([FakeResult(st.COPY_IN)])
    rc, stdout, stderr = client._render(conn)
    assert rc == 1 and stdout == b"" and b"COPY from stdin failed" in stderr and conn.copy_end and b"copy_from_csv" in conn.copy_end[0]


def test_an_error_after_a_result_fails_the_whole_command():
    st = client_pq().ExecStatus
    rc, _, stderr = client._render(FakeConn([_ok([b"1"]), FakeResult(st.FATAL_ERROR, error=b"ERROR:  division by zero\n")]))
    assert rc == 1 and stderr == b"ERROR:  division by zero\n"


def test_a_result_with_rows_but_no_columns_prints_nothing():
    st = client_pq().ExecStatus
    r = FakeResult(st.TUPLES_OK, rows=[], tag=b"SELECT 2")
    r.ntuples = 2
    assert client._render(FakeConn([r])) == (0, b"", b"")


# Values enter SQL only through the driver's binding (#345): psycopg.sql.Literal, the same text on both routes.

def test_params_are_bound_by_the_driver_on_the_docker_route(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.text("SELECT %s, %(x)s", params=None)                                  # params=None: the text is not parsed at all
    client.text("SELECT a FROM t WHERE k = %s AND n = %s AND p LIKE 'x%%'", params=["0101'; DROP TABLE t; --", 5])
    client.rows("SELECT %(k)s, %(k)s, %(d)s", params={"k": None, "d": "it's"})
    assert recorded[0][0][-1] == "SELECT %s, %(x)s"
    assert recorded[1][0][-1] == "SELECT a FROM t WHERE k = '0101''; DROP TABLE t; --' AND n = 5 AND p LIKE 'x%'"
    assert recorded[2][0][-1] == "SELECT NULL, NULL, 'it''s'"


def test_both_routes_send_the_server_the_same_statement(recorded, monkeypatch):
    import datetime
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    q, p = "SELECT x FROM t WHERE d = %s AND name = %s AND b = %s", [datetime.date(2024, 4, 1), HAIHEN, True]
    client.text(q, params=p)
    docker_command = recorded[0][0][-1]
    seen = _driver_session(monkeypatch, _ok([b"1"]))
    client.text(q, params=p)
    assert seen[0][1].sent == [docker_command.encode("utf-8")]
    assert docker_command == f"SELECT x FROM t WHERE d = '2024-04-01'::date AND name = '{HAIHEN}' AND b = true"


def test_a_backslash_in_a_value_cannot_break_the_quoting(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.text("SELECT %s", params=["a\\' OR 1=1 --"])
    assert recorded[0][0][-1] == "SELECT  E'a\\\\'' OR 1=1 --'"                  # psycopg's escape-string form, with the space it puts before it


@pytest.mark.parametrize("query,params,why", [
    ("SELECT %s, %s", [1], "more placeholders"),
    ("SELECT %s", [1, 2], "1 placeholders but 2"),
    ("SELECT %d", [1], "only '%s'"),
    ("SELECT 5 % 2, %s", [1], "only '%s'"),
    ("SELECT %(a)s, %s", {"a": 1}, "cannot be mixed"),
    ("SELECT %(b)s", {"a": 1}, "missing: b"),
    ("SELECT %(a)s", [1], "need a mapping"),
    ("SELECT %s", {"a": 1}, "need a sequence"),
])
def test_a_placeholder_that_does_not_match_its_params_raises(query, params, why):
    import psycopg
    with pytest.raises(psycopg.ProgrammingError, match=re.escape(why)):
        client._statement(query, params)


def test_params_must_be_a_sequence_or_a_mapping():
    for bad in ("ab", b"ab", 5):
        with pytest.raises(TypeError):
            client._statement("SELECT %s", bad)
    with pytest.raises(TypeError):
        client._statement(42)


def test_bind_is_the_statement_the_shapes_send_and_is_exported():
    from psycopg import sql

    from dt import db
    assert db.bind is client.bind and "bind" in db.__all__
    assert db.bind("SELECT %s, %(x)s", None) == "SELECT %s, %(x)s"                  # no params: the text as written
    assert db.bind("SELECT %s, %s", [1, "o'k"]) == client._statement("SELECT %s, %s", [1, "o'k"]) == "SELECT 1, 'o''k'"
    assert db.bind(sql.SQL("SELECT {} FROM t WHERE k = %(k)s").format(sql.Identifier("a")), {"k": None}) == 'SELECT "a" FROM t WHERE k = NULL'


def test_identifiers_are_composed_with_psycopg_sql(recorded, monkeypatch):
    from psycopg import sql
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    q = sql.SQL("SELECT {} FROM {} WHERE k = %s").format(sql.Identifier("station_id"), sql.Identifier("canonical", 'odd"name'))
    client.text(q, params=["0101"])
    client.frame(sql.SQL("SELECT {} FROM {}").format(sql.Identifier("k"), sql.Identifier("t")), ["k"])
    assert recorded[0][0][-1] == 'SELECT "station_id" FROM "canonical"."odd""name" WHERE k = \'0101\''
    assert recorded[1][0][-1] == 'COPY (SELECT "k" FROM "t") TO STDOUT WITH CSV'


def test_frame_binds_its_params_inside_the_copy(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.frame("SELECT k FROM t WHERE u = %(u)s", ["k"], params={"u": "tepco"})
    assert recorded[0][0][-1] == "COPY (SELECT k FROM t WHERE u = 'tepco') TO STDOUT WITH CSV"


def test_a_query_with_braces_and_percent_signs_reaches_the_copy_unchanged(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    q = "SELECT '{1,2}'::int[], 'a%b' FROM t"
    client.frame(q, ["a", "b"])
    assert recorded[0][0][-1] == "COPY (" + q + ") TO STDOUT WITH CSV"


def test_copy_from_csv_takes_a_composed_target_or_the_callers_own_text(recorded, monkeypatch, tmp_path):
    from psycopg import sql
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    f = tmp_path / "x.csv"
    f.write_text("1,2\n", encoding="utf-8")
    client.copy_from_csv("t(a, b)", f)
    client.copy_from_csv(sql.SQL("{} ({})").format(sql.Identifier("s", "t"), sql.SQL(", ").join(map(sql.Identifier, ["a", "b"]))), f)
    assert recorded[0][0][-2:] == ["-c", "COPY t(a, b) FROM STDIN WITH CSV"]
    assert recorded[1][0][-2:] == ["-c", 'COPY "s"."t" ("a", "b") FROM STDIN WITH CSV']


# copy_from_csv on the DSN route: the driver feeds the file as COPY data, and the answer is psql's on both routes, the tag
# `COPY n`; a failure stops with the server's message, as text() does (#345).

def test_copy_from_csv_on_the_dsn_route_feeds_the_whole_file_through_the_driver_and_answers_as_psql(monkeypatch, tmp_path):
    pq = client_pq()
    seen = _driver_session(monkeypatch, FakeResult(pq.ExecStatus.COPY_IN), FakeResult(pq.ExecStatus.COMMAND_OK, tag=b"COPY 2"))
    f = tmp_path / "x.csv"
    data = ("0101," + "x" * (1 << 20) + "\n0102,\n").encode("utf-8")      # longer than one read, so it goes in two chunks
    f.write_bytes(data)
    assert client.copy_from_csv("t(a, b)", f) == "COPY 2"
    (conninfo, conn), = seen
    assert conninfo == DSN and conn.sent == [b"COPY t(a, b) FROM STDIN WITH CSV"]
    assert b"".join(conn.copied) == data and len(conn.copied) == 2
    assert conn.copy_end == [None] and conn.finished


def test_copy_from_csv_answers_the_same_on_the_docker_route(monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, b"COPY 2\n", b""))
    f = tmp_path / "x.csv"
    f.write_text("1,2\n3,4\n", encoding="utf-8")
    assert client.copy_from_csv("t(a, b)", f) == "COPY 2"


def test_copy_from_csv_on_the_dsn_route_stops_with_the_servers_message_and_sends_no_data_to_a_failed_statement(monkeypatch, tmp_path):
    pq = client_pq()
    seen = _driver_session(monkeypatch, FakeResult(pq.ExecStatus.FATAL_ERROR, error=b'ERROR:  relation "t" does not exist\n'))
    f = tmp_path / "x.csv"
    f.write_text("1,2\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        client.copy_from_csv("t(a, b)", f)
    assert 'relation "t" does not exist' in str(e.value.code) and "sql: COPY t(a, b) FROM STDIN WITH CSV" in str(e.value.code)
    (_, conn), = seen
    assert conn.copied == [] and conn.copy_end == [] and conn.finished


def test_copy_from_csv_on_the_dsn_route_stops_when_the_server_rejects_the_data(monkeypatch, tmp_path):
    pq = client_pq()
    _driver_session(monkeypatch, FakeResult(pq.ExecStatus.COPY_IN),
                    FakeResult(pq.ExecStatus.FATAL_ERROR, error=b'ERROR:  invalid input syntax for type integer: "x"\nCONTEXT:  COPY t, line 2\n'))
    f = tmp_path / "x.csv"
    f.write_text("1,2\nx,4\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        client.copy_from_csv("t(a, b)", f)
    assert "invalid input syntax" in str(e.value.code) and "COPY t, line 2" in str(e.value.code)


def test_text_still_refuses_to_feed_a_copy_from_stdin_on_the_dsn_route(monkeypatch):
    pq = client_pq()
    seen = _driver_session(monkeypatch, FakeResult(pq.ExecStatus.COPY_IN))
    with pytest.raises(SystemExit) as e:
        client.text("COPY t FROM STDIN")
    assert "COPY from stdin failed" in str(e.value.code)
    (_, conn), = seen
    assert conn.copied == [] and conn.copy_end[0].startswith(b"dt.db feeds no COPY FROM STDIN")


# The psql() escape hatch is the psql client on both routes (#345 lists its callers). On the DSN route a non-ASCII -c
# command goes on stdin as UTF-8 (IWA-84); ASCII commands and the docker route are unchanged.

def _dsn_session(monkeypatch, stdout=b""):
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout, b"")

    monkeypatch.setattr(client.subprocess, "run", fake_run)
    monkeypatch.setattr(client.shutil, "which", lambda name: "/usr/bin/psql")
    monkeypatch.setenv("DT_DSN", DSN)
    return calls


def test_an_ascii_command_on_the_dsn_route_keeps_c(monkeypatch):
    calls = _dsn_session(monkeypatch)
    client.psql(["-v", "ON_ERROR_STOP=1", "-c", "SELECT 1"], capture_output=True)
    cmd, kw = calls[0]
    assert cmd == ["/usr/bin/psql", "-d", DSN, "-v", "ON_ERROR_STOP=1", "-c", "SELECT 1"]
    assert "input" not in kw


def test_a_lone_c_is_dropped_when_the_command_moves(monkeypatch):
    calls = _dsn_session(monkeypatch)
    client.psql(["-q", "-c", JA], capture_output=True)
    assert calls[0][0] == ["/usr/bin/psql", "-d", DSN, "-q", "-v", "ON_ERROR_STOP=1", "-1"]


def test_a_non_ascii_command_with_its_own_stdin_stops_on_the_dsn_route(monkeypatch):
    calls = _dsn_session(monkeypatch)
    with pytest.raises(SystemExit) as e:
        client.psql(["-c", f"COPY t FROM STDIN -- {HAIHEN}"], input=b"x\n", capture_output=True)
    assert "stdin" in str(e.value.code) and calls == []


def test_the_docker_route_is_byte_identical_for_non_ascii(recorded, monkeypatch):
    # The command the docker route builds, and the keywords it passes, are exactly
    # what they were before the fix, Japanese text included.
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.text(JA)
    client.psql(["-tAc", JA], capture_output=True)
    client.frame(f"SELECT '{HAIHEN}'", ["a"])
    assert recorded[0] == (PREFIX + ["-tAc", JA], {"capture_output": True, "stdin": None, "env": None})
    assert recorded[1] == (PREFIX + ["-tAc", JA], {"capture_output": True})
    assert recorded[2][0] == PREFIX + ["-tAc", f"COPY (SELECT '{HAIHEN}') TO STDOUT WITH CSV"]


def test_psql_on_the_dsn_route_without_a_client_stops(monkeypatch):
    calls = _dsn_session(monkeypatch)
    monkeypatch.setattr(client.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"])
    assert calls == []


# --- the default is not the superuser (the grants of migrate_018 must bind a session without DT_DSN) ---

def _user_of(cmd):
    return cmd[cmd.index("-U") + 1]


def test_the_default_session_is_not_the_superuser(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    client.text("SELECT 1")
    client.copy_from_csv("t(a)", __file__)
    assert [_user_of(c) for c, _ in recorded] == ["pgdt_platform"] * 3


def test_a_named_role_is_used_and_an_unknown_one_stops(recorded, monkeypatch):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_estimation")
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert _user_of(recorded[0][0]) == "pgdt_estimation"
    for bad in ("postgres", "pgdt_service_ro", "x; DROP ROLE y"):
        monkeypatch.setenv("DT_DB_ROLE", bad)
        with pytest.raises(SystemExit):
            client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert len(recorded) == 1


def test_the_projections_login_is_a_docker_exec_role(recorded, monkeypatch):
    # db/migrate_202612181600: pgdt_pipeline's sync_canonical and publish_capture run as pgdt_projection, through docker exec like pgdt_platform
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_projection")
    assert client.user() == "pgdt_projection" and "pgdt_projection" not in client.DSN_FILE_ROLES
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert _user_of(recorded[0][0]) == "pgdt_projection"


def test_the_read_layers_ops_login_is_a_docker_exec_role(recorded, monkeypatch):
    # db/migrate_202612181620: the read-only production jobs and the publication extracts run as pgdt_ops_ro, through docker exec; pgdt_ci_ro
    # alone takes the DSN file
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_ops_ro")
    assert "pgdt_ops_ro" in client.ROLES and "pgdt_ops_ro" not in client.DSN_FILE_ROLES and client.dsn() is None
    assert client.user() == "pgdt_ops_ro"
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert _user_of(recorded[0][0]) == "pgdt_ops_ro"


def test_the_superuser_needs_the_opt_in_and_the_opt_in_is_logged(recorded, monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(client, "_logged_superuser", set())
    for not_one in ("0", "true", "yes", ""):
        monkeypatch.setenv("DT_DB_SUPERUSER", not_one)
        client.psql(["-tAc", "SELECT 1"], capture_output=True)
        assert _user_of(recorded[-1][0]) == "pgdt_platform"
    assert not (tmp_path / "logs").exists()
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    client.psql(["-tAc", "SELECT 2"], capture_output=True)
    assert [_user_of(c) for c, _ in recorded[-2:]] == ["postgres", "postgres"]
    lines = (tmp_path / "logs" / "db_superuser.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1                                   # one line per process and container
    import json
    rec = json.loads(lines[0])
    assert rec["container"] == "pgdt-db" and rec["pid"] > 0 and rec["at"]


def test_the_audit_directory_is_the_products_own_variable_and_wins_over_the_state_directory(recorded, monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    monkeypatch.setattr(client, "_logged_superuser", set())
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DT_AUDIT_LOG_DIR", str(tmp_path / "audit"))
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert (tmp_path / "audit" / "db_superuser.jsonl").is_file()
    assert not (tmp_path / "state").exists()                # the old location is not touched when the new one is set


def test_the_audit_directory_alone_is_enough(recorded, monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    monkeypatch.setattr(client, "_logged_superuser", set())
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    monkeypatch.setenv("DT_AUDIT_LOG_DIR", str(tmp_path / "audit"))
    client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert len((tmp_path / "audit" / "db_superuser.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_the_opt_in_stops_when_it_cannot_be_logged(recorded, monkeypatch, tmp_path):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setenv("DT_DB_SUPERUSER", "1")
    monkeypatch.setattr(client, "_logged_superuser", set())
    monkeypatch.delenv("PGDT_STATE_DIR", raising=False)
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"], capture_output=True)
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")                # a file where the state directory should be
    monkeypatch.setenv("PGDT_STATE_DIR", str(blocker))
    with pytest.raises(SystemExit):
        client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert recorded == []                                    # nothing reached the database


def test_the_dsn_route_ignores_the_role_settings(monkeypatch):
    monkeypatch.setenv("DT_DSN", "postgresql://pgdt_estimation@localhost:5432/lab_database")
    monkeypatch.setenv("DT_DB_ROLE", "nonsense")
    monkeypatch.setattr(client.shutil, "which", lambda n: "psql")
    cmd, _, _ = client._argv(["-tAc", "SELECT 1"])
    assert "-U" not in cmd and cmd[:3] == ["psql", "-d", "postgresql://pgdt_estimation@localhost:5432/lab_database"]


def test_the_engine_role_runs_the_local_psql_on_its_own_dsn_and_never_docker_exec(recorded, monkeypatch, tmp_path):
    # the estimate (pipelines/persist_stage2_fy2024.py) loads through psql's \copy: as pgdt_engine that is the host's client on the DSN in
    # PGDT_ENGINE_DSN_FILE, with the write opt-in the estimate task sets beside it, whatever DT_DSN says
    engine_dsn = "host=127.0.0.1 port=15432 dbname=warehouse user=pgdt_engine"
    f = tmp_path / "pgdt_engine.dsn"
    f.write_text(engine_dsn + "\n", encoding="utf-8")
    monkeypatch.setenv("DT_DB_ROLE", "pgdt_engine")
    monkeypatch.setenv("PGDT_ENGINE_DSN_FILE", str(f))
    monkeypatch.setenv("DT_DSN", "postgresql://postgres@localhost:5432/warehouse")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.setattr(client.shutil, "which", lambda n: "psql")
    client.psql(["-q", "-1", "-v", "ON_ERROR_STOP=1", "-c", "SELECT 1"], capture_output=True)
    cmd, _ = recorded[0]
    assert cmd[:3] == ["psql", "-d", engine_dsn] and "docker" not in cmd and "-U" not in cmd
    monkeypatch.delenv("PGDT_ENGINE_DSN_FILE")
    with pytest.raises(SystemExit) as e:
        client.psql(["-tAc", "SELECT 1"], capture_output=True)
    assert "PGDT_ENGINE_DSN_FILE is not set" in str(e.value) and len(recorded) == 1


def test_a_permission_error_names_the_opt_in(monkeypatch, recorded):
    monkeypatch.setenv("DT_DB_CONTAINER", "pgdt-db")
    monkeypatch.setattr(client.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, b"", b"ERROR:  permission denied for table estimated_demand"))
    with pytest.raises(SystemExit) as e:
        client.text("DELETE FROM lab_data.estimated_demand")
    assert "DT_DB_SUPERUSER=1" in str(e.value) and "pgdt_platform" in str(e.value)


def test_the_warehouse_database_takes_the_name_its_host_setting_gives(monkeypatch, tmp_path):
    """DEFAULT_DB is pgdt_db where PGDT_DB_NAME is unset, and the name the host gives where it is set (#1373), read at import."""
    import importlib.util
    (tmp_path / "host.env").write_text("", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "host.env"))

    def default_db():
        spec = importlib.util.spec_from_file_location("pgdt_client_fresh", pathlib.Path(client.__file__))
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        return fresh.DEFAULT_DB
    monkeypatch.delenv("PGDT_DB_NAME", raising=False)
    assert default_db() == "pgdt_db"
    monkeypatch.setenv("PGDT_DB_NAME", "lab_database")
    assert default_db() == "lab_database"


def test_the_warehouse_container_takes_the_name_its_host_setting_gives_and_answers_to_both(recorded, monkeypatch, tmp_path):
    from dt.db import retired_names
    for host_setting in ("DT_DB_CONTAINER", *retired_names.HOST_NAMED.values()):     # a host's own names (pgdt-svc sets PGDT_DB_CONTAINER_NAME) never reach the test
        monkeypatch.delenv(host_setting, raising=False)
    assert client.container() == "pgdt-db" and retired_names.names_of("pgdt-db") == {"pgdt-db"}      # unset: its pgdt name
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_DB_CONTAINER_NAME=wh_host_db   # the name on this host\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))
    assert client.container() == "wh_host_db" and retired_names.live("pgdt-db-data") == "pgdt-db-data"
    assert retired_names.names_of("pgdt-db") == retired_names.names_of("wh_host_db") == {"pgdt-db", "wh_host_db"}
    for named in ("pgdt-db", "wh_host_db"):
        monkeypatch.setenv("DT_DB_CONTAINER", named)
        client.psql(["-tAc", "SELECT 1"], capture_output=True)
        assert recorded[-1][0][3] == "wh_host_db"
    monkeypatch.setenv("PGDT_DB_CONTAINER_NAME", "wh_env_db")              # the environment wins over the file, as for every host setting
    monkeypatch.delenv("DT_DB_CONTAINER")
    assert client.container() == "wh_env_db"


def test_a_dsn_password_never_reaches_a_log_line_or_a_message():
    for dsn in ("postgresql://postgres:s3cret@localhost:5432/lab_database", "host=localhost port=5432 user=postgres password=s3cret",
                "host=localhost port=5432 password='s3 cret' user=postgres"):
        out = client._redact(dsn)
        assert "s3cret" not in out and "s3 cret" not in out and "***" in out
    assert client._redact("plain_container") == "plain_container"


def test_the_dsn_reader_takes_the_setting_and_the_role_of_the_migration_route(monkeypatch, tmp_path):
    f = tmp_path / "dsn.txt"
    monkeypatch.setenv("PGDT_MIGRATOR_DSN_FILE", str(f))
    f.write_text("host=h dbname=some_database user=pgdt_migrator\n", encoding="utf-8")
    assert client.read_only_dsn("PGDT_MIGRATOR_DSN_FILE", "pgdt_migrator") == "host=h dbname=some_database user=pgdt_migrator"
    with pytest.raises(SystemExit) as e:
        client.read_only_dsn("PGDT_MIGRATOR_DSN_FILE")                                # the read-only role is the default: this user is not it
    assert "not pgdt_ci_ro" in str(e.value)
    f.write_text("host=h user=pgdt_migrator password=stand-in\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        client.read_only_dsn("PGDT_MIGRATOR_DSN_FILE", "pgdt_migrator")
    assert "carries a password" in str(e.value) and "stand-in" not in str(e.value)
    monkeypatch.delenv("PGDT_MIGRATOR_DSN_FILE")
    with pytest.raises(SystemExit) as e:
        client.read_only_dsn("PGDT_MIGRATOR_DSN_FILE", "pgdt_migrator")
    assert "PGDT_MIGRATOR_DSN_FILE is not set" in str(e.value)
