"""dt/api/store.py ScenarioRuns: the scenario write path's store (#1168, slice 1), on a fake connection; no database.

What is held here: the connection is refused unless it is pub_scenario_w; each call is one transaction that sets the organisation first; a submit takes the
organisation's advisory lock before it counts the open runs and inserts, and refuses over the quota without inserting; every value is bound; a run id that is
not a UUID, an unknown run and another organisation's run all read as None.
"""

import contextlib
import datetime
import uuid

import pytest

from dt.api import store

ORG = "org-a"
HASH = "a" * 64


class FakeConn:
    """Records each statement with its parameters and the transaction it ran in; answers from `answers` by the statement's first words."""

    def __init__(self, who="pub_scenario_w", open_runs=0, rows=None):
        self.who, self.open_runs, self.rows = who, open_runs, rows if rows is not None else []
        self.seen, self.closed, self.transactions, self.in_tx = [], False, 0, False
        self.served = True

    @contextlib.contextmanager
    def transaction(self):
        self.transactions += 1
        self.in_tx = True
        try:
            yield
        finally:
            self.in_tx = False

    def execute(self, sql, params=()):
        self.seen.append((sql, tuple(params), self.in_tx))
        if sql.startswith("SELECT current_user"):
            out = [{"who": self.who}]
        elif sql == store.SCENARIO_OPEN_RUNS:   # "rows": counted from the rows, as the statement counts them
            out = [{"n": self.open_runs if self.open_runs != "rows" else
                    sum(r["organisation"] == params[0] and r["status"] in ("queued", "running") for r in self.rows)}]
        elif sql == store.SCENARIO_CANCEL:      # the conditional UPDATE: the subject's own row of the organisation, still queued or running
            out = [r for r in self.rows if r["run_id"] == params[0] and r["organisation"] == self._organisation() and r.get("subject") == params[1]
                   and r["status"] in ("queued", "running")]
            for r in out:
                r["status"], r["updated_at"] = "cancelled", "now"
        elif sql == store.SCENARIO_INSERT:
            out = [{"run_id": uuid.UUID(int=1), "status": "queued", "spec_hash": params[0], "created_at": "t", "updated_at": None}]
        elif sql == store.SCENARIO_SAME_SPEC:
            out = [r for r in self.rows if r["spec_hash"] == params[0] and r["organisation"] == self._organisation()   # SQL: NULL = x matches nothing
                   and (r["status"] in ("queued", "running") or (r["status"] == "succeeded" and params[1] is not None
                                                                 and r.get("base_build") == params[1]))][:1]
        elif sql == store.SCENARIO_READ:
            out = [r for r in self.rows if r["run_id"] == params[0] and r["organisation"] == self._organisation()]
        elif sql == store.SCENARIO_SPEC:
            out = [{"spec_json": r["spec_json"]} for r in self.rows if r["run_id"] == params[0] and r["organisation"] == self._organisation()]
        elif sql == store.SCENARIO_KPIS:
            out = [{"station_id": "s", "kpi": "k", "value": 1.0}]
        elif sql == store.SCENARIO_HOURLY:
            out = [{"hour": 0, "net_flow_kw": 1.0, "demand_kw": 1.0, "pv_kw": 0.0}] if params[1] == "A/1" else []
        elif sql == store.SCENARIO_HOURLY_ALL:
            out = [{"station_id": s, "hour": h, "net_flow_kw": 1.0, "demand_kw": 1.0, "pv_kw": 0.0} for s in ("A/1", "B/2") for h in (0, 1)]
        elif sql == store.SCENARIO_HOURLY_SERVED:
            out = [{"served": self.served}]
        else:
            out = [{}]
        return type("Cursor", (), {"fetchall": lambda _self: out})()

    def _organisation(self):
        return next(p[0] for s, p, _ in reversed(self.seen) if s == store.SCENARIO_SET_ORGANISATION)

    def close(self):
        self.closed = True


def runs(conn, **kw):
    return store.ScenarioRuns({store.SCENARIO_ENV: "postgresql://scenario"}, connect=lambda dsn: conn, **kw)


def test_a_connection_as_any_role_but_pub_scenario_w_is_refused_and_closed():
    for who in ("pub_api_ro", "pub_log_w", "postgres"):
        conn = FakeConn(who=who)
        with pytest.raises(RuntimeError, match=f"connects as {who}, not pub_scenario_w"):
            runs(conn).submit(ORG, "sub", HASH, "{}", 1, 1)
        assert conn.closed and not [s for s, _, _ in conn.seen if "scenario_run" in s]


