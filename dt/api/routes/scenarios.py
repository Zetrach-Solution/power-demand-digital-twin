"""The scenario runs (decision 0081 points 3, 5.3 and 6), the Async Request-Reply pattern: a member submits a scenario spec (POST /v1/scenarios/runs,
202 with the status route in `Location`), reads the status of their own organisation's run (GET /v1/scenarios/runs/{run_id}) and, once it has
succeeded, its KPIs (GET /v1/scenarios/runs/{run_id}/kpis; 409 `not_ready` before) and the same result as a file (GET .../export, CSV or GeoJSON, #1467),
and one station's hourly delta (GET .../stations/{key}/hourly, #1564, from scenario.scenario_result_hourly), and every served station's hours as one
CSV file (GET .../hourly/export, #1650). A multi-site screening's stations, counted first and ordered by a constraint KPI, are GET .../stations (#1940).
A member finds their own runs again in GET /v1/scenarios/runs (#1478): the token's subject's runs, newest first, in pages with an opaque page token.
A member names a run of their own with PATCH /v1/scenarios/runs/{run_id} (#1727): its display_name, never part of the spec or its hash; and cancels
one still queued or running with POST /v1/scenarios/runs/{run_id}:cancel (#2189), which frees its quota slot and stops its DAG run.

The submit validates the body with `pddt_scenarios.spec.ScenarioSpec` (its bounds and its cost cap; 422 otherwise), then, in one transaction of the
caller's organisation, reuses that organisation's open run of the same spec hash, or its succeeded one on the newest sealed build (#1742), or inserts a
queued one, and triggers `scenario_run` in
Airflow for a queued run (dt/api/dag_runs.py; the DAG run id is the run's own, so a retry never starts a second one). Every submit that reaches the
route is a line of the disclosure audit (`dt.disclosure.record_write`), refused ones included. Without a kept audit location or the Airflow settings
it answers 503 and writes nothing. Only the spec model enters this API: the engine, the lake and the tracking never do (decision 0081 point 5.2).
The base case a spec names comes from GET /v1/scenarios/base-case: the model of the newest sealed build, parsed by the spec module's `model_name_of`.

The submit is the API's one resource-demanding write (ASVS 5.0 V15.1.3). Its defences, outermost first: the gateway's write zone rate limit; the
byte bound read on the wire (dt/api/body.py, `read_bounded` with `SPEC_JSON_BYTES_MAX`: a `Content-Length` over it, or the first chunk past it, is
the 422 with no more read, and the body is never buffered whole); the model's bounds and cost cap (`pddt_scenarios.limits`); the organisation's
quota of open runs (429); and the asynchronous run, so the request itself only validates, inserts and triggers.

The organisation is the one the verified token names (dt/api/tokens.py, `organisation_from_claims`), never a header, a parameter or the path. The
store (dt/api/store.py, `ScenarioRuns`) reads as pub_scenario_w with the organisation set for the transaction, and the database's row-level security
is the only filter: no organisation `WHERE` is written here. So another organisation's run, an unknown run and a run id that is not a UUID read alike,
and answer the one 404. The KPIs are the table scenario.scenario_result_kpi, which the DAG scenario_run's dbt step serves from the Iceberg tables
(decision 0081 point 2) before the run succeeds; this API reads no Iceberg.

The store is made on the route's first request, not at start, so a deployment without PGDT_PUB_DSN_SCENARIO serves every other route as before; this
one answers 503 until the store can be made and used.
"""

import base64
import datetime
import hashlib
import json
import logging
import re
import threading
import unicodedata
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from dt import disclosure
from dt.api import app as api
from dt.api import scenario_export
from dt.api.body import UNSUPPORTED, UnsupportedMediaType, loads_unique, read_bounded
from dt.api.scenario_export import same_base_case
from dt.api.store import NOT_CANCELLABLE, NOT_OWNER, QuotaSpent
from pddt_scenarios.base_case import OPERATING_MARGIN
from pddt_scenarios.spec import (
    PUBLISHED_WEATHER_YEAR,
    SPEC_JSON_BYTES_MAX,
    ScenarioSpec,
    canonical_json,
    model_name_of,
    run_cost,
    spec_hash,
)

RUN_FIELDS = ("run_id", "status", "spec_hash", "created_at", "updated_at")
NO_ORGANISATION = {
    "code": "refused",
    "message": "the token names no single organisation",
    "refusedBy": "organisation",
}
NOT_FOUND = {"code": "not-found", "message": "not found"}
UNAVAILABLE = {"code": "unavailable", "message": "unavailable"}
INVALID = {"code": "invalid", "message": "the body is not a valid scenario spec"}
# the submit's 422 (#1911): INVALID as an RFC 9457 problem (api.problem), with one RFC 6901 pointer into the body per error, at most ERRORS_MAX of them
PROBLEM_TITLE = "Unprocessable Content"
PROBLEM = {
    **INVALID,
    "type": "about:blank",
    "title": PROBLEM_TITLE,
    "status": 422,
}  # its members but the errors, as the tests hold the answer to
ERRORS_MAX = 20
OVER_THE_BOUND = "the body is over the spec's byte bound (SPEC_JSON_BYTES_MAX)"
REPEATED = "a member name is repeated (I-JSON, RFC 7493)"
# pydantic error types whose message names a submitted value: their detail is fixed here
FIXED_DETAIL = {"union_tag_invalid": "the tag is not one of the expected ones"}
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
QUOTA = {"code": "quota", "message": "the organisation has its quota of runs queued or running"}
NOT_READY = {"code": "not_ready", "message": "the run has not succeeded; poll its status route"}
DIFFERENT_BASE_CASE = {
    "code": "different_base_case",
    "message": "the runs name different base cases, so they are not set side by side",
}
NOT_SERVED = {
    "code": "not_served",
    "message": "the run's hours are not served: it holds more stations than the serving bound",
}
INVALID_NAME = {"code": "invalid", "message": "the body is not a valid display name"}
# the cancel (#2189): an AIP-136 custom method on the run, beside its GET and PATCH
CANCEL_PATH = "/v1/scenarios/runs/{run_id}:cancel"
NOT_YOURS = {
    "code": "refused",
    "message": "only the member who submitted the run may cancel it",
    "refusedBy": "subject",
}
NOT_CANCELLABLE_ANSWER = {
    "code": "not_cancellable",
    "message": "the run has ended: only a queued or running run is cancelled",
}
# a run's name (#1727): the column's bound, and the rename body's bytes (80 characters of up to 4 bytes, JSON-escaped, with the key)
DISPLAY_NAME_MAX, DISPLAY_NAME_BODY_MAX = 80, 1024
KPI_LIMIT_DEFAULT, KPI_LIMIT_MAX = 1000, 5000  # KPI rows per page
RUNS_PAGE_DEFAULT, RUNS_PAGE_MAX = 20, 100  # a member's runs per page of the list
STATUS_ROUTE = "/api/v1/scenarios/runs/{run_id}"  # as the client sees it: the gateway strips /api
# what the result file reads beside the organisation's rows: the station list's register rows and geometry (PubStore.station_list), the copy rows and the date
EXPORT_READS = [
    "pub.station",
    "pub.area",
    "pub.service_area",
    "pub.headroom_load",
    "pub.station_headroom",
    "pub.headroom_flags",
    "pub.product_copy",
    "metadata.build_info",
]
# what the status and the list read beside the organisation's rows: the newest sealed build and a run's build date (#1742). The write routes read
# the same, but declare no reads: an exposure is one per path (dbt/api_exposures.py), and their GET twins declare them
BASE_READS = ["metadata.build_info", "metadata.build_definition"]
# the ranked read of a run's stations (#1940) reads the result file's register rows (PubStore.station_list) and nothing else of it
STATIONS_READS = [r for r in EXPORT_READS if r != "pub.product_copy"]
# the hourly file reads, beyond them, the served year's net flow and the newest sealed build's base case (the base-case route's seal)
HOURLY_EXPORT_READS = [*EXPORT_READS, "pub.station_series", "metadata.build_definition"]
# every file's header names the register's sources with their vintage (#1897), as GET /v1/register-sources serves them
REGISTER_SOURCES = "dt/api/register_sources.json"
log = logging.getLogger(__name__)


