"""Japan's railway lines, stations and station ridership from MLIT's National Land Numerical Information (KSJ), loaded through dlt.

Sources, both CC BY 4.0 under the Government of Japan Standard Terms of Use (https://nlftp.mlit.go.jp/ksj/other/agreement_01.html): no
consent, no login, attribution required, and the processing stated.
  - N02 railway, edition N02-25 (https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N02-2025.html): railway sections and the stations on them.
  - S12 station ridership, edition S12-24, years 2011 to 2023 (https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-S12-2024.html).
The files are the published zips (N02-25_GML.zip, S12-24_GML.zip), untracked under data/railway/ksj/ and pinned in data/MANIFEST.yaml with a
retrieval.json beside them. Each zip carries the same features as GML, Shapefile and GeoJSON; this module reads the GeoJSON member, whose
attribute names are the product specification's codes (N02_001 ..., S12_001 ...), so a renamed or added attribute is refused by name.

What lands, in public_data (one dlt resource per table, each replaced whole):
  ksj_railway_line          one row per N02 railway section: its position in the file, railway class and institution type codes, line and
                            operator names, and its geometry, a LineString in EPSG:4326
  ksj_railway_station       one row per N02 line-station (a station on n lines has n rows): the same, plus station code and station group code
  ksj_station_ridership     S12 in long form, one row per (station_code, year): passengers_per_day, duplicate_code and data_code
  ksj_railway_class, ksj_institution_type, ksj_ridership_duplicate_code, ksj_ridership_data_code
                            the code lists, with the source codes as they are
Processing, as the attribution requires us to state it: S12's one column per year is turned into one row per year; geometry is written as
EPSG:4326 from the files' JGD2011 coordinates unchanged (the two datums agree to within a metre, and EPSG's transformation between them is the
null transformation); the remarks column of S12 is not kept.

Totalling ridership: sum only the rows with duplicate_code = 1. A station that several operators share reports its passengers under each of
them, and the code marks the copies.

Not here: KSJ A55 zoning (its own slice); L05 and P03 are non-commercial and are never ingested.
"""

import copy
import hashlib
import io
import json
import re
import zipfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # dlt is imported where the load runs; --check needs none of it
    from dlt.common.schema.typing import TColumnSchema


class Refused(ValueError):
    pass


# ---- the two items ---------------------------------------------------------------------------------------------------------------------
TERMS_URL = "https://nlftp.mlit.go.jp/ksj/other/agreement_01.html"
LICENSE = "CC-BY-4.0"
PUBLISHER = "Ministry of Land, Infrastructure, Transport and Tourism (MLIT), National Land Numerical Information"
RAW_DIR = ("railway", "ksj")  # under data/, untracked, pinned in data/MANIFEST.yaml
# The attribution each item's terms ask for, verbatim, as the item page gives it. Written as escapes so that no literal CJK character is in
# the code (the language rule). In English: 'Source: "National Land Numerical Information (railway data)" (MLIT) (<page>), processed by us',
# and the same with 'station ridership data'.
_SOURCE = "\u51fa\u5178\uff1a\u300c\u56fd\u571f\u6570\u5024\u60c5\u5831\uff08"
_PUBLISHED_BY = "\uff09\u300d\uff08\u56fd\u571f\u4ea4\u901a\u7701\uff09\uff08"
_PROCESSED = "\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
_RAILWAY_DATA = "\u9244\u9053\u30c7\u30fc\u30bf"
_RIDERSHIP_DATA = "\u99c5\u5225\u4e57\u964d\u5ba2\u6570\u30c7\u30fc\u30bf"

