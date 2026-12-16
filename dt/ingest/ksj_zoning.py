"""Japan's zoning (use districts) from MLIT's National Land Numerical Information (KSJ) A55, edition 2024, loaded through dlt, with a 500 m aggregate.

Source: KSJ A55, urban planning decisions, 2024 edition (https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A55-2024.html), CC BY 4.0 under the
Government of Japan Standard Terms of Use (https://nlftp.mlit.go.jp/ksj/other/agreement_01.html): no consent, no login, attribution required
(ATTRIBUTION, verbatim), and the processing stated. Restriction (RESTRICTION): reference information only, not for building confirmation or
real-estate disclosure; the boundaries are approximate, and may be incomplete or out of date for a given municipality.

The files. One shapefile zip per prefecture, A55-24_<pref>000_SHP.zip for prefectures 01 to 47 (about 948 MB in all), and the item's data list
A55_R6_datalist.xlsx, which gives each municipality's reference date. `--fetch` downloads the zips not on disk yet, in sequence through the
project's one polite client (dt/ingest/polite_http.py: robots.txt obeyed, a fixed gap of GAP_SECONDS, at least the 1.5 s the source asks for,
between two requests, a timeout on each), into data/zoning/ksj/ (untracked), and writes retrieval.json beside them. The data list is saved
there by hand from the item page. The operator then pins every file in data/MANIFEST.yaml (governance/data_manifest.py --write); `--check` and
`--load` read only pinned files.

Only the zoning layer is read: in each zip, every shapefile whose name ends with ZONING_LAYER_SUFFIX (one per municipality), with pyogrio. Its
attributes are found by name (FIELDS: the first of each column's candidate names the layer has, in any case); a layer without the zoning code or
the zone's name is refused, with the layer's own field names in the message. The other A55 layers (planning areas, district plans and the rest)
are not read.

What lands, in public_data:
  ksj_zoning            one row per zoning polygon (dlt): the file and layer it came from and its position there, the municipality code, the
                        zoning code as published (youto_code), the building coverage and floor-area ratios in percent where published, the
                        municipality's reference date from the data list (empty where the list gives none), and the geometry, a MultiPolygon
                        in EPSG:4326
  ksj_zoning_youto      the zoning code list (dlt): each code the files use, the zone's Japanese name as published, its English name and its
                        group (residential, commercial or industrial)
  ksj_zoning_mesh500    the aggregate, by this loader's SQL in PostGIS after the load: for each JIS half mesh (500 m) and zone group, the square
                        metres of zoning inside the cell (grid.cell_geom). A mesh with no zoning has no row: no zoning designated, not unknown.
Processing, as the terms ask us to state it: only the zoning layer is kept; a polygon that is not valid is repaired (shapely's make_valid) and
kept as its polygonal part; a feature with no geometry is left out (counted in --check); a layer in projected coordinates is transformed to
JGD2011 geographic, and JGD2011 geographic coordinates are stored as EPSG:4326 unchanged (the two agree to within a metre); the zone names
are matched to the thirteen statutory zones (ZONES); the reference date is taken from the data list; the 500 m aggregate is computed by us.
"""

import copy
import datetime as dt
import json
import pathlib
import re
import tempfile
import unicodedata
import zipfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # dlt is imported where the load runs; --check needs none of it
    from dlt.common.schema.typing import TColumnSchema


class Refused(ValueError):
    pass