def test_a_missing_dsn_stops_the_write_naming_the_variable():
    with pytest.raises(RuntimeError, match="PGDT_PUB_DSN_SCENARIO is not set"):
        store.ScenarioRuns({}, connect=lambda dsn: FakeConn()).submit(ORG, "sub", HASH, "{}", 1, 1)


def test_a_submit_is_one_transaction_organisation_then_lock_then_same_spec_then_count_then_insert_all_bound():
    conn = FakeConn()
    row, inserted = runs(conn).submit(ORG, "sub-1", HASH, '{"a":1}', 2, 3, "build-1")
    assert inserted and row["status"] == "queued" and row["spec_hash"] == HASH and conn.transactions == 1
    work = [(s, p) for s, p, in_tx in conn.seen if in_tx]
    assert work == [
        (store.SCENARIO_SET_ORGANISATION, (ORG,)),
        (store.SCENARIO_LOCK, (ORG,)),
        (store.SCENARIO_SAME_SPEC, (HASH, "build-1")),
        (store.SCENARIO_OPEN_RUNS, (ORG,)),
        (store.SCENARIO_INSERT, (HASH, '{"a":1}', ORG, "sub-1", 2, 3)),
    ]
    assert "set_config('pddt.organisation', %s, true)" in store.SCENARIO_SET_ORGANISATION                     # transaction-local
    assert "pg_advisory_xact_lock(hashtextextended(%s, 0))" in store.SCENARIO_LOCK
    for sql in (store.SCENARIO_INSERT, store.SCENARIO_READ, store.SCENARIO_OPEN_RUNS, store.SCENARIO_SAME_SPEC):
        assert ORG not in sql and HASH not in sql and "{" not in sql                                         # no value in the text


@pytest.mark.parametrize("status, base_build", [("queued", None), ("running", "build-0"), ("succeeded", "build-1")])
def test_a_submit_of_a_spec_with_an_open_run_or_a_succeeded_one_on_the_newest_build_returns_it_before_the_quota_and_inserts_nothing(status, base_build):
    old = {"run_id": uuid.UUID(int=7), "organisation": ORG, "status": status, "spec_hash": HASH, "base_build": base_build}
    conn = FakeConn(open_runs=store.SCENARIO_OPEN_RUNS_MAX, rows=[old])                                    # the quota is spent: a reuse is not counted
    row, inserted = runs(conn).submit(ORG, "sub", HASH, "{}", 1, 1, "build-1")
    assert not inserted and row["run_id"] == uuid.UUID(int=7)
    assert not {store.SCENARIO_OPEN_RUNS, store.SCENARIO_INSERT} & {s for s, _, _ in conn.seen}
    assert ("(status IN ('queued', 'running') OR (status = 'succeeded' AND base_build = %s))" in store.SCENARIO_SAME_SPEC
            and "ORDER BY created_at DESC LIMIT 1" in store.SCENARIO_SAME_SPEC)


@pytest.mark.parametrize("base_build, newest", [("build-0", "build-1"), (None, "build-1"), ("build-1", None)])
def test_a_succeeded_run_on_another_build_none_recorded_or_an_unread_newest_build_is_not_reused(base_build, newest):
    """#1742: a succeeded run on an earlier build, one from before base_build, and any when the newest build could not be read: a new run."""
    old = {"run_id": uuid.UUID(int=7), "organisation": ORG, "status": "succeeded", "spec_hash": HASH, "base_build": base_build}
    conn = FakeConn(rows=[old])
    row, inserted = runs(conn).submit(ORG, "sub", HASH, "{}", 1, 1, newest)
    assert inserted and row["run_id"] == uuid.UUID(int=1)
    assert (store.SCENARIO_SAME_SPEC, (HASH, newest)) in [(s, p) for s, p, _ in conn.seen]


def test_a_failed_run_or_another_organisations_run_of_the_same_spec_is_not_reused():
    rows = [{"run_id": uuid.UUID(int=8), "organisation": ORG, "status": "failed", "spec_hash": HASH},
            {"run_id": uuid.UUID(int=9), "organisation": "org-b", "status": "queued", "spec_hash": HASH}]
    row, inserted = runs(FakeConn(rows=rows)).submit(ORG, "sub", HASH, "{}", 1, 1)
    assert inserted and row["run_id"] == uuid.UUID(int=1)