N02_PAGE = "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N02-2025.html"
S12_PAGE = "https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-S12-2024.html"
ITEMS = {
    "n02": {
        "source_id": "mlit_ksj_n02_2025",
        "dataset_name": "KSJ N02 railway (lines and stations)",
        "page": N02_PAGE,
        "download_url": "https://nlftp.mlit.go.jp/ksj/gml/data/N02/N02-25/N02-25_GML.zip",
        "file_name": "N02-25_GML.zip",
        "edition": "N02-25 (2025)",
        "period": "network as of the 2025 edition",
        "attribution": _SOURCE + _RAILWAY_DATA + _PUBLISHED_BY + N02_PAGE + _PROCESSED,
    },
    "s12": {
        "source_id": "mlit_ksj_s12_2024",
        "dataset_name": "KSJ S12 station ridership",
        "page": S12_PAGE,
        "download_url": "https://nlftp.mlit.go.jp/ksj/gml/data/S12/S12-24/S12-24_GML.zip",
        "file_name": "S12-24_GML.zip",
        "edition": "S12-24 (2024 edition, years 2011 to 2023)",
        "period": "2011 to 2023",
        "attribution": _SOURCE + _RIDERSHIP_DATA + _PUBLISHED_BY + S12_PAGE + _PROCESSED,
    },
}

# The GeoJSON member of each zip, by the end of its name; a zip that carries it under both a UTF-8 and a Shift-JIS folder is read from UTF-8.
LINE_MEMBER = "_RailroadSection.geojson"
STATION_MEMBER = "_Station.geojson"
RIDERSHIP_MEMBER = "_NumberOfPassengers.geojson"

# ---- the code lists ----------------------------------------------------------------------------------------------------------------------
# (code, Japanese label as the code list writes it, English). The railway class (RailwayClassCd) and institution type (InstitutionTypeCd)
# labels are escapes of the code lists' Japanese text. The two S12 lists carry no Japanese label here: their English says what the code means.
RAILWAY_CLASS = (
    (11, "\u666e\u901a\u9244\u9053JR", "ordinary railway (JR)"),
    (12, "\u666e\u901a\u9244\u9053", "ordinary railway"),
    (13, "\u92fc\u7d22\u9244\u9053", "cable railway"),
    (14, "\u61f8\u5782\u5f0f\u9244\u9053", "suspended railway"),
    (15, "\u8de8\u5ea7\u5f0f\u9244\u9053", "straddle-beam railway"),
    (16, "\u6848\u5185\u8ecc\u6761\u5f0f\u9244\u9053", "guideway railway"),
    (17, "\u7121\u8ecc\u6761\u9244\u9053", "trackless railway"),
    (21, "\u8ecc\u9053", "tramway"),
    (22, "\u61f8\u5782\u5f0f\u30e2\u30ce\u30ec\u30fc\u30eb", "suspended monorail"),
    (23, "\u8de8\u5ea7\u5f0f\u30e2\u30ce\u30ec\u30fc\u30eb", "straddle-beam monorail"),
    (24, "\u6848\u5185\u8ecc\u6761\u5f0f", "guideway transit"),
    (25, "\u6d6e\u4e0a\u5f0f", "maglev"),
)
INSTITUTION_TYPE = (
    (1, "JR\u306e\u65b0\u5e79\u7dda", "JR Shinkansen"),
    (2, "JR\u5728\u6765\u7dda", "JR conventional line"),
    (3, "\u516c\u55b6\u9244\u9053", "public railway"),
    (4, "\u6c11\u55b6\u9244\u9053", "private railway"),
    (5, "\u7b2c\u4e09\u30bb\u30af\u30bf\u30fc", "third-sector railway"),
)
DUPLICATE_CODE = (
    (1, None, "counted here: sum these rows"),
    (
        2,
        None,
        "a copy of passengers counted under another operator's row of the same station: leave out of a total",
    ),
)
DATA_CODE = (
    (1, None, "a figure is published for the year"),
    (2, None, "the station existed but no figure is published for the year"),
    (3, None, "the station did not exist in the year"),
)
LOOKUPS = {
    "ksj_railway_class": RAILWAY_CLASS,
    "ksj_institution_type": INSTITUTION_TYPE,
    "ksj_ridership_duplicate_code": DUPLICATE_CODE,
    "ksj_ridership_data_code": DATA_CODE,
}