# ---- the item ----------------------------------------------------------------------------------------------------------------------------
TERMS_URL = "https://nlftp.mlit.go.jp/ksj/other/agreement_01.html"
LICENSE = "CC-BY-4.0"
PUBLISHER = "Ministry of Land, Infrastructure, Transport and Tourism (MLIT), National Land Numerical Information"
PAGE = "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A55-2024.html"
FILE_URL = "https://nlftp.mlit.go.jp/ksj/gml/data/A55/A55-24/A55-24_{pref}000_SHP.zip"
EDITION = "A55-24 (2024)"
SOURCE_ID = "mlit_ksj_a55_2024"
DATASET_NAME = "KSJ A55 urban planning decisions: zoning (use districts)"
RAW_DIR = ("zoning", "ksj")  # under data/, untracked, pinned in data/MANIFEST.yaml
DATALIST = "A55_R6_datalist.xlsx"  # the item's data list, saved by hand from PAGE
GAP_SECONDS = 6.0  # between two requests: the polite client's own gap, above the 1.5 s the source asks for at least
PREFECTURES = tuple(f"{p:02d}" for p in range(1, 48))
# The attribution the terms ask for, verbatim, as the item page gives it. Written as escapes so that no literal CJK character is in the code
# (the language rule). In English: 'Source: "National Land Numerical Information (urban planning decision data)" (MLIT) (<page>), processed by us'.
ATTRIBUTION = (
    "\u51fa\u5178\uff1a\u300c\u56fd\u571f\u6570\u5024\u60c5\u5831\uff08\u90fd\u5e02\u8a08\u753b\u6c7a\u5b9a\u60c5\u5831\u30c7\u30fc\u30bf\uff09\u300d"
    "\uff08\u56fd\u571f\u4ea4\u901a\u7701\uff09\uff08"
    + PAGE
    + "\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
RESTRICTION = (
    "Reference information only: not for building confirmation or real-estate disclosure. The boundaries are approximate and may be incomplete "
    "or out of date for a given municipality; each municipality's reference date is in the data list."
)

# ---- the zones ---------------------------------------------------------------------------------------------------------------------------
# The thirteen zones of the City Planning Act (art. 8), by their statutory Japanese name, written as escapes (the language rule); the English
# name is MLIT's, and the group is ours. The codes are the files' own (youto_code): ksj_zoning_youto pairs each with its name as the files give it.
_ZONE = "\u5730\u57df"  # zone
_RESIDENTIAL = "\u4f4f\u5c45"  # residential
_EXCLUSIVE = "\u5c02\u7528"  # exclusively
_LOW_RISE = "\u4f4e\u5c64"  # low-rise
_MID_HIGH_RISE = "\u4e2d\u9ad8\u5c64"  # medium-to-high-rise
_CATEGORY_1, _CATEGORY_2 = "\u7b2c\u4e00\u7a2e", "\u7b2c\u4e8c\u7a2e"
_QUASI = "\u6e96"
_COMMERCIAL = "\u5546\u696d"
_INDUSTRIAL = "\u5de5\u696d"
GROUPS = ("residential", "commercial", "industrial")
ZONES = (
    (
        _CATEGORY_1 + _LOW_RISE + _RESIDENTIAL + _EXCLUSIVE + _ZONE,
        "category I exclusively low-rise residential zone",
        "residential",
    ),
    (
        _CATEGORY_2 + _LOW_RISE + _RESIDENTIAL + _EXCLUSIVE + _ZONE,
        "category II exclusively low-rise residential zone",
        "residential",
    ),
    (
        _CATEGORY_1 + _MID_HIGH_RISE + _RESIDENTIAL + _EXCLUSIVE + _ZONE,
        "category I exclusively medium-to-high-rise residential zone",
        "residential",
    ),
    (
        _CATEGORY_2 + _MID_HIGH_RISE + _RESIDENTIAL + _EXCLUSIVE + _ZONE,
        "category II exclusively medium-to-high-rise residential zone",
        "residential",
    ),
    (_CATEGORY_1 + _RESIDENTIAL + _ZONE, "category I residential zone", "residential"),
    (_CATEGORY_2 + _RESIDENTIAL + _ZONE, "category II residential zone", "residential"),
    (_QUASI + _RESIDENTIAL + _ZONE, "quasi-residential zone", "residential"),
    ("\u7530\u5712" + _RESIDENTIAL + _ZONE, "rural residential zone", "residential"),
    ("\u8fd1\u96a3" + _COMMERCIAL + _ZONE, "neighbourhood commercial zone", "commercial"),
    (_COMMERCIAL + _ZONE, "commercial zone", "commercial"),
    (_QUASI + _INDUSTRIAL + _ZONE, "quasi-industrial zone", "industrial"),
    (_INDUSTRIAL + _ZONE, "industrial zone", "industrial"),
    (_INDUSTRIAL + _EXCLUSIVE + _ZONE, "exclusively industrial zone", "industrial"),
)


def zone_name(published):
    """The statutory name a published zone name stands for: NFKC, no spaces, and 'category 1' and '2' written in kanji as the act writes them."""
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(published)))
    return s.replace("\u7b2c1\u7a2e", _CATEGORY_1).replace("\u7b2c2\u7a2e", _CATEGORY_2)


# ---- the zoning layer ------------------------------------------------------------------------------------------------------------------
ZONING_LAYER_SUFFIX = (
    "youto"  # the zoning layer's shapefile name ends with it, before .shp, in any case
)
# Each column's candidate field names in the layer, first match wins, compared in any case. The code and the name are required; the
# municipality code falls back to the leading five digits of the layer's file name; a ratio whose field is absent is not published.
FIELDS = {
    "municipality_code": ("Citycode", "City_code", "JCODE"),
    "youto_code": ("YoutoID", "Youto_ID", "YoutoCode", "Youto_Code"),
    "youto_name": ("YoutoName", "Youto_Name", "Youto"),
    "building_coverage_pct": ("Kenpei", "Kenpeiritsu", "BCR"),
    "floor_area_ratio_pct": ("Yoseki", "Yosekiritsu", "FAR"),
}
REQUIRED = ("youto_code", "youto_name")
# The ratios the act allows, in percent, with a margin: a value outside is a fraction or a broken file.
RATIO_RANGE = {"building_coverage_pct": (10.0, 100.0), "floor_area_ratio_pct": (10.0, 2000.0)}
# Japan, with a margin: a coordinate outside it is a swapped axis, a projected layer read as degrees, or a broken file.
LON_RANGE, LAT_RANGE = (122.0, 154.0), (20.0, 46.0)
GEOGRAPHIC_KEPT = (
    6668,
    4612,
    4326,
)  # JGD2011, JGD2000 and WGS 84 geographic: stored as EPSG:4326 unchanged
_SHAPE_PARTS = (".shp", ".shx", ".dbf", ".prj", ".cpg")


def file_name(pref):
    return f"A55-24_{pref}000_SHP.zip"


def _field(columns, key):
    """The layer's field for column `key` (FIELDS), or None."""
    lower = {c.lower(): c for c in columns}
    return next((lower[c.lower()] for c in FIELDS[key] if c.lower() in lower), None)