def test_a_submit_over_the_quota_is_refused_without_an_insert_and_the_connection_is_kept():
    conn = FakeConn(open_runs=store.SCENARIO_OPEN_RUNS_MAX)
    r = runs(conn)
    with pytest.raises(store.QuotaSpent):
        r.submit(ORG, "sub", HASH, "{}", 1, 1)
    assert store.SCENARIO_INSERT not in [s for s, _, _ in conn.seen] and not conn.closed
    conn.open_runs = store.SCENARIO_OPEN_RUNS_MAX - 1
    assert r.submit(ORG, "sub", HASH, "{}", 1, 1)[0]["status"] == "queued"
    assert [s for s, _, _ in conn.seen].count("SELECT current_user AS who") == 1                           # the same connection
    assert store.SCENARIO_OPEN_RUNS_MAX >= 1 and "('queued', 'running')" in store.SCENARIO_OPEN_RUNS


def test_a_failed_call_drops_the_connection_and_the_next_call_opens_a_new_one():
    class Broken(FakeConn):
        def execute(self, sql, params=()):
            if sql == store.SCENARIO_INSERT:
                raise OSError("gone")
            return super().execute(sql, params)

    conns = [Broken(), FakeConn()]
    r = store.ScenarioRuns({store.SCENARIO_ENV: "x"}, connect=lambda dsn: conns.pop(0))
    with pytest.raises(OSError):
        r.submit(ORG, "sub", HASH, "{}", 1, 1)
    assert r.submit(ORG, "sub", HASH, "{}", 1, 1)[0]["status"] == "queued" and not conns


def test_the_status_of_a_run_reads_as_its_organisation_and_another_organisations_run_is_none():
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    rows = [{"run_id": mine, "organisation": ORG, "status": "queued"}, {"run_id": theirs, "organisation": "org-b", "status": "queued"}]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    assert r.status(ORG, str(mine))["run_id"] == mine
    assert r.status(ORG, str(theirs)) is None                                                                  # row-level security hides it
    assert r.status(ORG, str(uuid.uuid4())) is None
    for bad in ("not-a-uuid", "", "1; DROP TABLE x"):
        assert r.status(ORG, bad) is None
    reads = [(s, p) for s, p, _ in conn.seen if s == store.SCENARIO_READ]
    assert len(reads) == 3 and all(isinstance(p[0], uuid.UUID) for _, p in reads)                             # the id is bound as a UUID
    # One representation of a run (#1726): the status reads the columns the list reads, its spec's modifications and base case among them.
    columns = store.SCENARIO_LIST_COLUMNS.partition(" FROM ")[0]
    assert store.SCENARIO_READ.partition(" FROM ")[0] == columns and "spec_json->'base_case' AS base_case" in columns
    assert columns.endswith(", subject")                                     # whose run it is, which the route compares and never serves (#2091)


def test_the_kpis_are_read_in_one_transaction_of_the_organisation_for_a_succeeded_run_only_and_rls_is_the_only_filter():
    done, running, theirs = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = [{"run_id": done, "organisation": ORG, "status": "succeeded"}, {"run_id": running, "organisation": ORG, "status": "running"},
            {"run_id": theirs, "organisation": "org-b", "status": "succeeded"}]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    row, page = r.kpis(ORG, str(done), 3, ("A/1", "k"))
    assert row["run_id"] == done and page == [{"station_id": "s", "kpi": "k", "value": 1.0}] and conn.transactions == 1
    work = [(s, p) for s, p, in_tx in conn.seen if in_tx]
    assert work == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_READ, (done,)), (store.SCENARIO_KPIS, (done, "A/1", "k", 3))]
    assert r.kpis(ORG, str(running), 3) == (rows[1], [])                                                      # not succeeded: no KPI read
    assert r.kpis(ORG, str(theirs), 3) is None and r.kpis(ORG, str(uuid.uuid4()), 3) is None                  # hidden as the status hides it
    for bad in ("not-a-uuid", "", "1; DROP TABLE x"):
        assert r.kpis(ORG, bad, 3) is None
    assert [p for s, p, _ in conn.seen if s == store.SCENARIO_KPIS] == [(done, "A/1", "k", 3)]
    sql = store.SCENARIO_KPIS
    assert "organisation" not in sql and ORG not in sql and "%s" in sql and "ORDER BY station_id, kpi LIMIT %s" in sql   # bound; RLS filters
    assert "(station_id, kpi) > (%s, %s)" in sql


