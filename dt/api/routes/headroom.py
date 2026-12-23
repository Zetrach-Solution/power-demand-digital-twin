"""Headroom: one station's record (`/v1/stations/{key}/headroom`), and the map of every station and its CSV file (`/v1/headroom/map`,
`/v1/headroom/export`). Two functions, because the station search, the bundle and the opening finding sit between them in the matching order. The
headroom series of one station is in stations.py, registered before the series routes. The `kind` allow-list is the middleware's (app.py)."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from dt.api import app as api
from dt.api import disclose, export
from dt.api.app import GRAIN_KEY, MEDIA_KEY, READS_KEY
from dt.core import disclosure_rules as rules


def add_station_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/stations/{key:path}/headroom",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly",
            [
                "pub.station_headroom",
                "pub.headroom_load",
                "pub.station",
                "pub.headroom_flags",
                "metadata.build_info",
                "metadata.build_definition",
            ],
            internal_reads=["pub_internal.station_internal"],
        ),
    )  # the internal view adds the engine layer
    def headroom(request: Request, key: str, kind: str, run_id: str | None = None) -> Any:
        view = request.scope["audience_view"]
        record = store.headroom(key, kind, run_id, view)
        if record is None:
            return JSONResponse(status_code=404, content=store.no_record(key, kind, view))
        return record


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/headroom/map",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "area_hourly",
            [
                "pub.station",
                "pub.station_headroom",
                "pub.headroom_load",
                "pub.headroom_flags",
                "metadata.build_info",
                "metadata.build_definition",
            ],
        ),
    )
    def headroom_map(request: Request, kind: str, run_id: str | None = None) -> Any:
        found = store.headroom_map(kind, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return found

    @router.get(
        "/v1/headroom/export",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_summary",
            MEDIA_KEY: "bytes",
            READS_KEY: [
                "pub.station",
                "pub.station_headroom",
                "pub.headroom_load",
                "pub.headroom_flags",
                "pub.product_copy",
                "metadata.build_info",
            ],
        },
    )
    def headroom_export(
        request: Request, kind: str, lang: str = "en", run_id: str | None = None
    ) -> Any:
        """The map's stations that show a value, as one CSV file. A summary per station and no hourly value, so the grain is station_summary; the file is built from the
        member-readable tables and these columns only (dt/api/export.py), because a byte route is not run through member disclosure."""
        if lang not in export.LANGS:
            return JSONResponse(
                status_code=400, content={"code": "bad-request", "message": "lang must be en or ja"}
            )
        decision = rules.decide(request.scope.get("audience_name") or "public", "station_summary")
        if not decision:
            return JSONResponse(
                status_code=403,
                content={
                    "code": "refused",
                    "message": decision.reason,
                    "refusedBy": decision.reason,
                },
            )
        view = request.scope["audience_view"]
        found = store.headroom_export(kind, lang, run_id, view)
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        body = export.render(found, view == disclose.INTERNAL)
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers=api.attachment(f"headroom-{kind}.csv"),
        )