def zoning_layers(zip_path, workdir):
    """[(layer name, path of its .shp extracted under `workdir`)] of the zoning layers of a prefecture's zip, in the zip's order; refused when
    there is none or two share a name. Each layer's parts are extracted under plain names, so no member name reaches GDAL."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise Refused(f"{zip_path.name}: not a zip: {e}") from e
    out: list[tuple[str, pathlib.Path]] = []
    with zf:
        names = zf.namelist()
        shapes = [n for n in names if n.lower().endswith(ZONING_LAYER_SUFFIX + ".shp")]
        if not shapes:
            raise Refused(f"{zip_path.name}: no zoning layer (*{ZONING_LAYER_SUFFIX}.shp)")
        for k, shp in enumerate(shapes, start=1):
            stem = shp[:-4]
            layer = stem.rsplit("/", 1)[-1]
            if layer in (name for name, _ in out):
                raise Refused(f"{zip_path.name}: two zoning layers named {layer}")
            folder = workdir / f"{k:04d}"
            folder.mkdir()
            for n in names:
                if n[: len(stem)] == stem and n[len(stem) :].lower() in _SHAPE_PARTS:
                    (folder / f"layer{n[len(stem) :].lower()}").write_bytes(zf.read(n))
            if not (folder / "layer.dbf").exists() or not (folder / "layer.shx").exists():
                raise Refused(f"{zip_path.name}: zoning layer {layer} lacks its .dbf or .shx")
            out.append((layer, folder / "layer.shp"))
    return out


def read_layer(shp):
    """The layer as a GeoDataFrame, read with pyogrio; its text in the encoding its .cpg names, or Shift-JIS (cp932) when it has none."""
    import pyogrio

    encoding = None if shp.with_suffix(".cpg").exists() else "cp932"
    return pyogrio.read_dataframe(shp, encoding=encoding)


def _code(v, what, where):
    """A code written as a whole number, digits, or a float with no fraction."""
    if isinstance(v, bool) or v is None:
        raise Refused(f"{where}: {what} is not a code: {v!r}")
    if isinstance(v, float):
        if v != v or v != int(v):
            raise Refused(f"{where}: {what} is not a code: {v!r}")
        return int(v)
    if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit()):
        return int(v)
    if hasattr(v, "item"):  # a numpy scalar
        return _code(v.item(), what, where)
    raise Refused(f"{where}: {what} is not a code: {v!r}")


def _ratio(v, key, where):
    """A ratio in percent, or None where it is not published (empty, null or zero); refused outside RATIO_RANGE."""
    if hasattr(v, "item"):
        v = v.item()
    if v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, float) and v != v):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError) as e:
        raise Refused(f"{where}: {key} is not a number: {v!r}") from e
    if x == 0:
        return None
    lo, hi = RATIO_RANGE[key]
    if not lo <= x <= hi:
        raise Refused(f"{where}: {key} {x} is outside {lo} to {hi} percent")
    return x


def municipality(value, layer, pref, where):
    """The five-digit municipality code: the attribute's, or the leading digits of the layer's name; a six-digit code loses its check digit.
    Refused unless it is in prefecture `pref`."""
    if value is None:
        m = re.match(r"(\d{5})", layer)
        if not m:
            raise Refused(f"{where}: no municipality code, in the attributes or the layer's name")
        code = m.group(1)
    elif isinstance(value, str) and re.fullmatch(r"\d{4,6}", value.strip()):
        digits = value.strip()
        code = digits[:5] if len(digits) == 6 else digits.zfill(5)
    else:  # a number has lost its leading zero: read it as five digits, or as six with a check digit, whichever is in `pref`
        n = _code(value, "municipality code", where)
        code = next((c for c in (f"{n:05d}", f"{n:06d}"[:5]) if c[:2] == pref), f"{n:05d}")
    if len(code) != 5 or code[:2] != pref:
        raise Refused(f"{where}: municipality code {code} is not one of prefecture {pref}")
    return code


def multipolygon(geom, where):
    """(EWKT 'SRID=4326;MULTIPOLYGON(...)', the shapely MultiPolygon), or None for no geometry. An invalid polygon is repaired and kept as its
    polygonal part; anything else, or a coordinate outside Japan, is refused."""
    import shapely

    if geom is None or geom.is_empty:
        return None
    if geom.geom_type not in ("Polygon", "MultiPolygon"):
        raise Refused(f"{where}: geometry is a {geom.geom_type}, not a polygon")
    geom = shapely.force_2d(geom)
    if not geom.is_valid:
        geom = shapely.make_valid(geom)
    parts = []
    for p in shapely.get_parts(
        geom
    ):  # a repair can give a collection: keep its polygons, and the polygons of its multipolygons
        if p.geom_type == "MultiPolygon":
            parts.extend(shapely.get_parts(p))
        elif p.geom_type == "Polygon" and not p.is_empty:
            parts.append(p)
    if not parts:
        return None
    multi = shapely.MultiPolygon(parts)
    x0, y0, x1, y1 = multi.bounds
    if not (
        LON_RANGE[0] <= x0 and x1 <= LON_RANGE[1] and LAT_RANGE[0] <= y0 and y1 <= LAT_RANGE[1]
    ):
        raise Refused(
            f"{where}: geometry ({x0}, {y0}, {x1}, {y1}) is outside Japan (projected, or a swapped axis?)"
        )
    return "SRID=4326;" + shapely.to_wkt(multi, rounding_precision=-1), multi


def _geographic(frame, where):
    """The layer in geographic coordinates: kept when it has no CRS (KSJ's are JGD2011; the range check catches a projected one) or a
    geographic CRS of GEOGRAPHIC_KEPT; transformed to JGD2011 (EPSG:6668) when projected."""
    crs = frame.crs
    if crs is None or crs.to_epsg() in GEOGRAPHIC_KEPT:
        return frame
    if crs.is_geographic:
        raise Refused(f"{where}: a geographic CRS this loader does not know: {crs.to_string()}")
    return frame.to_crs(6668)


def new_tally():
    """What a pass over the files counts: rows, features with no geometry, the municipalities and those with no reference date, and the
    zone name of each code."""
    return {
        "rows": 0,
        "no_geometry": 0,
        "municipalities": set(),
        "undated": set(),
        "names": {},
        "layers": 0,
    }


def zoning_rows(zip_path, pref, dates, tally, workdir):
    """The rows of ksj_zoning from one prefecture's zip, layer by layer, feature by feature, counting into `tally`."""
    for layer, shp in zoning_layers(zip_path, workdir):
        frame = read_layer(shp)
        where = f"{zip_path.name} {layer}"
        fields = {k: _field(frame.columns, k) for k in FIELDS}
        missing = [k for k in REQUIRED if fields[k] is None]
        if missing:
            raise Refused(
                f"{where}: no field for {missing}; the layer has {sorted(c for c in frame.columns if c != 'geometry')}"
            )
        frame = _geographic(frame, where)
        tally["layers"] += 1
        records = frame.drop(columns="geometry").to_dict("records")
        for n, (props, geom) in enumerate(zip(records, frame.geometry, strict=True), start=1):
            at = f"{where} feature {n}"
            code = _code(props[fields["youto_code"]], "zoning code", at)
            name = zone_name(props[fields["youto_name"]])
            if name not in _STATUTORY:
                raise Refused(
                    f"{at}: zoning code {code} is named {name!r}, which is none of the thirteen zones"
                )
            if tally["names"].setdefault(code, name) != name:
                raise Refused(
                    f"{at}: zoning code {code} is named {name!r} here and {tally['names'][code]!r} before"
                )
            shape = multipolygon(geom, at)
            if shape is None:
                tally["no_geometry"] += 1
                continue
            muni_field = fields["municipality_code"]
            muni = municipality(None if muni_field is None else props[muni_field], layer, pref, at)
            tally["municipalities"].add(muni)
            if muni not in dates:
                tally["undated"].add(muni)
            tally["rows"] += 1
            yield {
                "source_file": zip_path.name,
                "layer": layer,
                "feature_no": n,
                "municipality_code": muni,
                "youto_code": code,
                "building_coverage_pct": None
                if fields["building_coverage_pct"] is None
                else _ratio(props[fields["building_coverage_pct"]], "building_coverage_pct", at),
                "floor_area_ratio_pct": None
                if fields["floor_area_ratio_pct"] is None
                else _ratio(props[fields["floor_area_ratio_pct"]], "floor_area_ratio_pct", at),
                "reference_date": dates.get(muni),
                "geometry": shape[0],
            }
        if len({v for v in tally["names"].values()}) != len(tally["names"]):
            raise Refused(f"{where}: one zone has two codes: {tally['names']}")


_STATUTORY = {ja: (en, group) for ja, en, group in ZONES}


def lookup_rows(names):
    """[row] of ksj_zoning_youto from {code: statutory name} (a tally's names), by code."""
    return [
        {"code": c, "name_ja": ja, "name_en": _STATUTORY[ja][0], "zone_group": _STATUTORY[ja][1]}
        for c, ja in sorted(names.items())
    ]


# ---- the data list: each municipality's reference date -------------------------------------------------------------------------------
_YEAR, _MONTH, _DAY = "\u5e74", "\u6708", "\u65e5"
_ERAS = {
    "R": 2018,
    "\u4ee4\u548c": 2018,
    "H": 1988,
    "\u5e73\u6210": 1988,
}  # Reiwa 1 is 2019, Heisei 1 is 1989
_FIRST_YEAR = "\u5143"  # 'first year' of an era


def as_date(v):
    """A date from a cell: a date or datetime, 'YYYY/M/D' (or - or .), 'YYYY<year>M<month>D<day>', or an era date ('R6.3.31', Reiwa or Heisei
    in kanji); None otherwise."""
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if not isinstance(v, str):
        return None
    s = re.sub(r"\s+", "", unicodedata.normalize("NFKC", v))
    m = re.fullmatch(
        rf"(\d{{4}})(?:[/.\-]|{_YEAR})(\d{{1,2}})(?:[/.\-]|{_MONTH})(\d{{1,2}}){_DAY}?", s
    )
    if m:
        y, mo, d = (int(g) for g in m.groups())
    else:
        eras = "|".join(map(re.escape, _ERAS))
        m = re.fullmatch(
            rf"({eras})(\d{{1,2}}|{_FIRST_YEAR})(?:\.|{_YEAR})(\d{{1,2}})(?:\.|{_MONTH})(\d{{1,2}}){_DAY}?",
            s,
        )
        if not m:
            return None
        era, ey, mo, d = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))
        y = _ERAS[era] + (1 if ey == _FIRST_YEAR else int(ey))
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