def test_the_hours_are_read_in_one_transaction_of_the_organisation_for_a_succeeded_run_only_and_say_whether_the_run_was_served():
    done, running = uuid.uuid4(), uuid.uuid4()
    rows = [{"run_id": done, "organisation": ORG, "status": "succeeded"}, {"run_id": running, "organisation": ORG, "status": "running"}]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    row, hours, served = r.hourly(ORG, str(done), "A/1")
    assert row["run_id"] == done and len(hours) == 1 and served and conn.transactions == 1
    assert [(s, p) for s, p, in_tx in conn.seen if in_tx] == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_READ, (done,)),
                                                             (store.SCENARIO_HOURLY, (done, "A/1"))]                 # rows found: served, not asked
    assert r.hourly(ORG, str(done), "B/9") == (rows[0], [], True)                                           # a station the run does not hold
    conn.served = False
    assert r.hourly(ORG, str(done), "B/9") == (rows[0], [], False)                                          # a run whose hours were not served
    assert r.hourly(ORG, str(running), "A/1") == (rows[1], [], False) and r.hourly(ORG, "not-a-uuid", "A/1") is None
    for sql in (store.SCENARIO_HOURLY, store.SCENARIO_HOURLY_SERVED):
        assert "organisation" not in sql and ORG not in sql and "%s" in sql                                     # bound; RLS filters
    assert store.SCENARIO_HOURLY.endswith("WHERE run_id = %s AND station_id = %s ORDER BY hour")


def test_every_stations_hours_are_one_transaction_of_the_organisation_by_station_and_hour_and_another_organisations_run_is_none():
    done, theirs = uuid.uuid4(), uuid.uuid4()
    rows = [{"run_id": done, "organisation": ORG, "status": "succeeded"}, {"run_id": theirs, "organisation": "org-b", "status": "succeeded"}]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    row, hours, served = r.hourly(ORG, str(done), None)
    assert row["run_id"] == done and served and conn.transactions == 1
    assert [(h["station_id"], h["hour"]) for h in hours] == [("A/1", 0), ("A/1", 1), ("B/2", 0), ("B/2", 1)]
    assert [(s, p) for s, p, in_tx in conn.seen if in_tx] == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_READ, (done,)),
                                                             (store.SCENARIO_HOURLY_ALL, (done,))]              # organisation first, every value bound
    assert r.hourly(ORG, str(theirs), None) is None and r.hourly(ORG, "not-a-uuid", None) is None             # row-level security hides it
    sql = store.SCENARIO_HOURLY_ALL
    assert "organisation" not in sql and "'" not in sql and sql.endswith("WHERE run_id = %s ORDER BY station_id, hour")


def test_the_spec_is_one_select_as_the_organisation_and_another_organisations_run_is_none():
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    rows = [{"run_id": mine, "organisation": ORG, "spec_json": {"a": 1}}, {"run_id": theirs, "organisation": "org-b", "spec_json": {"b": 2}}]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    assert r.spec(ORG, str(mine)) == {"a": 1} and r.spec(ORG, str(theirs)) is None and r.spec(ORG, "not-a-uuid") is None
    assert [(s, p) for s, p, in_tx in conn.seen if in_tx][:2] == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_SPEC, (mine,))]
    assert store.SCENARIO_SPEC.startswith("SELECT spec_json FROM scenario.scenario_run WHERE run_id = %s") and "organisation" not in store.SCENARIO_SPEC


