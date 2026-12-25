"""The store that reads the publication database (decision 0033): the one place the API's SQL lives.

Two views, two database roles. A member request reads as `pub_api_ro` and an internal request as `pub_api_internal`. Decision 0038 lets a signed-in member read the
load side of headroom, the basis marker and the full reasons; migrate_pub_006 moved pub.headroom_load and pub.headroom_flags into schema pub for that, so the member
role reads them and still has no privilege on schema pub_internal (the engine layer and the strict ranking), which only the internal role reads. `query(view, sql, params)`
runs one statement under the role of the view and returns a list of dict rows; production builds it with `pg_query` from two DSNs read from the environment
(no password lives in the repository), and the tests give it a fake.

Every read names its run: the caller's `run_id` if it is a known build, else the newest build of the fiscal year the request names (`fy`, SELECTED_YEAR), else the
newest build of the latest published year (by fiscal year, `built_at`, then run id, so the choice is deterministic).
"""

import collections
import contextvars
import datetime
import hashlib
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol, cast

import numpy as np

from dt.api import disclose, export, series_export, station_list_export
from dt.core import disclosure_rules as rules
from dt.core.fiscal_calendar import fiscal_year_hours, fiscal_year_start
from dt.core.seal import SEAL_NAME
from dt.publish import headroom as headroom_rules
from dt.publish import lens_geometry, service_areas

# A run is served only once it is SEALED: its build definition `run_sealed` names the run (db/pub/seal_run.py writes it, after the Validator's first-fill acceptance and the
# Lead's GO, never a loader). An unsealed run is invisible to every route and every view, and answers exactly as no run at all does. The value must equal the run id, so a
# seal row cannot belong to another run. Unsealing is `seal_run.py --rollback`.
SEALED = f"JOIN metadata.build_definition d ON d.run_id = i.run_id AND d.name = '{SEAL_NAME}' AND d.value = i.run_id"
# The sealed builds, newest first: the latest published fiscal year, then the newest build of it (#1935). LATEST_RUN, the default of every run-scoped route, is the first.
NEWEST_FIRST = "ORDER BY i.fiscal_year DESC, i.built_at DESC, i.run_id DESC"
LATEST_RUN = f"SELECT i.run_id FROM metadata.build_info i {SEALED} {NEWEST_FIRST} LIMIT 1"  # noqa: S608 (constant: SEALED is built from SEAL_NAME)
YEAR_RUN = f"SELECT i.run_id FROM metadata.build_info i {SEALED} WHERE i.fiscal_year = %s {NEWEST_FIRST} LIMIT 1"  # noqa: S608 (constant: SEALED is built from SEAL_NAME)
SEALED_BUILDS = f"SELECT i.run_id, i.fiscal_year, i.built_at, i.estimate_version FROM metadata.build_info i {SEALED} {NEWEST_FIRST}"  # noqa: S608 (constant: SEALED is built from SEAL_NAME)
KNOWN_RUN = f"SELECT i.run_id FROM metadata.build_info i {SEALED} WHERE i.run_id = %s"  # noqa: S608 (constant: SEALED is built from SEAL_NAME)
VERSION = f"SELECT run_id, main_sha, estimate_version, built_at, tier_notes_sha256 FROM metadata.build_info WHERE run_id = ({LATEST_RUN})"  # noqa: S608 (constant: LATEST_RUN)
RUN_YEAR = "SELECT fiscal_year FROM metadata.build_info WHERE run_id = %s"  # a served run's fiscal year, from its build record (#1924)
HEADROOM_SQL = {
    "reverse": ("pub.station_headroom", "AND h.kind = 'reverse'"),
    "load": ("pub.headroom_load", ""),
}  # kind -> (table, filter): the only table names a headroom statement takes
SERIES_COLUMN = {
    "net": "net",
    "pv": "pv",
    "demand": "gross",
}  # the contract's variables to the columns of pub.station_series
STATISTICS = ("max", "min", "percentile", "hours_above")
# variables whose year matrix is kept (105 MB each in FY2024: 5,968 stations x 8,760 hours x float16)
STATISTICS_CACHE_MAX = 2
STATISTICS_CHUNK = 256  # stations widened to float64 at a time
DSN_ENV = {disclose.MEMBER: "PGDT_PUB_DSN_RO", disclose.INTERNAL: "PGDT_PUB_DSN_INTERNAL"}
AGGREGATE_CACHE_MAX = (
    64  # scopes whose summed year is kept (70 KB each); the least recently used goes first
)
POOL_MAX = 4  # idle connections kept per view
CONNECT_SLOTS = 4  # connects in flight at once: a burst of calls waits for a slot instead of opening them all together
CONNECT_RETRY_PAUSE = 0.3  # seconds before the one retry of a connect that failed in transit
ROLE_OF_VIEW = {disclose.MEMBER: "pub_api_ro", disclose.INTERNAL: "pub_api_internal"}
LOG_ENV, LOG_ROLE = "PGDT_PUB_DSN_LOG", "pub_log_w"
# entry_id is the request's id (the X-Request-ID the client is sent, the request_id of its JSON log lines); a row written without one takes a new UUID
INSERT_LOG = (
    "INSERT INTO metadata.access_log (audience, method, path, status, refusal, subject, response_bytes, entry_id) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, COALESCE(%s::uuid, gen_random_uuid()))"
)
UNIQUE_VIOLATION = "23505"  # SQLSTATE; on the retry, entry_id already written means the first insert committed before its connection dropped
LOG_COLUMNS = frozenset({"subject", "response_bytes"})  # added by migrate_pub_007
LOG_PATH_MAX = (
    2048  # a path is what the caller typed: the row keeps its start, not all of a very long one
)
# The scenario write path (decision 0081 point 6; migrate_pub_202612152201): one insert-and-read role, row-level security keyed on the transaction's
# organisation. Every value is bound; the organisation reaches the policies only through set_config(..., true), which ends with the transaction.
SCENARIO_ENV, SCENARIO_ROLE = "PGDT_PUB_DSN_SCENARIO", "pub_scenario_w"
SCENARIO_OPEN_RUNS_MAX = 3  # the quota: an organisation's runs still queued or running at once
SCENARIO_SET_ORGANISATION = "SELECT set_config('pddt.organisation', %s, true)"
SCENARIO_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"  # one organisation's submits, one at a time: the count and the insert agree
SCENARIO_OPEN_RUNS = "SELECT count(*) AS n FROM scenario.scenario_run WHERE organisation = %s AND status IN ('queued', 'running')"
SCENARIO_INSERT = (
    "INSERT INTO scenario.scenario_run (spec_hash, spec_json, organisation, subject, stations, modifications) "
    "VALUES (%s, %s::jsonb, %s, %s, %s, %s) RETURNING run_id, status, spec_hash, created_at, updated_at"
)
# The run a re-submit of the same spec reuses (row-level security limits it to the organisation; a failed run is not reused): the newest open one, or
# the newest succeeded one whose base case was read from the build given, the newest sealed one (#1742): a cache keyed on every input the run read. A
# null build (unread, or a run from before base_build) matches no row, so no succeeded run is reused.
SCENARIO_SAME_SPEC = (
    "SELECT run_id, status, spec_hash, created_at, updated_at FROM scenario.scenario_run WHERE spec_hash = %s "
    "AND (status IN ('queued', 'running') OR (status = 'succeeded' AND base_build = %s)) ORDER BY created_at DESC LIMIT 1"
)
# One run, as the list names it: the five status fields, the project as entered, the base case it names (#1726), the member's name of it (#1727) and
# the build its base case was read from (#1742), and the subject that submitted it (#2091): the route compares both and serves neither.
# SCENARIO_READ, SCENARIO_RENAME and SCENARIO_LIST_COLUMNS read the same columns (tests/unit/test_api_scenario_store.py holds them equal).
SCENARIO_READ = (
    "SELECT run_id, status, spec_hash, created_at, updated_at, spec_json->'modifications' AS modifications, "
    "spec_json->'base_case' AS base_case, display_name, base_build, subject FROM scenario.scenario_run WHERE run_id = %s"
)
# A member names a run of their own (migrate_pub_202612231700): the one column pub_scenario_w may update, under row-level security on the organisation;
# the subject narrows it to the member's own runs. No row: a run that is not the member's own, which SCENARIO_HELD then tells apart.
SCENARIO_RENAME = (
    "UPDATE scenario.scenario_run SET display_name = %s WHERE run_id = %s AND subject = %s "
    "RETURNING run_id, status, spec_hash, created_at, updated_at, spec_json->'modifications' AS modifications, "
    "spec_json->'base_case' AS base_case, display_name, base_build, subject"
)
# After an empty rename, in its transaction: whether the organisation holds the run (#1951). Row-level security bounds it, so an unknown run and another
# organisation's still read alike; true means a colleague's run, an object-level authorisation failure.
SCENARIO_HELD = "SELECT EXISTS (SELECT 1 FROM scenario.scenario_run WHERE run_id = %s) AS held"
NOT_OWNER = object()  # rename's and cancel's answer for a run the organisation holds under another subject
# A member cancels a run of their own still queued or running (migrate_pub_202612251200, #2189; Google AIP-151): one conditional UPDATE of the two
# columns pub_scenario_w may set for it, under the rename's policy; the database's trigger admits no other transition of the status. No row: a run that is
# not the member's own, already ended or already cancelled, which SCENARIO_READ then tells apart.
SCENARIO_CANCEL = (
    "UPDATE scenario.scenario_run SET status = 'cancelled', updated_at = now() WHERE run_id = %s AND subject = %s "
    "AND status IN ('queued', 'running') RETURNING run_id, status, spec_hash, created_at, updated_at"
)
NOT_CANCELLABLE = object()  # cancel's answer for the member's own run that has succeeded or failed
SCENARIO_SPEC = "SELECT spec_json FROM scenario.scenario_run WHERE run_id = %s"  # the project as entered, for a result's file header
# One subject's runs, newest first, a page at a time after the keyset (created_at, run_id) of the last row of the previous page (#1478). The subject is
# the token's `sub`; row-level security bounds the organisation. The project as entered is the spec's list of modifications, and the base case it was
# screened on is the spec's base_case, so two runs are compared only on one (#1488).
SCENARIO_LIST_COLUMNS = (
    "SELECT run_id, status, spec_hash, created_at, updated_at, spec_json->'modifications' AS modifications, "
    "spec_json->'base_case' AS base_case, display_name, base_build, subject FROM scenario.scenario_run WHERE subject = %s"
)
SCENARIO_LIST_ORDER = " ORDER BY created_at DESC, run_id DESC LIMIT %s"
SCENARIO_LIST_FIRST = SCENARIO_LIST_COLUMNS + SCENARIO_LIST_ORDER
SCENARIO_LIST_AFTER = (
    SCENARIO_LIST_COLUMNS + " AND (created_at, run_id) < (%s, %s)" + SCENARIO_LIST_ORDER
)
# A succeeded run's KPIs, one page after the keyset (station_id, kpi); row-level security shows a member its organisation's succeeded runs' rows alone
# (migrate_pub_202612211600). The first page's keyset is ('', ''): every station id and KPI name is at least one character.
SCENARIO_KPIS = (
    "SELECT station_id, kpi, value FROM scenario.scenario_result_kpi WHERE run_id = %s AND (station_id, kpi) > (%s, %s) "
    "ORDER BY station_id, kpi LIMIT %s"
)
# A succeeded run's hourly delta at one station, hour by hour (migrate_pub_202612230200, #1564), under the same row-level security; and whether the run
# has any hourly row at all, since a run of more stations than the serving bound (dbt var lake_target.hourly_stations_max) is served none.
# One projection for both (#1713): the curtailment profiles (migrate_pub_202612231500, #1704) are null for a run served before them,
# and so is the storage operating profile (migrate_pub_202612232100, #1832), which the JSON hourly route does not return.
SCENARIO_HOURLY_COLUMNS = "hour, net_flow_kw, demand_kw, pv_kw, pv_curtailed_kw, load_curtailed_kw, storage_kw, storage_soc_kwh"
SCENARIO_HOURLY = f"SELECT {SCENARIO_HOURLY_COLUMNS} FROM scenario.scenario_result_hourly WHERE run_id = %s AND station_id = %s ORDER BY hour"  # noqa: S608 (constant: SCENARIO_HOURLY_COLUMNS)
# Every station's hours of the run, for its hourly file (#1650); the size is bounded by the serving bound.
SCENARIO_HOURLY_ALL = f"SELECT station_id, {SCENARIO_HOURLY_COLUMNS} FROM scenario.scenario_result_hourly WHERE run_id = %s ORDER BY station_id, hour"  # noqa: S608 (constant: SCENARIO_HOURLY_COLUMNS)
SCENARIO_HOURLY_SERVED = (
    "SELECT EXISTS (SELECT 1 FROM scenario.scenario_result_hourly WHERE run_id = %s) AS served"
)