# The data list's columns, found by their headers: the code column's header holds CODE_HEADER ('code'), the date column's one of DATE_HEADERS
# ('reference', 'as of', 'date'). Written as escapes (the language rule).
CODE_HEADER = "\u30b3\u30fc\u30c9"
DATE_HEADERS = ("\u57fa\u6e96", "\u6642\u70b9", "\u5e74\u6708\u65e5")


def _code_text(v):
    """The digits of a code cell, or None: a number as it is (its leading zero lost), a text stripped."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str) and re.fullmatch(r"\d{4,6}", v.strip()):
        return v.strip()
    return None


def reference_dates(path):
    """{municipality code: reference date} from the data list. In each sheet, the header row is the first row with a cell holding CODE_HEADER
    and a cell holding one of DATE_HEADERS; every row below with a code and a date in those columns counts. A code is six digits (with its check
    digit) when any code of the list is six digits long or a number of six digits, and five otherwise; a number gets its leading zero back.
    Refused when a municipality has two dates, or when no row has both."""
    import openpyxl

    pairs: list[tuple[str, dt.date]] = []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            columns = None
            for row in ws.iter_rows(values_only=True):
                cells = list(row)
                if columns is None:
                    heads = [str(v) if v is not None else "" for v in cells]
                    code_at = next((i for i, h in enumerate(heads) if CODE_HEADER in h), None)
                    date_at = next(
                        (i for i, h in enumerate(heads) if any(d in h for d in DATE_HEADERS)), None
                    )
                    if code_at is not None and date_at is not None:
                        columns = (code_at, date_at)
                    continue
                code = _code_text(cells[columns[0]]) if len(cells) > columns[0] else None
                day = as_date(cells[columns[1]]) if len(cells) > columns[1] else None
                if code and day:
                    pairs.append((code, day))
    finally:
        wb.close()
    six = any(len(c) == 6 for c, _ in pairs)
    out: dict[str, dt.date] = {}
    for c, day in pairs:
        code = c.zfill(6 if six else 5)[:5]
        if not 1 <= int(code[:2]) <= 47:
            raise Refused(f"{path.name}: {c} is not a municipality code")
        if out.setdefault(code, day) != day:
            raise Refused(
                f"{path.name}: municipality {code} has two reference dates, {out[code]} and {day}"
            )
    if not out:
        raise Refused(
            f"{path.name}: no sheet has a code column and a reference date column with values under them"
        )
    return out


# ---- the load, through dlt -----------------------------------------------------------------------------------------------------------
# As the ingestion pilot (dt/ingest/national_holidays.py, #1173, decision 0059) and the KSJ railway slice (dt/ingest/ksj_railway.py, #1217):
# dlt writes the rows; every table is replaced by insert-from-staging, all or nothing per table; the schema contract is frozen, and Platform's
# migration (migrate_202612161800) owns the DDL. The polygons' resource reads the zips one at a time, so the national load never holds the
# whole table in memory. The geometry column is a PostGIS MultiPolygon there; dlt writes it as EWKT text, which PostgreSQL reads into it.
DATASET = "public_data"
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
PIPELINE = (
    "ksj_zoning"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
)
DATA_TABLE = "ksj_zoning"
LOOKUP = "ksj_zoning_youto"
TABLES = (DATA_TABLE, LOOKUP)
AGGREGATE = "ksj_zoning_mesh500"  # written by MESH500_SQL, not by dlt


def _col(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, naming itself; a precision of 16 on bigint is PostgreSQL's smallint."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


def _zoning_columns():
    return _columns(
        _col("source_file", "text"),
        _col("layer", "text"),
        _col("feature_no", "bigint"),
        _col("municipality_code", "text"),
        _col("youto_code", "bigint", precision=16),
        _col("building_coverage_pct", "double", nullable=True),
        _col("floor_area_ratio_pct", "double", nullable=True),
        _col("reference_date", "date", nullable=True),
        _col("geometry", "text"),
        _col("source_id", "text"),
        _col("source_sha256", "text"),
        _col("load_batch_id", "bigint"),
        _col("_dlt_load_id", "text"),
        _col("_dlt_id", "text"),
    )


def _lookup_columns():
    return _columns(
        _col("code", "bigint", precision=16),
        _col("name_ja", "text"),
        _col("name_en", "text"),
        _col("zone_group", "text"),
        _col("_dlt_load_id", "text"),
        _col("_dlt_id", "text"),
    )


# The columns dlt writes to each table, in the order the migration creates them; the last two are dlt's own (the load and the row).
COLUMNS: "dict[str, dict[str, TColumnSchema]]" = {
    "ksj_zoning": _zoning_columns(),
    "ksj_zoning_youto": _lookup_columns(),
}
# The aggregate's columns, in the migration's order.
AGGREGATE_COLUMNS = ("mesh_code", "zone_group", "area_m2", "polygon_count", "zoning_load_id")
# Every relation the load touches. The four of dlt's own came with the pilot's migrate_202612152330; migrate_202612161800 creates the rest.
DLT_RELATIONS = (
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}._dlt_version",
)
RELATIONS = (
    tuple(f"{DATASET}.{t}" for t in TABLES)
    + tuple(f"{STAGING_SCHEMA}.{t}" for t in TABLES)
    + (f"{DATASET}.{AGGREGATE}",)
    + DLT_RELATIONS
)
# dlt reads and appends to every relation and empties each table and its staging copy with TRUNCATE (insert-from-staging); MESH500_SQL
# empties the aggregate the same way and fills it.
TRUNCATED = RELATIONS[: 2 * len(TABLES) + 1]
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")] + [
    (r, "TRUNCATE") for r in TRUNCATED
]
# The grid functions MESH500_SQL calls; the session's role needs USAGE on the schema grid and EXECUTE on each.
GRID_FUNCTIONS = ("grid.mesh_code_from_index(integer, integer)", "grid.cell_geom(text)")


def items(rows, sha_of, batch_id):
    """The rows dlt loads into ksj_zoning: `rows` (from zoning_rows) with the source, their file's sha256 (`sha_of`: {file name: sha256})
    and the batch."""
    b = int(batch_id)
    for r in rows:
        sha = sha_of[r["source_file"]]
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise Refused("sha256 is not plain")
        yield {**r, "source_id": SOURCE_ID, "source_sha256": sha, "load_batch_id": b}


def destination_options():
    """As the pilot's: replace through a staging copy, in the scratch schema `staging`."""
    return {"replace_strategy": REPLACE_STRATEGY, "staging_dataset_name_layout": STAGING_SCHEMA}


