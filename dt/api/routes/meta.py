"""The routes that carry no station data: health, the public copy and key numbers, the version, the file catalogue and the register of sources."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from dt.api import app as api
from dt.api import disclose
from dt.api.app import GRAIN_KEY, READS_KEY


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get("/healthz", response_model=None)
    def healthz() -> Any:
        return {"status": "ok"}

    @router.get(
        "/v1/copy",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={GRAIN_KEY: "area_hourly", READS_KEY: ["pub.product_copy"]},
    )  # text, no station data: the coarsest grain; public by design (PUBLIC_PATHS)
    def product_copy(
        request: Request, response: Response, lang: str | None = None, run_id: str | None = None
    ) -> Any:  # lang and run_id are held to the contract by the ParameterValidator (app.py)
        found = store.copy(run_id, lang, disclose.MEMBER)
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        order = store.copy_order(run_id, disclose.MEMBER)
        if order is not None:
            response.headers["X-Copy-Order"] = str(
                order
            )  # which copy commit this load holds, as an integer; absent when the run recorded none
        return found

    @router.get(
        "/v1/key-numbers",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={GRAIN_KEY: "area_hourly", READS_KEY: ["pub.key_number"]},
    )  # figures, no station data; public by design (PUBLIC_PATHS)
    def key_numbers(run_id: str | None = None) -> Any:
        found = store.key_numbers(run_id, disclose.MEMBER)
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return found

    @router.get(
        "/v1/version",
        **api.route("area_hourly", ["metadata.build_info", "metadata.build_definition"]),
    )  # no station data: the coarsest grain; the audience is still required
    def version() -> Any:
        return store.version()

    @router.get(
        "/v1/fiscal-years",
        **api.route("area_hourly", ["metadata.build_info", "metadata.build_definition"]),
    )  # the sealed builds a caller may pin with `fy` (#1935): no station data, the grain /v1/version uses; the audience is required
    def fiscal_years(request: Request) -> Any:
        return store.fiscal_years(request.scope["audience_view"])

    @router.get(
        "/v1/files",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "area_hourly",
            READS_KEY: [
                "pub.frames",
                "pub.lens_frame",
                "pub.lens_unit",
                "metadata.build_info",
                "metadata.build_definition",
            ],
        },
    )  # a list of files, with no value in it
    def data_files(request: Request, run_id: str | None = None) -> Any:
        """The catalogue of downloadable data files: codes and measures, never wording (the product copy names each file by its id)."""
        found = store.files(run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return found

    @router.get(
        "/v1/register-sources",
        **api.route("area_hourly", [], files=["dt/api/register_sources.json"]),
    )  # the register of public sources: text and addresses, no station data; behind the token (it is not on PUBLIC_PATHS)
    def register_sources() -> Any:
        return api._register_sources()