# S12-24: seven attributes of the station, then four per year from FIRST_YEAR: duplicate code, data code, remarks, passengers per day.
FIRST_YEAR, LAST_YEAR = 2011, 2023
S12_STATION = ("S12_001", "S12_001c", "S12_001g", "S12_002", "S12_003", "S12_004", "S12_005")
N02_LINE = ("N02_001", "N02_002", "N02_003", "N02_004")
N02_STATION = N02_LINE + ("N02_005", "N02_005c", "N02_005g")
_CODE = re.compile(r"^\d{6}$")
# Japan, with a margin: a coordinate outside it is a swapped axis or a broken file.
LON_RANGE, LAT_RANGE = (122.0, 154.0), (20.0, 46.0)


def s12_year_keys(year):
    """The four S12 attributes of `year`: (duplicate code, data code, remarks, passengers per day)."""
    first = 6 + 4 * (year - FIRST_YEAR)
    return tuple(f"S12_{n:03d}" for n in range(first, first + 4))


S12_KEYS = frozenset(
    (*S12_STATION, *(k for y in range(FIRST_YEAR, LAST_YEAR + 1) for k in s12_year_keys(y)))
)


# ---- reading the files ---------------------------------------------------------------------------------------------------------------
def member(raw_zip, suffix):
    """The bytes of the zip member whose name ends with `suffix`; under a UTF-8 folder when there are several. Refused when there is none,
    or several and not exactly one under UTF-8."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile as e:
        raise Refused(f"not a zip: {e}") from e
    with zf:
        names = [n for n in zf.namelist() if n.endswith(suffix)]
        if len(names) > 1:
            names = [n for n in names if "UTF-8/" in n or "UTF8/" in n]
        if len(names) != 1:
            raise Refused(
                f"expected one member ending {suffix!r}, found {sorted(n for n in zf.namelist() if n.endswith(suffix))}"
            )
        return zf.read(names[0])


def features(raw_geojson, keys):
    """The features of a GeoJSON FeatureCollection, each with exactly the attributes `keys`; refused otherwise."""
    try:
        doc = json.loads(raw_geojson.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise Refused(f"not UTF-8 GeoJSON: {e}") from e
    if (
        not isinstance(doc, dict)
        or doc.get("type") != "FeatureCollection"
        or not isinstance(doc.get("features"), list)
    ):
        raise Refused("not a GeoJSON FeatureCollection")
    out = doc["features"]
    if not out:
        raise Refused("no features")
    want = set(keys)
    for n, f in enumerate(out, start=1):
        props = f.get("properties") if isinstance(f, dict) else None
        if not isinstance(props, dict) or set(props) != want:
            got = set(props) if isinstance(props, dict) else set()
            raise Refused(
                f"feature {n}: attributes differ from the profile: missing {sorted(want - got)}, unexpected {sorted(got - want)}"
            )
    return out


def _text(v, what, n):
    if not isinstance(v, str) or not v.strip():
        raise Refused(f"feature {n}: {what} is not a non-empty text: {v!r}")
    return v.strip()


def _code(v, allowed, what, n):
    """A code of a code list, written as a number or as digits; refused unless it is one of `allowed`."""
    if isinstance(v, bool) or not (
        isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit())
    ):
        raise Refused(f"feature {n}: {what} is not a code: {v!r}")
    c = int(v)
    if c not in allowed:
        raise Refused(f"feature {n}: {what} {c} is not in its code list {sorted(allowed)}")
    return c


def _station_code(v, what, n):
    if not isinstance(v, str) or not _CODE.match(v):
        raise Refused(f"feature {n}: {what} is not six digits: {v!r}")
    return v


def linestring_ewkt(geometry, n):
    """The geometry as EWKT, 'SRID=4326;LINESTRING(lon lat, ...)'. Refused unless it is a GeoJSON LineString of two or more positions in Japan."""
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise Refused(
            f"feature {n}: geometry is not a LineString: {(geometry or {}).get('type') if isinstance(geometry, dict) else geometry!r}"
        )
    coords = geometry.get("coordinates")
    if not isinstance(coords, list) or len(coords) < 2:
        raise Refused(f"feature {n}: a LineString needs two or more positions")
    points = []
    for p in coords:
        if not (
            isinstance(p, list)
            and len(p) == 2
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in p)
        ):
            raise Refused(f"feature {n}: position {p!r} is not (lon, lat)")
        lon, lat = float(p[0]), float(p[1])
        if not (LON_RANGE[0] <= lon <= LON_RANGE[1] and LAT_RANGE[0] <= lat <= LAT_RANGE[1]):
            raise Refused(
                f"feature {n}: position ({lon}, {lat}) is outside Japan (a swapped axis?)"
            )
        points.append(f"{lon!r} {lat!r}")
    return "SRID=4326;LINESTRING(" + ", ".join(points) + ")"


_CLASSES = {c for c, *_ in RAILWAY_CLASS}
_INSTITUTIONS = {c for c, *_ in INSTITUTION_TYPE}
_DUPLICATES = {c for c, *_ in DUPLICATE_CODE}
_DATA = {c for c, *_ in DATA_CODE}


def _section(props, n):
    return {
        "railway_class_code": _code(props["N02_001"], _CLASSES, "railway class", n),
        "institution_type_code": _code(props["N02_002"], _INSTITUTIONS, "institution type", n),
        "line_name": _text(props["N02_003"], "line name", n),
        "operator_name": _text(props["N02_004"], "operator", n),
    }


def lines(raw_zip):
    """[row] of ksj_railway_line from the N02 zip, one per railway section, in the file's order."""
    rows = []
    for n, f in enumerate(features(member(raw_zip, LINE_MEMBER), N02_LINE), start=1):
        rows.append(
            {
                "feature_no": n,
                **_section(f["properties"], n),
                "geometry": linestring_ewkt(f.get("geometry"), n),
            }
        )
    return rows


