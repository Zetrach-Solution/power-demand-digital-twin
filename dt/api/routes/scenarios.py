"""The scenario runs (decision 0081 points 5.3 and 6): a member reads the status of their own organisation's run, the status endpoint of the Async
Request-Reply pattern. The write half (POST) is a later slice.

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

from dt.api import app as api

RUN_FIELDS = ("run_id", "status", "spec_hash", "created_at", "updated_at")
NO_ORGANISATION = {
    "code": "refused",
    "message": "the token names no single organisation",
    "refusedBy": "organisation",
}
NOT_FOUND = {"code": "not-found", "message": "not found"}
UNAVAILABLE = {"code": "unavailable", "message": "unavailable"}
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


def add_routes(router: APIRouter, scenario_runs: Callable[[], Any] | None) -> None:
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
