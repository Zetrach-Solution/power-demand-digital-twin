"""The service-area geometry: the current address (a redirect) and the immutable collection at its content hash."""

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from dt.api import app as api
from dt.api.app import CACHE_KEY, GRAIN_KEY, READS_KEY
from dt.api.store import with_year


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/service-areas",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "area_hourly", ["pub.service_area", "metadata.build_info", "metadata.build_definition"]
        ),
    )
    def service_areas_current(request: Request, run_id: str | None = None) -> Any:
        """The geometry changes with a rebuild, so an immutable copy may only live at an address that carries the build's content hash. This path is never
        cached (the middleware's no-store) and sends the caller to the current address."""
        digest = store.service_area_hash(run_id, request.scope["audience_view"])
        if digest is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        suffix = f"?run_id={quote(run_id, safe='')}" if run_id else ""
        return RedirectResponse(
            with_year(f"/v1/service-areas/{digest}{suffix}"), status_code=307
        )

    @router.get(
        "/v1/service-areas/{buildHash}",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "area_hourly",
            CACHE_KEY: "immutable",
            READS_KEY: ["pub.service_area", "metadata.build_definition"],
        },
    )
    def service_areas(request: Request, buildHash: str, run_id: str | None = None) -> Any:  # noqa: N803 (the contract's name)
        """Immutable: the address is the content hash, so the same address always holds the same bytes. A hash that is not the run's current one is a 404
        (never the new body under an old address), and the ETag answers If-None-Match with 304. Caching headers are the middleware's (private, immutable,
        Vary Authorization); the route sets only the ETag."""
        if (
            store.service_area_hash(run_id, request.scope["audience_view"]) != buildHash
        ):  # answered from the recorded hash: a stale address builds nothing
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        headers = {
            "ETag": f'"{buildHash}"'
        }  # the address is the recorded hash, so a 304 needs no geometry
        if request.headers.get("if-none-match") == headers["ETag"]:
            return Response(status_code=304, headers=headers)
        body, digest = store.service_areas(
            run_id, request.scope["audience_view"]
        )  # builds the collection and checks it against the record
        return JSONResponse(content=body, headers={"ETag": f'"{digest}"'})