# The fiscal year the request names (`fy`, #1935), set once per request by the routes' dependency (dt/api/app.py, FISCAL_YEAR) and read by `PubStore.run`, so
# no store method takes it as an argument. None: the request named none, and the latest published year is served.
SELECTED_YEAR: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "fiscal_year", default=None
)


class FiscalYearUnknown(LookupError):
    """A request named a fiscal year with no sealed build, or an internal run id whose build is of another year: the app answers its 404 problem."""


# The read pool's statement_timeout (ASVS 5.0 V15.1.3, V15.2.2): under the web page's 20 s SLOW_START_MS (web/src/lib/useSlowStart.ts), so the server gives up
# on a held or slow read, and frees its worker thread, before the page offers Retry.
READ_STATEMENT_TIMEOUT_MS = 15_000
# True for a call whose statements run without the read bound: a file route (the middleware sets it from the path) and the background warm threads (`unbounded`).
# The dataset files are bulkheaded on their own (dt/api/routes/exports.py); a measured bound for the file routes is a later slice.
UNBOUNDED_READ: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "unbounded_read", default=False
)


class StoreUnavailable(Exception):
    """The publication database did not answer within the read bound (SQLSTATE 57014) or could not be reached: the app answers 503 with Retry-After."""


def unbounded(work: Callable[[], Any]) -> Callable[[], Any]:
    """`work`, run with the read bound lifted: the target of a background thread, which starts with a context of its own."""

    def run() -> Any:
        UNBOUNDED_READ.set(True)
        return work()

    return run


def with_year(href: str) -> str:
    """An href the answer builds, with the request's `fy` when it named one, so a follow-up call reads the same build."""
    year = SELECTED_YEAR.get()
    return href if year is None else f"{href}{'&' if '?' in href else '?'}fy={year}"


# A row is one database row, column name to value (psycopg's dict_row); the values are whatever the columns hold.
Row = dict[str, Any]


class Query(Protocol):
    """`query(view, sql, params)`: one statement under the role of the view, its rows."""

    def __call__(self, view: str, sql: str, params: Sequence[Any] = ...) -> list[Row]: ...


class PooledQuery(Query, Protocol):
    """The production query of `pg_query`, with `warm()`, which opens one connection per view."""

    def warm(self) -> None: ...


def pg_access_log(
    env: Mapping[str, str] = os.environ, connect: Callable[[str], Any] | None = None
) -> Callable[[dict[str, Any]], bool]:
    """The production `log` for the disclosure middleware: one insert into metadata.access_log per request, as the insert-only role pub_log_w (DSN from
    PGDT_PUB_DSN_LOG). The connection is asked `current_user` first and refused unless it is pub_log_w, so a swapped DSN cannot write the log as a role that
    can read data. One connection is kept and re-opened once if it has dropped (a retry that finds the request's entry_id already written counts as written); a write that still fails raises, which the middleware turns into a refused
    request (it fails closed). `connect` is injectable."""
    if connect is None:
        import psycopg
        from psycopg.rows import dict_row

        def connect(dsn: str) -> Any:
            return psycopg.connect(
                dsn,
                row_factory=dict_row,
                autocommit=True,
                connect_timeout=5,
                options="-c statement_timeout=3000",
            )

    state: list[Any] = [None]
    lock = threading.Lock()

    def opened() -> Any:
        dsn = env.get(LOG_ENV)
        if not dsn:
            raise RuntimeError(f"{LOG_ENV} is not set")
        conn = connect(dsn)
        try:
            who = conn.execute("SELECT current_user AS who").fetchall()[0]["who"]
            if who != LOG_ROLE:
                raise RuntimeError(
                    f"{LOG_ENV} connects as {who}, not {LOG_ROLE}; refusing to write the access log"
                )
            have = {
                r["column_name"]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema = 'metadata' AND table_name = 'access_log'"
                ).fetchall()
            }
            if not LOG_COLUMNS <= have:
                raise RuntimeError(
                    "metadata.access_log has no subject or response_bytes column: apply db/pub/migrate_pub_007 before starting this API"
                )
        except BaseException:
            conn.close()
            raise
        return conn

    def log(row: dict[str, Any]) -> bool:  # type: ignore[return]  # never falls off the loop: the second attempt returns or raises
        values = (
            row["audience"],
            row["method"],
            row["path"][:LOG_PATH_MAX],
            row["status"],
            row.get("refusal"),
            row.get("subject"),
            row.get("bytes"),
            row.get("request_id"),
        )
        with lock:
            for attempt in (1, 2):
                try:
                    if state[0] is None:
                        state[0] = opened()
                    state[0].execute(INSERT_LOG, values)
                    return True
                except BaseException as exc:
                    if (
                        attempt == 2
                        and values[-1] is not None
                        and getattr(exc, "sqlstate", None) == UNIQUE_VIOLATION
                    ):
                        return True  # the row of this request is there: written once, not refused
                    if state[0] is not None:
                        try:
                            state[0].close()
                        except Exception:
                            pass
                        state[0] = None
                    if attempt == 2:
                        raise

    return log


class QuotaSpent(Exception):
    """The organisation already has its quota of runs queued or running; nothing was written (the write route answers 429)."""


class ScenarioRuns:
    """The scenario write path's store: submits a run and reads a run's status and its served KPIs, as the role pub_scenario_w (DSN from PGDT_PUB_DSN_SCENARIO).

    The connection is asked `current_user` when it is opened and refused unless it is pub_scenario_w, so a swapped DSN cannot write as a role that reads
    the read models. Each call is one transaction: `set_config('pddt.organisation', <organisation>, true)` first, so row-level security shows and
    accepts the caller's organisation's rows alone (migrate_pub_202612152201); a submit then takes the organisation's transaction-scoped advisory lock,
    returns its run of the same spec if one is open or succeeded, and only otherwise counts its open runs against the quota and inserts. Every value is bound. One connection is kept; a call that fails closes it, and the next call
    opens a new one (a failed submit is not retried: its insert may have committed). `connect` is injectable."""

    def __init__(
        self,
        env: Mapping[str, str] = os.environ,
        connect: Callable[[str], Any] | None = None,
        open_runs_max: int = SCENARIO_OPEN_RUNS_MAX,
    ) -> None:
        if connect is None:
            import psycopg
            from psycopg.rows import dict_row

            def connect(dsn: str) -> Any:
                return psycopg.connect(
                    dsn,
                    row_factory=dict_row,
                    autocommit=True,  # each call opens its own transaction (conn.transaction())
                    connect_timeout=5,
                    options="-c statement_timeout=5000",
                )

        self.env, self.connect, self.open_runs_max = env, connect, open_runs_max
        self._conn: Any = None
        self._lock = threading.Lock()

    def _opened(self) -> Any:
        if self._conn is None:
            dsn = self.env.get(SCENARIO_ENV)
            if not dsn:
                raise RuntimeError(f"{SCENARIO_ENV} is not set")
            conn = self.connect(dsn)
            try:
                who = conn.execute("SELECT current_user AS who").fetchall()[0]["who"]
                if who != SCENARIO_ROLE:
                    raise RuntimeError(
                        f"{SCENARIO_ENV} connects as {who}, not {SCENARIO_ROLE}; refusing to write scenario runs"
                    )
            except BaseException:
                conn.close()
                raise
            self._conn = conn
        return self._conn

    def _as_organisation(self, organisation: str, work: Callable[[Any], Any]) -> Any:
        """`work(conn)` in one transaction whose pddt.organisation is `organisation`."""
        if not isinstance(organisation, str) or not organisation:
            raise ValueError("an organisation is required")
        with self._lock:
            conn = self._opened()
            try:
                with conn.transaction():
                    conn.execute(SCENARIO_SET_ORGANISATION, (organisation,))
                    return work(conn)
            except QuotaSpent:  # the transaction rolled back cleanly; the connection stays
                raise
            except BaseException:
                self._conn = None
                try:
                    conn.close()
                except Exception:
                    pass
                raise

    def submit(
        self,
        organisation: str,
        subject: str,
        spec_hash: str,
        spec_json: str,
        stations: int,
        modifications: int,
        base_build: str | None = None,
    ) -> tuple[Row, bool]:
        """The organisation's newest queued or running run of the same spec hash, or its newest succeeded one on `base_build` (the newest sealed
        build, read by the caller before this transaction; None reuses no succeeded run), or else one queued run inserted: (its run_id, status,
        spec_hash, created_at and updated_at; whether it was inserted). Raises QuotaSpent, before an insert, when the organisation already has
        `open_runs_max` runs queued or running; a reused run is not counted."""

        def work(conn: Any) -> tuple[Row, bool]:
            conn.execute(SCENARIO_LOCK, (organisation,))
            same = conn.execute(SCENARIO_SAME_SPEC, (spec_hash, base_build)).fetchall()
            if same:
                return cast(Row, same[0]), False
            open_runs = conn.execute(SCENARIO_OPEN_RUNS, (organisation,)).fetchall()[0]["n"]
            if open_runs >= self.open_runs_max:
                raise QuotaSpent(
                    f"{open_runs} runs queued or running; the quota is {self.open_runs_max}"
                )
            values = (spec_hash, spec_json, organisation, subject, stations, modifications)
            return cast(Row, conn.execute(SCENARIO_INSERT, values).fetchall()[0]), True

        return cast(tuple[Row, bool], self._as_organisation(organisation, work))

    def status(self, organisation: str, run_id: str) -> Row | None:
        """The run's run_id, status, spec_hash, created_at, updated_at, modifications and base_case, or None: for a run id that is not a
        UUID, an unknown run, and another organisation's run alike (row-level security hides it)."""
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None
        rows = self._as_organisation(
            organisation, lambda conn: list(conn.execute(SCENARIO_READ, (key,)).fetchall())
        )
        return cast(Row, rows[0]) if rows else None

    def kpis(
        self, organisation: str, run_id: str, limit: int, after: tuple[str, str] = ("", "")
    ) -> tuple[Row, list[Row]] | None:
        """The run's status row and up to `limit` of its KPI rows after the keyset `after` (station_id, kpi), in that order, read in one
        transaction; None as `status` gives it. A run that has not succeeded has no rows read: (its row, [])."""
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None

        def work(conn: Any) -> tuple[Row, list[Row]] | None:
            found = conn.execute(SCENARIO_READ, (key,)).fetchall()
            if not found:
                return None
            if found[0]["status"] != "succeeded":
                return cast(Row, found[0]), []
            page = conn.execute(SCENARIO_KPIS, (key, after[0], after[1], limit)).fetchall()
            return cast(Row, found[0]), list(page)

        return cast(tuple[Row, list[Row]] | None, self._as_organisation(organisation, work))

    def hourly(
        self, organisation: str, run_id: str, station_id: str | None
    ) -> tuple[Row, list[Row], bool] | None:
        """The run's status row, its hourly rows at the station in hour order (`station_id` None: every station's, with its station_id, by station
        and hour), and whether the run has any hourly row served, read in one transaction; None as `status` gives it. A run that has not succeeded has
        no rows read: (its row, [], False)."""
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None

        def work(conn: Any) -> tuple[Row, list[Row], bool] | None:
            found = conn.execute(SCENARIO_READ, (key,)).fetchall()
            if not found:
                return None
            if found[0]["status"] != "succeeded":
                return cast(Row, found[0]), [], False
            sql, params = (
                (SCENARIO_HOURLY_ALL, (key,))
                if station_id is None
                else (SCENARIO_HOURLY, (key, station_id))
            )
            rows = list(conn.execute(sql, params).fetchall())
            served = bool(rows) or bool(
                conn.execute(SCENARIO_HOURLY_SERVED, (key,)).fetchall()[0]["served"]
            )
            return cast(Row, found[0]), rows, served

        return cast(tuple[Row, list[Row], bool] | None, self._as_organisation(organisation, work))

    def spec(self, organisation: str, run_id: str) -> Any:
        """The run's spec as it was submitted (`spec_json`), or None as `status` gives it; read only, in the organisation's transaction."""
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None
        rows = self._as_organisation(
            organisation, lambda conn: list(conn.execute(SCENARIO_SPEC, (key,)).fetchall())
        )
        return rows[0]["spec_json"] if rows else None

    def rename(
        self, organisation: str, subject: str, run_id: str, display_name: str | None
    ) -> Row | object | None:
        """Sets the subject's own run's display name (None clears it) in the organisation's transaction and returns the run as the list gives it;
        NOT_OWNER for a run the organisation holds under another subject; None for a run id that is not a UUID, an unknown run and another
        organisation's run alike."""
        if not isinstance(subject, str) or not subject:
            raise ValueError("a subject is required")
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None

        def work(conn: Any) -> Row | object | None:
            rows = conn.execute(SCENARIO_RENAME, (display_name, key, subject)).fetchall()
            if rows:
                return cast(Row, rows[0])
            held = conn.execute(SCENARIO_HELD, (key,)).fetchall()
            return NOT_OWNER if held and held[0]["held"] else None

        return cast(Row | object | None, self._as_organisation(organisation, work))

    def cancel(self, organisation: str, subject: str, run_id: str) -> Row | object | None:
        """Cancels the subject's own queued or running run in the organisation's transaction and returns its run_id, status, spec_hash, created_at and
        updated_at; the same fields, unchanged, for a run already cancelled; NOT_CANCELLABLE for one that succeeded or failed; NOT_OWNER for a run the
        organisation holds under another subject; None for a run id that is not a UUID, an unknown run and another organisation's run alike. A cancelled
        run frees its quota slot (SCENARIO_OPEN_RUNS counts queued and running alone) and is never reused (SCENARIO_SAME_SPEC)."""
        if not isinstance(subject, str) or not subject:
            raise ValueError("a subject is required")
        try:
            key = uuid.UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None

        def work(conn: Any) -> Row | object | None:
            rows = conn.execute(SCENARIO_CANCEL, (key, subject)).fetchall()
            if rows:
                return cast(Row, rows[0])
            found = conn.execute(SCENARIO_READ, (key,)).fetchall()
            if not found:
                return None
            if found[0]["subject"] != subject:
                return NOT_OWNER
            return cast(Row, found[0]) if found[0]["status"] == "cancelled" else NOT_CANCELLABLE

        return cast(Row | object | None, self._as_organisation(organisation, work))

    def list(
        self,
        organisation: str,
        subject: str,
        limit: int,
        after: tuple[datetime.datetime, uuid.UUID] | None = None,
    ) -> list[Row]:
        """Up to `limit` of the subject's runs, newest first (created_at, then run_id, both descending), after the keyset `after` of the previous
        page's last row; read only, in the organisation's transaction. A row is run_id, status, spec_hash, created_at, updated_at, modifications and base_case."""
        if not isinstance(subject, str) or not subject:
            raise ValueError("a subject is required")
        sql, params = (
            (SCENARIO_LIST_FIRST, (subject, limit))
            if after is None
            else (SCENARIO_LIST_AFTER, (subject, after[0], after[1], limit))
        )
        return cast(
            list[Row],
            self._as_organisation(
                organisation, lambda conn: list(conn.execute(sql, params).fetchall())
            ),
        )