def postgres_destination():
    """dlt's postgres destination over the session's DSN, built as the pilot builds it."""
    from dt.db import client
    from dt.ingest import national_holidays

    creds = national_holidays.postgres_credentials(client.dsn_fields())
    import dlt

    return dlt.destinations.postgres(
        credentials=creds, create_indexes=False, **destination_options()
    )


def schema():
    """dlt's schema with both tables already in it, complete: a frozen contract refuses a table new to the schema, and these are the migration's."""
    import dlt
    from dlt.common.schema.utils import new_table

    s = dlt.Schema(PIPELINE)
    for t in TABLES:
        s.update_table(
            new_table(
                t, write_disposition="replace", columns=list(copy.deepcopy(COLUMNS[t]).values())
            )
        )
    return s


def source(data):
    """The dlt source: one resource per table of `data` ({table: rows, or an iterable of rows}), each replaced whole, under a frozen schema
    contract."""
    import dlt

    if set(data) != set(TABLES):
        raise Refused(
            f"the load needs every table: missing {sorted(set(TABLES) - set(data))}, unexpected {sorted(set(data) - set(TABLES))}"
        )

    @dlt.source(
        schema=schema(), schema_contract="freeze"
    )  # the source's name is its schema's, PIPELINE
    def ksj_zoning():
        return [
            dlt.resource(
                data[t],
                name=t,
                table_name=t,
                write_disposition="replace",
                columns=copy.deepcopy(COLUMNS[t]),
                schema_contract="freeze",
            )
            for t in TABLES
        ]

    return ksj_zoning()