def stations(raw_zip):
    """[row] of ksj_railway_station from the N02 zip, one per line-station, in the file's order; refused when a station code repeats."""
    rows, seen = [], set()
    for n, f in enumerate(features(member(raw_zip, STATION_MEMBER), N02_STATION), start=1):
        p = f["properties"]
        code = _station_code(p["N02_005c"], "station code", n)
        if code in seen:
            raise Refused(f"feature {n}: station code {code} repeats")
        seen.add(code)
        rows.append(
            {
                "feature_no": n,
                **_section(p, n),
                "station_name": _text(p["N02_005"], "station name", n),
                "station_code": code,
                "station_group_code": _station_code(p["N02_005g"], "station group code", n),
                "geometry": linestring_ewkt(f.get("geometry"), n),
            }
        )
    return rows


def ridership(raw_zip):
    """[row] of ksj_station_ridership from the S12 zip: one per (station_code, year), FIRST_YEAR to LAST_YEAR; refused when a station repeats."""
    rows, seen = [], set()
    for n, f in enumerate(features(member(raw_zip, RIDERSHIP_MEMBER), S12_KEYS), start=1):
        p = f["properties"]
        code = _station_code(p["S12_001c"], "station code", n)
        if code in seen:
            raise Refused(f"feature {n}: station code {code} repeats")
        seen.add(code)
        for year in range(FIRST_YEAR, LAST_YEAR + 1):
            dup, data, _remarks, passengers = s12_year_keys(year)
            value = p[passengers]
            if isinstance(value, bool) or not (
                isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit())
            ):
                raise Refused(f"feature {n}: passengers in {year} is not a whole number: {value!r}")
            rows.append(
                {
                    "station_code": code,
                    "year": year,
                    "passengers_per_day": int(value),
                    "duplicate_code": _code(p[dup], _DUPLICATES, f"duplicate code of {year}", n),
                    "data_code": _code(p[data], _DATA, f"data code of {year}", n),
                }
            )
    return rows


