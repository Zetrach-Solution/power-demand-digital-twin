"""The member frame: every unit's value for a span of hours (`/v1/frames`), and the whole year as one float16 file with its column list
(`/v1/frames/columns`, `/v1/frames/file`). Two functions, because the station headroom, search, bundle, export and geometry routes sit between them
in the matching order."""

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response

from dt.api import app as api
from dt.api.app import FRAME_VARIABLES, GRAIN_KEY, MEDIA_KEY, READS_KEY


def frame_variable(request: Request) -> tuple[str | None, JSONResponse | None]:
    """(variable, None) from the optional `variable` parameter (net when it is absent), or (None, the 400) for a value that is not net, pv or demand or a repeat. All three
    frames are the same units with the same blank units, so the choice changes the series and nothing about who may see it."""
    values = request.query_params.getlist("variable")
    if not values:
        return "net", None
    # a repeat is refused before the handler (the ParameterValidator, app.py)
    if values[0] not in FRAME_VARIABLES:
        return None, JSONResponse(
            status_code=400,
            content={
                "code": "bad-request",
                "message": "variable must be one of net, pv, demand",
            },
        )
    return values[0], None


def add_hour_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/frames",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly", ["pub.frames", "metadata.build_info", "metadata.build_definition"]
        ),
    )
    def frames_json(
        request: Request,
        hour: str | None = None,
        start: str = Query(None, alias="from"),
        to: str | None = None,
        run_id: str | None = None,
        variable: str | None = None,
    ) -> Any:
        variable, refusal = frame_variable(request)
        if refusal is not None:
            return refusal
        try:
            if hour is not None and start is None and to is None:
                first = last = int(hour)
            elif hour is None and start is not None and to is not None:
                first, last = int(start), int(to)
            else:
                first = last = -1
        except ValueError:
            first = last = -1
        view = request.scope["audience_view"]
        # the run's own hours (its build record's fiscal year); an unknown run is bounded by the hour only and answers 404 below
        hours = store.run_hours(run_id, view) if 0 <= first <= last else None
        if not (0 <= first <= last) or (hours is not None and last > hours - 1):
            return JSONResponse(
                status_code=400,
                content={
                    "code": "bad-request",
                    "message": "give hour, or from and to, as whole hours 0 to the run's last hour (8759, or 8783 in a fiscal year that holds 29 February) with from not after to",
                },
            )
        got = store.frame(first, last, run_id, view, variable)
        if got is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        body, run, sha = got
        etag = api.frame_etag(run, sha, view)[:-1] + f'-{first}-{last}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(content=body, headers={"ETag": etag})


def add_file_routes(router: APIRouter, store: Any) -> None:
    # The member frame: one value per unit per hour, float16, the same for both views. A unit with a series and a geometry holds its hourly series, whatever its capacity; a unit with
    # none holds NaN (dt/publish/station_frames.py, applied by dbt's stg_pub__frames). The grain declared is station_hourly.
    @router.get(
        "/v1/frames/columns",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly", ["pub.frames", "metadata.build_info", "metadata.build_definition"]
        ),
    )
    def frames_columns(
        request: Request, run_id: str | None = None, variable: str | None = None
    ) -> Any:
        variable, refusal = frame_variable(request)
        if refusal is not None:
            return refusal
        got = store.frames_info(run_id, request.scope["audience_view"], variable)
        if got is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        body, sha = got
        etag = api.frame_etag(body["runId"], sha, request.scope["audience_view"])
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(content=body, headers={"ETag": etag})

    @router.get(
        "/v1/frames/file",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_hourly",
            MEDIA_KEY: "bytes",
            READS_KEY: ["pub.frames", "metadata.build_definition"],
        },
    )
    def frames_file(
        request: Request, run_id: str | None = None, variable: str | None = None
    ) -> Any:
        variable, refusal = frame_variable(request)
        if refusal is not None:
            return refusal
        view = request.scope["audience_view"]
        got = store.frames_info(run_id, view, variable)
        if got is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        info, sha = got
        size, run = info["bytes"], info["runId"]
        etag = api.frame_etag(run, sha, view)
        headers = {
            "ETag": etag,
            "Accept-Ranges": "bytes",
            "X-Frame-Columns": "/v1/frames/columns"
            + "".join(
                f"{sep}{name}={quote(value, safe='')}"
                for sep, (name, value) in zip(
                    "?&",
                    [
                        (n, v)
                        for n, v in (
                            ("run_id", run_id),
                            ("variable", variable if variable != "net" else None),
                        )
                        if v
                    ],
                    strict=False,
                )
            ),
        }
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        wanted = api.parse_range(request.headers.get("range"), size)
        if wanted == "unsatisfiable":
            return Response(
                status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"}
            )
        first, last = wanted if wanted else (0, size - 1)
        part = store.frame_bytes(run, first, last, view, variable)
        if wanted:
            return Response(
                content=part,
                status_code=206,
                media_type="application/octet-stream",
                headers={**headers, "Content-Range": f"bytes {first}-{last}/{size}"},
            )
        return Response(content=part, media_type="application/octet-stream", headers=headers)