def run(data, destination, pipelines_dir):
    """Load `data` ({table: rows}) through dlt and return dlt's load id; dlt's working state goes to `pipelines_dir`, telemetry is off."""
    import os

    os.environ["RUNTIME__DLTHUB_TELEMETRY"] = "false"
    import dlt

    pipeline = dlt.pipeline(
        pipeline_name=PIPELINE,
        destination=destination,
        dataset_name=DATASET,
        pipelines_dir=str(pipelines_dir),
    )
    info = pipeline.run(source(data))
    info.raise_on_failed_jobs()
    (load_id,) = info.loads_ids
    return load_id


# ---- the 500 m aggregate, in PostGIS ---------------------------------------------------------------------------------------------------
# One statement batch, so one transaction (dt.db sends it as one simple query): the aggregate is emptied and rebuilt from the polygons of dlt
# load %(load)s. Each polygon is laid on the half-mesh lattice (i = floor(lat * 240), j = floor(lon * 160), migrate_026), over its bounding box
# padded by one cell each way, as migrate_026 builds grid.cell_500m; each cell it meets gets the geodesic area of the part inside it
# (grid.cell_geom). A cell the polygon only touches gets nothing. The areas of one zone group in one cell are summed: zoning polygons do not
# overlap, so the sum is the zoned area.
MESH500_SQL = """
TRUNCATE public_data.ksj_zoning_mesh500;
INSERT INTO public_data.ksj_zoning_mesh500 (mesh_code, zone_group, area_m2, polygon_count, zoning_load_id)
SELECT c.mesh_code, y.zone_group, sum(a.m2), count(*), %(load)s
  FROM public_data.ksj_zoning z
  JOIN public_data.ksj_zoning_youto y ON y.code = z.youto_code
  CROSS JOIN LATERAL generate_series(floor(ST_YMin(z.geometry) * 240)::int - 1, floor(ST_YMax(z.geometry) * 240)::int + 1) AS li
  CROSS JOIN LATERAL generate_series(floor(ST_XMin(z.geometry) * 160)::int - 1, floor(ST_XMax(z.geometry) * 160)::int + 1) AS lj
  CROSS JOIN LATERAL (SELECT grid.mesh_code_from_index(li, lj) AS mesh_code, grid.cell_geom(grid.mesh_code_from_index(li, lj)) AS cell) c
  CROSS JOIN LATERAL (SELECT ST_Area(ST_Intersection(z.geometry, c.cell)::geography) AS m2) a
 WHERE z._dlt_load_id = %(load)s AND ST_Intersects(z.geometry, c.cell) AND a.m2 > 0
 GROUP BY c.mesh_code, y.zone_group;
"""
# What the aggregate holds from load %(load)s: rows, meshes, and its total area against the polygons' own, in square metres.
MESH500_CHECK_SQL = (
    "SELECT (SELECT count(*) FROM public_data.ksj_zoning_mesh500 WHERE zoning_load_id = %(load)s) || ',' || "
    "(SELECT count(DISTINCT mesh_code) FROM public_data.ksj_zoning_mesh500 WHERE zoning_load_id = %(load)s) || ',' || "
    "(SELECT coalesce(sum(area_m2), 0) FROM public_data.ksj_zoning_mesh500 WHERE zoning_load_id = %(load)s) || ',' || "
    "(SELECT coalesce(sum(ST_Area(geometry::geography)), 0) FROM public_data.ksj_zoning WHERE _dlt_load_id = %(load)s)"
)
AREA_TOLERANCE = 1e-3  # the cells' total may differ from the polygons' by this fraction: geodesic areas of the cut pieces, not of the whole


