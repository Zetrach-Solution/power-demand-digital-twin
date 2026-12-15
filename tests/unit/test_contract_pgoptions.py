"""governance/check_contracts.py q(): PGDT_CONTRACT_PGOPTIONS adds session options; unset leaves the command exactly as it was.

The module runs its contracts on import, so q() is cut out of the source and run with a recording stand-in for subprocess.
"""
import pathlib
import types

from dt.db import client

REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = (REPO / "governance" / "check_contracts.py").read_text(encoding="utf-8")
Q_SRC = SRC[SRC.index("_PGO = "):SRC.index("def check(")]
OLD = "PGOPTIONS=-c max_parallel_workers_per_gather=0 -c default_transaction_read_only=on"      # the fixed options: the checks only read, and the session says so


def _run_q(monkeypatch, extra):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return types.SimpleNamespace(returncode=0, stdout=b"1\n", stderr=b"")

    ns = {"subprocess": types.SimpleNamespace(run=fake_run), "_DB_CONTAINER": "c", "_dbc": types.SimpleNamespace(user=lambda: "u", dsn=lambda: None, DEFAULT_DB="d", _statement=client._statement)}
    if extra is None:
        monkeypatch.delenv("PGDT_CONTRACT_PGOPTIONS", raising=False)
    else:
        monkeypatch.setenv("PGDT_CONTRACT_PGOPTIONS", extra)
    exec(Q_SRC, ns)
    ns["q"]("SELECT 1")
    return seen["cmd"]


def test_unset_gives_the_fixed_options_which_include_read_only(monkeypatch):
    cmd = _run_q(monkeypatch, None)
    assert cmd[3] == OLD and "default_transaction_read_only=on" in cmd[3]


def test_empty_is_the_same_as_unset(monkeypatch):
    assert _run_q(monkeypatch, "")[3] == OLD


def test_set_appends_to_the_fixed_option_and_changes_nothing_else(monkeypatch):
    extra = "-c default_transaction_read_only=on -c statement_timeout=900000"
    cmd = _run_q(monkeypatch, extra)
    assert cmd[3] == OLD + " " + extra
    assert cmd[:3] == ["docker", "exec", "-e"] and cmd[4:] == _run_q(monkeypatch, None)[4:]


def test_the_variable_is_named_where_the_gate_looks_for_it():
    assert "PGDT_CONTRACT_PGOPTIONS" in SRC


def test_with_a_dsn_q_goes_through_dt_db_with_the_same_session_options(monkeypatch):
    """DT_DSN set (a runner with no Docker access): the same fixed options, plus PGDT_CONTRACT_PGOPTIONS, are handed to dt.db's psql as `options`; docker is not called."""
    seen = {}

    def fake_psql(args, options=None, **kw):
        seen["args"], seen["options"] = args, options
        return types.SimpleNamespace(returncode=0, stdout=b"1|2\n", stderr=b"")

    def no_docker(cmd, **kw):
        raise AssertionError("docker must not be called on the DSN route")

    dbc = types.SimpleNamespace(user=lambda: "u", dsn=lambda: "host=localhost dbname=lab_database user=r", psql=fake_psql, _statement=client._statement)
    ns = {"subprocess": types.SimpleNamespace(run=no_docker), "_DB_CONTAINER": "c", "_dbc": dbc}
    monkeypatch.setenv("PGDT_CONTRACT_PGOPTIONS", "-c statement_timeout=900000")
    exec(Q_SRC, ns)
    assert ns["q"]("SELECT 1") == [["1", "2"]]
    assert seen["args"] == ["-tA", "-F", "|", "-c", "SELECT 1"]
    assert seen["options"] == OLD.replace("PGOPTIONS=", "") + " -c statement_timeout=900000"


def test_params_are_bound_by_dt_db_and_without_them_the_sql_is_as_written(monkeypatch):
    """q(sql, params): the values go through dt.db's own binding (#345) and psql receives the bound statement; no params, no parsing."""
    import sys
    sys.path.insert(0, str(REPO))

    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd[-1])
        return types.SimpleNamespace(returncode=0, stdout=b"1\n", stderr=b"")

    dbc = types.SimpleNamespace(user=lambda: "u", dsn=lambda: None, DEFAULT_DB="d", _statement=client._statement)
    ns = {"subprocess": types.SimpleNamespace(run=fake_run), "_DB_CONTAINER": "c", "_dbc": dbc}
    monkeypatch.delenv("PGDT_CONTRACT_PGOPTIONS", raising=False)
    exec(Q_SRC, ns)
    ns["q"]("SELECT 1 WHERE s <> ALL(%s) AND left(s, %s) <> %s", (["a'b", "c"], 3, "pg_"))
    ns["q"]("SELECT '100%' WHERE 1 = 1")
    assert seen == ["SELECT 1 WHERE s <> ALL('{a''b,c}') AND left(s, 3) <> 'pg_'", "SELECT '100%' WHERE 1 = 1"]