def test_the_list_is_one_bound_select_of_the_subject_as_the_organisation_newest_first_after_the_keyset():
    conn = FakeConn()
    r = runs(conn)
    after = (datetime.datetime(2026, 12, 15, 1, 2, 3, tzinfo=datetime.UTC), uuid.UUID(int=4))
    assert r.list(ORG, "sub-1", 21) == [{}] and r.list(ORG, "sub-1", 3, after) == [{}] and conn.transactions == 2
    work = [(s, p) for s, p, in_tx in conn.seen if in_tx]
    assert work == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_LIST_FIRST, ("sub-1", 21)),
                    (store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_LIST_AFTER, ("sub-1", *after, 3))]
    for sql in (store.SCENARIO_LIST_FIRST, store.SCENARIO_LIST_AFTER):
        assert sql.startswith("SELECT run_id, status, spec_hash, created_at, updated_at, spec_json->'modifications' AS modifications, "
                              "spec_json->'base_case' AS base_case, display_name, base_build, subject FROM")  # the base case beside the project (#1488), the name (#1727), the build (#1742), the subject (#2091)
        assert "WHERE subject = %s" in sql and sql.endswith("ORDER BY created_at DESC, run_id DESC LIMIT %s")
        assert "organisation" not in sql and ORG not in sql and "sub-1" not in sql                       # bound; RLS bounds the organisation
        for column in ("subject,", "dag_run_id", "error", "organisation"):
            assert column not in sql.split(" FROM ")[0]                                                    # never read, so never answered
        assert not {"INSERT", "UPDATE", "DELETE"} & set(sql.upper().split())                               # SELECT only
    assert "AND (created_at, run_id) < (%s, %s)" in store.SCENARIO_LIST_AFTER
    for subject in ("", None):
        with pytest.raises(ValueError):
            r.list(ORG, subject, 3)


def test_a_rename_is_one_bound_update_of_the_name_alone_of_the_subjects_own_run_and_returns_the_listed_columns():
    mine, unknown = uuid.uuid4(), uuid.uuid4()
    conn = FakeConn()
    answers = {store.SCENARIO_RENAME: lambda p: [{"run_id": p[1], "display_name": p[0]}] if p[2] == "sub-1" else [],
               store.SCENARIO_HELD: lambda p: [{"held": p[0] == mine}]}                                     # RLS: the organisation holds `mine` alone
    conn.execute = lambda sql, params=(), _execute=conn.execute: _execute(sql, params) if sql not in answers else (
        conn.seen.append((sql, tuple(params), conn.in_tx)) or type("Cursor", (), {"fetchall": lambda _s: answers[sql](params)})())
    r = runs(conn)
    assert r.rename(ORG, "sub-1", str(mine), "Storage 2 h") == {"run_id": mine, "display_name": "Storage 2 h"} and conn.transactions == 1
    assert [(s, p) for s, p, in_tx in conn.seen if in_tx][:2] == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_RENAME, ("Storage 2 h", mine, "sub-1"))]
    assert store.SCENARIO_HELD not in [s for s, _, _ in conn.seen]                                         # a rename that updated asks nothing more
    del conn.seen[:]
    assert r.rename(ORG, "sub-2", str(mine), None) is store.NOT_OWNER                                       # a colleague's run: held, not theirs
    assert [(s, p, in_tx) for s, p, in_tx in conn.seen][-2:] == [(store.SCENARIO_RENAME, (None, mine, "sub-2"), True), (store.SCENARIO_HELD, (mine,), True)]
    assert r.rename(ORG, "sub-2", str(unknown), None) is None and conn.transactions == 3                    # unknown or another organisation's: no run
    held = store.SCENARIO_HELD
    assert held == "SELECT EXISTS (SELECT 1 FROM scenario.scenario_run WHERE run_id = %s) AS held"          # SELECT-only, one bound id
    assert "organisation" not in held and "subject" not in held and "%s" in held and held.count("%s") == 1  # RLS bounds the organisation
    for bad in ("not-a-uuid", "", "1; DROP TABLE x"):
        assert r.rename(ORG, "sub-1", bad, "x") is None
    assert conn.transactions == 3                                                                            # a malformed id never reaches the database
    sql = store.SCENARIO_RENAME
    assert sql.startswith("UPDATE scenario.scenario_run SET display_name = %s WHERE run_id = %s AND subject = %s RETURNING ")
    assert sql.partition(" RETURNING ")[2] == store.SCENARIO_LIST_COLUMNS.removeprefix("SELECT ").partition(" FROM ")[0]   # the run as the list gives it
    assert "organisation" not in sql and "spec_hash =" not in sql and "spec_json =" not in sql                # RLS bounds the organisation; the spec is untouched
    with pytest.raises(ValueError):
        r.rename(ORG, "", str(mine), "x")