def mesh500_counts(answer):
    """(rows, meshes) of the aggregate from MESH500_CHECK_SQL's answer; refused when its area is not the polygons' within AREA_TOLERANCE."""
    rows, meshes, cells, polygons = answer.strip().split(",")
    if float(polygons) <= 0 or abs(float(cells) - float(polygons)) > AREA_TOLERANCE * float(
        polygons
    ):
        raise Refused(f"the aggregate's area {cells} m2 is not the polygons' {polygons} m2")
    return int(rows), int(meshes)


# ---- the files on disk -----------------------------------------------------------------------------------------------------------------
def fetch(root, client=None, prefectures=PREFECTURES, now=None):
    """Download each prefecture's zip in `prefectures` that is not on disk yet, in sequence, into data/zoning/ksj/. Writes retrieval.json.
    Returns that record. The data list is not fetched: it is saved by hand from the item page."""
    from dt.ingest import polite_http

    client = client or polite_http.PoliteClient(gap=GAP_SECONDS)
    base = root.joinpath("data", *RAW_DIR)
    base.mkdir(parents=True, exist_ok=True)
    for pref in prefectures:
        path = base / file_name(pref)
        if not path.exists():
            body, _ = client.get(FILE_URL.format(pref=pref))
            if not body.startswith(b"PK"):
                raise Refused(f"{FILE_URL.format(pref=pref)}: not a zip")
            path.write_bytes(body)
    record = {
        "retrieved_at": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
        "user_agent": polite_http.USER_AGENT,
        "file_url": FILE_URL,
        "prefectures": len(prefectures),
        "data_list": f"{DATALIST}, saved by hand from {PAGE}",
    }
    (base / "retrieval.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def read(root, verify=None):
    """([(prefecture, zip path)], {file name: sha256}, {municipality: reference date}) from data/zoning/ksj/: every prefecture's zip and the
    data list must be there and pinned (`verify(path)` returns the sha256 or raises; the manifest's check by default)."""
    if verify is None:
        from dt.ingest import flow_source_hash as fsh

        manifest = fsh.load_manifest(root)

        def verify(path):
            return fsh.verified_sha256(path, root, manifest)

    base = root.joinpath("data", *RAW_DIR)
    missing = [file_name(p) for p in PREFECTURES if not (base / file_name(p)).is_file()]
    if not (base / DATALIST).is_file():
        missing.append(DATALIST)
    if missing:
        raise SystemExit(
            f"[ksj_zoning] not on disk: {', '.join(missing)}; run --fetch (the data list by hand), then pin the files"
        )
    files = [(p, base / file_name(p)) for p in PREFECTURES]
    sha = {path.name: verify(path) for _, path in files}
    verify(base / DATALIST)
    return files, sha, reference_dates(base / DATALIST)


def all_rows(files, dates, tally):
    """The rows of ksj_zoning from every zip in turn, each zip's layers extracted to a temporary folder for as long as it is read."""
    for pref, path in files:
        with tempfile.TemporaryDirectory(prefix="pgdt-a55-") as work:
            yield from zoning_rows(path, pref, dates, tally, pathlib.Path(work))


def summary(tally):
    """The lines --check prints."""
    groups: dict[str, int] = {}
    for row in lookup_rows(tally["names"]):
        groups[row["zone_group"]] = groups.get(row["zone_group"], 0) + 1
    return [
        f"{tally['rows']} zoning polygons in {tally['layers']} layers, {len(tally['municipalities'])} municipalities; "
        f"{tally['no_geometry']} features with no geometry left out",
        f"zoning codes: {' '.join(str(c) for c in sorted(tally['names']))} ({', '.join(f'{g} {n}' for g, n in sorted(groups.items()))})",
        f"no reference date in the data list: {len(tally['undated'])} municipalities: {' '.join(sorted(tally['undated'])) or '-'}",
    ]


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
NO_GRID_SQL = (
    "SELECT CASE WHEN NOT has_schema_privilege('grid', 'USAGE') THEN 'USAGE on schema grid' ELSE coalesce(("
    "SELECT string_agg('EXECUTE on ' || f, ', ') FROM unnest(%s::text[]) f "
    "WHERE to_regprocedure(f) IS NULL OR NOT has_function_privilege(f, 'EXECUTE')), '') END"
)
CATALOGUE_SQL = """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, %s, 'MLIT', 'public', 'land_use', %s, %s, %s, %s, 'zip (Shapefile) per prefecture', %s, %s, %s, 'cp932', %s, 'ksj_zoning', %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now()
"""
RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', %s, 'dt/ingest/ksj_zoning.py', %s, 'partial', 'ksj_zoning', %s) RETURNING ingestion_id"
)
BATCH_DONE_SQL = "UPDATE metadata.raw_ingestion SET rows_loaded = %s, status = 'success', notes = notes || ' ' || %s WHERE ingestion_id = %s"
# The rows each dlt table holds from load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'ksj_zoning' t, count(*) n FROM public_data.ksj_zoning WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'ksj_zoning_youto', count(*) FROM public_data.ksj_zoning_youto WHERE _dlt_load_id = %(load)s"
    ") c"
)