def lookup_rows(table):
    return [{"code": c, "name_ja": ja, "name_en": en} for c, ja, en in LOOKUPS[table]]


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


# ---- the load, through dlt -----------------------------------------------------------------------------------------------------------
# As the ingestion pilot (dt/ingest/national_holidays.py, #1173, decision 0059): dlt writes the rows, with no SQL of ours; every table is replaced
# by insert-from-staging, all or nothing per table; the schema contract is frozen, and Platform's migration owns the DDL. The geometry columns are
# PostGIS LineStrings there (migrate_202612161200); dlt writes them as EWKT text, which PostgreSQL reads into the geometry column.
DATASET = "public_data"
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
PIPELINE = (
    "ksj_railway"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
)
DATA_TABLES = ("ksj_railway_line", "ksj_railway_station", "ksj_station_ridership")
TABLES = DATA_TABLES + tuple(LOOKUPS)
# The item each data table comes from.
ITEM_OF = {"ksj_railway_line": "n02", "ksj_railway_station": "n02", "ksj_station_ridership": "s12"}


def _col(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, naming itself; a precision of 16 on bigint is PostgreSQL's smallint."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


_PROVENANCE = [
    _col("source_id", "text"),
    _col("source_sha256", "text"),
    _col("load_batch_id", "bigint"),
]
_DLT = [_col("_dlt_load_id", "text"), _col("_dlt_id", "text")]
_SECTION = [
    _col("railway_class_code", "bigint", precision=16),
    _col("institution_type_code", "bigint", precision=16),
    _col("line_name", "text"),
    _col("operator_name", "text"),
]
_LOOKUP = [
    _col("code", "bigint", precision=16),
    _col("name_ja", "text", nullable=True),
    _col("name_en", "text"),
]
# The columns dlt writes to each table, in the order the migration creates them; the last two are dlt's own (the load and the row).
COLUMNS: "dict[str, dict[str, TColumnSchema]]" = {
    "ksj_railway_line": _columns(
        _col("feature_no", "bigint"), *_SECTION, _col("geometry", "text"), *_PROVENANCE, *_DLT
    ),
    "ksj_railway_station": _columns(
        _col("feature_no", "bigint"),
        *_SECTION,
        _col("station_name", "text"),
        _col("station_code", "text"),
        _col("station_group_code", "text"),
        _col("geometry", "text"),
        *_PROVENANCE,
        *_DLT,
    ),
    "ksj_station_ridership": _columns(
        _col("station_code", "text"),
        _col("year", "bigint", precision=16),
        _col("passengers_per_day", "bigint"),
        _col("duplicate_code", "bigint", precision=16),
        _col("data_code", "bigint", precision=16),
        *_PROVENANCE,
        *_DLT,
    ),
    "ksj_railway_class": _columns(*_LOOKUP, *_DLT),
    "ksj_institution_type": _columns(*_LOOKUP, *_DLT),
    "ksj_ridership_duplicate_code": _columns(*_LOOKUP, *_DLT),
    "ksj_ridership_data_code": _columns(*_LOOKUP, *_DLT),
}
# Every relation the load touches. The four of dlt's own (public_data._dlt_*, staging._dlt_version) came with the pilot's migrate_202612152330;
# migrate_202612161200 creates the rest, so the loader's role creates nothing.
DLT_RELATIONS = (
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}._dlt_version",
)
RELATIONS = (
    tuple(f"{DATASET}.{t}" for t in TABLES)
    + tuple(f"{STAGING_SCHEMA}.{t}" for t in TABLES)
    + DLT_RELATIONS
)
# dlt reads and appends to every relation, and empties each table and its staging copy with TRUNCATE (insert-from-staging).
TRUNCATED = RELATIONS[: 2 * len(TABLES)]
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")] + [
    (r, "TRUNCATE") for r in TRUNCATED
]


