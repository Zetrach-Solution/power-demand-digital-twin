"""The scenario runs (decision 0081 points 3, 5.3 and 6), the Async Request-Reply pattern: a member submits a scenario spec (POST /v1/scenarios/runs,
202 with the status route in `Location`) and reads the status of their own organisation's run (GET /v1/scenarios/runs/{run_id}).

The submit validates the body with `pddt_scenarios.spec.ScenarioSpec` (its bounds and its cost cap; 422 otherwise), then, in one transaction of the
caller's organisation, reuses that organisation's open or succeeded run of the same spec hash or inserts a queued one, and triggers `scenario_run` in
Airflow for a queued run (dt/api/dag_runs.py; the DAG run id is the run's own, so a retry never starts a second one). Every submit that reaches the
route is a line of the disclosure audit (`dt.disclosure.record_write`), refused ones included. Without a kept audit location or the Airflow settings
it answers 503 and writes nothing. Only the spec model enters this API: the engine, the lake and the tracking never do (decision 0081 point 5.2).

The organisation is the one the verified token names (dt/api/tokens.py, `organisation_from_claims`), never a header, a parameter or the path. The
store (dt/api/store.py, `ScenarioRuns`) reads as pub_scenario_w with the organisation set for the transaction, and the database's row-level security
is the only filter: no organisation `WHERE` is written here. So another organisation's run, an unknown run and a run id that is not a UUID read alike,
and answer the one 404. No result is served: results are dbt models in schema pub built from the Iceberg tables (decision 0081 point 2), and this API
reads no Iceberg.

The store is made on the route's first request, not at start, so a deployment without PGDT_PUB_DSN_SCENARIO serves every other route as before; this
one answers 503 until the store can be made and used.
"""

import datetime
import logging
import threading
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from dt import disclosure
from dt.api import app as api
from dt.api.store import QuotaSpent
from pddt_scenarios.spec import (
    SPEC_JSON_BYTES_MAX,
    ScenarioSpec,
    canonical_json,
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
QUOTA = {"code": "quota", "message": "the organisation has its quota of runs queued or running"}
STATUS_ROUTE = "/api/v1/scenarios/runs/{run_id}"  # as the client sees it: the gateway strips /api
log = logging.getLogger(__name__)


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


def add_routes(
    router: APIRouter, scenario_runs: Callable[[], Any] | None, dag_runs: Any = None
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

    @router.post(
        "/v1/scenarios/runs",
        status_code=202,
        **api.route("area_hourly", [], organisation_writes=["scenario.scenario_run"]),
    )  # the answer carries no station data: the coarsest grain, as the status route
    async def submit_scenario_run(request: Request) -> Any:
        """Submit a scenario spec as a run of the caller's organisation: 202 with `Location`, the run's status route, and {run_id, status, spec_hash}.
        The same spec again answers its open or succeeded run. 403 when the token names no single organisation, 422 for a body that is not a valid
        spec, 429 over the organisation's quota, 503 when the audit location, the Airflow settings, the store or the trigger is unavailable."""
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
            return JSONResponse(status_code=403, content=NO_ORGANISATION)
        raw = await request.body()
        try:
            if len(raw) > SPEC_JSON_BYTES_MAX:
                raise ValueError("the body is over SPEC_JSON_BYTES_MAX")
            spec = ScenarioSpec.model_validate_json(raw)
        except (ValidationError, ValueError):
            audit("invalid")
            return JSONResponse(status_code=422, content=INVALID)
        digest = spec_hash(spec)
        # refused before the insert, so no run is left that nothing would start
        if dag_runs is None or not dag_runs.configured():
            audit("unavailable", digest)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        modifications = len(spec.modifications)
        stations = run_cost(spec) // modifications if modifications else 0
        try:
            row, inserted = await run_in_threadpool(
                lambda: runs().submit(
                    organisation,
                    subject,
                    digest,
                    canonical_json(spec).decode("utf-8"),
                    stations,
                    modifications,
                )
            )
        except QuotaSpent:
            audit("quota", digest)
            return JSONResponse(status_code=429, content=QUOTA)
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
        "/v1/scenarios/runs/{run_id}",
        **api.route("area_hourly", [], organisation_reads=["scenario.scenario_run"]),
    )  # a run's status carries no station data: the coarsest grain; the audience and an organisation are required
    def scenario_run_status(request: Request, run_id: str) -> Any:
        """The status of one scenario run of the caller's organisation: run_id, status, spec_hash, created_at and updated_at. 403 when the token names
        no single organisation; the one 404 for another organisation's run, an unknown run and a malformed id; 503 when the store cannot be used."""
        organisation = request.scope.get("organisation")
        if not isinstance(organisation, str) or not organisation:
            return JSONResponse(status_code=403, content=NO_ORGANISATION)
        try:
            row = runs().status(organisation, run_id)
        except Exception as e:  # no DSN, a DSN of another role, a database that cannot be reached: the route is unavailable, the rest of the API is not
            log.warning("the scenario run status is unavailable: %s", type(e).__name__)
            return JSONResponse(status_code=503, content=UNAVAILABLE)
        if row is None:
            return JSONResponse(status_code=404, content=NOT_FOUND)
        return run_answer(row)