# The curtailment profiles of the hourly route (#1713): a run served before them (#1704) holds null in their columns.
CURTAILED = ("pv_curtailed_kw", "load_curtailed_kw")


def curtailed(rows: list[dict[str, Any]], column: str) -> list[Any] | None:
    """The column's values in hour order, or None when any row holds none: an empty column never becomes zeros."""
    values = [r.get(column) for r in rows]
    return None if any(v is None for v in values) else values


def utc_text(value: Any) -> str:
    """A timestamp as ISO 8601 in UTC, `2026-12-15T01:02:03.000004Z`. A timestamp without a zone is taken as UTC (the column is timestamptz)."""
    if not isinstance(value, datetime.datetime):
        raise TypeError(f"not a timestamp: {type(value).__name__}")
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.UTC)
    return value.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def run_answer(row: dict[str, Any]) -> dict[str, Any]:
    """The five fields of a run's status, and nothing else the row may hold."""
    return {
        "run_id": str(row["run_id"]),
        "status": row["status"],
        "spec_hash": row["spec_hash"],
        "created_at": utc_text(row["created_at"]),
        "updated_at": utc_text(row["updated_at"]),
    }


def run_listed(
    row: dict[str, Any], base: Callable[[dict[str, Any]], dict[str, Any]], own: bool = True
) -> dict[str, Any]:
    """A run as the list and the status route both answer it (#1726, Google AIP-131): its status's five fields, its modifications, its base case,
    the member's name of it, null when none (#1727), whether its base case is still current with the date of the build it read (`base`, #1742),
    and `own`, whether the caller submitted it (#2091): the list and the rename hold the caller's own runs alone; the subject is never served."""
    return {
        **run_answer(row),
        "modifications": modifications_of(row),
        "base_case": base_case_of(row),
        "display_name": row.get("display_name"),
        **base(row),
        "own": own,
    }


def own_run(row: dict[str, Any], subject: Any) -> bool:
    """Whether the run's subject is the token's (#2091): a colleague's run of the organisation is not, and neither is any run when the token names no
    subject."""
    return isinstance(subject, str) and bool(subject) and row.get("subject") == subject


def base_build_of(row: dict[str, Any]) -> str | None:
    """The build the run's base case was read from (`base_build`, recorded by the run DAG's plan step); None before it. Never served."""
    found = row.get("base_build")
    return found if isinstance(found, str) and found else None


def newest_build(store: Any) -> str | None:
    """The newest sealed build's id (`store.version()`, LATEST_RUN), or None when there is none or it cannot be read."""
    try:
        found = store.version().get("buildId")
    except Exception as e:  # a store that cannot be read: the runs are answered, their base case not known to be current
        log.warning("the newest sealed build is unavailable: %s", type(e).__name__)
        return None
    return found if isinstance(found, str) and found else None