def catalogue_params(n_files, n_bytes, retrieved):
    """The bound values of CATALOGUE_SQL."""
    return [
        SOURCE_ID,
        DATASET_NAME,
        PAGE,
        FILE_URL.format(pref="<prefecture>"),
        f"{LICENSE} ({TERMS_URL}); attribution: {ATTRIBUTION}; restriction: {RESTRICTION}; processed: the zoning layer only, one row per "
        "polygon, invalid polygons repaired, a 500 m aggregate computed by us",
        "edition 2024; each municipality's reference date in the data list",
        f"A55-24_<prefecture>000_SHP.zip ({n_files} files) and {DATALIST}",
        "data/" + "/".join(RAW_DIR) + "/",
        int(n_bytes),
        str(retrieved),
        f"edition {EDITION}; the zoning layer (*{ZONING_LAYER_SUFFIX}.shp) only",
    ]


def expected_landed(counts):
    """What LANDED_SQL answers when `counts` ({table: rows}) landed."""
    return ",".join(f"{t}={counts[t]}" for t in TABLES)


def preflight(query):
    """Stop before any write unless every relation of the load exists, the session's role holds PRIVILEGES on them, and it may call the grid
    functions of MESH500_SQL (`query` is dt.db.text)."""
    missing = query(MISSING_SQL, params=[list(RELATIONS)]).strip()
    if missing:
        raise SystemExit(
            f"[ksj_zoning] missing: {missing}; they arrive with Platform's migrations, never from this loader"
        )
    lacking = query(
        UNPRIVILEGED_SQL, params=[[r for r, _ in PRIVILEGES], [p for _, p in PRIVILEGES]]
    ).strip()
    if lacking:
        raise SystemExit(
            f"[ksj_zoning] the session's role does not hold: {lacking}; a grant is Platform's, by migration"
        )
    grid = query(NO_GRID_SQL, params=[list(GRID_FUNCTIONS)]).strip()
    if grid:
        raise SystemExit(
            f"[ksj_zoning] the session's role lacks {grid}; a grant is Platform's, by migration"
        )


def retrieval(root):
    """The record --fetch wrote beside the files (pinned with them), or SystemExit."""
    p = root.joinpath("data", *RAW_DIR, "retrieval.json")
    if not p.is_file():
        raise SystemExit(f"[ksj_zoning] no retrieval record at {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def main(argv=None):
    """`--fetch` downloads the zips not on disk yet (no database; save the data list and pin the files afterwards). `--check` (the default)
    reads and profiles the pinned files and prints the counts, with no database. `--load` also writes, with ALLOW_DB_WRITE=1, over the
    session's DSN, and builds the 500 m aggregate. Run as `dt.ingest.ksj_zoning:main` (orchestration/pgdt_pins.call)."""
    import os
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit("[ksj_zoning] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    root = pathlib.Path(__file__).resolve().parents[2]
    if "--fetch" in argv:
        fetch(root)
        print(
            f"[ksj_zoning] fetched; save {DATALIST} from {PAGE} beside the zips, then pin with governance/data_manifest.py --write"
        )
        return 0
    files, sha, dates = read(root)
    tally = new_tally()
    for _ in all_rows(
        files, dates, tally
    ):  # the profile: every file read and refused here, before the database is touched
        pass
    for line in summary(tally):
        print("[ksj_zoning] " + line)
    if "--load" not in argv:
        return 0
    import subprocess

    destination = (
        postgres_destination()
    )  # stops here, before any write, when the session has no DSN
    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process("ksj_zoning")
    preflight(db.text)
    db.execute(
        CATALOGUE_SQL,
        params=catalogue_params(
            len(files),
            sum(p.stat().st_size for _, p in files),
            retrieval(root)["retrieved_at"][:10],
        ),
    )
    found = re.search(
        r"\d+",
        db.text(RAW_INGESTION_SQL, params=[SOURCE_ID, DATA_TABLE, git, f"{len(files)} files"]),
    )
    if not found:
        raise SystemExit(f"[ksj_zoning] no batch id for {DATA_TABLE}")
    batch = found.group(0)
    flow_reload.track_batch(
        db.text, batch
    )  # a batch that does not finish is marked 'failed' on the way out
    lookup = lookup_rows(tally["names"])
    counts = {DATA_TABLE: tally["rows"], LOOKUP: len(lookup)}
    again = new_tally()
    data = {DATA_TABLE: items(all_rows(files, dates, again), sha, batch), LOOKUP: lookup}
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(data, destination, work)
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal
            raise SystemExit(f"[ksj_zoning] the load failed: {str(e)[:600]}") from e
    landed = db.text(LANDED_SQL, params={"load": load_id}).strip()
    if landed != expected_landed(counts) or again["names"] != tally["names"]:
        raise SystemExit(
            f"[ksj_zoning] dlt load {load_id}: landed {landed}, expected {expected_landed(counts)}"
        )
    db.execute(MESH500_SQL, params={"load": load_id})
    try:
        rows, meshes = mesh500_counts(db.text(MESH500_CHECK_SQL, params={"load": load_id}))
    except Refused as e:
        raise SystemExit(f"[ksj_zoning] dlt load {load_id}: {e}") from e
    db.execute(
        BATCH_DONE_SQL,
        params=[
            counts[DATA_TABLE],
            f"dlt_load_id={load_id}; {AGGREGATE} {rows} rows, {meshes} meshes",
            int(batch),
        ],
    )
    flow_reload.batch_succeeded(batch)
    print(
        f"[ksj_zoning] dlt load {load_id}: {DATA_TABLE} {counts[DATA_TABLE]}; {LOOKUP} {counts[LOOKUP]}; {AGGREGATE} {rows} rows in {meshes} meshes"
    )
    return 0
