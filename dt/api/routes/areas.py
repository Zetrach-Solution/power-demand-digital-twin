"""The utility areas: every area's value at one hour (`/v1/areas/frame`) and the area aggregate over a span of hours (`/v1/aggregate`)."""

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from dt.api import app as api
from dt.api.app import MEMBER_REFUSED
from dt.core import disclosure_rules as rules

# what both routes read: the member set and its series, the areas, and the sealed run
AREA_READS = (
    "pub.station",
    "pub.station_series",
    "pub.area",
    "metadata.build_info",
    "metadata.build_definition",
)


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/areas/frame", dependencies=api.FISCAL_YEAR, **api.route("area_hourly", AREA_READS)
    )
    def areas_frame(
        request: Request,
        hour: str | None = None,
        variable: str | None = None,
        run_id: str | None = None,
    ) -> Any:
        try:
            h = int(hour or "")
        except (TypeError, ValueError):
            h = -1
        if not 0 <= h <= 8759 or variable not in ("net", "pv", "demand"):
            return JSONResponse(
                status_code=400,
                content={
                    "code": "bad-request",
                    "message": "hour must be 0 to 8759 and variable one of net, pv, demand",
                },
            )
        decision = rules.decide(request.scope.get("audience_name") or "public", "area_hourly")
        if not decision:
            return JSONResponse(
                status_code=403,
                content={
                    "code": "refused",
                    "message": decision.reason,
                    "refusedBy": decision.reason,
                },
            )
        found = store.area_frame(h, variable, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return found

    @router.get(
        "/v1/aggregate", dependencies=api.FISCAL_YEAR, **api.route("area_hourly", AREA_READS)
    )
    def aggregate(
        request: Request,
        variable: str | None = None,
        areas: str | None = None,
        eligibleOnly: str = "false",
        run_id: str | None = None,  # noqa: N803 (the contract name)
        from_: str = Query(None, alias="from"),
        to: str | None = None,
    ) -> Any:  # declared so the document names them; read from the query below, parsed with the 400
        def bad(message: str) -> JSONResponse:
            return JSONResponse(
                status_code=400, content={"code": "bad-request", "message": message}
            )

        q = request.query_params
        if variable not in ("net", "pv", "demand"):
            return bad("variable must be one of net, pv, demand")
        member = request.scope["audience_view"] != "internal"
        # A member aggregate accepts only a whole-area scope (`areas` names whole areas, or none for all of them), and only the member set. The Validator's
        # record PGDT_state/validator/external_total_differencing_2026-10-22.md shows that subtracting our member-set sum from a published area total recovers no
        # station, and that result holds only while the scopes are whole areas. Widening the scope (a station list, a prefecture, a polygon, a bounding box,
        # any finer cut) requires that record to be re-run first; any parameter the contract does not declare is refused before this handler (the
        # ParameterValidator, app.py), with the same body as eligibleOnly other than true below.
        if member and "eligibleOnly" in q and eligibleOnly != "true":
            return JSONResponse(status_code=400, content=MEMBER_REFUSED)
        if eligibleOnly not in ("true", "false"):
            return bad("eligibleOnly must be true or false")
        try:
            first, last = (
                (int(q["from"]), int(q["to"])) if ("from" in q or "to" in q) else (0, 8759)
            )
        except (KeyError, ValueError):
            return bad("from and to are given together, as integers")
        if not 0 <= first <= last <= 8759:
            return bad("from and to must satisfy 0 <= from <= to <= 8759")
        names = [a for a in (areas or "").split(",") if a]
        decision = rules.decide(request.scope.get("audience_name") or "public", "area_hourly")
        if not decision:
            return JSONResponse(
                status_code=403,
                content={
                    "code": "refused",
                    "message": decision.reason,
                    "refusedBy": decision.reason,
                },
            )
        found = store.aggregate(
            variable,
            names,
            eligibleOnly == "true",
            first,
            last,
            run_id,
            request.scope["audience_view"],
        )
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        if isinstance(found, tuple):
            if found[0] == "unknown-area":
                return bad("unknown area")
            return JSONResponse(
                status_code=404, content={"code": "no-data", "message": "no stations in scope"}
            )
        if "from" in q:
            found["from"] = first
        return found