def items(table, rows, sha, batch_id):
    """The rows dlt loads into a data table: `rows` (lines, stations or ridership) with the source, the file's sha256 and the batch."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise Refused("sha256 is not plain")
    if not rows:
        raise Refused(f"{table}: no rows")
    extra = {
        "source_id": ITEMS[ITEM_OF[table]]["source_id"],
        "source_sha256": sha,
        "load_batch_id": int(batch_id),
    }
    return [{**r, **extra} for r in rows]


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
    """dlt's schema with every table already in it, complete: a frozen contract refuses a table new to the schema, and these are the migration's."""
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
    """The dlt source: one resource per table of `data` ({table: rows}), each replaced whole, under a frozen schema contract."""
    import dlt

    if set(data) != set(TABLES):
        raise Refused(
            f"the load needs every table: missing {sorted(set(TABLES) - set(data))}, unexpected {sorted(set(data) - set(TABLES))}"
        )

    @dlt.source(
        schema=schema(), schema_contract="freeze"
    )  # the source's name is its schema's, PIPELINE
    def ksj_railway():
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

    return ksj_railway()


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


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
CATALOGUE_SQL = """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, %s, 'MLIT', 'public', 'transport', %s, %s, %s, %s, 'zip (GeoJSON member)', %s, %s, %s, 'utf-8', %s, 'ksj_railway', %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now()
"""
RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', %s, 'dt/ingest/ksj_railway.py', %s, 'partial', 'ksj_railway', %s) RETURNING ingestion_id"
)
BATCH_DONE_SQL = "UPDATE metadata.raw_ingestion SET rows_loaded = %s, status = 'success', notes = notes || ' ' || %s WHERE ingestion_id = %s"


def catalogue_params(key, n_bytes, retrieved):
    """The bound values of CATALOGUE_SQL for one item."""
    item = ITEMS[key]
    return [
        item["source_id"],
        item["dataset_name"],
        item["page"],
        item["download_url"],
        f"{LICENSE} ({TERMS_URL}); attribution: {item['attribution']}; processed: reshaped to one row per feature or per station-year",
        item["period"],
        item["file_name"],
        "data/" + "/".join((*RAW_DIR, item["file_name"])),
        int(n_bytes),
        str(retrieved),
        f"edition {item['edition']}",
    ]


# The rows each table holds from dlt load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'ksj_railway_line' t, count(*) n FROM public_data.ksj_railway_line WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'ksj_railway_station', count(*) FROM public_data.ksj_railway_station WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 3, 'ksj_station_ridership', count(*) FROM public_data.ksj_station_ridership WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 4, 'ksj_railway_class', count(*) FROM public_data.ksj_railway_class WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 5, 'ksj_institution_type', count(*) FROM public_data.ksj_institution_type WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 6, 'ksj_ridership_duplicate_code', count(*) FROM public_data.ksj_ridership_duplicate_code WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 7, 'ksj_ridership_data_code', count(*) FROM public_data.ksj_ridership_data_code WHERE _dlt_load_id = %(load)s"
    ") c"
)


def expected_landed(data):
    """What LANDED_SQL answers when every row of `data` ({table: rows}) landed."""
    return ",".join(f"{t}={len(data[t])}" for t in TABLES)


def preflight(query):
    """Stop before any write unless every relation of the load exists and the session's role holds PRIVILEGES on them (`query` is dt.db.text)."""
    missing = query(MISSING_SQL, params=[list(RELATIONS)]).strip()
    if missing:
        raise SystemExit(
            f"[ksj_railway] missing: {missing}; they arrive with Platform's migrations, never from this loader"
        )
    lacking = query(
        UNPRIVILEGED_SQL, params=[[r for r, _ in PRIVILEGES], [p for _, p in PRIVILEGES]]
    ).strip()
    if lacking:
        raise SystemExit(
            f"[ksj_railway] the session's role does not hold: {lacking}; a grant is Platform's, by migration"
        )


