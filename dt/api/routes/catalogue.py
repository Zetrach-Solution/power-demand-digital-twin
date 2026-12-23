"""What a client loads to find its way: the station search, the bundle (every unit's description, no hourly value), the opening finding, and the
catalogue of published datasets (`/v1/datasets`, generated from dbt's manifest by dt/api/datasets.py, with each dataset's files counted by
dt/api/dataset_export.py)."""

import logging
import unicodedata
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from dt import disclosure
from dt.api import app as api
from dt.api import dataset_export, datasets
from dt.api.app import (
    GRAIN_KEY,
    MEMBER_REFUSED,
    READS_KEY,
    SEARCH_DEFAULT_LIMIT,
    SEARCH_MAX_LIMIT,
    SEARCH_MAX_QUERY,
)
from dt.core import disclosure_rules as rules

NOT_ON = {"code": "not-available", "message": "the dataset downloads are not switched on"}


def dataset_entry(ds: datasets.Dataset, files: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """One catalogue row: the definition's facts and the two files' measures. None when the two files disagree on what they hold (a half-rebuilt pair)."""
    first = files[dataset_export.FORMATS[0]]
    counted = ("rows", "stations", "areas", "period")
    if any(files[fmt][k] != first[k] for fmt in dataset_export.FORMATS for k in counted):
        return None
    return {
        "id": ds.id,
        "group": ds.group,
        "copy": ds.copy,
        "description": ds.description,
        "unit": ds.unit,
        "grain": ds.grain,
        "period": first["period"],
        "areas": first["areas"],
        "stations": first["stations"],
        "columns": [
            {"name": c.name, "description": c.description, "type": c.data_type, "unit": c.unit}
            for c in ds.columns
        ],
        "files": [
            {
                "format": fmt,
                "media": files[fmt]["media"],
                "packaging": files[fmt]["packaging"],
                "bytes": files[fmt]["bytes"],
                "rows": files[fmt]["rows"],
                "sha256": files[fmt]["sha256"],
                "href": f"/v1/export/dataset?dataset={ds.id}&format={fmt}",
            }
            for fmt in dataset_export.FORMATS
        ],
    }


def add_routes(router: APIRouter, store: Any, files: Any = None) -> None:
    @router.get(
        "/v1/datasets",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "area_hourly",
            READS_KEY: [
                "pub.station",
                "pub.area",
                "metadata.build_info",
                "metadata.build_definition",
            ],
        },
    )  # a list of datasets with counts and sizes, and no value in it: the coarsest grain, like /v1/files
    def dataset_catalogue(request: Request) -> Any:
        """The published datasets whose whole-year files are ready, in the page's order: each with its group, its copy key, unit, grain, the period, areas and
        substations counted from its file, its columns, and its two files (format, size, rows, sha256, download path). A dataset whose files are not built
        yet is left out and its build is started; a dataset the manifest does not mark published is never listed. No run id and no version: the dataset
        version of decision 0049 cannot be computed yet, so none is given."""
        if (
            files is None
            or files.problem() is not None
            or disclosure.audit_problem() is not None
            or dataset_export.max_concurrent(disclosure.policy()) is None
        ):
            return JSONResponse(
                status_code=503, content=NOT_ON
            )  # a row whose button could only answer 503 is not listed
        try:
            found = datasets.load()
        except (datasets.DefinitionError, ValueError) as e:
            logging.getLogger(__name__).error("the dataset catalogue is not served: %s", e)
            return JSONResponse(status_code=503, content=NOT_ON)
        if found is None:
            return JSONResponse(status_code=503, content=NOT_ON)
        view = request.scope["audience_view"]
        run = store.run(None, view)
        built = store.built_on(run, view) if run else None
        if run is None or built is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        rows, missing = [], []
        for ds in found:
            ready = files.ready(run, ds)
            entry = dataset_entry(ds, ready) if ready is not None else None
            if entry is None:
                missing.append(ds)
            else:
                rows.append(entry)
        if missing:
            files.start_warm(run, missing)
        return {"builtOn": built, "datasets": rows}

    @router.get(
        "/v1/stations",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "area_hourly",
            ["pub.station", "pub.service_area", "metadata.build_info", "metadata.build_definition"],
        ),
    )  # an identity list with no value: the coarsest grain, like /v1/version; the audience is still required
    def stations_search(
        request: Request, q: str | None = None, limit: str | None = None, run_id: str | None = None
    ) -> Any:
        """Find a station by the start of its name or register key. The answer names stations (key, name, area, primary voltage, a point) and carries no value; the
        answer is capped at 20, which keeps it a search box and its payload small (the bundle already lists the units). An unknown parameter, a missing or over-long q, or a bad limit is the one fixed 400."""
        text = unicodedata.normalize("NFKC", q or "").strip()
        try:
            count = SEARCH_DEFAULT_LIMIT if limit is None else int(limit)
        except ValueError:
            count = 0
        if (
            not text
            or len(text) > SEARCH_MAX_QUERY
            or any(unicodedata.category(c) == "Cc" for c in text)
            or not 1 <= count <= SEARCH_MAX_LIMIT
        ):
            return JSONResponse(status_code=400, content=MEMBER_REFUSED)
        found = store.search_stations(text, count, run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return {"query": text, "limit": count, **found}

    @router.get(
        "/v1/bundle",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "station_summary",
            [
                "pub.station",
                "pub.station_series",
                "pub.headroom_load",
                "pub.service_area",
                "pub.headroom_flags",
                "pub.area",
                "pub.finding",
                "metadata.build_info",
                "metadata.build_definition",
            ],
            internal_reads=["pub_internal.station_internal", "pub_internal.finding"],
        ),
    )  # a per-station description (identity, capacity, eligibility) and no hourly value; the internal view adds the engine layer and the strict finding
    def bundle(request: Request, run_id: str | None = None) -> Any:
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
        found = store.bundle(run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return api.bundle_with_export(found)

    @router.get(
        "/v1/findings/opening",
        dependencies=api.FISCAL_YEAR,
        **api.route(
            "area_hourly",
            ["pub.finding", "metadata.build_info", "metadata.build_definition"],
            internal_reads=["pub_internal.finding"],
        ),
    )  # an area share and one example station's net at one hour: the coarse build value the bundle also carries
    def findings_opening(request: Request, run_id: str | None = None) -> Any:
        found = store.opening_finding(run_id, request.scope["audience_view"])
        if found is None:
            return JSONResponse(
                status_code=404, content={"code": "not-found", "message": "not found"}
            )
        return found
