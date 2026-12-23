"""The lenses: municipality and prefecture, hourly for every unit (the project lead's ruling of 2026-11-13: the lens has no disclosure rule of its own).

A value is an ALLOCATION of estimated station values by public weights; the units body carries the coverage of every unit and the residual line of the
whole lens, so a client can say what the lens leaves out. The grain declared is area_hourly: a lens value is an allocation, not a station value.
"""

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from dt.api import app as api
from dt.api.app import GRAIN_KEY, MEDIA_KEY, READS_KEY
from dt.api.routes.frames import frame_variable
from dt.core import disclosure_rules as rules


def lens_refusal(request: Request) -> JSONResponse | None:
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
    return None


def not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"code": "not-found", "message": "not found"})


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/lens/{lens}",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "area_hourly",
            READS_KEY: ["pub.lens_unit", "metadata.build_definition"],
        },
    )
    def lens_units(request: Request, lens: str, run_id: str | None = None) -> Any:
        refused = lens_refusal(request)
        if refused is not None:
            return refused
        got = store.lens_info(lens, run_id, request.scope["audience_view"])
        if got is None:
            return not_found()
        body, sha = got
        etag = api.frame_etag(body["runId"], sha, request.scope["audience_view"])
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(content=body, headers={"ETag": etag})

    @router.get(
        "/v1/lens/{lens}/geometry",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={GRAIN_KEY: "area_hourly", READS_KEY: ["pub.lens_unit"]},
    )
    def lens_geometry_route(request: Request, lens: str, run_id: str | None = None) -> Any:
        refused = lens_refusal(request)
        if refused is not None:
            return refused
        got = store.lens_polygons(lens, run_id, request.scope["audience_view"])
        if got is None:
            return not_found()
        body, sha = got
        etag = f'"{sha}"'  # the content hash of the collection: a cached copy is valid for exactly the geometry it names
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(content=body, headers={"ETag": etag})

    @router.get(
        "/v1/lens/{lens}/frame",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "area_hourly",
            MEDIA_KEY: "bytes",
            READS_KEY: ["pub.lens_frame", "pub.lens_unit", "metadata.build_definition"],
        },
    )
    def lens_frame_file(
        request: Request, lens: str, run_id: str | None = None, variable: str | None = None
    ) -> Any:
        refused = lens_refusal(request)
        if refused is not None:
            return refused
        variable, refusal = frame_variable(request)
        if refusal is not None:
            return refusal
        view = request.scope["audience_view"]
        got = store.lens_frame_info(lens, variable, run_id, view)
        if got is None:
            return not_found()
        info, sha = got
        size, run = info["bytes"], info["runId"]
        etag = api.frame_etag(run, sha, view)
        headers = {
            "ETag": etag,
            "Accept-Ranges": "bytes",
            "X-Frame-Units": f"/v1/lens/{lens}"
            + (f"?run_id={quote(run_id, safe='')}" if run_id else ""),
        }
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        wanted = api.parse_range(request.headers.get("range"), size)
        if wanted == "unsatisfiable":
            return Response(
                status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"}
            )
        first, last = wanted if wanted else (0, size - 1)
        part = store.lens_frame_bytes(run, lens, variable, first, last, view)
        if wanted:
            return Response(
                content=part,
                status_code=206,
                media_type="application/octet-stream",
                headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"},
            )
        return Response(content=part, media_type="application/octet-stream", headers=headers)
