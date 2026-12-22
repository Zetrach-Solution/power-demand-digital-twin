"""The member exports: the hourly series of one station or one area (`/v1/export/series`), the substation list as a file and as a count
(`/v1/export/stations`, `/v1/export/stations/count`), and the whole-year file of one published dataset (`/v1/export/dataset`). Each file is recorded
with dt.disclosure.release once it exists."""

import hashlib
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from dt import disclosure
from dt.api import app as api
from dt.api import dataset_export, datasets, series_export, station_list_export
from dt.api.app import GRAIN_KEY, HEAD_KEY, MEDIA_KEY, READS_KEY


def add_routes(router: APIRouter, store: Any, files: Any = None) -> None:
    @router.get(
        "/v1/export/dataset",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_hourly",
            MEDIA_KEY: "bytes",
            READS_KEY: [
                "pub.station",
                "pub.area",
                "pub.station_series",
                "pub.station_headroom",
                "pub.headroom_load",
                "pub.headroom_flags",
                "pub.product_copy",
                "metadata.build_info",
                "metadata.build_definition",
            ],
        },
    )
    def dataset_file(request: Request, dataset: str, format: str) -> Any:
        """The whole-year file of one published dataset, as the catalogue (`/v1/datasets`) lists it: `format` is parquet or csv. The file is an export of the
        latest sealed run (dt/api/dataset_export.py), built once and then served as stored; it is checked against its recorded sha256 before it is sent, and
        each delivery is recorded with dt.disclosure.release, with the run id and the sha256, by the token's pseudonymous subject. The route's grain is the
        finest a dataset has (station_hourly); the release records the dataset's own. Signed-in members and the lab; no run id in the file, its name or a header.
        At most `dataset_export.max_concurrent` files are sent at once (governance/policies/disclosure.yaml); above it the answer is 503 busy. HEAD answers the
        headers from the file's record, its Content-Length included, and builds, reads, hashes and records nothing."""

        def refuse(status: int, code: str, message: str, **more: Any) -> JSONResponse:
            return JSONResponse(
                status_code=status, content=dict({"code": code, "message": message}, **more)
            )

        def not_on() -> JSONResponse:
            return refuse(503, "not-available", "the dataset downloads are not switched on")

        if format not in dataset_export.FORMATS:
            return refuse(
                400, "bad-request", "dataset names a published dataset and format is parquet or csv"
            )
        name = request.scope.get("audience_name") or "public"
        if name not in ("authenticated", "partner", "internal"):
            return refuse(
                403, "refused", "the dataset files are for signed-in members", refusedBy="audience"
            )
        limit = dataset_export.max_concurrent(disclosure.policy())
        if (
            files is None
            or limit is None
            or disclosure.audit_problem() is not None
            or files.problem() is not None
        ):
            return not_on()
        try:
            found = datasets.load()
        except (datasets.DefinitionError, ValueError) as e:
            logging.getLogger(__name__).error("the dataset files are not served: %s", e)
            return not_on()
        if found is None:
            return not_on()
        ds = datasets.by_id(found, dataset)
        view = request.scope["audience_view"]
        run = store.run(None, view)
        if ds is None or run is None:
            return refuse(404, "not-found", "not found")
        if not disclosure.evaluate(
            name, ds.disclosure_grain, evidence_class="estimated", labelled=True
        ):
            return refuse(403, "refused", "refused", refusedBy="disclosure")

        def disposition(record: dict[str, Any]) -> dict[str, str]:
            saved = dataset_export.download_name(ds, format, record["built"])
            return {"Content-Disposition": f'attachment; filename="{saved}"'}

        if request.scope.get(HEAD_KEY):
            # Headers alone, from the record: nothing is built, read, hashed or recorded as delivered, and no delivery slot is taken.
            ready = files.ready(run, ds)
            if ready is None:
                return not_on()
            record = ready[format]
            return Response(
                content=b"",
                media_type=record["media"],
                headers={**disposition(record), "Content-Length": str(record["bytes"])},
            )
        if not files.begin_delivery(limit):
            return refuse(
                503, "busy", "too many dataset files are being sent at once; try again shortly"
            )
        try:
            try:
                record = files.ensure(run, ds)[format]
                body = files.path(run, ds, format).read_bytes()
            except (dataset_export.BuildError, RuntimeError, OSError) as e:
                logging.getLogger(__name__).error(
                    "dataset file %s %s not served: %s", ds.id, format, repr(e)[:300]
                )
                return not_on()
            if len(body) != record["bytes"] or hashlib.sha256(body).hexdigest() != record["sha256"]:
                logging.getLogger(__name__).error(
                    "dataset file %s %s differs from its record: not served", ds.id, format
                )
                return not_on()
            what = f"dataset file {ds.id} {format}: {record['rows']} rows, {record['bytes']} bytes, sha256 {record['sha256']}, run {run}"
            try:  # recorded only once the file is in hand: a file that cannot be read is never recorded as delivered
                disclosure.release(
                    name,
                    ds.disclosure_grain,
                    what=what,
                    actor=request.scope.get("subject") or "api",
                    evidence_class="estimated",
                    labelled=True,
                )
            except OSError:
                return not_on()
            return Response(content=body, media_type=record["media"], headers=disposition(record))
        finally:
            files.end_delivery()

    @router.get(
        "/v1/export/series",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_hourly",
            MEDIA_KEY: "bytes",
            READS_KEY: [
                "pub.station",
                "pub.station_series",
                "pub.headroom_flags",
                "pub.product_copy",
                "metadata.build_info",
            ],
        },
    )
    def series_export_route(
        request: Request,
        scope: str,
        key: str | None = None,
        area: str | None = None,
        vars: str | None = None,
        lang: str = "en",
    ) -> Any:
        """The estimated net flow, total demand and PV of one substation or of every substation of one area, as one CSV file (dt/api/series_export.py). The grain is
        station_hourly: every station with a series goes in, and each request is recorded with dt.disclosure.release
        (the audit location is a setting, PGDT_AUDIT_PATH). Until that location is fit and a size limit is defined, the route answers 503: switching it on is a decision."""
        refuse = lambda status, code, message, **more: JSONResponse(
            status_code=status, content=dict({"code": code, "message": message}, **more)
        )  # noqa: E731
        names, target = series_export.variables(vars), (key if scope == "station" else area)
        if (
            scope not in series_export.SCOPES
            or lang not in series_export.LANGS
            or names is None
            or not target
            or (scope == "station") == (area is not None)
            or (scope == "area") == (key is not None)
        ):
            return refuse(
                400,
                "bad-request",
                "scope must be station with key, or area with area; vars and lang as the contract says",
            )
        name = request.scope.get("audience_name") or "public"
        if name not in ("authenticated", "partner", "internal"):
            return refuse(
                403, "refused", "the series export is for signed-in members", refusedBy="audience"
            )
        limit = (disclosure.policy().get("series_export") or {}).get("max_stations")
        if disclosure.audit_problem() is not None or not isinstance(limit, int) or limit < 1:
            return refuse(503, "not-available", "the series export is not switched on")
        view = request.scope["audience_view"]
        actor = (
            request.scope.get("subject") or "api"
        )  # the verified token's pseudonymous subject: the audit alone shows who received what
        found = store.series_export_stations(scope, target, None, view)
        if found is None:
            return refuse(404, "not-found", "not found")
        run, stations = found
        left = {"no_series": 0}
        included = []
        for s in stations:
            why = api.series_left_out(s)
            if why:
                left[why] += 1
            else:
                included.append(s)
        if not included:
            return refuse(404, "not-found", "not found")
        if len(included) > limit:
            return refuse(
                413,
                "too-large",
                f"a request may hold at most {limit} stations; ask for one station",
                limit=limit,
            )
        what = f"series export {scope} {target}: {len(included)} stations"
        copy, built = store.series_export_copy(run, lang, view)
        arrays = store.series_export_arrays(run, [s["station_key"] for s in included], view)
        body = b"".join(
            series_export.chunks(
                copy,
                built=built,
                scope=scope,
                target=target,
                names=names,
                stations=included,
                arrays=arrays,
                left_out=left,
            )
        )
        try:  # recorded only once the file exists: a build that cannot make it never writes "delivered"
            disclosure.release(
                name,
                "station_hourly",
                what=what,
                actor=actor,
                evidence_class="estimated",
                labelled=True,
            )
        except OSError:
            return refuse(503, "not-available", "the series export is not switched on")
        filename = "series-" + "".join(c if c.isalnum() else "-" for c in target) + ".csv"
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def _station_list(
        request: Request, geometry: bool, enforce_limit: bool = True, file: bool = True
    ) -> tuple[JSONResponse | None, Any]:
        """The checks the two station-list routes share, in order: the shape of the request (400), the audience (403), the switch (503), the rows (404, 409, 400, 413).
        Returns (None, context) or (the refusal, None); nothing is read before the audience and the switch have answered. The count route does not enforce the limit: it says `fits`."""
        refuse = lambda status, code, message, **more: JSONResponse(
            status_code=status, content=dict({"code": code, "message": message}, **more)
        )  # noqa: E731
        q = request.query_params
        problem = station_list_export.request_problem(q, file)
        filters = (
            station_list_export.clean_filters(q.get("filters")) if q.get("scope") == "list" else ""
        )
        units = (
            station_list_export.parse_units(q.get("units")) if q.get("scope") == "list" else None
        )
        if problem or filters is None or (q.get("scope") == "list" and units is None):
            return refuse(
                400,
                "bad-request",
                problem
                or "units must be a base64url bitmask and filters short text without control characters",
            ), None
        name = request.scope.get("audience_name") or "public"
        if name not in ("authenticated", "partner", "internal"):
            return refuse(
                403,
                "refused",
                "the station list export is for signed-in members",
                refusedBy="audience",
            ), None
        limit = (disclosure.policy().get("station_list_export") or {}).get("max_stations")
        if disclosure.audit_problem() is not None or not isinstance(limit, int) or limit < 1:
            return refuse(503, "not-available", "the station list export is not switched on"), None
        scope = q["scope"]
        target = q.get("area") if scope == "area" else q.get("key")
        try:
            found = store.station_list(
                scope, target, units, q.get("build"), geometry, request.scope["audience_view"]
            )
        except station_list_export.NoBuildDate:  # a build with no build date is incomplete: a 503 like the copy rows, never a 500; other errors stay loud
            return refuse(503, "not-available", "the station list export is not switched on"), None
        if found == "stale":
            return refuse(
                409,
                "stale-build",
                "the list belongs to an earlier build: reload the page and ask again",
            ), None
        if found == "bad":
            return refuse(
                400, "bad-request", "the list names a unit this build does not hold"
            ), None
        if found is None:
            return refuse(404, "not-found", "not found"), None
        if enforce_limit and len(found["rows"]) > limit:
            return refuse(
                413,
                "too-large",
                f"a file may hold at most {limit} stations: narrow the list or ask for one area",
                limit=limit,
            ), None
        return None, {
            "name": name,
            "scope": scope,
            "target": target,
            "filters": filters,
            "found": found,
            "limit": limit,
        }

    @router.get(
        "/v1/export/stations/count",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_summary",
            READS_KEY: ["pub.station", "pub.area", "metadata.build_info"],
        },
    )
    def station_list_count(
        request: Request,
        scope: str,
        lang: str | None = None,
        units: str | None = None,
        build: str | None = None,
        filters: str | None = None,
        area: str | None = None,
        key: str | None = None,
    ) -> Any:
        """How many stations the station-list file will hold, for the panel to say before the click: the same checks as the file, no rows built, nothing recorded."""
        refusal, ctx = _station_list(request, False, enforce_limit=False, file=False)
        if refusal is not None:
            return refusal
        n = len(ctx["found"]["rows"])
        return {
            "scope": ctx["scope"],
            "stations": n,
            "limit": ctx["limit"],
            "fits": n <= ctx["limit"],
            "builtOn": ctx["found"]["built"],
        }

    @router.get(
        "/v1/export/stations",
        response_model=None,
        openapi_extra={
            GRAIN_KEY: "station_summary",
            MEDIA_KEY: "bytes",
            READS_KEY: [
                "pub.station",
                "pub.area",
                "pub.service_area",
                "pub.headroom_load",
                "pub.station_headroom",
                "pub.headroom_flags",
                "pub.product_copy",
                "pub.key_number",
                "metadata.build_info",
            ],
        },
    )
    def station_list_file(
        request: Request,
        scope: str,
        format: str | None = None,
        lang: str | None = None,
        units: str | None = None,
        build: str | None = None,
        filters: str | None = None,
        area: str | None = None,
        key: str | None = None,
    ) -> Any:
        """The substation grid's rows as one CSV or GeoJSON file (dt/api/station_list_export.py). Grain station_summary: a per-station summary, never an hourly value. Each
        request that makes a file is recorded with dt.disclosure.release once the file exists, by the token's pseudonymous subject (the audit location is PGDT_AUDIT_PATH)."""
        refusal, ctx = _station_list(request, request.query_params.get("format") == "geojson")
        if refusal is not None:
            return refusal
        fail = lambda: JSONResponse(
            status_code=503,
            content={
                "code": "not-available",
                "message": "the station list export is not switched on",
            },
        )  # noqa: E731
        lang, fmt, found = (
            request.query_params.get("lang", "en"),
            request.query_params.get("format", "csv"),
            ctx["found"],
        )
        view, name = request.scope["audience_view"], ctx["name"]
        what = f"station list export {ctx['scope']}: {len(found['rows'])} stations"
        if not disclosure.evaluate(
            name, "station_summary", evidence_class="estimated", labelled=True
        ):  # refused before any row is rendered
            return JSONResponse(
                status_code=403,
                content={"code": "refused", "message": "refused", "refusedBy": "disclosure"},
            )
        try:
            copy, share = store.station_list_copy(found["run"], lang, view)
            render = (
                station_list_export.render_csv
                if fmt == "csv"
                else station_list_export.render_geojson
            )
            body = render(
                copy,
                copy["Headroom, caveat, member, lead"],
                built=found["built"],
                share=share,
                filters=ctx["filters"],
                rows=found["rows"],
            )
        except (RuntimeError, ValueError):
            return fail()  # an incomplete build: no file, and nothing recorded as delivered
        try:  # recorded only once the file exists
            disclosure.release(
                name,
                "station_summary",
                what=what,
                actor=request.scope.get("subject") or "api",
                evidence_class="estimated",
                labelled=True,
            )
        except OSError:
            return fail()
        media = "text/csv; charset=utf-8" if fmt == "csv" else "application/geo+json"
        return Response(
            content=body,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="{station_list_export.file_name(ctx["scope"], found["built"], fmt)}"'
            },
        )