def test_a_cancel_is_one_bound_conditional_update_of_the_subjects_own_open_run_and_tells_the_rest_apart():
    queued, running, done, failed, theirs, other_org = (uuid.uuid4() for _ in range(6))
    rows = [{"run_id": i, "organisation": org, "subject": sub, "status": status, "spec_hash": HASH}
            for i, org, sub, status in ((queued, ORG, "sub-1", "queued"), (running, ORG, "sub-1", "running"), (done, ORG, "sub-1", "succeeded"),
                                        (failed, ORG, "sub-1", "failed"), (theirs, ORG, "sub-2", "queued"), (other_org, "org-b", "sub-1", "queued"))]
    conn = FakeConn(rows=rows)
    r = runs(conn)
    assert r.cancel(ORG, "sub-1", str(queued))["status"] == "cancelled" and conn.transactions == 1
    assert [(s, p) for s, p, in_tx in conn.seen if in_tx] == [(store.SCENARIO_SET_ORGANISATION, (ORG,)), (store.SCENARIO_CANCEL, (queued, "sub-1"))]
    assert r.cancel(ORG, "sub-1", str(running))["status"] == "cancelled"
    again = r.cancel(ORG, "sub-1", str(queued))                                                            # a second cancel answers the same run
    assert again["status"] == "cancelled" and again["run_id"] == queued and [s for s, _, _ in conn.seen][-1] == store.SCENARIO_READ
    assert r.cancel(ORG, "sub-1", str(done)) is store.NOT_CANCELLABLE and r.cancel(ORG, "sub-1", str(failed)) is store.NOT_CANCELLABLE
    assert r.cancel(ORG, "sub-1", str(theirs)) is store.NOT_OWNER and rows[4]["status"] == "queued"        # a colleague's run is left as it is
    assert r.cancel(ORG, "sub-1", str(other_org)) is None and r.cancel(ORG, "sub-1", str(uuid.uuid4())) is None   # RLS hides it: no run
    assert [row["status"] for row in rows] == ["cancelled", "cancelled", "succeeded", "failed", "queued", "queued"]
    before = conn.transactions
    for bad in ("not-a-uuid", "", "1; DROP TABLE x"):
        assert r.cancel(ORG, "sub-1", bad) is None
    assert conn.transactions == before                                                                     # a malformed id never reaches the database
    sql = store.SCENARIO_CANCEL
    assert sql.startswith("UPDATE scenario.scenario_run SET status = 'cancelled', updated_at = now() WHERE run_id = %s AND subject = %s "
                          "AND status IN ('queued', 'running') RETURNING ")
    assert sql.partition(" RETURNING ")[2] == "run_id, status, spec_hash, created_at, updated_at" and sql.count("%s") == 2
    assert "organisation" not in sql and "sub-1" not in sql                                                # bound; RLS bounds the organisation
    with pytest.raises(ValueError):
        r.cancel(ORG, "", str(queued))


def test_a_cancelled_run_frees_its_quota_slot_and_is_never_reused():
    rows = [{"run_id": uuid.UUID(int=10 + i), "organisation": ORG, "subject": "sub", "status": "queued", "spec_hash": f"{i}" * 64}
            for i in range(store.SCENARIO_OPEN_RUNS_MAX)]
    conn = FakeConn(open_runs="rows", rows=rows)
    r = runs(conn)
    with pytest.raises(store.QuotaSpent):
        r.submit(ORG, "sub", HASH, "{}", 1, 1)
    r.cancel(ORG, "sub", str(rows[0]["run_id"]))
    row, inserted = r.submit(ORG, "sub", HASH, "{}", 1, 1)                                                  # the slot is free again
    assert inserted and row["run_id"] == uuid.UUID(int=1)
    row, inserted = r.submit(ORG, "sub", rows[0]["spec_hash"], "{}", 1, 1)                                  # the cancelled run's spec: a new run
    assert inserted and row["run_id"] == uuid.UUID(int=1)
    assert "'cancelled'" not in store.SCENARIO_OPEN_RUNS and "'cancelled'" not in store.SCENARIO_SAME_SPEC


def test_no_organisation_is_refused_before_any_connection():
    opened = []
    r = store.ScenarioRuns({store.SCENARIO_ENV: "x"}, connect=lambda dsn: opened.append(dsn) or FakeConn())
    for org in ("", None):
        with pytest.raises(ValueError):
            r.submit(org, "sub", HASH, "{}", 1, 1)
        with pytest.raises(ValueError):
            r.list(org, "sub", 3)
    assert not opened
