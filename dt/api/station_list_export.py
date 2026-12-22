"""The member station-list export: the substation grid's rows as one CSV or GeoJSON file (docs/design/spec-station-grid.md, section Export; decision 0027 class 6, Zetrach-Solution/power-grid-dt-history#1190).

What the file holds, and why:

  * One row per substation of the scope, in the register's fixed order (the area's place in the bundle's area list, then the register key), whatever order the grid is sorted
    in: the file is the grid's rows, not its sort.
  * The grid's columns: station_key, station_name, area, municipality, operating_capacity_mw, headroom_load_mw, headroom_generation_mw, headroom_note, caveat. A station that
    has no value has an empty cell, never zero, and the file says nothing about why beyond the grid's own sentence (no flag reason code, no tier, no basis marker, no engine layer).
  * No run id, estimate version, build id or release anywhere (name, header, column): the build date takes their place.
  * GeoJSON carries the same properties plus the station's service area exactly as the build holds it (Polygon or MultiPolygon, the point for a unit that has none, null for
    the unplaced ones). Nothing is computed here.
  * The list scope names the bundle's unit indexes as a bitmask (`units=<base64url>`: bit i of byte i//8, least significant first, is unit i) and the build they belong to
    (`build=<hash>`): the API serves GET only, and a list of thousands of keys does not fit in a URL. The mask for 5,968 units is 746 bytes, 995 characters, whatever the list,
    so the worst case is fixed (a list of ranges would reach 15 KB, over what the server reads in a request line and headers). The `build` hash is the one the bundle carries;
    a different one is a stale page and is refused, so a shifted index can never name the wrong station.
  * An empty headroom cell is explained by the grid's own member-safe sentence (`headroom_note`: no series of its own, or total demand below zero), and by nothing else; the
    held-back designation is shown nowhere (the Validator's ruling on #281, 2026-11-11).

This is a byte route: the middleware does not run member disclosure over a body that is not JSON, so what the file holds is decided here and in `PubStore.station_list_*`,
and tests/unit/test_api_station_list_export.py reads the file against the hidden names.
"""

import base64
import csv
import io
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from starlette.datastructures import QueryParams

from dt.api import export, series_export

SCOPES = ("list", "area", "station")
FORMATS = ("csv", "geojson")
LANGS = export.LANGS
COLUMNS = (
    "station_key",
    "station_name",
    "area",
    "municipality",
    "operating_capacity_mw",
    "headroom_load_mw",
    "headroom_generation_mw",
    "headroom_note",
    "caveat",
)
COPY_STEM = "workbench"
COPY_ROWS = (
    "Export file, list, title",
    "Export file, filters",
    "Export file, filters, none",
    "Export file, list, units",
    "Export file, counts",
    "Series export, terms",
)  # the PM's rows (workbench.md, Export file)
HEADROOM_ROWS = (
    "Headroom, caveat, member",
    "Headroom, caveat, member, lead",
    "memberReason.noOwnSeries",
    "memberReason.negativeDemand",
)  # headroom.md: the file's caveat, the row phrase, the two reasons the grid says
PARAMS = {
    "list": {"scope", "format", "lang", "units", "build", "filters"},
    "area": {"scope", "format", "lang", "area"},
    "station": {"scope", "format", "lang", "key"},
}
MAX_FILTERS = 300


class NoBuildDate(RuntimeError):
    """The build has no build date, so it is incomplete: the route answers 503. Any other RuntimeError (no DSN, a wrong role) is not this and stays loud."""


