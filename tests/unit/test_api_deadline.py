"""The read deadline (ASVS 5.0 V15.1.3, V15.2.2, V16.5.2): every page read on the publication database carries a statement_timeout under the web
page's 20 s budget, a database that cannot answer in time or cannot be reached is a 503 with Retry-After, and the file routes read without the bound.

Injected fakes only: no database, no HTTP client.
"""
import ast
import contextlib
import json
import pathlib
import sys
import threading

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402

ENV = {"PGDT_PUB_DSN_RO": "ro"}


class Transient(Exception):
    """The injected transient error, as psycopg's OperationalError is; QueryCanceled carries SQLSTATE 57014."""

    sqlstate = "57014"


class Conn:
    """A pub_api_ro connection: records every statement, and raises Transient on the first one that is not the role check when `fail` is set."""

    instances: list["Conn"] = []

    def __init__(self, fail=False):
        self.fail, self.statements, self.closed = fail, [], False
        Conn.instances.append(self)

    def execute(self, sql, params=()):
        self.statements.append(sql)
        if "current_user" in sql:
            rows = [{"who": "pub_api_ro"}]
        elif self.fail:
            raise Transient("canceling statement due to statement timeout")
        else:
            rows = []
        return type("R", (), {"fetchall": lambda s: rows})()

    @contextlib.contextmanager
    def transaction(self):
        self.statements.append("BEGIN")
        yield
        self.statements.append("COMMIT")

    def close(self):
        self.closed = True


def test_the_read_pool_asks_for_the_named_statement_timeout_beside_read_only(monkeypatch):
    import psycopg

    seen = {}

    def capture(dsn, **kwargs):
        seen.update(kwargs)
        raise psycopg.OperationalError("no server")

    monkeypatch.setattr(psycopg, "connect", capture)
    monkeypatch.setattr(pubstore, "CONNECT_RETRY_PAUSE", 0)
    with pytest.raises(pubstore.StoreUnavailable):
        pubstore.pg_query(ENV)("member", "SELECT 1")
    options = seen["options"].split()
    assert "default_transaction_read_only=on" in options
    assert f"statement_timeout={pubstore.READ_STATEMENT_TIMEOUT_MS}" in options
    assert pubstore.READ_STATEMENT_TIMEOUT_MS < 20_000                                 # under the web page's SLOW_START_MS


def test_a_transient_error_in_execute_is_store_unavailable_and_its_connection_is_closed_and_never_pooled():
    Conn.instances = []
    query = pubstore.pg_query(ENV, connect=lambda dsn: Conn(fail=not Conn.instances), transient=(Transient,))
    with pytest.raises(pubstore.StoreUnavailable) as raised:
        query("member", "SELECT 1")
    assert isinstance(raised.value.__cause__, Transient)
    assert Conn.instances[0].closed
    query("member", "SELECT 1")
    assert len(Conn.instances) == 2                                                     # the failed connection was not handed out again


def test_a_transient_error_in_checkout_is_store_unavailable_after_the_one_retry(monkeypatch):
    monkeypatch.setattr(pubstore, "CONNECT_RETRY_PAUSE", 0)
    calls = []

    def refuse(dsn):
        calls.append(dsn)
        raise Transient("connection refused")

    with pytest.raises(pubstore.StoreUnavailable):
        pubstore.pg_query(ENV, connect=refuse, transient=(Transient,))("member", "SELECT 1")
    assert len(calls) == 2


class Raising:
    def __init__(self, error):
        self.error = error

    def version(self):
        return {"buildId": "b1", "contractVersion": "0.2.1"}

    def bundle(self, run_id, view=None):
        raise self.error


def test_a_store_that_cannot_answer_is_a_503_with_retry_after_and_its_refusal_word(caplog):
    rows = []
    try:
        raise pubstore.StoreUnavailable("the member view did not answer") from Transient("SELECT secret FROM pub.x")
    except pubstore.StoreUnavailable as e:
        app = api.create_app(Raising(e), resolve=resolve, log=rows.append)
    with caplog.at_level("WARNING", logger="dt.api.app"):
        r = call(app, "/v1/bundle", audience="partner")
    assert r["status"] == 503 and json.loads(r["body"]) == {"code": "unavailable", "message": "unavailable"}
    assert r["headers"][b"retry-after"] == str(api.RETRY_AFTER_SECONDS).encode()
    assert r["headers"][b"cache-control"] == b"no-store" and b"x-request-id" in r["headers"]
    assert all(r["headers"][k] == v for k, v in api.SECURITY_HEADERS)
    assert rows[-1]["status"] == 503 and rows[-1]["refusal"] == "store-unavailable" and "store-unavailable" in api.REFUSALS
    logged = " ".join(m.getMessage() for m in caplog.records)
    assert "Transient" in logged and "57014" in logged and "secret" not in logged       # the cause's class and SQLSTATE, never its text


def test_any_other_error_is_still_the_generic_500():
    rows = []
    r = call(api.create_app(Raising(RuntimeError("bug")), resolve=resolve, log=rows.append), "/v1/bundle", audience="partner")
    assert r["status"] == 500 and json.loads(r["body"])["code"] == "internal" and b"retry-after" not in r["headers"]
    assert rows[-1]["refusal"] == "internal"


def _set_configs(conn):
    return [s for s in conn.statements if "set_config('statement_timeout'" in s]


def test_a_file_route_reads_without_the_bound_and_a_page_route_keeps_it():
    Conn.instances = []
    query = pubstore.pg_query(ENV, connect=lambda dsn: Conn())
    app = api.create_app(pubstore.PubStore(query, "0.4.1"), resolve=resolve)
    call(app, "/v1/bundle", audience="partner")
    assert Conn.instances and not _set_configs(Conn.instances[0])                     # a page read: the pool's own bound, nothing lifted
    before = len(Conn.instances[0].statements)
    call(app, "/v1/headroom/export", audience="partner", query="kind=reverse")
    after = Conn.instances[0].statements[before:]
    assert after and _set_configs(Conn.instances[0])
    reads = [s for s in after if s not in ("BEGIN", "COMMIT") and "set_config" not in s]
    assert len(_set_configs(Conn.instances[0])) == len(reads)                          # every statement of the file route, each in its own transaction
    assert pubstore.UNBOUNDED_READ.get() is False                                       # the request's setting does not outlive it


def test_every_route_that_answers_through_attachment_is_a_file_route():
    found = []
    for source in sorted((REPO / "dt" / "api" / "routes").glob("*.py")):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            paths = [d.args[0].value for d in node.decorator_list
                     if isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant) and isinstance(d.args[0].value, str)]
            if paths and any(isinstance(n, ast.Attribute) and n.attr == "attachment" for n in ast.walk(node)):
                found += paths
    assert len(found) >= 5, found
    assert [p for p in found if not api.FILE_ROUTE.fullmatch(p)] == []
    assert not api.FILE_ROUTE.fullmatch("/v1/bundle") and not api.FILE_ROUTE.fullmatch("/v1/frames/file")


def test_a_warm_thread_sets_the_exemption_itself():
    seen = []
    thread = threading.Thread(target=pubstore.unbounded(lambda: seen.append(pubstore.UNBOUNDED_READ.get())))
    thread.start()
    thread.join()
    assert seen == [True] and pubstore.UNBOUNDED_READ.get() is False