def pg_query(
    env: Mapping[str, str] = os.environ,
    connect: Callable[[str], Any] | None = None,
    transient: tuple[type[BaseException], ...] | None = None,
) -> PooledQuery:
    """The production `query`: one short read-only connection per statement, role chosen by the view, DSN from the environment. Every connection is asked
    `current_user` first and refused unless it is the view's own role, so a swapped DSN cannot make the member view read as internal. `connect` is injectable.
    A connect that fails in transit (`transient`: psycopg's OperationalError, which a connect timeout is) is tried once more after a short pause, and at most CONNECT_SLOTS
    connects run at once, so a burst of page calls on an empty pool does not open them all together and lose one to a timeout. `query.warm()` opens one connection per view.
    Every statement is bounded by READ_STATEMENT_TIMEOUT_MS but under UNBOUNDED_READ; a `transient` error in checkout or execute is raised as StoreUnavailable."""
    if connect is None:
        import psycopg
        from psycopg.rows import dict_row

        transient = (psycopg.OperationalError,) if transient is None else transient

        def connect(dsn: str) -> Any:
            return psycopg.connect(
                dsn,
                row_factory=dict_row,
                autocommit=True,
                connect_timeout=5,
                options=f"-c default_transaction_read_only=on -c statement_timeout={READ_STATEMENT_TIMEOUT_MS}",
            )

    idle: dict[str, list[Any]] = {
        disclose.MEMBER: [],
        disclose.INTERNAL: [],
    }  # per-view idle connections; the role is checked when one is opened
    lock = threading.Lock()
    slots = threading.BoundedSemaphore(CONNECT_SLOTS)
    transient = transient or ()

    def connected(dsn: str) -> Any:
        with slots:
            try:
                return connect(dsn)
            except transient as e:
                logging.getLogger(__name__).warning(
                    "publication database connect failed (%s); trying once more", type(e).__name__
                )
                time.sleep(CONNECT_RETRY_PAUSE)
                return connect(dsn)

    def checkout(view: str) -> Any:
        with lock:
            if idle[view]:
                return idle[view].pop()
        dsn = env.get(DSN_ENV[view])
        if not dsn:
            raise RuntimeError(f"{DSN_ENV[view]} is not set")
        conn = connected(dsn)
        try:
            who = conn.execute("SELECT current_user AS who").fetchall()[0]["who"]
            if who != ROLE_OF_VIEW[view]:
                raise RuntimeError(
                    f"{DSN_ENV[view]} connects as {who}, not {ROLE_OF_VIEW[view]}; refusing the {view} view"
                )
        except BaseException:
            conn.close()
            raise
        return conn

    def query(view: str, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        try:
            conn = checkout(view)
        except transient as e:
            raise StoreUnavailable(f"the {view} view could not be reached") from e
        try:
            if UNBOUNDED_READ.get():
                # the bound lifted for this transaction only, so the pooled connection keeps no other call's setting
                with conn.transaction():
                    conn.execute("SELECT set_config('statement_timeout', '0', true)")
                    rows = list(conn.execute(sql, params).fetchall())
            else:
                rows = list(conn.execute(sql, params).fetchall())
        except BaseException as e:
            conn.close()  # a connection that failed is not reused
            if isinstance(e, transient):
                raise StoreUnavailable(f"the {view} view did not answer") from e
            raise
        with lock:
            if len(idle[view]) < POOL_MAX:
                idle[view].append(conn)
                return rows
        conn.close()
        return rows

    def warm() -> None:
        """One idle connection per view whose DSN is set, so the first calls after a start do not all open their own. A failure is logged and left to the first real call."""
        for view in idle:
            if not env.get(DSN_ENV[view]):
                continue
            try:
                conn = checkout(view)
            except Exception as e:
                logging.getLogger(__name__).warning(
                    "warming the %s connection failed: %s", view, repr(e)[:200]
                )
                continue
            with lock:
                idle[view].append(conn)

    query.warm = warm  # type: ignore[attr-defined]
    return cast(PooledQuery, query)


def curve(blob: bytes | memoryview | None) -> list[float] | None:
    """The duration curve: one float16 value per hour of the year, highest to lowest, as a list of numbers."""
    if blob is None:
        return None
    return [round(float(v), 4) for v in np.frombuffer(bytes(blob), dtype="<f2")]


def key_number_value(text: str) -> bool | int | float:
    """A stored key number back to its type: `dbt build --target pub --select tag:pub_build` (dbt/models/pub_build/stg_pub__key_number.sql) writes a boolean
    as Python prints it, an int as digits, a float in the shortest text that reads back."""
    if text in ("True", "False"):
        return text == "True"
    try:
        return int(text)
    except ValueError:
        return float(text)


BUNDLE_ORDER_BY = 'ORDER BY a.frame_col NULLS LAST, s.utility COLLATE "C", s.station_key COLLATE "C"'  # the order of the bundle's units; the year statistics are in the same order
BUNDLE_UNITS = (
    "SELECT s.station_key, s.utility, s.name, s.municipality, (to_jsonb(s) ->> 'municipality_code') AS municipality_code, s.operating_capacity_mw, s.operating_capacity_source, s.rank_eligible_member, s.reverse_eligible, "  # noqa: S608 (constant: BUNDLE_ORDER_BY)
    "EXISTS (SELECT 1 FROM pub.station_series q WHERE q.run_id = s.run_id AND q.station_key = s.station_key) AS has_series, "
    "EXISTS (SELECT 1 FROM pub.headroom_load l WHERE l.run_id = s.run_id AND l.station_key = s.station_key AND l.reached90 IS NOT NULL) AS load_eligible, "
    "a.frame_col, a.label_lon, a.label_lat, (a.geometry IS NOT NULL AND a.geometry <> 'null'::jsonb) AS placed, f.reason AS flag_reason, f.basis "
    "FROM pub.station s LEFT JOIN pub.service_area a ON a.run_id = s.run_id AND a.station_key = s.station_key "
    "LEFT JOIN pub.headroom_flags f ON f.run_id = s.run_id AND f.station_key = s.station_key AND f.kind = 'reverse' "
    "WHERE s.run_id = %s " + BUNDLE_ORDER_BY
)


SERIES_SCOPE_WHERE = {
    "station": "s.station_key = %s",
    "area": "s.utility = %s",
}  # scope -> the filter of the series export; the target is always a bound parameter


class PubStore:
    _sums: collections.OrderedDict[tuple[Any, ...], tuple[np.ndarray, tuple[int, ...]]]
    _sums_building: dict[tuple[Any, ...], threading.Lock]
    _years: collections.OrderedDict[tuple[str, str, str], tuple[np.ndarray, np.ndarray]]

    def __init__(self, query: Query, contract_version: str) -> None:
        self.query, self.contract_version = query, contract_version
        self._sums, self._sums_lock, self._sums_building = (
            collections.OrderedDict(),
            threading.Lock(),
            {},
        )
        self._years, self._years_lock = collections.OrderedDict(), threading.Lock()
        self._fiscal_years: dict[str, int] = {}

    # ---- run and definitions ---------------------------------------------------------------------------------------------------------------
    def run(
        self, run_id: str | None = None, view: str = disclose.MEMBER, fy: int | None = None
    ) -> str | None:
        """The sealed run a read serves: `run_id` if it is a known build (and of year `fy`, when one is named), else the newest build of `fy`, else LATEST_RUN.
        `fy` defaults to the request's (SELECTED_YEAR). None for an unknown run id; FiscalYearUnknown for a named year no sealed build of it answers."""
        year = SELECTED_YEAR.get() if fy is None else fy
        if run_id:
            rows = self.query(view, KNOWN_RUN, (run_id,))
            if rows and year is not None and self.fiscal_year(rows[0]["run_id"], view) != year:
                raise FiscalYearUnknown(year)
        elif year is not None:
            rows = self.query(view, YEAR_RUN, (year,))
            if not rows:
                raise FiscalYearUnknown(year)
        else:
            rows = self.query(view, LATEST_RUN)
        return rows[0]["run_id"] if rows else None

    def fiscal_years(self, view: str = disclose.MEMBER) -> dict[str, Any]:
        """GET /v1/fiscal-years: one row per sealed build, newest first in LATEST_RUN's order; `default` marks the one an omitted `fy` serves. The seal records
        no time, so `builtAt` stands for the published-at. A member's view drops `buildId` and `estimateVersion` (disclose.MEMBER_HIDDEN)."""
        rows = self.query(view, SEALED_BUILDS)
        return {
            "fiscalYears": [
                {
                    "fiscalYear": r["fiscal_year"],
                    "buildId": r["run_id"],
                    "builtAt": r["built_at"].isoformat(),
                    "estimateVersion": r["estimate_version"],
                    "default": i == 0,
                }
                for i, r in enumerate(rows)
            ]
        }

    def fiscal_year(self, run: str, view: str = disclose.MEMBER) -> int:
        """The fiscal year of a run the store serves, from its build record (metadata.build_info.fiscal_year, #1924), kept per run: a run is sealed, so its year never
        changes. Every hour count the API serves for the run is this year's (`hours`). A run whose record holds no year is an incomplete build and fails loudly."""
        year = self._fiscal_years.get(run)
        if year is None:
            rows = self.query(view, RUN_YEAR, (run,))
            if not rows or not isinstance(rows[0]["fiscal_year"], int):
                raise RuntimeError(f"build {run}: metadata.build_info records no fiscal_year")
            year = self._fiscal_years.setdefault(run, rows[0]["fiscal_year"])
        return year

    def hours(self, run: str, view: str = disclose.MEMBER) -> int:
        """The hours of a served run's fiscal year (8,760, or 8,784 in a leap year)."""
        return fiscal_year_hours(self.fiscal_year(run, view))

    def run_hours(self, run_id: str | None, view: str = disclose.MEMBER) -> int | None:
        """The hours of the run a route serves (`run_id`, or the latest sealed run), or None when there is no such run."""
        run = self.run(run_id, view)
        return None if run is None else self.hours(run, view)

    def definition(self, run: str, name: str, view: str = disclose.MEMBER) -> str | None:
        rows = self.query(
            view,
            "SELECT value FROM metadata.build_definition WHERE run_id = %s AND name = %s",
            (run, name),
        )
        return rows[0]["value"] if rows else None

    def gridlines(self, run: str, view: str) -> list[float]:
        text = self.definition(run, "headroom_gridlines_mw", view)
        return [float(v) for v in text.split(",")] if text else []

    # ---- the routes ------------------------------------------------------------------------------------------------------------------------
    def version(self) -> dict[str, Any]:
        rows = self.query(disclose.MEMBER, VERSION)
        if not rows:
            return {"buildId": None, "contractVersion": self.contract_version}
        r = rows[0]
        return {
            "buildId": r["run_id"],
            "mainSha": r["main_sha"],
            "estimateVersion": r["estimate_version"],
            "builtAt": r["built_at"].isoformat(),
            "tierNotesSha256": r["tier_notes_sha256"],
            "contractVersion": self.contract_version,
        }

    def copy(
        self, run_id: str | None, lang: str | None = None, view: str = disclose.MEMBER
    ) -> dict[str, dict[str, dict[str, str]]] | None:
        """The product text of the run as {file stem: {en: {row: text}, ja: {row: text}}} (the contract's Copy), or only the language asked for. The key is `stem.row`, split at its
        first dot (a stem has none; a row may). None when there is no such run. Always read as the member role: this route is public (app.PUBLIC_PATHS)."""
        run = self.run(run_id, view)
        if run is None:
            return None
        langs = (lang,) if lang else ("en", "ja")
        rows = self.query(
            view,
            'SELECT key, lang, text FROM pub.product_copy WHERE run_id = %s AND lang = ANY(%s) ORDER BY key COLLATE "C", lang',
            (run, list(langs)),
        )
        out: dict[Any, Any] = {}
        for r in rows:
            stem, _, row = r["key"].partition(".")
            if (
                stem == rules.COPY_META_STEM
            ):  # the load's own record of the copy commit: sent in a header (copy_order), never in the body
                continue
            out.setdefault(stem, {l: {} for l in langs})[r["lang"]][row] = r["text"]
        return out

    def copy_order(self, run_id: str | None, view: str = disclose.MEMBER) -> int | None:
        """The copy order the run's load recorded (the integer of `_copy.order`), or None when the run has none, or the stored text is not a positive integer. A client treats None as "no order known"."""
        run = self.run(run_id, view)
        if run is None:
            return None
        got = self.query(
            view,
            "SELECT text FROM pub.product_copy WHERE run_id = %s AND key = %s AND lang = %s",
            (run, f"{rules.COPY_META_STEM}.order", "en"),
        )
        text = got[0]["text"] if got else ""
        return int(text) if text.isascii() and text.isdigit() and int(text) >= 1 else None

    def key_numbers(self, run_id: str | None, view: str = disclose.MEMBER) -> dict[str, Any] | None:
        """The published key numbers of the run, nested as docs/key_numbers.json nests them, with the sha256 of the file they came from: {values, fileSha256}. No run id and no
        provenance (the member shape). None when there is no such run or it holds none. Always read as the member role: this route is public (app.PUBLIC_PATHS)."""
        run = self.run(run_id, view)
        rows = (
            self.query(
                view,
                'SELECT key, value, file_sha256 FROM pub.key_number WHERE run_id = %s ORDER BY key COLLATE "C"',
                (run,),
            )
            if run
            else []
        )
        if not rows:
            return None
        values: dict[Any, Any] = {}
        for r in rows:
            *path, leaf = r["key"].split(".")
            node = values
            for part in path:
                node = node.setdefault(part, {})
            node[leaf] = key_number_value(r["value"])
        return {"values": values, "fileSha256": rows[0]["file_sha256"]}

    def headroom(
        self, key: str, kind: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """The record of one station and kind, or None. Both views read both kinds (decision 0038); only the engine layer is for the internal view alone."""
        run = self.run(run_id, view)
        if run is None:
            return None
        if kind == "reverse":
            sql = (
                "SELECT h.* FROM pub.station_headroom h JOIN pub.station s USING (run_id, station_key) "
                "WHERE h.run_id = %s AND h.station_key = %s AND h.kind = 'reverse'"
            )
        elif kind == "load":
            sql = (
                "SELECT h.* FROM pub.headroom_load h JOIN pub.station s USING (run_id, station_key) "
                "WHERE h.run_id = %s AND h.station_key = %s"
            )
        else:
            return None
        rows = self.query(view, sql, (run, key))
        if not rows or rows[0]["reached90"] is None:
            return None
        h = rows[0]
        record = {
            "unitKey": key,
            "kind": kind,
            "operatingCapacityMw": h["operating_capacity_mw"],
            "operatingCapacitySource": h["operating_capacity_source"],
            "capacity": h[
                "operating_capacity_mw"
            ],  # deprecated: the same value (openapi.yaml, Sunset)
            "capacitySource": h["operating_capacity_source"],  # deprecated
            "reached90": h["reached90"],
            "aboveCapacity": None
            if h["operating_capacity_mw"] is None
            else h["reached90"] > h["operating_capacity_mw"],
            "exceedsCapacity": h["exceeds_capacity"],
            "longFeederLikely": h["long_feeder_likely"],
            "median": h["median"],
            "hoursAbove": h["hours_above"],
            "lowest": {"hour": h["lowest_hour"], "value": h["lowest_value"]},
            "duration": curve(h["duration_curve"]),
            "gridlines": self.gridlines(run, view),
            "runId": run,
            "asOf": h["as_of"].isoformat(),
            "claimId": h["claim_id"],
        }
        flags = self.query(
            view,
            "SELECT basis FROM pub.headroom_flags WHERE run_id = %s AND station_key = %s AND kind = %s",
            (run, key, kind),
        )
        if flags:
            record["basis"] = flags[0]["basis"]
        if (
            view == disclose.INTERNAL
        ):  # the engine layer is the engine's label, not the basis marker: the internal view only
            layer = self.query(
                view,
                "SELECT layer FROM pub_internal.station_internal WHERE run_id = %s AND station_key = %s",
                (run, key),
            )
            if layer:
                record["layer"] = layer[0]["layer"]
        return record

    def no_record(self, key: str, kind: str, view: str = disclose.MEMBER) -> dict[str, str]:
        """The 404 body for a station with no value: 'not-found' when the station is not in the register at all, else 'no-record' with the member's two-word
        reason and the full reason (both views, decision 0038)."""
        run = self.run(view=view)
        station = (
            self.query(
                view, "SELECT 1 FROM pub.station WHERE run_id = %s AND station_key = %s", (run, key)
            )
            if run
            else []
        )
        if not station:
            return {"code": "not-found", "message": "not found"}
        body = {"code": "no-record", "message": "no value"}
        member = self.query(
            view,
            "SELECT member_reason FROM pub.station_headroom WHERE run_id = %s AND station_key = %s AND kind = 'reverse'",
            (run, key),
        )
        if member and member[0]["member_reason"]:
            body["memberReason"] = member[0]["member_reason"]
        full = self.query(
            view,
            "SELECT reason FROM pub.headroom_flags WHERE run_id = %s AND station_key = %s AND kind = %s",
            (run, key, kind),
        )
        if full and full[0]["reason"]:
            body["reason"] = full[0]["reason"]
        return body

    def service_area_hash(
        self, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> str | None:
        """The content hash the build recorded for the run's geometry (build definition `service_area_content_hash`), or None when the run has no geometry. It
        names the immutable address without rebuilding the collection. A run that has geometry but no recorded hash fails loudly: the build is incomplete."""
        run = self.run(run_id, view)
        return None if run is None else self.area_hash_of(run, view)

    def area_hash_of(self, run: str, view: str = disclose.MEMBER) -> str | None:
        """service_area_hash for a run that is already resolved (no second lookup of the run)."""
        if not self.query(view, "SELECT 1 FROM pub.service_area WHERE run_id = %s LIMIT 1", (run,)):
            return None
        recorded = self.definition(run, "service_area_content_hash", view)
        if not recorded:
            raise RuntimeError(f"build {run} has geometry but records no service_area_content_hash")
        return recorded

    def service_areas(
        self, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> tuple[dict[str, Any], str] | None:
        """The FeatureCollection of the run (unit order), its content hash, or None when the run has no geometry. Geometry is the same for both views.
        The hash is computed from the body served and must equal the one the build recorded: a build whose record disagrees with its data fails loudly
        rather than serving a body under an address that does not name it."""
        run = self.run(run_id, view)
        if run is None:
            return None
        rows = self.query(
            view,
            "SELECT station_key, geometry, frame_col FROM pub.service_area WHERE run_id = %s ORDER BY frame_col",
            (run,),
        )
        if not rows:
            return None
        defs = {
            r["name"]: r["value"]
            for r in self.query(
                view,
                "SELECT name, value FROM metadata.build_definition WHERE run_id = %s AND name LIKE 'service_area_%%'",
                (run,),
            )
        }
        body = service_areas.collection(rows, defs)
        digest = service_areas.content_hash(body)
        if defs.get("service_area_content_hash") != digest:
            raise RuntimeError(
                f"build {run} records service_area_content_hash {defs.get('service_area_content_hash')!r} but its geometry hashes to {digest!r}"
            )
        return body, digest

    def search_stations(
        self, text: str, limit: int, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """Stations whose name or register key starts with `text` (already normalised and checked by the route): at most `limit`, and whether there were more.
        A station is named by its register key, its name, its area, its primary voltage and the point where the map labels it (None when it has no coordinates). Both
        views read the same member-safe table, so the answer is the same for both. Order: the exact key first, then name and key, byte order, so the cut at
        `limit` is the same every time."""
        run = self.run(run_id, view)
        if run is None:
            return None
        pattern = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self.query(
            view,
            "SELECT s.station_key, s.name, s.utility, s.primary_kv, a.label_lon, a.label_lat FROM pub.station s "
            "LEFT JOIN pub.service_area a ON a.run_id = s.run_id AND a.station_key = s.station_key "
            "WHERE s.run_id = %s AND (s.name LIKE %s OR s.station_key LIKE %s) "
            'ORDER BY (s.station_key = %s) DESC, s.name COLLATE "C", s.station_key COLLATE "C" LIMIT %s',
            (run, pattern, pattern, text, limit + 1),
        )
        results = [
            {
                "key": r["station_key"],
                "name": r["name"],
                "area": r["utility"],
                "primaryKv": r["primary_kv"],
                "point": None
                if r["label_lon"] is None or r["label_lat"] is None
                else [r["label_lon"], r["label_lat"]],
            }
            for r in rows[:limit]
        ]
        return {"truncated": len(rows) > limit, "results": results}

    # ---- the check-result table (decision 0049) -------------------------------------------------------------------------------------------------
    CHECK_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"

    def check_results(
        self,
        subject: str | None,
        check_id: str | None,
        limit: int,
        view: str = disclose.MEMBER,
        history: int = 1,
    ) -> list[dict[str, Any]]:
        """The last `history` rows of each (subject, check_id, scope) of `metadata.check_result`, for at most `limit` of these series, ordered by subject, check id and scope
        (byte order) and newest first within each series: the newer `checked_at` comes first and `result_id` breaks a tie, so the answer is the same every time. history = 1
        is the latest row of each. `limit` counts series, never rows, so no series is cut short; the answer holds at most limit x history rows. `subject` and `check_id` are
        already checked against the patterns of check_result.py, and `limit` and `history` against their bounds, by the route; None means every value. The member view answers
        twelve fields and never the run, the producer, the audience or the row id (decision 0039); the internal view adds `runId`, `producer` and `audience`. Which rows a
        caller may see is held three times: the database's row-level security (the member role reads only audience = 'member'), the statement's own audience filter for the
        member view, applied before the rows are ranked so that a member's history counts member rows only, and a last look at each row here, so a member never gets an
        internal row even if the policy were off or the role mapped wrongly."""
        internal = view == disclose.INTERNAL
        rows = self.query(
            view,
            "SELECT result_id, checked_at, check_id, subject, column_name, scope, source, status, audience, measured, threshold, detail, failures, run_id, "
            "producer, duration_ms FROM (SELECT result_id, checked_at, check_id, subject, column_name, scope, source, status, audience, measured, threshold, "
            "detail, failures, run_id, producer, duration_ms, "
            'row_number() OVER (PARTITION BY subject COLLATE "C", check_id COLLATE "C", scope::text ORDER BY checked_at DESC, result_id DESC) AS nth, '
            'dense_rank() OVER (ORDER BY subject COLLATE "C", check_id COLLATE "C", scope::text) AS series FROM metadata.check_result '
            "WHERE (%s::text IS NULL OR subject = %s) AND (%s::text IS NULL OR check_id = %s) AND (%s OR audience = 'member')) ranked "
            "WHERE nth <= %s AND series <= %s "
            'ORDER BY subject COLLATE "C", check_id COLLATE "C", scope::text, checked_at DESC, result_id DESC',
            (subject, subject, check_id, check_id, internal, history, limit),
        )
        out = []
        for r in rows:
            if not internal and r["audience"] != "member":
                continue
            when = r["checked_at"]
            if hasattr(when, "astimezone"):
                when = when.astimezone(datetime.UTC).strftime(self.CHECK_FORMAT)
            row = {
                "checkId": r["check_id"],
                "subject": r["subject"],
                "columnName": r["column_name"],
                "scope": r["scope"],
                "source": r["source"],
                "status": r["status"],
                "measured": r["measured"],
                "threshold": r["threshold"],
                "detail": r["detail"],
                "failures": r["failures"],
                "durationMs": r["duration_ms"],
                "checkedAt": when,
            }
            if internal:
                row.update(
                    {"runId": r["run_id"], "producer": r["producer"], "audience": r["audience"]}
                )
            out.append(row)
        return out

    def area_frame(
        self, hour: int, variable: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """One value per area at an hour: the sum over the one counted set (the member flag, for both views: decision 0038, Lead 2026-10-28).
        No order is served: a member response carries no ordering of the areas. Areas in the fixed order (north to south, then utility, byte order).
        For the net flow each area also carries shareBelowZero: the share of the counted stations whose net flow at the hour is below zero (4 decimals), over the same
        set as the sum; null for any other variable and for an area answered as empty. No area is withheld for having few stations: the sums are open data behind member
        login (the project lead, 2026-11-13)."""
        column = SERIES_COLUMN.get(variable)
        run = self.run(run_id, view)
        if column is None or run is None:
            return None
        rows = self.query(
            view,
            f"SELECT s.utility, substring(ss.{column} FROM %s FOR 2) AS v FROM pub.station s "  # noqa: S608 (column from SERIES_COLUMN)
            f"JOIN pub.station_series ss ON ss.run_id = s.run_id AND ss.station_key = s.station_key "
            f'WHERE s.run_id = %s AND s.rank_eligible_member ORDER BY s.utility COLLATE "C", s.station_key COLLATE "C"',
            (2 * hour + 1, run),
        )
        total: dict[Any, Any] = {}
        count: dict[Any, Any] = {}
        below: dict[Any, Any] = {}
        for r in rows:
            v = float(np.frombuffer(bytes(r["v"]), dtype="<f2")[0])
            if np.isfinite(v):
                total[r["utility"]] = total.get(r["utility"], 0.0) + v
                count[r["utility"]] = count.get(r["utility"], 0) + 1
                below[r["utility"]] = below.get(r["utility"], 0) + (v < 0)
        areas = self.query(
            view,
            'SELECT utility FROM pub.area WHERE run_id = %s ORDER BY north_south, utility COLLATE "C"',
            (run,),
        )
        values = {
            a["utility"]: (round(total[a["utility"]], 3) if a["utility"] in total else None)
            for a in areas
        }
        out = [
            {
                "area": a["utility"],
                "value": values[a["utility"]],
                "stations": count.get(a["utility"], 0),
                "shareBelowZero": round(below[a["utility"]] / count[a["utility"]], 4)
                if variable == "net" and a["utility"] in count
                else None,
            }
            for a in areas
        ]
        return {"hour": hour, "variable": variable, "areas": out, "runId": run}

    def areas(self, run: str, view: str) -> list[str]:
        return [
            a["utility"]
            for a in self.query(
                view,
                'SELECT utility FROM pub.area WHERE run_id = %s ORDER BY north_south, utility COLLATE "C"',
                (run,),
            )
        ]

    def aggregate(
        self,
        variable: str,
        areas: Sequence[str],
        eligible_only: bool,
        first: int,
        last: int,
        run_id: str | None,
        view: str = disclose.MEMBER,
    ) -> dict[str, Any] | tuple[str, str | None] | None:
        """The hourly sum of a variable over the stations in scope, MW, for hours first..last. `areas` empty means every area; with eligible_only only the one
        counted set counts (the member flag, for both views: decision 0038, Lead 2026-10-28). Returns None for an unknown run or variable, ("unknown-area", name) for an area
        that is not in the run, and ("no-stations", None) when the scope holds no station. One query per area, so a full-year request never holds the whole
        table in memory.

        A member never gets a sum over a set that differs from the member set: `eligible_only` is forced true for the member view. A member aggregate is
        withheld only when the scope holds no station (answered like an empty scope); a small area is not withheld (the project lead, 2026-11-13)."""
        column = SERIES_COLUMN.get(variable)
        run = self.run(run_id, view)
        if column is None or run is None:
            return None
        known = self.areas(run, view)
        for name in areas:
            if name not in known:
                return ("unknown-area", name)
        scope = [a for a in known if not areas or a in areas]
        if (
            not scope
        ):  # a run with no area: an empty scope, answered as such (404 no-data), never a 500
            return ("no-stations", None)
        member = view != disclose.INTERNAL
        eligible_only = eligible_only or member
        year, counts = self._scope_sum(view, column, run, scope, eligible_only)
        n = sum(counts)
        if n == 0:
            return ("no-stations", None)
        return {"values": [round(float(v), 3) for v in year[first : last + 1]], "runId": run}

    def _scope_sum(
        self, view: str, column: str, run: str, scope: Sequence[str], eligible_only: bool
    ) -> tuple[np.ndarray, tuple[int, ...]]:
        """(the hourly sum of the whole year over the scope, the station count of each area in it), kept per sealed run.

        The sum is built exactly as it was before it was kept: areas in scope order, stations by key in byte order, each series added to the running total as float64 with
        NaN taken as zero. Hours do not interact, so a window is a slice of the year and equals the sum built for the window alone, bit for bit (tests/unit/test_api_aggregate_cache.py
        proves it against the earlier code). The key holds the run id: a run is sealed, so its series do not change, and a new run never finds an old sum. Only the sum and the
        counts are kept. The view is in the key, so a sum read as the member
        role is never served to an internal caller or the other way round, whatever the database later grants either role. Calls for the same missing key wait for one build."""
        key = (view, run, column, tuple(scope), bool(eligible_only))
        with self._sums_lock:
            hit = self._sums.get(key)
            if hit is not None:
                self._sums.move_to_end(key)
                return hit
            building = self._sums_building.setdefault(key, threading.Lock())
        with building:
            with self._sums_lock:
                hit = self._sums.get(key)
            if hit is not None:
                return hit
            try:
                total, counts = np.zeros(self.hours(run, view), dtype=np.float64), []
                for area in scope:
                    rows = self.query(
                        view,
                        f"SELECT ss.{column} AS v FROM pub.station s "  # noqa: S608 (column from SERIES_COLUMN)
                        f"JOIN pub.station_series ss ON ss.run_id = s.run_id AND ss.station_key = s.station_key "
                        f"WHERE s.run_id = %s AND s.utility = %s"
                        + (" AND s.rank_eligible_member" if eligible_only else "")
                        + ' ORDER BY s.station_key COLLATE "C"',
                        (run, area),
                    )
                    for r in rows:
                        total += np.nan_to_num(
                            np.frombuffer(bytes(r["v"]), dtype="<f2").astype(np.float64)
                        )
                    counts.append(len(rows))
                total.flags.writeable = False
                value = (total, tuple(counts))
                with self._sums_lock:
                    self._sums[key] = value
                    while len(self._sums) > AGGREGATE_CACHE_MAX:
                        self._sums.popitem(last=False)
            finally:
                with self._sums_lock:
                    self._sums_building.pop(key, None)
        return value

    def station_statistics(
        self,
        variable: str,
        stat: str,
        p: int | None,
        x: float | None,
        run_id: str | None,
        view: str = disclose.MEMBER,
    ) -> tuple[str, list[float | None]] | None:
        """(run, values) with one value per register station in the bundle's order (the `frame_col` order of `bundle()`), or None for an unknown run, variable or statistic. A value is
        null for a station that has no series, and for a station whose result is not a finite number. The statistic is read over the station's stored hourly values of the run's year, which are
        float16 (about three significant digits), widened to float64 before it is taken: `max` and `min` are the extremes; `percentile` is the p-th percentile, p an integer from 1 to 99,
        by linear interpolation between the sorted values (numpy's default, the "type 7" method, so it can lie between two hourly values); `hours_above` is the number of hours whose
        value is strictly greater than x MW (an integer). max, min and percentile are rounded to four decimals, as the duration curve is."""
        column = SERIES_COLUMN.get(variable)
        run = self.run(run_id, view)
        if column is None or stat not in STATISTICS or run is None:
            return None
        matrix, present = self._year_matrix(view, column, run)
        out: list[Any] = [None] * len(present)
        for lo in range(0, len(present), STATISTICS_CHUNK):
            rows = np.flatnonzero(present[lo : lo + STATISTICS_CHUNK]) + lo
            if rows.size == 0:
                continue
            block = matrix[rows].astype(np.float64)
            if stat == "max":
                got: np.ndarray = block.max(axis=1)
            elif stat == "min":
                got = block.min(axis=1)
            elif stat == "percentile":
                got = np.percentile(block, p, axis=1, method="linear")  # type: ignore[call-overload]  # p is set for percentile (the route requires it)
            else:
                got = (block > x).sum(axis=1)  # type: ignore[operator]  # x is set for hours_above (the route requires it)
            for i, v in zip(rows, got, strict=False):
                if np.isfinite(v):
                    out[i] = int(v) if stat == "hours_above" else round(float(v), 4)
        return run, out

    def _year_matrix(self, view: str, column: str, run: str) -> tuple[np.ndarray, np.ndarray]:
        """(the stored year of every register station as a float16 matrix in bundle order, which rows hold a series), kept per view, run and column, at most STATISTICS_CACHE_MAX at a time
        (the least recently used goes first). A run is sealed, so a kept matrix never goes stale; the view is in the key, as in `_scope_sum`. One query reads the whole year of one
        column, in the order of `bundle()`; a stored series that is not the run's hours long is an incomplete build and fails loudly."""
        key = (view, run, column)
        with self._years_lock:
            hit = self._years.get(key)
            if hit is not None:
                self._years.move_to_end(key)
                return hit
        rows = self.query(
            view,
            f"SELECT ss.{column} AS v FROM pub.station s "  # noqa: S608 (column from SERIES_COLUMN)
            "LEFT JOIN pub.service_area a ON a.run_id = s.run_id AND a.station_key = s.station_key "
            "LEFT JOIN pub.station_series ss ON ss.run_id = s.run_id AND ss.station_key = s.station_key "
            "WHERE s.run_id = %s " + BUNDLE_ORDER_BY,
            (run,),
        )
        hours = self.hours(run, view)
        matrix, present = np.zeros((len(rows), hours), dtype="<f2"), np.zeros(len(rows), dtype=bool)
        for i, r in enumerate(rows):
            if r["v"] is None:
                continue
            values = np.frombuffer(bytes(r["v"]), dtype="<f2")
            if values.shape != (hours,):
                raise RuntimeError(
                    f"build {run}: a {column} series holds {values.shape[0]} values, expected {hours}"
                )
            matrix[i], present[i] = values, True
        matrix.flags.writeable = present.flags.writeable = False
        with self._years_lock:
            self._years[key] = (matrix, present)
            self._years.move_to_end(key)
            while len(self._years) > STATISTICS_CACHE_MAX:
                self._years.popitem(last=False)
        return matrix, present

    def warm(self) -> list[str]:
        """Build the sums the workbench asks for first (every area, the member set, each variable) so the first page after a start finds them. A failure is returned, not raised:
        the cache is an optimisation, and a database that is not ready yet must not stop the API from starting."""
        problems = []
        for variable in SERIES_COLUMN:
            try:
                hours = self.run_hours(None, disclose.MEMBER)
                if hours is not None:
                    self.aggregate(variable, [], True, 0, hours - 1, None, disclose.MEMBER)
            except Exception as e:  # noqa: BLE001 (every failure is reported, none is fatal)
                problems.append(f"{variable}: {type(e).__name__}")
        return problems

    def headroom_map(
        self, kind: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """reached90 per station in a fixed order (utility, then register key, byte order), with the reasons the value is absent."""
        run = self.run(run_id, view)
        if run is None or kind not in ("reverse", "load"):
            return None
        table, flags = HEADROOM_SQL[kind]
        rows = self.query(
            view,
            f"SELECT s.station_key, h.reached90, h.long_feeder_likely, h.as_of FROM pub.station s LEFT JOIN {table} h "  # noqa: S608 (table and filter from HEADROOM_SQL)
            f"ON h.run_id = s.run_id AND h.station_key = s.station_key {flags} WHERE s.run_id = %s "
            f'ORDER BY s.utility COLLATE "C", s.station_key COLLATE "C"',
            (run,),
        )
        if (
            not rows
        ):  # a run with no station has nothing to map: answered like an unknown run, never a 500
            return None
        scale = self.definition(run, "headroom_map_scale_mw", view)
        if (
            scale is None
        ):  # a run WITH stations and no scale is an incomplete build: it fails loudly
            raise RuntimeError(f"build {run} records no headroom_map_scale_mw")
        member = {
            r["station_key"]: r["member_reason"]
            for r in self.query(
                view,
                "SELECT station_key, member_reason FROM pub.station_headroom WHERE run_id = %s AND kind = 'reverse'",
                (run,),
            )
        }
        out: dict[str, Any] = {
            "kind": kind,
            "values": [r["reached90"] for r in rows],
            "scale": float(scale),
            "runId": run,
            "memberReasons": [
                None if r["reached90"] is not None else member.get(r["station_key"]) for r in rows
            ],
            "longFeederLikely": [
                None if r["reached90"] is None else r["long_feeder_likely"] for r in rows
            ],
            "asOf": max((r["as_of"] for r in rows if r["as_of"]), default=None),
        }
        out["asOf"] = out["asOf"].isoformat() if out["asOf"] else None
        full = {
            r["station_key"]: r["reason"]
            for r in self.query(
                view,
                "SELECT station_key, reason FROM pub.headroom_flags WHERE run_id = %s AND kind = %s",
                (run, kind),
            )
        }
        out["reasons"] = [
            None if r["reached90"] is not None else full.get(r["station_key"]) for r in rows
        ]
        out["counts"] = self.map_counts(out["values"], out["reasons"])
        return out

    @staticmethod
    def map_counts(values: Sequence[object], reasons: Sequence[str | None]) -> dict[str, Any]:
        """What the screen says about the units without a value, counted here from the very lists the map is drawn from (`values`, `reasons`), so the count cannot disagree with
        the map and nothing types it. byReason holds each reason that occurs; a unit with no value and no recorded reason is counted under "unexplained"."""
        by_reason: dict[Any, Any] = {}
        for v, reason in zip(values, reasons, strict=False):
            if v is None:
                by_reason[reason or "unexplained"] = by_reason.get(reason or "unexplained", 0) + 1
        without = sum(by_reason.values())
        return {
            "units": len(values),
            "withValue": len(values) - without,
            "withoutValue": without,
            "byReason": dict(sorted(by_reason.items())),
        }

    # ---- one station's series, and the frame as JSON ----------------------------------------------------------------------------------------
    MONTH_ORDER = (
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        1,
        2,
        3,
    )  # the contract flattens the typical days from April, the fiscal year's first month

    def station_year(
        self, key: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> tuple[str, dict[str, np.ndarray]] | None:
        """(run, {net, gross, pv} as float32 arrays of the run's hours in MW) for one station, or None for an unknown run or a station with no series. Both views read the
        same member-safe table."""
        run = self.run(run_id, view)
        if run is None:
            return None
        rows = self.query(
            view,
            "SELECT net, gross, pv FROM pub.station_series WHERE run_id = %s AND station_key = %s",
            (run, key),
        )
        if not rows:
            return None
        out: dict[Any, Any] = {}
        hours = self.hours(run, view)
        for name in ("net", "gross", "pv"):
            values = np.frombuffer(bytes(rows[0][name]), dtype="<f2").astype(np.float32)
            if values.shape != (hours,):
                raise RuntimeError(
                    f"build {run}: the {name} series of {key} holds {values.shape[0]} values, expected {hours}"
                )
            out[name] = values
        return run, out

    def headroom_series(
        self, key: str, kind: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> tuple[str, list[float]] | None:
        """(run, the run's hourly headroom values in MW floored at zero) for a station and kind that show a value, or None (unknown run, a kind the station has no value for, or
        no series). The value of the kind is the one `headroom()` serves: a station with no record for the kind has no series for it either. Computed from the stored net
        series and the record's capacity with the same arithmetic as the build (`dt.publish.headroom.hourly`), so the 90th-percentile position of this series is the stored reached90."""
        run = self.run(run_id, view)
        if run is None or kind not in headroom_rules.KINDS:
            return None
        table, flags = HEADROOM_SQL[kind]
        extra = flags + " " if flags else ""
        rows = self.query(
            view,
            f"SELECT h.operating_capacity_mw, h.reached90, q.net FROM {table} h JOIN pub.station_series q ON q.run_id = h.run_id AND q.station_key = h.station_key "  # noqa: S608 (table and filter from HEADROOM_SQL)
            f"WHERE h.run_id = %s AND h.station_key = %s {extra}",
            (run, key),
        )
        if not rows or rows[0]["reached90"] is None or rows[0]["operating_capacity_mw"] is None:
            return None
        net = np.frombuffer(bytes(rows[0]["net"]), dtype="<f2").astype(np.float32)
        return run, [
            round(float(v), 4)
            for v in headroom_rules.hourly(rows[0]["operating_capacity_mw"], net, kind)
        ]

    def typical_days(
        self, key: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> tuple[str, list[float]] | None:
        """(run, 576 values) of one station's net: [month from April][weekday, weekend][hour], or None. A station with some but not all 24 month-and-daytype rows is an
        incomplete build and fails loudly."""
        run = self.run(run_id, view)
        if run is None:
            return None
        rows = self.query(
            view,
            "SELECT month, daytype, net FROM pub.station_typical WHERE run_id = %s AND station_key = %s",
            (run, key),
        )
        if not rows:
            return None
        by = {(r["month"], r["daytype"]): r["net"] for r in rows}
        missing = [
            (m, d) for m in self.MONTH_ORDER for d in ("weekday", "weekend") if (m, d) not in by
        ]
        if missing:
            raise RuntimeError(
                f"build {run}: the typical days of {key} lack {len(missing)} of 24 month-and-daytype rows, first {missing[0]}"
            )
        return run, [
            round(float(v), 4)
            for m in self.MONTH_ORDER
            for d in ("weekday", "weekend")
            for v in by[(m, d)]
        ]

    def frame(
        self,
        first: int,
        last: int,
        run_id: str | None,
        view: str = disclose.MEMBER,
        variable: str = "net",
    ) -> tuple[dict[str, Any], str, str] | None:
        """({values per unit in unit order, MW or None; cap}, run, sha) for one hour (first == last) or the mean over the inclusive hours, read from the member-safe frame
        file (a unit with a series holds its hourly series in it). A unit with no value in
        the file stays None. cap is the run's recorded `legend_scale_mw`, one number per build (the bundle serves the same one); it is not worked out per request, and a run
        that does not record it fails loudly. None for an unknown run or a run with no frame."""
        got = self.frames_info(run_id, view, variable)
        if got is None:
            return None
        info, sha = got
        n, per_hour = len(info["columns"]), info["bytesPerHour"]
        part = self.frame_bytes(
            info["runId"], first * per_hour, (last + 1) * per_hour - 1, view, variable
        )
        grid = np.frombuffer(part, dtype="<f2").astype(np.float64).reshape(last - first + 1, n)
        mean = grid.mean(
            axis=0
        )  # NaN in a column means NaN at every hour of it: the unit has no value
        scale = self.definition(info["runId"], "legend_scale_mw", view)
        if scale is None:
            raise RuntimeError(
                f"build {info['runId']} does not record legend_scale_mw: the frame has no colour cap to serve"
            )
        return (
            {
                "values": [None if not np.isfinite(v) else round(float(v), 4) for v in mean],
                "cap": round(float(scale), 4),
            },
            info["runId"],
            sha,
        )

    # ---- the bundle ---------------------------------------------------------------------------------------------------------------------------
    def bundle(self, run_id: str | None, view: str = disclose.MEMBER) -> dict[str, Any] | None:
        """The one call the page opens with (contract: Bundle). Units are in the order of the service areas' unit index (`frame_col`), which is the index the map and
        every per-unit array uses; a run whose index is not 0..n-1 in that order is an incomplete build and fails loudly, because a silent shift would colour the
        wrong station. Both views read member-safe tables (schema pub); the internal view adds the run id, the engine layer and the strict opening finding.
        None for an unknown run or one with no station."""
        run = self.run(run_id, view)
        if run is None:
            return None
        rows = self.query(view, BUNDLE_UNITS, (run,))
        if not rows:
            return None
        if [r["frame_col"] for r in rows] != list(range(len(rows))):
            raise RuntimeError(
                f"build {run}: the service areas' unit index is not 0..{len(rows) - 1} over its stations, so the units cannot be put in index order"
            )
        internal = view == disclose.INTERNAL
        layers = (
            {
                r["station_key"]: r["layer"]
                for r in self.query(
                    view,
                    "SELECT station_key, layer FROM pub_internal.station_internal WHERE run_id = %s",
                    (run,),
                )
            }
            if internal
            else {}
        )
        units = []
        for r in rows:
            unit = {
                "key": r["station_key"],
                "name": r["name"],
                "area": r["utility"],
                "municipality": r["municipality"],
                "municipalityCode": r.get("municipality_code"),
                "centre": None
                if r["label_lon"] is None or r["label_lat"] is None
                else [r["label_lon"], r["label_lat"]],
                "hasSeries": r["has_series"],
                "rankingEligible": r["rank_eligible_member"],
                "loadHeadroomEligible": r["load_eligible"],
                "reverseHeadroomEligible": r["reverse_eligible"],
                "operatingCapacityMw": r["operating_capacity_mw"],
                "operatingCapacitySource": r["operating_capacity_source"],
                "capacity": r[
                    "operating_capacity_mw"
                ],  # deprecated: the same value (openapi.yaml, Sunset)
                "capacitySource": r["operating_capacity_source"],  # deprecated
            }
            if r["flag_reason"]:
                unit["flagReason"] = r["flag_reason"]
            if r["basis"]:
                unit["basis"] = r["basis"]
            if internal and layers.get(r["station_key"]):
                unit["layer"] = layers[r["station_key"]]
            units.append(unit)
        areas = self.query(
            view,
            'SELECT utility, name_en, name_ja FROM pub.area WHERE run_id = %s ORDER BY north_south, utility COLLATE "C"',
            (run,),
        )
        href = self.area_hash_of(run, view)
        scale = self.definition(run, "legend_scale_mw", view)
        info = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        if not areas or href is None or scale is None or not info:
            raise RuntimeError(
                f"build {run} is incomplete for the bundle: areas {bool(areas)}, service areas {href is not None}, legend_scale_mw {scale is not None}, build date {bool(info)}"
            )
        as_of = info[0]["built"].isoformat()
        fiscal_year = self.fiscal_year(run, view)
        out = {
            "audience": "internal" if internal else "member",
            "headroomKinds": ["reverse", "load"],
            "units": units,
            "areas": [a["utility"] for a in areas],
            "areaNames": {a["utility"]: {"en": a["name_en"], "ja": a["name_ja"]} for a in areas},
            "serviceAreasHref": with_year(f"/v1/service-areas/{href}"),
            "opening": self.opening(run, as_of, view),
            "legendScale": float(scale),
            "asOf": as_of,
            # The build's fiscal year from the calendar (dt/core/fiscal_calendar.py): the page's hour axis, never a constant of its own.
            "year": {
                "fiscalYear": fiscal_year,
                "start": fiscal_year_start(fiscal_year).date().isoformat(),
                "hours": fiscal_year_hours(fiscal_year),
            },
        }
        if internal:
            out["runId"] = run
        return out

    def opening_finding(
        self, run_id: str | None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """GET /v1/findings/opening: the same opening finding the bundle carries, alone. None for an unknown run."""
        run = self.run(run_id, view)
        if run is None:
            return None
        info = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        if not info:
            raise RuntimeError(f"build {run} has no build date")
        return self.opening(run, info[0]["built"].isoformat(), view)

    def opening(self, run: str, as_of: str, view: str = disclose.MEMBER) -> dict[str, Any]:
        """The opening finding of the run in the contract's shape (OpeningFinding), from the build's stored body: the member set for the member view, the strict set for the
        internal one. A body with no hour or no station is an incomplete build and fails loudly, because the screens need both to open."""
        table = "pub_internal.finding" if view == disclose.INTERNAL else "pub.finding"
        rows = self.query(
            view,
            f"SELECT body FROM {table} WHERE run_id = %s AND key = 'opening_finding'",  # noqa: S608 (table by view: pub.finding or pub_internal.finding)
            (run,),
        )
        if not rows:
            raise RuntimeError(f"build {run} has no opening finding")
        body = rows[0]["body"]
        if not body.get("hour") or not body.get("station"):
            raise RuntimeError(f"build {run}: the opening finding names no hour or no station")
        out = {
            "areas": [{"area": a["area"], "shareBelowZero": a["share"]} for a in body["areas"]],
            "marginPp": body["margin_pp"],
            "station": {
                "unitKey": body["station"]["key"],
                "net": body["station"]["net_mw"],
                "hour": body["hour"]["index"],
            },
            "hour": {"hour": body["hour"]["index"], "labelKey": body["hour"]["label_key"]},
            "agreed": bool(body["agreed"]),
            "asOf": as_of,
        }
        if view == disclose.INTERNAL:
            out["runId"] = run
        return out

    def headroom_export(
        self, kind: str, lang: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """The rows of the export file: every station that shows a value for `kind` on the map, in the map's order, with the build date and the copy row that is the file's
        caveat. Both views read only schema pub and metadata; the internal view adds the run id when the file is rendered, not here. None for an unknown run or kind or
        a run with no value; a run that has values and no file note in the copy is an incomplete build and fails loudly. A file not in English also carries `words`, the
        copy rows that say its area, kind and basis values in its language (export.word_keys); a value without one fails loudly too."""
        run = self.run(run_id, view)
        if run is None or kind not in export.KINDS or lang not in export.LANGS:
            return None
        table, flags = HEADROOM_SQL[kind]
        rows = self.query(
            view,
            f"SELECT s.station_key, s.utility, s.name, h.operating_capacity_mw, h.operating_capacity_source, h.reached90, h.long_feeder_likely, h.as_of, h.claim_id, f.basis "  # noqa: S608 (table and filter from HEADROOM_SQL)
            f"FROM pub.station s JOIN {table} h ON h.run_id = s.run_id AND h.station_key = s.station_key {flags} "
            f"LEFT JOIN pub.headroom_flags f ON f.run_id = s.run_id AND f.station_key = s.station_key AND f.kind = %s "
            f'WHERE s.run_id = %s AND h.reached90 IS NOT NULL ORDER BY s.utility COLLATE "C", s.station_key COLLATE "C"',
            (kind, run),
        )
        if not rows:
            return None
        built = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        key = "headroom." + export.NOTE_ROW[view == disclose.INTERNAL]
        note = self.query(
            view,
            "SELECT text FROM pub.product_copy WHERE run_id = %s AND key = %s AND lang = %s",
            (run, key, lang),
        )
        if not built or not note:
            raise RuntimeError(
                f"build {run} has no build date or no copy row {key!r} ({lang}): the export file cannot carry its caveat"
            )
        words = None
        if lang != "en":
            keys = export.word_keys(kind, rows)
            texts = self.copy_rows(run, set(keys.values()), view)
            missing = sorted({k for k in keys.values() if lang not in texts.get(k, {})})
            if missing:
                raise RuntimeError(
                    f"build {run} has no copy row {missing} ({lang}): the export file cannot say its values in that language"
                )
            words = {cv: texts[k][lang] for cv, k in keys.items()}
        return {
            "words": words,
            "kind": kind,
            "runId": run,
            "built": built[0]["built"].isoformat(),
            "asOf": max(r["as_of"] for r in rows).isoformat(),
            "note": note[0]["text"],
            "rows": rows,
        }

    # ---- the member series export (dt/api/series_export.py) -----------------------------------------------------------------------------------
    def series_export_stations(
        self, scope: str, target: str, run_id: str | None, view: str = disclose.MEMBER
    ) -> tuple[str, list[Row]] | None:
        """(run, stations) for the series export: every register station of the scope (`station`: one key; `area`: one utility), in key order, with its capacity, whether it
        has a series row and its basis marker (the one the headroom flags carry; None where there is none). Nothing of the validation tier or the engine layer is read: the
        tables are schema pub. None for an unknown run or a scope that names no station."""
        run = self.run(run_id, view)
        if run is None or scope not in series_export.SCOPES:
            return None
        where = SERIES_SCOPE_WHERE[scope]
        rows = self.query(
            view,
            "SELECT s.station_key, s.operating_capacity_mw, (q.station_key IS NOT NULL) AS has_series, f.basis "  # noqa: S608 (filter from SERIES_SCOPE_WHERE)
            "FROM pub.station s LEFT JOIN pub.station_series q ON q.run_id = s.run_id AND q.station_key = s.station_key "
            "LEFT JOIN (SELECT DISTINCT ON (station_key) station_key, basis FROM pub.headroom_flags WHERE run_id = %s ORDER BY station_key, kind) f "
            f'ON f.station_key = s.station_key WHERE s.run_id = %s AND {where} ORDER BY s.station_key COLLATE "C"',
            (run, run, target),
        )
        return (run, rows) if rows else None

    def series_export_arrays(
        self,
        run: str,
        keys: Iterable[str],
        view: str = disclose.MEMBER,
        stored: Sequence[str] = ("net", "gross", "pv"),
    ) -> dict[str, dict[str, np.ndarray]]:
        """{key: {net, gross, pv}} as float32 arrays of the run's hours in MW for the keys asked (NaN where an hour holds no value). A series of any other length fails loudly.
        `stored` narrows the read to some of the stored columns (the values of SERIES_COLUMN); a key with no series row is absent from the answer."""
        if not stored or any(name not in SERIES_COLUMN.values() for name in stored):
            raise ValueError(f"stored columns must be among {sorted(SERIES_COLUMN.values())}")
        out: dict[Any, Any] = {}
        columns = ", ".join(stored)
        hours = self.hours(run, view)
        for r in self.query(
            view,
            f'SELECT station_key, {columns} FROM pub.station_series WHERE run_id = %s AND station_key = ANY(%s) ORDER BY station_key COLLATE "C"',  # noqa: S608 (columns checked against SERIES_COLUMN)
            (run, list(keys)),
        ):
            out[r["station_key"]] = {}
            for name in stored:
                values = np.frombuffer(bytes(r[name]), dtype="<f2").astype(np.float32)
                if values.shape != (hours,):
                    raise RuntimeError(
                        f"build {run}: the {name} series of {r['station_key']} holds {values.shape[0]} values, expected {hours}"
                    )
                out[r["station_key"]][name] = values
        return out

    def series_export_copy(
        self, run: str, lang: str, view: str = disclose.MEMBER
    ) -> tuple[dict[str, str], str]:
        """({row: text}, build date) for the file header: the PM's rows of workbench.md and the build date. A run without one of them is an incomplete build and fails loudly."""
        keys = [f"{series_export.COPY_STEM}.{row}" for row in series_export.COPY_ROWS]
        rows = self.query(
            view,
            "SELECT key, text FROM pub.product_copy WHERE run_id = %s AND lang = %s AND key = ANY(%s)",
            (run, lang, keys),
        )
        copy = {r["key"].partition(".")[2]: r["text"] for r in rows}
        built = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        missing = [row for row in series_export.COPY_ROWS if row not in copy]
        if missing or not built:
            raise RuntimeError(
                f"build {run} has no build date or no copy row {missing} ({lang}): the series export cannot carry its header"
            )
        return copy, built[0]["built"].isoformat()

    # ---- the dataset files (dt/api/dataset_export.py): reads of a sealed run, schema pub and metadata only ------------------------------------
    def dataset_stations(self, run: str, view: str = disclose.MEMBER) -> list[Row]:
        """[{station_key, utility}] for every register station of the run, in the register's fixed order (the area's place in the area list, then the key)."""
        return self.query(
            view,
            "SELECT s.station_key, s.utility FROM pub.station s JOIN pub.area ar ON ar.run_id = s.run_id AND ar.utility = s.utility "
            'WHERE s.run_id = %s ORDER BY ar.north_south, s.station_key COLLATE "C"',
            (run,),
        )

    def dataset_table(
        self,
        run: str,
        table: str,
        sources: Sequence[str],
        order_by: Sequence[str],
        view: str = disclose.MEMBER,
    ) -> list[Row]:
        """The rows of one pub table for the run: the columns `sources`, ordered by `order_by`. Every name was checked as a plain identifier by
        dt/api/datasets.py and the schema is fixed to pub, which both views may read."""
        names = (table, *sources, *order_by)
        if not all(isinstance(n, str) and n.isidentifier() and n.isascii() for n in names):
            raise ValueError("a dataset table read names plain identifiers only")
        columns = ", ".join(f"t.{c}" for c in sources)
        order = ", ".join(f't.{c}::text COLLATE "C"' for c in order_by)
        return self.query(
            view,
            f"SELECT {columns} FROM pub.{table} t WHERE t.run_id = %s ORDER BY {order}",  # noqa: S608 (identifiers from the dbt definition, checked plain; schema fixed to pub)
            (run,),
        )

    def built_on(self, run: str, view: str = disclose.MEMBER) -> str | None:
        """The run's build date in Japan time, as an ISO date, or None when the run records none."""
        rows = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        return rows[0]["built"].isoformat() if rows else None

    def copy_rows(
        self, run: str, keys: Iterable[str], view: str = disclose.MEMBER
    ) -> dict[str, dict[str, str]]:
        """{key: {lang: text}} for the copy rows asked (`stem.row` keys), as the run's load holds them; a key the run lacks is absent."""
        out: dict[Any, Any] = {}
        for r in self.query(
            view,
            "SELECT key, lang, text FROM pub.product_copy WHERE run_id = %s AND key = ANY(%s)",
            (run, list(keys)),
        ):
            out.setdefault(r["key"], {})[r["lang"]] = r["text"]
        return out

    # ---- the member station-list export (dt/api/station_list_export.py) ----------------------------------------------------------------------
    def station_list(
        self,
        scope: str,
        target: str | None,
        units: Sequence[int] | None,
        build: str | None,
        geometry: bool,
        view: str = disclose.MEMBER,
        keys: Sequence[str] = (),
    ) -> dict[str, Any] | str | None:
        """The rows of the station-list export for one scope, in the register's fixed order (the area's place in the area list, then the register key), or a word:
        None for an unknown run or a scope that names no station; "stale" for a list whose build hash is not the run's; "bad" for unit indexes the run does not hold.
        {run, built, rows}: a row is the grid's columns, the member-safe reason inputs, whether it is counted (`rank_eligible_member`, the ranked read of a
        scenario run's stations, #1940) and, when `geometry`, the service area. Tables are schema pub only.
        The scope "keys" is the register keys `keys` (a scenario result's stations, dt/api/scenario_export.py); no URL names it."""
        run = self.run(None, view)
        if run is None or scope not in (*station_list_export.SCOPES, "keys"):
            return None
        if scope == "list" and self.area_hash_of(run, view) != build:
            return "stale"
        where, params = {
            "list": ("g.frame_col = ANY(%s)", [list(units or [])]),
            "area": ("s.utility = %s", [target]),
            "station": ("s.station_key = %s", [target]),
            "keys": ("s.station_key = ANY(%s)", [list(keys)]),
        }[scope]
        extra = ", g.geometry, g.label_lon, g.label_lat" if geometry else ""
        rows = self.query(
            view,
            "SELECT s.station_key, s.utility, s.name, s.municipality, s.operating_capacity_mw, lo.reached90 AS load_mw, re.reached90 AS generation_mw, "  # noqa: S608 (filter from the scope dict; geometry columns are a literal)
            f"re.member_reason, f.reason AS flag_reason, s.rank_eligible_member{extra} "
            "FROM pub.station s JOIN pub.area ar ON ar.run_id = s.run_id AND ar.utility = s.utility "
            "LEFT JOIN pub.service_area g ON g.run_id = s.run_id AND g.station_key = s.station_key "
            "LEFT JOIN pub.headroom_load lo ON lo.run_id = s.run_id AND lo.station_key = s.station_key "
            "LEFT JOIN pub.station_headroom re ON re.run_id = s.run_id AND re.station_key = s.station_key AND re.kind = 'reverse' "
            "LEFT JOIN pub.headroom_flags f ON f.run_id = s.run_id AND f.station_key = s.station_key AND f.kind = 'reverse' "
            f'WHERE s.run_id = %s AND {where} ORDER BY ar.north_south, s.station_key COLLATE "C"',
            [run] + params,  # type: ignore[operator]  # params is a list in every scope
        )
        if not rows:
            return None
        if scope == "list" and len(rows) != len(units):  # type: ignore[arg-type]  # the list scope always has units (the route refuses one without)
            return "bad"
        built = self.query(
            view,
            "SELECT (built_at AT TIME ZONE 'Asia/Tokyo')::date AS built FROM metadata.build_info WHERE run_id = %s",
            (run,),
        )
        if not built:
            raise station_list_export.NoBuildDate(
                f"build {run} has no build date: the station list cannot carry one"
            )
        return {"run": run, "built": built[0]["built"].isoformat(), "rows": rows}

    def station_list_copy(
        self, run: str, lang: str, view: str = disclose.MEMBER
    ) -> tuple[dict[str, str], float]:
        """({row: text}, share) for the file header and the rows' sentences: the PM's Export file rows, headroom's caveat rows and the share of hours from the key numbers.
        A run without one of them is an incomplete build and fails loudly (the route answers 503)."""
        wanted = [f"{station_list_export.COPY_STEM}.{r}" for r in station_list_export.COPY_ROWS] + [
            f"headroom.{r}" for r in station_list_export.HEADROOM_ROWS
        ]
        found = {
            r["key"].partition(".")[2]: r["text"]
            for r in self.query(
                view,
                "SELECT key, text FROM pub.product_copy WHERE run_id = %s AND lang = %s AND key = ANY(%s)",
                (run, lang, wanted),
            )
        }
        numbers = self.key_numbers(run, view)
        share = ((numbers or {}).get("values") or {}).get("headroom", {}).get("share_of_hours")
        missing = [
            r
            for r in station_list_export.COPY_ROWS + station_list_export.HEADROOM_ROWS
            if r not in found
        ]
        if missing or share is None:
            raise RuntimeError(
                f"build {run} lacks copy rows {missing} ({lang}) or the headroom share of hours: the station list cannot carry its header"
            )
        return found, share

    # ---- the member frame file --------------------------------------------------------------------------------------------------------------
    FRAME_DEFINITIONS = (
        "frames_sha256",
    )  # the net frame's; a run is ready on this (a pv or demand frame is optional)
    FRAME_VARIABLES = (
        "net",
        "pv",
        "demand",
    )  # the frames pub.frames may hold; the loader writes one row per run and variable

    def frames_info(
        self, run_id: str | None = None, view: str = disclose.MEMBER, variable: str = "net"
    ) -> tuple[dict[str, Any], str] | None:
        """(body, sha256) for GET /v1/frames/columns: the column order and what a client needs to read the frame file by range, or None when the run has no frame.
        The frame is the same for both views (pub.frames is member-safe). A build whose frame length
        is not hours x columns x 2, or that lacks one of its definitions, fails loudly. `variable` is net, pv or demand; a run that holds no frame of it answers None."""
        run = self.run(run_id, view)
        if run is None or variable not in self.FRAME_VARIABLES:
            return None
        rows = self.query(
            view,
            "SELECT column_order, length(frame) AS size FROM pub.frames WHERE run_id = %s AND variable = %s",
            (run, variable),
        )
        if not rows:
            return None
        columns, size = list(rows[0]["column_order"]), int(rows[0]["size"])
        hours = self.hours(run, view)
        if size != hours * len(columns) * 2:
            raise RuntimeError(
                f"build {run} has a frame of {size} bytes for {len(columns)} columns: expected {hours * len(columns) * 2}"
            )
        wanted = (
            self.FRAME_DEFINITIONS if variable == "net" else (f"frames_{variable}_sha256",)
        )  # each variable has its own hash
        defs = {
            r["name"]: r["value"]
            for r in self.query(
                view,
                "SELECT name, value FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s)",
                (run, list(wanted)),
            )
        }
        lacking = [n for n in wanted if n not in defs]
        if lacking:
            raise RuntimeError(f"build {run} has a frame but records no {', '.join(lacking)}")
        body = {
            "runId": run,
            "columns": columns,
            "hours": hours,
            "bytesPerHour": len(columns) * 2,
            "bytes": size,
        }
        return body, defs[wanted[0]]

    # ---- the lenses: municipality and prefecture (migrate_pub_009, dt/publish/lens.py) ---------------------------------------------------------
    LENSES = ("municipality", "prefecture")
    LENS_RESIDUAL = (
        "lens_residual_stations",
        "lens_unserved_stations",
        "lens_coverage_min_share",
        "lens_inputs_sha256",
    )

    def lens_info(
        self, lens: str, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> tuple[dict[str, Any], str] | None:
        """(body, sha) for GET /v1/lens/{lens}: the units in column order (public name, prefecture, grain, coverage, label point), the residual line of the whole lens and the coverage
        level, or None when the run holds no such lens. A lens value is an allocation of station values by public weights: the body says so and carries numbers, never wording of a claim.
        The sha covers the three frames and the inputs, so a cached copy is valid for exactly the values it names."""
        run = self.run(run_id, view)
        if run is None or lens not in self.LENSES:
            return None
        units = self.query(
            view,
            "SELECT unit_index, unit_key, name_ja, parent, grain, coverage_demand, coverage_pv, centre_lon, centre_lat, geometry IS NOT NULL AS has_polygon FROM pub.lens_unit WHERE run_id = %s AND lens = %s ORDER BY unit_index",
            (run, lens),
        )
        if not units:
            return None
        if [int(u["unit_index"]) for u in units] != list(range(len(units))):
            raise RuntimeError(
                f"build {run}: the {lens} lens units are not indexed 0..{len(units) - 1}"
            )
        want = (
            [f"lens_{lens}_{v}_sha256" for v in ("net", "pv", "demand")]
            + list(self.LENS_RESIDUAL)
            + [f"lens_residual_energy_mwh_{v}" for v in ("net", "pv", "demand")]
            + [f"lens_unserved_weight_share_{v}" for v in ("pv", "demand")]
        )
        defs = {
            r["name"]: r["value"]
            for r in self.query(
                view,
                "SELECT name, value FROM metadata.build_definition WHERE run_id = %s AND name = ANY(%s)",
                (run, list(want)),
            )
        }
        lacking = [n for n in want if n not in defs]
        if lacking:
            raise RuntimeError(f"build {run} has a {lens} lens but records no {', '.join(lacking)}")
        body = {
            "runId": run,
            "lens": lens,
            "kind": "allocation",
            "hours": self.hours(run, view),
            "variables": ["net", "pv", "demand"],
            "coverageMinShare": float(defs["lens_coverage_min_share"]),
            "residual": {
                "stations": int(defs["lens_residual_stations"]),
                "energyMwh": {
                    v: float(defs[f"lens_residual_energy_mwh_{v}"]) for v in ("net", "pv", "demand")
                },
                "unservedStations": int(defs["lens_unserved_stations"]),
                "unservedWeightShare": {
                    v: float(defs[f"lens_unserved_weight_share_{v}"]) for v in ("pv", "demand")
                },
            },
            "units": [
                {
                    "i": int(u["unit_index"]),
                    "key": u["unit_key"],
                    "nameJa": u["name_ja"],
                    "parent": u["parent"],
                    "grain": u["grain"],
                    "coverage": {"demand": u["coverage_demand"], "pv": u["coverage_pv"]},
                    "centre": None
                    if u["centre_lon"] is None
                    else [u["centre_lon"], u["centre_lat"]],
                    "hasPolygon": bool(u["has_polygon"]),
                }
                for u in units
            ],
        }
        joined = (
            "".join(defs[f"lens_{lens}_{v}_sha256"] for v in ("net", "pv", "demand"))
            + defs["lens_inputs_sha256"]
        )
        return body, hashlib.sha256(joined.encode("ascii")).hexdigest()[:16]

    def files(
        self, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> dict[str, Any] | None:
        """The stored data files a member can download, for GET /v1/files: {runId, builtAt, files}, or None when there is no run. A file is a code and its measures, never wording: `id` keys
        the copy, `grain` is a code of dt.core.disclosure_rules.GRAINS, `covers` is register, municipality or prefecture, the period is the fiscal year in ISO dates, and `bytes` and
        `sha256` come from the build record. A file generated for each request (the two exports) is not stored and is not listed. A frame or lens frame the run does not hold is not listed."""
        run = self.run(run_id, view)
        if run is None:
            return None
        built = self.query(
            view, "SELECT built_at FROM metadata.build_info WHERE run_id = %s", (run,)
        )
        if not built:
            return None
        fiscal_year = self.fiscal_year(run, view)
        first, last = f"{fiscal_year}-04-01", f"{fiscal_year + 1}-03-31"
        out: list[dict[str, Any]] = []

        def add(
            file_id: str, grain: str, covers: str, variable: str, href: str, size: int, sha: str
        ) -> None:
            out.append(
                {
                    "id": file_id,
                    "grain": grain,
                    "covers": covers,
                    "variable": variable,
                    "periodStart": first,
                    "periodEnd": last,
                    "bytes": size,
                    "sha256": sha,
                    "href": href,
                }
            )

        for variable in self.FRAME_VARIABLES:
            got = self.frames_info(run, view, variable)
            if got is not None:
                body, sha = got
                add(
                    f"frames_{variable}",
                    "station_hourly",
                    "register",
                    variable,
                    with_year(f"/v1/frames/file?variable={variable}"),
                    body["bytes"],
                    sha,
                )
        for lens in self.LENSES:
            for variable in self.FRAME_VARIABLES:
                recorded = self.query(
                    view,
                    "SELECT value FROM metadata.build_definition WHERE run_id = %s AND name = %s",
                    (run, f"lens_{lens}_{variable}_sha256"),
                )
                if not recorded:
                    # Not listed: an entry without a hash is not a file a member can check, and the frame route still stops on it. A stored frame with no hash is a broken build, so it is logged; a frame the run never held is normal and stays quiet.
                    if self.query(
                        view,
                        "SELECT 1 AS held FROM pub.lens_frame WHERE run_id = %s AND lens = %s AND variable = %s",
                        (run, lens, variable),
                    ):
                        logging.getLogger(__name__).warning(
                            "build %s holds a %s %s frame but records no hash of it; GET /v1/files leaves it out",
                            run,
                            lens,
                            variable,
                        )
                    continue
                got = self.lens_frame_info(lens, variable, run, view)
                if got is not None:
                    info, _ = got
                    full = recorded[0]["value"]
                    add(
                        f"lens_{lens}_{variable}",
                        "area_hourly",
                        lens,
                        variable,
                        with_year(f"/v1/lens/{lens}/frame?variable={variable}"),
                        info["bytes"],
                        full,
                    )
        return {"runId": run, "builtAt": built[0]["built_at"].isoformat(), "files": out}

    def lens_polygons(
        self, lens: str, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> tuple[dict[str, Any], str] | None:
        """(FeatureCollection, content hash) for GET /v1/lens/{lens}/geometry, or None. A unit with no polygon is not a feature."""
        run = self.run(run_id, view)
        if run is None or lens not in self.LENSES:
            return None
        rows = self.query(
            view,
            "SELECT unit_index, geometry FROM pub.lens_unit WHERE run_id = %s AND lens = %s ORDER BY unit_index",
            (run, lens),
        )
        if not rows:
            return None
        body = lens_geometry.collection(
            [{"unit_index": int(r["unit_index"]), "geometry": r["geometry"]} for r in rows], {}
        )
        return body, lens_geometry.content_hash(body)

    def lens_frame_info(
        self, lens: str, variable: str, run_id: str | None = None, view: str = disclose.MEMBER
    ) -> tuple[dict[str, Any], str] | None:
        """(info, sha) for the frame file of a lens and variable: its size and the number of units, or None. The frame is hours x units x 2 bytes, hour-major."""
        run = self.run(run_id, view)
        if run is None or lens not in self.LENSES or variable not in self.FRAME_VARIABLES:
            return None
        n = self.query(
            view,
            "SELECT count(*) AS n FROM pub.lens_unit WHERE run_id = %s AND lens = %s",
            (run, lens),
        )
        rows = self.query(
            view,
            "SELECT length(frame) AS size FROM pub.lens_frame WHERE run_id = %s AND lens = %s AND variable = %s",
            (run, lens, variable),
        )
        if not rows or not n or not int(n[0]["n"]):
            return None
        units, size = int(n[0]["n"]), int(rows[0]["size"])
        hours = self.hours(run, view)
        if size != hours * units * 2:
            raise RuntimeError(
                f"build {run}: the {lens} {variable} frame is {size} bytes for {units} units, expected {hours * units * 2}"
            )
        sha = self.query(
            view,
            "SELECT value FROM metadata.build_definition WHERE run_id = %s AND name = %s",
            (run, f"lens_{lens}_{variable}_sha256"),
        )
        if not sha:
            raise RuntimeError(
                f"build {run} has a {lens} {variable} frame but records no hash of it"
            )
        return {
            "runId": run,
            "lens": lens,
            "variable": variable,
            "units": units,
            "hours": hours,
            "bytesPerHour": units * 2,
            "bytes": size,
        }, sha[0]["value"][:16]

    def lens_frame_bytes(
        self, run: str, lens: str, variable: str, first: int, last: int, view: str = disclose.MEMBER
    ) -> bytes:
        rows = self.query(
            view,
            "SELECT substring(frame FROM %s FOR %s) AS part FROM pub.lens_frame WHERE run_id = %s AND lens = %s AND variable = %s",
            (first + 1, last - first + 1, run, lens, variable),
        )
        if not rows or rows[0]["part"] is None or len(bytes(rows[0]["part"])) != last - first + 1:
            raise RuntimeError(
                f"build {run}: the {lens} {variable} frame range {first}-{last} could not be read"
            )
        return bytes(rows[0]["part"])

    def frame_bytes(
        self, run: str, first: int, last: int, view: str = disclose.MEMBER, variable: str = "net"
    ) -> bytes:
        """The bytes first..last (inclusive, zero-based) of the run's frame file, read in the database (substring of an external bytea). A request with no Range, or a HEAD (served as GET with the body dropped), asks for 0..size-1 and so reads the whole
        file (about 100 MB); the range request is the intended use."""
        rows = self.query(
            view,
            "SELECT substring(frame FROM %s FOR %s) AS part FROM pub.frames WHERE run_id = %s AND variable = %s",
            (first + 1, last - first + 1, run, variable),
        )
        if not rows or rows[0]["part"] is None or len(bytes(rows[0]["part"])) != last - first + 1:
            raise RuntimeError(f"build {run}: the frame range {first}-{last} could not be read")
        return bytes(rows[0]["part"])