_MASK = re.compile(r"^[A-Za-z0-9_-]{1,1100}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_BUILD = re.compile(r"^[0-9a-f]{12}$")


def parse_units(text: object) -> list[int] | None:
    """The bundle's unit indexes from the base64url bitmask, as a sorted list; None for any other shape (not base64url, not a whole byte count, no bit set)."""
    if not isinstance(text, str) or not _MASK.match(text) or len(text) % 4 == 1:
        return None
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        return None
    out = [8 * i + b for i, byte in enumerate(raw) for b in range(8) if byte >> b & 1]
    return out or None


def mask(indexes: Sequence[int]) -> str:
    """The bitmask text for unit indexes (the inverse of parse_units; the panel does the same in its own language, and the tests hold the two to one rule)."""
    top = max(indexes)
    raw = bytearray(top // 8 + 1)
    for i in indexes:
        raw[i // 8] |= 1 << (i % 8)
    return base64.urlsafe_b64encode(bytes(raw)).decode("ascii").rstrip("=")


def clean_filters(text: str | None) -> str | None:
    """The filters text for the header, or None when it is longer than the limit or holds a control character."""
    if text is None:
        return ""
    return text.strip() if len(text) <= MAX_FILTERS and not _CONTROL.search(text) else None


def request_problem(query_params: QueryParams, file: bool = True) -> str | None:
    """None when the query holds exactly the parameters its scope takes, each once; else a reason for the 400. Format and lang have their defaults; the rest are required.
    `file` False is the count route: it makes no file, so `format` is a parameter it does not take."""
    scope = query_params.get("scope")
    if scope not in SCOPES:
        return "scope must be list, area or station"
    names = set(query_params.keys())
    if names - (PARAMS[scope] if file else PARAMS[scope] - {"format"}) or any(
        len(query_params.getlist(n)) > 1 for n in names
    ):
        return "a parameter this scope does not take, or a repeat"
    if (file and query_params.get("format", "csv") not in FORMATS) or query_params.get(
        "lang", "en"
    ) not in LANGS:
        return "format must be csv or geojson and lang en or ja"
    need = {"list": ("units", "build"), "area": ("area",), "station": ("key",)}[scope]
    if any(not query_params.get(n) for n in need):
        return "the scope's parameters are missing"
    if scope == "list" and not _BUILD.match(query_params.get("build")):  # type: ignore[arg-type]  # set: the check above refuses an empty build
        return "build is not a build hash"
    return None


def file_name(scope: str, built: str, fmt: str) -> str:
    return f"pgdt_list_{scope}_{built}.{fmt}"


def fill(template: str, **values: object) -> str:
    return series_export.fill(template, **values)


def header(
    copy: Mapping[str, str],
    *,
    built: str,
    share: float,
    filters: str,
    rows: Sequence[Mapping[str, Any]],
) -> list[tuple[str, str]]:
    """The header block as a list of (key, sentence). The station count is counted from the rows; every sentence is a copy row."""
    return [
        ("title", fill(copy["Export file, list, title"], built=built)),
        (
            "filters",
            fill(copy["Export file, filters"], filters=filters)
            if filters
            else fill(copy["Export file, filters, none"]),
        ),
        ("units", fill(copy["Export file, list, units"], share=share)),
        ("counts", fill(copy["Export file, counts"], stations=len(rows))),
        ("caveat", fill(copy["Headroom, caveat, member"], built=built)),
        ("terms", fill(copy["Series export, terms"])),
    ]


REASON_ROW = {
    "noOwnSeries": "memberReason.noOwnSeries",
    "negativeDemand": "memberReason.negativeDemand",
}
FLAG_TO_REASON = {
    "series-shared": "noOwnSeries",
    "no-covariates": "noOwnSeries",
    "negative-demand": "negativeDemand",
}  # the grid's own mapping (HeadroomDisplay.tsx)


def _values(r: Mapping[str, Any], caveat: str, copy: Mapping[str, str]) -> list[Any]:
    has_value = r["load_mw"] is not None or r["generation_mw"] is not None
    code = (
        None
        if r["generation_mw"] is not None
        else (r["member_reason"] or FLAG_TO_REASON.get(r["flag_reason"]))
    )
    note = copy[REASON_ROW[code]] if code in REASON_ROW else None
    return [
        r["station_key"],
        r["name"],
        r["utility"],
        r["municipality"],
        r["operating_capacity_mw"],
        r["load_mw"],
        r["generation_mw"],
        note,
        caveat if has_value else None,
    ]


def render_csv(
    copy: Mapping[str, str],
    caveat: str,
    *,
    built: str,
    share: float,
    filters: str,
    rows: Sequence[Mapping[str, Any]],
) -> bytes:
    """The file as bytes: UTF-8 with a byte order mark, CRLF, the `#` header block, the column row, then one row per station."""
    block = header(copy, built=built, share=share, filters=filters, rows=rows)
    return write_csv(block, COLUMNS, (_values(r, caveat, copy) for r in rows))


def write_csv(
    block: Sequence[tuple[str, str]], columns: Sequence[str], rows: Iterable[Sequence[Any]]
) -> bytes:
    """The one CSV writer of the member files (this one and dt/api/scenario_export.py), RFC 4180: UTF-8 with a byte order mark, CRLF, the `#` header
    block, the column row, then the rows, each cell through `export.cell` (None is an empty cell, a formula is defused)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for _, line in block:
        out.write("# " + line + "\r\n")
    writer.writerow(columns)
    for r in rows:
        writer.writerow([export.cell(v) for v in r])
    return (export.BOM + out.getvalue()).encode("utf-8")


def geometry_of(r: Mapping[str, Any]) -> Any:
    """A station's geometry as the build holds it: its service area, else its label point, else null (an unplaced station)."""
    if r["geometry"] is None and r["label_lon"] is not None and r["label_lat"] is not None:
        return {"type": "Point", "coordinates": [r["label_lon"], r["label_lat"]]}
    return r["geometry"]


def write_geojson(
    block: Sequence[tuple[str, str]],
    built: str,
    columns: Sequence[str],
    features: Iterable[tuple[Any, Sequence[Any]]],
) -> bytes:
    """The one GeoJSON writer of the member files, RFC 7946: a FeatureCollection of (geometry, the CSV's values as properties); the header block and the
    data date are the foreign member `pgdt`."""
    body = {
        "type": "FeatureCollection",
        "pgdt": {"builtOn": built, "columns": list(columns), **dict(block)},
        "features": [
            {
                "type": "Feature",
                "geometry": geometry,
                "properties": dict(zip(columns, values, strict=True)),
            }
            for geometry, values in features
        ],
    }
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def render_geojson(
    copy: Mapping[str, str],
    caveat: str,
    *,
    built: str,
    share: float,
    filters: str,
    rows: Sequence[Mapping[str, Any]],
) -> bytes:
    """The file as bytes: a FeatureCollection whose features carry the CSV's columns as properties and the service area as geometry; the header block is the `pgdt` member."""
    block = header(copy, built=built, share=share, filters=filters, rows=rows)
    return write_geojson(
        block, built, COLUMNS, ((geometry_of(r), _values(r, caveat, copy)) for r in rows)
    )