def base_states(
    store: Any, rows: list[dict[str, Any]]
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The two base case fields of each of `rows` (#1742): `base_case_current`, true when the run's build is the newest sealed build, false when it is
    another, null when the run records none or the newest cannot be read; and `base_built_on`, the run's build's date (`store.built_on`), read once per
    distinct build of the rows. As `base_case_answer` does, the newest sealed build (LATEST_RUN) is taken to be the one the champion points to. The
    build's id never leaves the server; its date may (ruling of 2026-10-23)."""
    builds = sorted({b for b in map(base_build_of, rows) if b})
    newest = newest_build(store) if builds else None
    dates: dict[str, str | None] = {}
    for b in builds:
        try:
            dates[b] = store.built_on(b)
        except Exception as e:  # as newest_build: no date, never an error
            log.warning("a run's build date is unavailable: %s", type(e).__name__)
            dates[b] = None

    def fields(row: dict[str, Any]) -> dict[str, Any]:
        b = base_build_of(row)
        current = None if b is None or newest is None else b == newest
        return {"base_case_current": current, "base_built_on": dates.get(b) if b else None}

    return fields


def refused(request: Request, status: int, content: dict[str, Any], word: str) -> JSONResponse:
    """A denial answered as before, its word (a key of dt.api.app.REFUSALS) named for the access log's row (ASVS 5.0 V16.3.2)."""
    request.scope["refusal"] = word
    return JSONResponse(status_code=status, content=content)


def spec_refused(request: Request, errors: list[dict[str, str]]) -> JSONResponse:
    """The submit's 422: INVALID's code and message as an RFC 9457 problem with its `errors` extension, at most ERRORS_MAX of them."""
    return api.problem(request, 422, PROBLEM_TITLE, INVALID, "body-invalid", errors[:ERRORS_MAX])


def unsupported(request: Request) -> JSONResponse:
    """A write's 415, its body never read (dt/api/body.py): the RFC 9457 problem, logged unsupported-media-type."""
    return api.problem(
        request, 415, "Unsupported Media Type", UNSUPPORTED, "unsupported-media-type"
    )


def json_pointer(loc: tuple[Any, ...], body: Any) -> str:
    """An RFC 6901 pointer into the request body from pydantic's `loc`. `loc` is walked along the body: a segment that is not a member or an index
    there (a union member's tag, a dict key's `[key]` marker) is not a place in the body and is dropped, but a last member a dict lacks (missing)."""
    parts, node = [], body
    for i, seg in enumerate(loc):
        if isinstance(node, list) and isinstance(seg, int) and 0 <= seg < len(node):
            node = node[seg]
        elif isinstance(node, dict) and isinstance(seg, str) and seg in node:
            node = node[seg]
        elif not (isinstance(node, dict) and isinstance(seg, str) and i == len(loc) - 1):
            continue
        parts.append(str(seg).replace("~", "~0").replace("/", "~1"))
    return "".join("/" + p for p in parts)


def validation_errors(error: ValidationError, raw: bytes) -> list[dict[str, str]]:
    """The first ERRORS_MAX of pydantic's errors as {pointer, detail}: the detail its `msg`, never its `input` or `ctx`. A message pydantic writes
    with a submitted value in it (FIXED_DETAIL) is replaced, and a quoted text in one of the spec's own messages (`value_error`, a `repr`) is cut."""
    found = error.errors(include_url=False, include_input=False, include_context=False)[:ERRORS_MAX]
    body = None
    if any(e["loc"] for e in found):  # the body is JSON once pydantic placed an error in it
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            body = None
    return [{"pointer": json_pointer(e["loc"], body), "detail": detail_of(e)} for e in found]


def detail_of(error: Any) -> str:
    if error["type"] in FIXED_DETAIL:
        return FIXED_DETAIL[error["type"]]
    msg = str(error["msg"])
    return QUOTED.sub("'…'", msg) if error["type"] == "value_error" else msg


def run_not_found(request: Request) -> JSONResponse:
    """The one 404 for a run id the caller's organisation does not hold. Row-level security reads an unknown run and another organisation's alike,
    and so does the access log: the store is never asked which it was."""
    return refused(request, 404, NOT_FOUND, "run-not-found")


def base_case_answer(store: Any) -> dict[str, Any] | None:
    """The base case a member's spec names: the registered model of the newest sealed build, its champion alias and the published weather year;
    None when no sealed build names a registry version. The build's version is read here and never leaves the server (ruling of 2026-10-23)."""
    found = store.version().get("estimateVersion")
    name = model_name_of(found) if isinstance(found, str) else None
    if name is None:
        return None
    return {"model_name": name, "alias": "champion", "weather_year": PUBLISHED_WEATHER_YEAR}


def add_routes(
    router: APIRouter,
    scenario_runs: Callable[[], Any] | None,
    dag_runs: Any = None,
    store: Any = None,
) -> None:
    made: list[Any] = []
    lock = threading.Lock()

    def runs() -> Any:
        with lock:
            if not made:
                if scenario_runs is None:
                    raise RuntimeError("no scenario store is configured")
                made.append(scenario_runs())
            return made[0]

    @router.get(
        "/v1/scenarios/base-case",
        **api.route("area_hourly", ["metadata.build_info", "metadata.build_definition"]),
    )  # a model name and a year, no station data: the coarsest grain; the seal is in build_definition
    def scenario_base_case(request: Request) -> Any:
        """The base case of a member's scenario spec: {model_name, alias, weather_year}, the registered model of the newest sealed build under its
        champion alias, and the published weather year; never the build's version. 403 when the token names no single organisation, 503 when no
        sealed build names a registry version or the store cannot be read."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        try:
            answer = base_case_answer(store)
        except Exception as e:  # no store, a database that cannot be reached: this route is unavailable, the rest of the API is not
            log.warning("the scenario base case is unavailable: %s", type(e).__name__)
            answer = None
        if answer is None:
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        return answer

    @router.post(
        "/v1/scenarios/runs",
        status_code=202,
        **api.route("area_hourly", [], organisation_writes=["scenario.scenario_run"]),
    )  # the answer carries no station data: the coarsest grain, as the status route
    async def submit_scenario_run(request: Request) -> Any:
        """Submit a scenario spec as a run of the caller's organisation: 202 with `Location`, the run's status route, and {run_id, status, spec_hash}.
        The same spec again answers its open or succeeded run. 403 when the token names no single organisation, 422 for a body that is not a valid
        spec (`spec_refused`: a problem whose `errors` point at the failing fields), 429 over the organisation's quota, 503 when the audit location, the Airflow settings, the store or the trigger is unavailable."""
        organisation, subject = request.scope.get("organisation"), request.scope.get("subject")

        def audit(decision: str, digest: str | None = None, run_id: str | None = None) -> None:
            disclosure.record_write(
                subject=subject,
                organisation=organisation,
                spec_hash=digest,
                decision=decision,
                run_id=run_id,
            )

        if disclosure.audit_problem() is not None:  # no line can be kept: nothing is written
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if not isinstance(organisation, str) or not organisation:
            audit("no-organisation")
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        try:
            raw = await read_bounded(
                request, SPEC_JSON_BYTES_MAX, api.WRITE_MEDIA_TYPES[("POST", "/v1/scenarios/runs")]
            )
        except UnsupportedMediaType:
            audit("invalid")
            return unsupported(request)
        try:
            if raw is None:
                raise ValueError(OVER_THE_BOUND)
            # strict: types match the published schema exactly; then a repeated name, checked only on a body pydantic has bounded in depth
            spec = ScenarioSpec.model_validate_json(raw, strict=True)
            loads_unique(raw)
        except ValidationError as e:
            audit("invalid")
            return spec_refused(request, validation_errors(e, raw or b""))
        except ValueError:  # over the bound, or a repeated member name (a body that is not JSON is pydantic's json_invalid)
            audit("invalid")
            detail = OVER_THE_BOUND if raw is None else REPEATED
            return spec_refused(request, [{"pointer": "", "detail": detail}])
        digest = spec_hash(spec)
        # refused before the insert, so no run is left that nothing would start
        if dag_runs is None or not dag_runs.configured():
            audit("unavailable", digest)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        modifications = len(spec.modifications)
        stations = run_cost(spec) // modifications if modifications else 0
        # read before the submit's transaction: a succeeded run is reused only on the newest sealed build (#1742), none when it cannot be read
        newest = await run_in_threadpool(newest_build, store)
        try:
            row, inserted = await run_in_threadpool(
                lambda: runs().submit(
                    organisation,
                    subject,
                    digest,
                    canonical_json(spec).decode("utf-8"),
                    stations,
                    modifications,
                    newest,
                )
            )
        except QuotaSpent:
            audit("quota", digest)
            return refused(request, 429, QUOTA, "quota")
        except Exception as e:  # no DSN, a DSN of another role, a database that cannot be reached
            log.warning("the scenario run submit is unavailable: %s", type(e).__name__)
            audit("unavailable", digest)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        run_id = str(row["run_id"])
        # a new run, or one whose trigger failed before: trigger (again); Airflow answers 409 for a DAG run it has
        if row["status"] == "queued":
            try:
                await run_in_threadpool(dag_runs.trigger, run_id)
            except Exception as e:  # the row stays queued; a re-submit of the same spec tries again
                log.warning("the scenario run trigger failed: %s", type(e).__name__)
                audit("unavailable", digest, run_id)
                return JSONResponse(status_code=503, content=UNAVAILABLE)
        audit("accepted" if inserted else "reused", digest, run_id)
        return JSONResponse(
            status_code=202,
            content={"run_id": run_id, "status": row["status"], "spec_hash": row["spec_hash"]},
            headers={"location": STATUS_ROUTE.format(run_id=run_id)},
        )

    @router.get(
        "/v1/scenarios/runs",
        **api.route("area_hourly", BASE_READS, organisation_reads=["scenario.scenario_run"]),
    )  # the status route's rows and the project as entered, no station data: the status route's grain
    def list_scenario_runs(
        request: Request, page_size: str | None = None, page_token: str | None = None
    ) -> Any:  # as text: runs_page reads them, so a bad one is the fixed 400
        """The caller's own runs (the token's subject, within its organisation), newest first, a page at a time: runs, each the status route's five
        fields, the spec's modifications and its base_case, and next_page_token, null on the last page. The status route's 403 and 503; 400 for any other
        parameter, a repeat, a page_size outside 1 to RUNS_PAGE_MAX or a page_token this route did not give."""
        organisation, subject = request.scope.get("organisation"), request.scope.get("subject")
        if (
            not isinstance(organisation, str)
            or not organisation
            or not isinstance(subject, str)
            or not subject
        ):
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        page = runs_page(request.query_params)
        if page is None:
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        size, after = page
        # one more than the page: whether there is a next one; a store that cannot be used is the status route's 503
        try:
            rows = runs().list(organisation, subject, size + 1, after)
        except Exception as e:
            log.warning("the scenario run list is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        more, rows = len(rows) > size, rows[:size]
        # one read of the newest build, and of each distinct build's date, per page
        base = base_states(store, rows)
        return {
            "runs": [run_listed(r, base) for r in rows],
            "next_page_token": page_token_of(rows[-1]) if more else None,
        }

    @router.get(
        "/v1/scenarios/runs/{run_id}",
        **api.route("area_hourly", BASE_READS, organisation_reads=["scenario.scenario_run"]),
    )  # a run as the list names it, the stations its member entered and no station data: the coarsest grain; the audience and an organisation are required
    def scenario_run_status(request: Request, run_id: str) -> Any:
        """One scenario run of the caller's organisation, as the list names it (#1726): run_id, status, spec_hash, created_at, updated_at,
        modifications, base_case, display_name, base_case_current and base_built_on (`base_states`), and own (`own_run`, #2091). 403 when the token names no single organisation;
        the one 404 for another organisation's run, an unknown run and a
        malformed id; 503 when the store cannot be used."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        try:
            row = runs().status(organisation, run_id)
        except Exception as e:  # no DSN, a DSN of another role, a database that cannot be reached: the route is unavailable, the rest of the API is not
            log.warning("the scenario run status is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if row is None:
            return run_not_found(request)
        return run_listed(
            row, base_states(store, [row]), own_run(row, request.scope.get("subject"))
        )

    @router.patch(
        "/v1/scenarios/runs/{run_id}",
        **api.route("area_hourly", [], organisation_writes=["scenario.scenario_run"]),
    )  # the status route's answer: the same grain
    async def update_scenario_run(request: Request, run_id: str) -> Any:
        """Name or rename one of the caller's own runs (#1727, AIP-134 partial update of the AIP-148 display_name): the body is {"display_name": a
        string or null}, surrounding whitespace stripped, an empty name stored as null. 200 with the run as the list names it; 403 when the token names
        no single organisation or subject; 422 for a body that is not valid; the one 404 for a run that is not the caller's own; 503 as the submit route.
        Each request is one line of the disclosure audit, which never holds the name."""
        organisation, subject = request.scope.get("organisation"), request.scope.get("subject")

        def audit(decision: str, found: str | None = None) -> None:
            disclosure.record_write(
                subject=subject,
                organisation=organisation,
                spec_hash=None,
                decision=decision,
                run_id=found,
            )

        if disclosure.audit_problem() is not None:  # no line can be kept: nothing is written
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if not all(isinstance(v, str) and v for v in (organisation, subject)):
            audit("no-organisation")
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        patch_type = api.WRITE_MEDIA_TYPES[("PATCH", "/v1/scenarios/runs/{run_id}")]
        try:
            name = display_name_of(await read_bounded(request, DISPLAY_NAME_BODY_MAX, patch_type))
        except UnsupportedMediaType:
            audit("invalid")
            answer = unsupported(request)
            answer.headers["accept-patch"] = patch_type  # RFC 5789 §2.2
            return answer
        if name is False:
            audit("invalid")
            return refused(request, 422, INVALID_NAME, "body-invalid")
        try:
            row = await run_in_threadpool(
                lambda: runs().rename(organisation, subject, run_id, name or None)
            )
        except Exception as e:  # as the submit route
            log.warning("the scenario run rename is unavailable: %s", type(e).__name__)
            audit("unavailable")
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if row is None:
            audit("not-found")
            return run_not_found(request)
        # a colleague's run: logged as the authorisation failure it is (OWASP authz_fail), answered as the one 404 (#1951)
        if row is NOT_OWNER:
            audit("not-owner")
            return refused(request, 404, NOT_FOUND, "run-not-owned")
        audit("renamed" if name else "cleared", str(row["run_id"]))
        return run_listed(row, base_states(store, [row]))

    @router.post(
        CANCEL_PATH,
        **api.route("area_hourly", [], organisation_writes=["scenario.scenario_run"]),
    )  # the status route's five fields: its grain
    async def cancel_scenario_run(request: Request, run_id: str) -> Any:
        """Cancel one of the caller's own queued or running runs (#2189, the AIP-151 cancel of a long-running operation as an AIP-136 custom
        method). The row first, for the database is the truth: the run is cancelled, which frees its quota slot; then its DAG run is stopped
        (`DagRuns.stop`), and a stop that fails is logged and still answered 200, for the runner's guarded statements end it without touching the row.
        200 with the status route's five fields, the same for a run already cancelled; 403 when the token names no single organisation or subject,
        and for a colleague's run; 409 `not_cancellable` for a run that succeeded or failed; the one 404 for the rest; 503 as the submit route. It takes
        no body. Each request is one line of the disclosure audit."""
        organisation, subject = request.scope.get("organisation"), request.scope.get("subject")

        def audit(decision: str, found: str | None = None) -> None:
            disclosure.record_write(
                subject=subject,
                organisation=organisation,
                spec_hash=None,
                decision=decision,
                run_id=found,
            )

        if disclosure.audit_problem() is not None:  # no line can be kept: nothing is written
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if not all(isinstance(v, str) and v for v in (organisation, subject)):
            audit("no-organisation")
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        try:
            row = await run_in_threadpool(lambda: runs().cancel(organisation, subject, run_id))
        except Exception as e:  # as the submit route
            log.warning("the scenario run cancel is unavailable: %s", type(e).__name__)
            audit("unavailable")
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if row is None:
            audit("not-found")
            return run_not_found(request)
        # a colleague's run: the organisation reads it (`own` false), and only its submitter ends it
        if row is NOT_OWNER:
            audit("not-owner")
            return refused(request, 403, NOT_YOURS, "run-not-owned")
        if row is NOT_CANCELLABLE:
            audit("not-cancellable", str(uuid.UUID(run_id)))
            return refused(request, 409, NOT_CANCELLABLE_ANSWER, "run-not-cancellable")
        found = str(row["run_id"])
        # every 200 stops again, so a second cancel retries a stop that failed; Airflow answers 404 for a DAG run it never had
        if dag_runs is not None and dag_runs.configured():
            try:
                await run_in_threadpool(dag_runs.stop, found)
            except Exception as e:
                log.warning("the scenario run's DAG run was not stopped: %s", type(e).__name__)
        audit("cancelled", found)
        return run_answer(row)

    @router.get(
        "/v1/scenarios/runs/{run_id}/kpis",
        **api.route("station_summary", [], organisation_reads=["scenario.scenario_result_kpi"]),
    )  # per-station KPIs, no hourly value: the station summary grain
    def scenario_run_kpis(
        request: Request, run_id: str, limit: str | None = None, cursor: str | None = None
    ) -> Any:  # limit and cursor as text: kpi_page reads them, so a bad one is the fixed 400
        """The KPIs of one succeeded scenario run of the caller's organisation, a page at a time: run_id, spec_hash, rows of station_id, kpi and value
        ordered by both, limit, truncated and next, the cursor of the next page. 409 `not_ready` with the status for a run that has not succeeded; the
        status route's 403, 404 and 503; 400 for any other parameter, a repeat, a limit outside 1 to KPI_LIMIT_MAX or a cursor this route did not give."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        page = kpi_page(request.query_params)
        if page is None:
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        size, after = page
        try:
            found = runs().kpis(
                organisation, run_id, size + 1, after
            )  # one more than the page: whether there is a next one
        except (
            Exception
        ) as e:  # as the status route: the route is unavailable, the rest of the API is not
            log.warning("the scenario run KPIs are unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if found is None:
            return run_not_found(request)
        row, rows = found
        if (
            row["status"] != "succeeded"
        ):  # Async Request-Reply: the client polls the status route until the run succeeds
            return JSONResponse(status_code=409, content={**NOT_READY, "status": row["status"]})
        truncated = len(rows) > size
        rows = rows[:size]
        return {
            "run_id": str(row["run_id"]),
            "spec_hash": row["spec_hash"],
            "rows": [
                {"station_id": r["station_id"], "kpi": r["kpi"], "value": r["value"]} for r in rows
            ],
            "limit": size,
            "truncated": truncated,
            "next": cursor_of(rows[-1]["station_id"], rows[-1]["kpi"]) if truncated else None,
        }

    @router.get(
        "/v1/scenarios/runs/{run_id}/stations",
        **api.route(
            "station_summary", STATIONS_READS, organisation_reads=["scenario.scenario_result_kpi"]
        ),
    )  # per-station KPIs and the counted flag, no hourly value: the KPI route's grain
    def scenario_run_stations(request: Request, run_id: str, order: str | None = None) -> Any:
        """A multi-site screening (#1940): the stations of one succeeded run of the caller's organisation, counted stations first by the scenario value
        of `order` (one of SCREEN_ORDERS, default overload_hours) ascending, or by the first part's firm size (`firm_size_kw`, #2022) or the first
        arbitrage store's revenue (`arbitrage_revenue_yen`, #2073) descending, ties by key, then the stations not counted by key
        (`scenario_export.screened`): run_id, spec_hash, order and stations, each station_id, counted, reason, the four KPIs' base, scenario and
        change, firm_size_kw, arbitrage_revenue_yen and arbitrage_revenue_lost_to_margin_yen, and the curve that priced the first arbitrage store
        (#2102: price_curve uploaded, jepx or no_market_price_area, with price_area and fiscal_year for jepx; all null without one). The KPI route's 403, 404, 409 `not_ready` and 503; 400 for any other
        parameter, a repeat or an order outside SCREEN_ORDERS."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        order = request.query_params.get("order", scenario_export.SCREEN_KPIS[0])
        if (
            order not in scenario_export.SCREEN_ORDERS
        ):  # the contract's enum refuses it first (the ParameterValidator, app.py)
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        listed: Any = None
        spec: Any = None
        try:
            found = every_kpi(runs(), organisation, run_id)
            if found is not None and found[0]["status"] == "succeeded":
                spec = runs().spec(organisation, run_id)  # which curve priced each station (#2102)
                keys = sorted({r["station_id"] for r in found[1]})
                view = request.scope["audience_view"]
                listed = (
                    store.station_list("keys", None, None, None, False, view, keys)
                    if keys
                    else None
                )
        except Exception as e:  # as the KPI route
            log.warning("the scenario run stations are unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if found is None:
            return run_not_found(request)
        row, rows = found
        if row["status"] != "succeeded":
            return JSONResponse(status_code=409, content={**NOT_READY, "status": row["status"]})
        # a station the register does not hold, or a build with none, is not counted
        register = {r["station_key"]: r for r in listed["rows"]} if isinstance(listed, dict) else {}
        return {
            "run_id": str(row["run_id"]),
            "spec_hash": row["spec_hash"],
            "order": order,
            "stations": scenario_export.screened(
                rows,
                register,
                order,
                json.loads(spec) if isinstance(spec, str | bytes) else spec or {},
            ),
        }

    @router.get(
        "/v1/scenarios/runs/{run_id}/stations/{key:path}/hourly",
        **api.route("station_hourly", [], organisation_reads=["scenario.scenario_result_hourly"]),
    )  # one station's delta, hour by hour: the series routes' grain
    def scenario_run_hourly(request: Request, run_id: str, key: str) -> Any:
        """The hourly delta of one succeeded scenario run of the caller's organisation at one station: run_id, spec_hash, station_id and net_flow_kw,
        demand_kw and pv_kw, one value per hour of the base case's year, pv_curtailed_kw and load_curtailed_kw likewise or null (`curtailed`), and operating_margin, the engine's share of the operating capacity its overload
        and curtailment are read against (`pddt_scenarios.base_case.OPERATING_MARGIN`). The KPI route's 403, 404, 409 `not_ready` and 503; 404 for a station the run
        does not hold, 404 `not_served` for a run whose hours were not served (over the serving bound); 400 for any parameter."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        try:  # the route declares no query parameter: any one is refused before it (the ParameterValidator, app.py)
            found = runs().hourly(organisation, run_id, key)
        except Exception as e:  # as the KPI route
            log.warning("the scenario run hours are unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if found is None:
            return run_not_found(request)
        row, rows, served = found
        if row["status"] != "succeeded":
            return JSONResponse(status_code=409, content={**NOT_READY, "status": row["status"]})
        if not served:
            return JSONResponse(status_code=404, content=NOT_SERVED)
        if not rows:
            return JSONResponse(status_code=404, content=NOT_FOUND)
        return {
            "run_id": str(row["run_id"]),
            "spec_hash": row["spec_hash"],
            "station_id": key,
            **{c: [r[c] for r in rows] for c in ("net_flow_kw", "demand_kw", "pv_kw")},
            **{c: curtailed(rows, c) for c in CURTAILED},
            "operating_margin": OPERATING_MARGIN,
        }

    export_route = api.route(
        "station_summary",
        EXPORT_READS,
        files=[REGISTER_SOURCES],
        organisation_reads=["scenario.scenario_run", "scenario.scenario_result_kpi"],
    )
    # a file: what it holds is decided in scenario_export, as the station list's is in station_list_export
    export_route["openapi_extra"][api.MEDIA_KEY] = "bytes"

    @router.get(
        "/v1/scenarios/runs/{run_id}/export", **export_route
    )  # per-station KPIs, no hourly value: the KPI route's grain, as a file
    def scenario_run_export(
        request: Request,
        run_id: str,
        format: str | None = None,
        lang: str | None = None,
        compare: str | None = None,
        order: str | None = None,
    ) -> Any:
        """A succeeded run's base, scenario and change per station as one CSV or GeoJSON file (dt/api/scenario_export.py), recorded with
        dt.disclosure.release once it exists. With `compare`, another succeeded run of the organisation on the same base case: the two side by side
        as one CSV (`scenario_export.render_compare`, #1767), 409 `different_base_case` on another base case. With `order`, the multi-site screening
        as one CSV or GeoJSON in the stations route's order (`scenario_export.render_screening`, #1957, #2034). The KPI route's 403, 404 (either
        run), 409 `not_ready` (either run) and 503; 400 for any other parameter, a repeat, a format or lang outside csv|geojson and en|ja, `compare`
        with GeoJSON, or `order` outside SCREEN_ORDERS or with `compare`."""
        organisation, name = request.scope.get("organisation"), request.scope.get("audience_name")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        if scenario_export.request_problem(request.query_params):
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        fmt, lang = (
            request.query_params.get("format", "csv"),
            request.query_params.get("lang", "en"),
        )
        other, order = request.query_params.get("compare"), request.query_params.get("order")

        def read(rid: str) -> tuple[dict[str, Any], list[dict[str, Any]], Any] | None:
            """(the status row, every KPI row, the spec once succeeded) of a run, or None for the one 404."""
            found = every_kpi(runs(), organisation, rid)
            if found is None:
                return None
            if found[0]["status"] != "succeeded":
                return found[0], found[1], None
            spec = runs().spec(organisation, rid)
            return found[0], found[1], (json.loads(spec) if isinstance(spec, str | bytes) else spec)

        try:
            asked = [read(r) for r in (run_id, *([] if other is None else [other]))]
        except Exception as e:  # as the KPI route
            log.warning("the scenario run export is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        held = [r for r in asked if r is not None]
        if len(held) < len(asked):
            return run_not_found(request)
        waiting = [r[0]["status"] for r in held if r[0]["status"] != "succeeded"]
        if waiting:
            return JSONResponse(status_code=409, content={**NOT_READY, "status": waiting[0]})
        (row, rows, spec), *second = held
        sides = [
            {
                "spec": s or {},
                "digest": r["spec_hash"],
                "kpis": k,
                "base_case": base_case_of(s or {}),
            }
            for r, k, s in held
        ]
        if second and not scenario_export.same_base_case(
            sides[0]["base_case"], sides[1]["base_case"]
        ):
            return JSONResponse(status_code=409, content=DIFFERENT_BASE_CASE)
        digest, view = row["spec_hash"], request.scope["audience_view"]
        if disclosure.audit_problem() is not None or not disclosure.evaluate(
            name, "station_summary", evidence_class="estimated", labelled=True
        ):  # no delivery that cannot be recorded or that the rules refuse
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        try:
            keys = sorted({r["station_id"] for s in sides for r in s["kpis"]})
            register = store.station_list("keys", None, None, None, fmt == "geojson", view, keys)
            run = register["run"] if isinstance(register, dict) else store.run(None, view)
            built = register["built"] if isinstance(register, dict) else store.built_on(run, view)
            if not built:
                raise RuntimeError("no build date: the file cannot carry its data date")
            wanted = (
                scenario_export.COMPARE_COPY_KEYS
                if second
                else scenario_export.SCREEN_COPY_KEYS
                if order
                else scenario_export.COPY_KEYS
            )
            copy = {
                k.partition(".")[2]: texts[lang]
                for k, texts in store.copy_rows(run, wanted, view).items()
                if lang in texts
            }
            listed = register["rows"] if isinstance(register, dict) else []
            assumed = assumptions_of(copy, sides[0]["base_case"], lang)
            if second:
                body, count = scenario_export.render_compare(
                    copy, sides[0], sides[1], built=built, register=listed, assumed=assumed
                )
                what = f"scenario comparison export csv: organisation {organisation}, specs {digest} and {sides[1]['digest']}"
            elif order:
                body, count = scenario_export.render_screening(
                    copy,
                    spec or {},
                    built=built,
                    digest=digest,
                    kpi_rows=rows,
                    register=listed,
                    order=order,
                    assumed=assumed,
                    fmt=fmt,
                )
                what = f"scenario screening export {fmt} by {order}: organisation {organisation}, spec {digest}"
            else:
                body, count = scenario_export.render(
                    fmt,
                    copy,
                    spec or {},
                    built=built,
                    digest=digest,
                    kpi_rows=rows,
                    register=listed,
                    assumed=assumed,
                )
                what = f"scenario result export {fmt}: organisation {organisation}, spec {digest}"
            disclosure.release(
                name,
                "station_summary",
                what=f"{what}, {count} rows, sha256 {hashlib.sha256(body).hexdigest()}",
                actor=request.scope.get("subject") or "api",
                evidence_class="estimated",
                labelled=True,
            )  # recorded only once the file exists
        except Exception as e:  # an incomplete build (no date, a copy row missing) or an audit that cannot be written: no file
            log.warning("the scenario run export is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        file = scenario_export.file_name(
            spec or {},
            built,
            digest,
            fmt,
            *(
                ("whatif_compare", sides[1]["digest"])
                if second
                else (f"whatif_screening_{scenario_export.SCREEN_NAME[order]}",)
                if order
                else ()
            ),
        )
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8" if fmt == "csv" else "application/geo+json",
            headers=api.attachment(file),
        )

    hourly_export_route = api.route(
        "station_hourly",
        HOURLY_EXPORT_READS,
        files=[REGISTER_SOURCES],
        organisation_reads=["scenario.scenario_run", "scenario.scenario_result_hourly"],
    )
    hourly_export_route["openapi_extra"][api.MEDIA_KEY] = "bytes"

    @router.get(
        "/v1/scenarios/runs/{run_id}/hourly/export", **hourly_export_route
    )  # every served station's hours: the hourly route's grain, as a file
    def scenario_run_hourly_export(
        request: Request, run_id: str, lang: str | None = None, compare: str | None = None
    ) -> Any:
        """A succeeded run's hours at every served station as one CSV file (`scenario_export.render_hourly`), recorded with dt.disclosure.release once
        it exists. With `compare`, another succeeded run of the organisation on the same base case: the two runs' hours side by side
        (`scenario_export.render_hourly_compare`, #2168), 409 `different_base_case` on another base case. The hourly route's 403, 404, 409
        `not_ready`, 404 `not_served` (either run) and 503; 400 for any parameter but lang and compare, a repeat, or a lang outside en|ja. The body is
        held whole until audited; its size is bounded by the serving bound (dbt var lake_target.hourly_stations_max), twice for a comparison."""
        organisation, name = request.scope.get("organisation"), request.scope.get("audience_name")
        if not isinstance(organisation, str) or not organisation:
            return refused(request, 403, NO_ORGANISATION, "refused:no-organisation")
        if scenario_export.hourly_request_problem(request.query_params):
            return JSONResponse(status_code=400, content=api.MEMBER_REFUSED)
        lang, other = request.query_params.get("lang", "en"), request.query_params.get("compare")
        asked: list[Any] = []
        try:
            for rid in (run_id, *([] if other is None else [other])):
                found = runs().hourly(organisation, rid, None)
                asked.append(None if found is None else (*found, runs().spec(organisation, rid)))
        except Exception as e:  # as the hourly route
            log.warning("the scenario run hourly export is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if any(a is None for a in asked):
            return run_not_found(request)
        waiting = [a[0]["status"] for a in asked if a[0]["status"] != "succeeded"]
        if waiting:
            return JSONResponse(status_code=409, content={**NOT_READY, "status": waiting[0]})
        if not all(a[2] for a in asked):
            return JSONResponse(status_code=404, content=NOT_SERVED)
        sides = [
            {
                "row": r,
                "hourly": h,
                "spec": json.loads(s) if isinstance(s, str | bytes) else (s or {}),
                "digest": r["spec_hash"],
            }
            for r, h, _, s in asked
        ]
        second = sides[1] if other is not None else None
        if second is not None and not scenario_export.same_base_case(
            base_case_of(sides[0]["spec"]), base_case_of(second["spec"])
        ):
            return JSONResponse(status_code=409, content=DIFFERENT_BASE_CASE)
        row, rows, spec = sides[0]["row"], sides[0]["hourly"], sides[0]["spec"]
        digest, view = row["spec_hash"], request.scope["audience_view"]
        if disclosure.audit_problem() is not None or not disclosure.evaluate(
            name, "station_hourly", evidence_class="estimated", labelled=True
        ):  # no delivery that cannot be recorded or that the rules refuse
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        try:
            keys = sorted({r["station_id"] for s in sides for r in s["hourly"]})
            register = store.station_list("keys", None, None, None, False, view, keys)
            run = register["run"] if isinstance(register, dict) else store.run(None, view)
            built = register["built"] if isinstance(register, dict) else store.built_on(run, view)
            if not built:
                raise RuntimeError("no build date: the file cannot carry its data date")
            wanted = (
                scenario_export.HOURLY_COMPARE_COPY_KEYS
                if second
                else scenario_export.HOURLY_COPY_KEYS
            )
            copy = {
                k.partition(".")[2]: texts[lang]
                for k, texts in store.copy_rows(run, wanted, view).items()
                if lang in texts
            }
            base = None  # a delta on another base case, or on an earlier build of it (#1742), is never added to the served year (#1488)
            # run is the newest sealed build (LATEST_RUN); a run that records no build is read as before
            on_served = all(base_build_of(s["row"]) in (None, run) for s in sides)
            if on_served and same_base_case(base_case_of(spec), base_case_answer(store)):
                arrays = store.series_export_arrays(run, keys, view, stored=("net",))
                base = {k: v["net"] for k, v in arrays.items()}
            listed = register["rows"] if isinstance(register, dict) else []
            assumed = assumptions_of(copy, base_case_of(spec), lang)
            if second:
                body, count = scenario_export.render_hourly_compare(
                    copy,
                    sides[0],
                    second,
                    built=built,
                    base=base,
                    register=listed,
                    assumed=assumed,
                    fiscal_year=store.fiscal_year(run, view),
                )
                what = f"scenario hourly comparison export csv: organisation {organisation}, specs {digest} and {second['digest']}"
            else:
                body, count = scenario_export.render_hourly(
                    copy,
                    spec,
                    built=built,
                    digest=digest,
                    hourly_rows=rows,
                    base=base,
                    register=listed,
                    assumed=assumed,
                    fiscal_year=store.fiscal_year(run, view),
                )
                what = f"scenario hourly export csv: organisation {organisation}, spec {digest}"
            disclosure.release(
                name,
                "station_hourly",
                what=f"{what}, {count} rows, sha256 {hashlib.sha256(body).hexdigest()}",
                actor=request.scope.get("subject") or "api",
                evidence_class="estimated",
                labelled=True,
            )  # recorded only once the file exists
        except Exception as e:  # an incomplete build (no date, a copy row missing) or an audit that cannot be written: no file
            log.warning("the scenario run hourly export is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        file = scenario_export.file_name(
            spec,
            built,
            digest,
            "csv",
            *(("whatif_hourly_compare", second["digest"]) if second else ("whatif_hourly",)),
        )
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers=api.attachment(file),
        )


def every_kpi(
    store: Any, organisation: str, run_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """(the status row, every KPI row in order) of a run, read in keyset pages of KPI_LIMIT_MAX until a short one; None for the one 404."""
    rows: list[dict[str, Any]] = []
    after = ("", "")
    while True:
        found = store.kpis(organisation, run_id, KPI_LIMIT_MAX, after)
        if found is None:
            return None
        rows += found[1]
        if len(found[1]) < KPI_LIMIT_MAX:
            return found[0], rows
        after = (found[1][-1]["station_id"], found[1][-1]["kpi"])


def cursor_of(station_id: str, kpi: str) -> str:
    """The opaque cursor naming the last row of a page: base64url of the JSON pair, unpadded."""
    return base64.urlsafe_b64encode(json.dumps([station_id, kpi]).encode()).decode().rstrip("=")


def kpi_page(query: Any) -> tuple[int, tuple[str, str]] | None:
    """(limit, keyset) from the query, or None: a limit that is not 1 to KPI_LIMIT_MAX in plain digits, or a cursor that is not one `cursor_of`
    makes. Another name and a repeat are refused before the route (the ParameterValidator, app.py)."""
    text = query.get("limit", str(KPI_LIMIT_DEFAULT))
    if (
        not (text.isascii() and text.isdigit() and len(text) <= 4)
        or not 1 <= int(text) <= KPI_LIMIT_MAX
    ):
        return None
    after = ("", "")
    if "cursor" in query:
        try:
            raw = query["cursor"]
            pair = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode())
        except (ValueError, UnicodeDecodeError):
            return None
        if not (
            isinstance(pair, list)
            and len(pair) == 2
            and all(isinstance(p, str) and p for p in pair)
        ):
            return None
        after = (pair[0], pair[1])
    return int(text), after


def display_name_of(raw: bytes | None) -> str | None | bool:
    """The name a rename body sets, stripped: a string, "" or None to clear it; or False for a body that is not exactly {"display_name": string or
    null} (`additionalProperties: false`), over its byte bound, or a name over DISPLAY_NAME_MAX characters or with a control character (the column's
    CHECK, migrate_pub_202612231700)."""
    try:
        # not JSON, a repeated name, a body nested too deep: each a ValueError (UnicodeDecodeError is one)
        body = loads_unique(raw) if raw is not None else None
    except ValueError:
        return False
    if not isinstance(body, dict) or set(body) != {"display_name"}:
        return False
    name = body["display_name"]
    if name is None:
        return None
    if not isinstance(name, str):
        return False
    name = name.strip()
    if len(name) > DISPLAY_NAME_MAX or any(unicodedata.category(c) == "Cc" for c in name):
        return False
    return name


def modifications_of(row: dict[str, Any]) -> list[Any]:
    """The run's modifications as its spec was submitted (`spec_json->'modifications'`), a list; none written is the empty list."""
    found = row.get("modifications")
    found = json.loads(found) if isinstance(found, str | bytes) else found
    return found if isinstance(found, list) else []


def assumptions_of(
    copy: dict[str, str], base_case: dict[str, Any] | None, lang: str
) -> list[tuple[str, str]]:
    """A file's assumption lines (`scenario_export.assumptions`): the run's base case, the operating margin and the register's sources in `lang`."""
    rows = api._register_sources()["rows"]
    return scenario_export.assumptions(copy, base_case, OPERATING_MARGIN, rows, lang)


def base_case_of(row: dict[str, Any]) -> dict[str, Any] | None:
    """The base case the run's spec names (`spec_json->'base_case'`, #1488), an object; none written is null."""
    found = row.get("base_case")
    found = json.loads(found) if isinstance(found, str | bytes) else found
    return found if isinstance(found, dict) else None


def page_token_of(row: dict[str, Any]) -> str:
    """The opaque page token naming the last run of a page, its keyset (created_at, run_id): base64url of the JSON pair, unpadded, as the KPI cursor."""
    pair = [utc_text(row["created_at"]), str(row["run_id"])]
    return base64.urlsafe_b64encode(json.dumps(pair).encode()).decode().rstrip("=")


def runs_page(query: Any) -> tuple[int, tuple[datetime.datetime, uuid.UUID] | None] | None:
    """(page size, keyset or None for the first page) from the query, or None: a page_size that is not 1 to RUNS_PAGE_MAX in plain digits, or a
    page_token that is not one `page_token_of` makes. Another name and a repeat are refused before the route (the ParameterValidator, app.py)."""
    text = query.get("page_size", str(RUNS_PAGE_DEFAULT))
    if (
        not (text.isascii() and text.isdigit() and len(text) <= 3)
        or not 1 <= int(text) <= RUNS_PAGE_MAX
    ):
        return None
    if "page_token" not in query:
        return int(text), None
    # not base64, not JSON, not a pair, not a timestamp as utc_text writes it, not a UUID; or another spelling than the token this route gave
    raw = query["page_token"]
    try:
        created, run_id = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode())
        when = datetime.datetime.strptime(created, "%Y-%m-%dT%H:%M:%S.%fZ")
        when, key = when.replace(tzinfo=datetime.UTC), uuid.UUID(run_id)
    except (ValueError, TypeError, AttributeError, UnicodeDecodeError):
        return None
    if page_token_of({"created_at": when, "run_id": key}) != raw:
        return None
    return int(text), (when, key)