def read(root):
    """({key: raw zip}, {key: sha256}, {table: rows}) from the pinned files under data/; refuses a file the manifest does not pin."""
    from dt.ingest import flow_source_hash as fsh

    manifest = fsh.load_manifest(root)
    raw, sha = {}, {}
    for key, item in ITEMS.items():
        path = root.joinpath("data", *RAW_DIR, item["file_name"])
        sha[key] = fsh.verified_sha256(path, root, manifest)
        raw[key] = path.read_bytes()
    rows = {
        "ksj_railway_line": lines(raw["n02"]),
        "ksj_railway_station": stations(raw["n02"]),
        "ksj_station_ridership": ridership(raw["s12"]),
    }
    return raw, sha, rows


def retrieval_date(root):
    """The UTC date the pinned files were fetched, from data/railway/ksj/retrieval.json (pinned beside them), or SystemExit."""
    p = root.joinpath("data", *RAW_DIR, "retrieval.json")
    if not p.is_file():
        raise SystemExit(f"[ksj_railway] no retrieval record at {p}")
    return json.loads(p.read_text(encoding="utf-8"))["retrieved_at"][:10]


def main(argv=None):
    """`--check` (the default) reads and profiles the pinned files and prints the counts, with no database. `--load` also writes, with
    ALLOW_DB_WRITE=1, over the session's DSN. Run as `dt.ingest.ksj_railway:main` (orchestration/pgdt_pins.call)."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit(
            "[ksj_railway] --load writes the database; set ALLOW_DB_WRITE=1 to mean it"
        )
    root = pathlib.Path(__file__).resolve().parents[2]
    raw, sha, rows = read(root)
    print("[ksj_railway] " + "; ".join(f"{t} {len(rows[t])} rows" for t in DATA_TABLES))
    if "--load" not in argv:
        return 0
    import subprocess
    import tempfile

    destination = (
        postgres_destination()
    )  # stops here, before any write, when the session has no DSN
    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process("ksj_railway")
    preflight(db.text)
    retrieved = retrieval_date(root)
    for key in ITEMS:
        db.execute(CATALOGUE_SQL, params=catalogue_params(key, len(raw[key]), retrieved))
    batch = {}
    for t in DATA_TABLES:
        key = ITEM_OF[t]
        found = re.search(
            r"\d+",
            db.text(
                RAW_INGESTION_SQL, params=[ITEMS[key]["source_id"], t, git, "sha256=" + sha[key]]
            ),
        )
        if not found:
            raise SystemExit(f"[ksj_railway] no batch id for {t}")
        batch[t] = found.group(0)
        flow_reload.track_batch(
            db.text, batch[t]
        )  # a batch that does not finish is marked 'failed' on the way out
    data = {t: items(t, rows[t], sha[ITEM_OF[t]], batch[t]) for t in DATA_TABLES} | {
        t: lookup_rows(t) for t in LOOKUPS
    }
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(data, destination, work)
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal
            raise SystemExit(f"[ksj_railway] the load failed: {str(e)[:600]}") from e
    landed = db.text(LANDED_SQL, params={"load": load_id}).strip()
    if landed != expected_landed(data):
        raise SystemExit(
            f"[ksj_railway] dlt load {load_id}: landed {landed}, expected {expected_landed(data)}"
        )
    for t in DATA_TABLES:
        db.execute(BATCH_DONE_SQL, params=[len(data[t]), "dlt_load_id=" + load_id, int(batch[t])])
        flow_reload.batch_succeeded(batch[t])
    print(f"[ksj_railway] dlt load {load_id}: " + "; ".join(f"{t} {len(data[t])}" for t in TABLES))
    return 0
