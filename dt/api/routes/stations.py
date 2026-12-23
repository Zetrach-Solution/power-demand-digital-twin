"""One station's hourly series and what is derived from it: the headroom series, the series as JSON and as float16 bytes, the typical days and the
duration curve, and the statistic of every station (the colour of the map)."""

from typing import Any

import numpy as np
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from dt.api import app as api
from dt.api import disclose
from dt.api.app import (
    GRAIN_KEY,
    MEDIA_KEY,
    MEMBER_REFUSED,
    READS_KEY,
    STATISTIC_X,
    STATISTIC_X_MAX,
)
from dt.api.store import SERIES_COLUMN, STATISTICS


def add_routes(router: APIRouter, store: Any) -> None:
    @router.get(
        "/v1/stations/{key:path}/headroom/series",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly",
            [
                "pub.station_headroom",
                "pub.headroom_load",
                "pub.station_series",
                "metadata.build_info",
                "metadata.build_definition",
            ],
        ),
    )  # registered before the series routes: their greedy key would take this path
    def headroom_series(request: Request, key: str, kind: str, run_id: str | None = None) -> Any:
        found = store.headroom_series(key, kind, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        body = {"values": found[1]}
        if request.scope["audience_view"] == disclose.INTERNAL:
            body["runId"] = found[0]
        return body

    @router.get(
        "/v1/station-statistics",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_hourly",
            READS_KEY: ["pub.station", "pub.service_area", "pub.station_series"],
        },
    )
    def station_statistics(
        request: Request, variable: str, stat: str, p: str | None = None, x: str | None = None
    ) -> Any:
        refused = JSONResponse(status_code=400, content=MEMBER_REFUSED)
        if variable not in SERIES_COLUMN or stat not in STATISTICS:
            return refused
        if (stat == "percentile") != (p is not None) or (stat == "hours_above") != (x is not None):
            return (
                refused  # p goes with percentile and x with hours_above, and each is required there
            )
        percentile = threshold = None
        if p is not None:
            if not (p.isascii() and p.isdigit()) or not 1 <= int(p) <= 99:
                return refused
            percentile = int(p)
        if x is not None:
            if not STATISTIC_X.fullmatch(x) or abs(float(x)) > STATISTIC_X_MAX:
                return refused
            threshold = float(x)
        found = store.station_statistics(
            variable, stat, percentile, threshold, None, request.scope["audience_view"]
        )
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        run, values = found
        body = {"values": values}
        if request.scope["audience_view"] == disclose.INTERNAL:
            body["runId"] = run
        return body

    @router.get(
        "/v1/stations/{key:path}/series.bin",
        dependencies=api.FISCAL_YEAR,
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_hourly",
            MEDIA_KEY: "bytes",
            READS_KEY: ["pub.station_series", "pub.station"],
        },
    )
    def station_series_bin(request: Request, key: str, run_id: str | None = None) -> Any:
        found = store.station_year(key, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        year = found[1]
        return Response(
            content=b"".join(year[name].astype("<f2").tobytes() for name in ("net", "gross", "pv")),
            media_type="application/octet-stream",
        )

    @router.get(
        "/v1/stations/{key:path}/series",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly",
            ["pub.station_series", "metadata.build_info", "metadata.build_definition"],
        ),
    )
    def station_series(request: Request, key: str, run_id: str | None = None) -> Any:
        found = store.station_year(key, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        run, year = found
        body = {name: [float(v) for v in year[name]] for name in ("net", "gross", "pv")}
        if request.scope["audience_view"] == disclose.INTERNAL:
            body["runId"] = run
        return body

    @router.get(
        "/v1/stations/{key:path}/typical",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly",
            ["pub.station_typical", "metadata.build_info", "metadata.build_definition"],
        ),
    )
    def station_typical(request: Request, key: str, run_id: str | None = None) -> Any:
        found = store.typical_days(key, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        body = {"values": found[1]}
        if request.scope["audience_view"] == disclose.INTERNAL:
            body["runId"] = found[0]
        return body

    @router.get(
        "/v1/stations/{key:path}/duration",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_hourly",
            ["pub.station_series", "metadata.build_info", "metadata.build_definition"],
        ),
    )
    def station_duration(
        request: Request, key: str, variable: str, run_id: str | None = None
    ) -> Any:
        if variable not in SERIES_COLUMN:
            return JSONResponse(
                status_code=400,
                content={
                    "code": "bad-request",
                    "message": "variable must be one of net, pv, demand",
                },
            )
        found = store.station_year(key, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        run, year = found
        body = {
            "values": [round(float(v), 4) for v in np.sort(year[SERIES_COLUMN[variable]])[::-1]]
        }
        if request.scope["audience_view"] == disclose.INTERNAL:
            body["runId"] = run
        return body
