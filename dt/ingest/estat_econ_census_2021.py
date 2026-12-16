"""The 2021 Economic Census for Business Activity on the JIS half mesh (500 m), from e-Stat's statistical GIS, loaded through dlt.

Source: the regional mesh statistics of the 2021 Economic Census for Business Activity (Ministry of Internal Affairs and Communications and
Ministry of Economy, Trade and Industry), survey date 2021-06-01, distributed by e-Stat's statistical GIS as one zip per table and first-level
mesh. The government standard terms of use, version 2.0 (https://www.e-stat.go.jp/terms-of-use), compatible with CC BY 4.0: no consent, no
login, no API key; the source is credited with ATTRIBUTION and the processing is stated.
  - T001162: establishments and employees by industry division (A to S).
  - T001165: establishments and employees by employee-size band, organisation type and opening period.
The mesh is the JIS half mesh (level 4, 9-digit code) on JGD2011.

The files. `--fetch` asks e-Stat for each table's file of each first-level mesh in FIRST_LEVEL, in sequence through the project's one polite
client (dt/ingest/polite_http.py: robots.txt obeyed, a fixed gap of at least 1.5 s between two requests, a timeout on each), and keeps what it
gets under data/estat/econ_census_2021/<table>/, untracked: `tbl<table>_<mesh>.zip`, or an empty `tbl<table>_<mesh>.none` when e-Stat
published nothing for that mesh (an answer with no zip in it is "none published", never an error). It writes retrieval.json beside them with
the codes that returned nothing. The operator then pins every file in data/MANIFEST.yaml (governance/data_manifest.py --write); `--check`
and `--load` read only pinned files.

Each zip holds one text file, a CSV in Shift-JIS (or UTF-8): a header row of column codes (KEY_CODE, perhaps e-Stat's bookkeeping columns
HTKSYORI, HTKSAKI and GASSAN, then one code per indicator, `<table><3 digits>`), a row of the published Japanese labels, then one row per
half mesh. A cell is a whole number, the publisher's suppression mark (SUPPRESSED: the value is kept secret because the mesh has very few
establishments), or its mark for "no such value" (NONE_MARK, a zero). Anything else is refused, as is a file whose columns differ from the
other files of its table.

What lands, in public_data (one dlt resource per table, each replaced whole):
  estat_econ_census_2021_mesh500_industry   T001162 in long form: one row per (mesh_code, indicator_code)
  estat_econ_census_2021_mesh500_size       T001165 in long form, the same
      columns: mesh_code (9 digits), survey_year (2021), indicator_code (e-Stat's column code, as published), value (null when suppressed),
      suppressed (true where the publisher suppressed the value: never imputed), and the provenance (source_id, the file's sha256, the batch)
  estat_econ_census_2021_indicator          one row per indicator_code of either table: its column, the published Japanese label, an English
                                            label and the unit
Processing, as the terms ask us to state it: the published wide rows are turned into one row per mesh and indicator; a suppressed cell is a
null value with the flag set; the mark for "no such value" is 0; the English label and the unit are ours, composed from the Japanese label
(label_en). The e-Stat bookkeeping columns are not kept.

Not here: retiring public_data.mesh_economic (2016) and public_data.econ_census_mesh_1km (T000918), which this source supersedes, and
repointing the substation load engine's input; both are a separate, reviewed step. dbt's stg_estat__econ_census_2021_mesh500 pivots the
indicators the estimate reads today (establishments, employees and manufacturing employees) into wide columns.

The helpers below serve every e-Stat mesh-statistics slice of the same layout: what differs between two slices (tables, folder, survey year,
labels, catalogue words) is a Slice. ECON is this one; dt/ingest/estat_pop_census_2020.py (#1223) is the 2020 Population Census.
"""

import copy
import csv
import datetime as dt
import hashlib
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # dlt is imported where the load runs; --check needs none of it
    from dlt.common.schema.typing import TColumnSchema


class Refused(ValueError):
    pass


# ---- the source ------------------------------------------------------------------------------------------------------------------------
TERMS_URL = "https://www.e-stat.go.jp/terms-of-use"
LICENSE = "Government of Japan Standard Terms of Use 2.0 (CC-BY-4.0 compatible)"
PUBLISHER = "Ministry of Internal Affairs and Communications and Ministry of Economy, Trade and Industry, via e-Stat (statistical GIS)"
EDITION = "2021"
SURVEY_YEAR = 2021
SURVEY_DATE = "2021-06-01"
# The credit the source asks for, verbatim, as escapes so that no literal CJK character is in the code (the language rule). In English:
# 'Source: MIC and METI, "2021 Economic Census for Business Activity", regional mesh statistics (e-Stat statistical GIS), processed by us'.
ATTRIBUTION = (
    "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u30fb\u7d4c\u6e08\u7523\u696d\u7701"
    "\u300c\u4ee4\u548c3\u5e74\u7d4c\u6e08\u30bb\u30f3\u30b5\u30b9\u2010\u6d3b\u52d5\u8abf\u67fb\u300d"
    "\u5730\u57df\u30e1\u30c3\u30b7\u30e5\u7d71\u8a08"
    "\uff08e-Stat \u7d71\u8a08\u5730\u7406\u60c5\u5831\u30b7\u30b9\u30c6\u30e0\uff09"
    "\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
PAGE = (
    "https://www.e-stat.go.jp/gis/statmap-search/data?datatype=1&statsId={stats_id}&downloadType=1"
)
FILE_URL = (
    "https://www.e-stat.go.jp/gis/statmap-search/data?statsId={stats_id}&code={code}&downloadType=2"
)
RAW_DIR = ("estat", "econ_census_2021")  # under data/, untracked, pinned in data/MANIFEST.yaml
GAP_SECONDS = 6.0  # between two requests to e-Stat: the polite client's own gap, above the 1.5 s the source asks for at least

INDUSTRY, SIZE = "T001162", "T001165"
STATS = {
    INDUSTRY: {
        "table": "estat_econ_census_2021_mesh500_industry",
        "source_id": "estat_t001162_2021",
        "dataset_name": "2021 Economic Census for Business Activity, half mesh: establishments and employees by industry division",
    },
    SIZE: {
        "table": "estat_econ_census_2021_mesh500_size",
        "source_id": "estat_t001165_2021",
        "dataset_name": "2021 Economic Census for Business Activity, half mesh: establishments and employees by employee-size band, "
        "organisation type and opening period",
    },
}
LOOKUP = "estat_econ_census_2021_indicator"

# The first-level meshes asked for: the 174 that cover Japan's land, as the population census mesh files cover them (data/MANIFEST.yaml,
# estat_mesh_pop/national). e-Stat publishes no file for some of them; --fetch records which.
FIRST_LEVEL = tuple(
    """
    3622 3623 3624 3631 3641 3724 3725 3741 3823 3824 3831 3841 3926 3927 3928 3942 4027 4028 4040 4042 4128 4129 4142 4229 4230 4328 4329
    4429 4440 4529 4530 4531 4540 4629 4630 4631 4728 4729 4730 4731 4739 4740 4828 4829 4830 4831 4839 4928 4929 4930 4931 4932 4933 4934
    4939 5029 5030 5031 5032 5033 5034 5035 5036 5038 5039 5129 5130 5131 5132 5133 5134 5135 5136 5137 5138 5139 5229 5231 5232 5233 5234
    5235 5236 5237 5238 5239 5240 5332 5333 5334 5335 5336 5337 5338 5339 5340 5432 5433 5435 5436 5437 5438 5439 5440 5531 5536 5537 5538
    5539 5540 5541 5636 5637 5638 5639 5640 5641 5738 5739 5740 5741 5839 5840 5841 5939 5940 5941 5942 6039 6040 6041 6139 6140 6141 6239
    6240 6241 6243 6339 6340 6341 6342 6343 6439 6440 6441 6442 6443 6444 6445 6540 6541 6542 6543 6544 6545 6546 6641 6642 6643 6644 6645
    6646 6647 6740 6741 6742 6747 6748 6840 6841 6842 6847 6848
    """.split()
)

# ---- the file's layout -----------------------------------------------------------------------------------------------------------------
KEY = "KEY_CODE"
BOOKKEEPING = (
    "HTKSYORI",
    "HTKSAKI",
    "GASSAN",
)  # e-Stat's columns for a mesh merged into another; read past, not kept
SUPPRESSED = ("*", "X")  # the publisher's marks for a value kept secret
NONE_MARK = "-"  # the publisher's mark for no such value: zero
_MESH = re.compile(r"[0-9]{9}")
_WHOLE = re.compile(r"[0-9]+")

# The Japanese terms label_en reads, as escapes: 'number of establishments', 'number of employees', 'all industries', 'total',
# 'persons', 'or more'.
_ESTABLISHMENTS = "\u4e8b\u696d\u6240\u6570"
_EMPLOYEES = "\u5f93\u696d\u8005\u6570"
_ALL_INDUSTRIES = "\u5168\u7523\u696d"
_TOTAL = "\u7dcf\u6570"
_PERSONS = "\u4eba"
_OR_MORE = "\u4ee5\u4e0a"
# The industry divisions of the Japan Standard Industrial Classification (Rev. 14), by letter.
DIVISIONS = {
    "A": "agriculture and forestry",
    "B": "fisheries",
    "C": "mining and quarrying of stone and gravel",
    "D": "construction",
    "E": "manufacturing",
    "F": "electricity, gas, heat supply and water",
    "G": "information and communications",
    "H": "transport and postal activities",
    "I": "wholesale and retail trade",
    "J": "finance and insurance",
    "K": "real estate and goods rental and leasing",
    "L": "scientific research, professional and technical services",
    "M": "accommodations, eating and drinking services",
    "N": "living-related and personal services and amusement services",
    "O": "education, learning support",
    "P": "medical, health care and welfare",
    "Q": "compound services",
    "R": "services, not elsewhere classified",
    "S": "government, except elsewhere classified",
}
# The three indicators the estimate reads today, which stg_estat__econ_census_2021_mesh500 pivots into columns: {column: (table, English label)}.
STAGED = {
    "establishments": (INDUSTRY, "establishments, all industries"),
    "employees": (INDUSTRY, "employees, all industries"),
    "employees_manufacturing": (INDUSTRY, "employees, industry E (manufacturing)"),
}


def label_en(label_ja):
    """(English label, unit) composed from a published Japanese label, or (None, unit) where the label says more than the terms above.

    The measure is establishments (unit establishments) or employees (unit persons); the qualifier is an employee-size band, all industries,
    or an industry division or range of divisions by letter. A label read with NFKC, so full-width letters and digits count."""
    t = unicodedata.normalize("NFKC", label_ja).replace("\uff5e", "~").replace("\u301c", "~")
    if _ESTABLISHMENTS in t:
        measure, unit = "establishments", "establishments"
    elif _EMPLOYEES in t:
        measure, unit = "employees", "persons"
    else:
        return None, None
    band = re.search(rf"([0-9]+)\s*~\s*([0-9]+)\s*{_PERSONS}", t)
    more = re.search(rf"([0-9]+)\s*{_PERSONS}\s*{_OR_MORE}", t)
    division = re.search(r"(?<![A-Za-z])([A-S])(?:\s*~\s*([A-S]))?(?![A-Za-z])", t)
    if band:
        qualifier = f"employee-size band {band.group(1)} to {band.group(2)} persons"
    elif more:
        qualifier = f"employee-size band {more.group(1)} persons or more"
    elif _ALL_INDUSTRIES in t or _TOTAL in t:
        qualifier = "all industries"
    elif division and division.group(2):
        a, b = division.group(1), division.group(2)
        qualifier = f"industries {a} to {b} ({DIVISIONS[a]} to {DIVISIONS[b]})"
    elif division:
        qualifier = f"industry {division.group(1)} ({DIVISIONS[division.group(1)]})"
    else:
        return None, unit
    return f"{measure}, {qualifier}", unit


# ---- reading the files -------------------------------------------------------------------------------------------------------------------
def text_of(raw_zip):
    """The one text member of a zip, decoded: UTF-8 when it is, else Shift-JIS (cp932). Refused otherwise."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile as e:
        raise Refused(f"not a zip: {e}") from e
    with zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".txt")]
        if len(names) != 1:
            raise Refused(f"expected one .txt member, found {sorted(zf.namelist())}")
        raw = zf.read(names[0])
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise Refused("the text member is neither UTF-8 nor Shift-JIS")


def _value(cell, where):
    c = cell.strip()
    if c in SUPPRESSED:
        return None, True
    if c == NONE_MARK:
        return 0, False
    if _WHOLE.fullmatch(c):
        return int(c), False
    raise Refused(
        f"{where}: {cell!r} is neither a whole number, a suppression mark {SUPPRESSED} nor {NONE_MARK!r}"
    )


def parse(stats_id, code, raw_zip, survey_year=SURVEY_YEAR):
    """(indicator codes, their Japanese labels, [row]) of one table's file of first-level mesh `code`; a row per mesh and indicator.

    Refused unless the header is KEY_CODE, any of e-Stat's bookkeeping columns, then one or more distinct `<stats_id><3 digits>` codes; every
    indicator has a label; and every data row has the header's width, a 9-digit mesh code inside `code` that does not repeat, and cells
    _value reads."""
    lines = [r for r in csv.reader(io.StringIO(text_of(raw_zip))) if any(c.strip() for c in r)]
    if len(lines) < 3:
        raise Refused(f"{stats_id} {code}: no data rows")
    head = [c.strip() for c in lines[0]]
    if head[0].lstrip("\ufeff") != KEY:
        raise Refused(f"{stats_id} {code}: the header starts {head[0]!r}, not {KEY}")
    k = 1
    while k < len(head) and head[k] in BOOKKEEPING:
        k += 1
    indicators = tuple(head[k:])
    bad = [c for c in indicators if not re.fullmatch(rf"{stats_id}[0-9]{{3}}", c)]
    if not indicators or bad or len(set(indicators)) != len(indicators):
        raise Refused(
            f"{stats_id} {code}: the indicator columns are not distinct {stats_id}nnn codes: {bad or indicators}"
        )
    label_row = [c.strip() for c in lines[1]]
    if len(label_row) != len(head) or not all(label_row[k:]):
        raise Refused(f"{stats_id} {code}: the label row does not label every indicator")
    rows, seen = [], set()
    for n, r in enumerate(lines[2:], start=3):
        if len(r) != len(head):
            raise Refused(
                f"{stats_id} {code} line {n}: {len(r)} fields, the header has {len(head)}"
            )
        mesh = r[0].strip()
        if not _MESH.fullmatch(mesh) or not mesh.startswith(code):
            raise Refused(
                f"{stats_id} {code} line {n}: {mesh!r} is not a 9-digit mesh code in first-level mesh {code}"
            )
        if mesh in seen:
            raise Refused(f"{stats_id} {code} line {n}: mesh {mesh} repeats")
        seen.add(mesh)
        for indicator, cell in zip(indicators, r[k:], strict=True):
            value, suppressed = _value(cell, f"{stats_id} {code} line {n} {indicator}")
            rows.append(
                {
                    "mesh_code": mesh,
                    "survey_year": survey_year,
                    "indicator_code": indicator,
                    "value": value,
                    "suppressed": suppressed,
                }
            )
    return indicators, tuple(label_row[k:]), rows


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def scan(stats_id, files, survey_year=SURVEY_YEAR):
    """(code, sha256, indicators, labels, rows) of each file of a table, in turn; `files` is [(code, raw zip)]. Refused when a file's
    columns or labels differ from the table's first file."""
    first = None
    for code, raw in files:
        indicators, labels, rows = parse(stats_id, code, raw, survey_year)
        if first is None:
            first = (indicators, labels)
        elif (indicators, labels) != first:
            raise Refused(
                f"{stats_id} {code}: the columns or labels differ from the table's first file"
            )
        yield code, sha256(raw), indicators, labels, rows


def profile(stats_id, files, survey_year=SURVEY_YEAR):
    """What a table's files hold: {indicators, labels, rows, meshes, suppressed, totals {indicator: sum of its published values}}."""
    indicators: tuple = ()
    labels: tuple = ()
    n_rows = meshes = suppressed = 0
    totals: dict[str, int] = {}
    for _, _, columns, labelled, rows in scan(stats_id, files, survey_year):
        indicators, labels = (
            columns,
            labelled,
        )  # one and the same in every file: scan refuses a file that differs
        n_rows += len(rows)
        meshes += len({r["mesh_code"] for r in rows})
        for r in rows:
            if r["suppressed"]:
                suppressed += 1
            else:
                totals[r["indicator_code"]] = totals.get(r["indicator_code"], 0) + r["value"]
    if not n_rows:
        raise Refused(f"{stats_id}: no file, or no rows")
    return {
        "indicators": indicators,
        "labels": labels,
        "rows": n_rows,
        "meshes": meshes,
        "suppressed": suppressed,
        "totals": totals,
    }


def lookup_rows(profiles, label=label_en):
    """[row] of the indicator lookup from {stats_id: profile}: each indicator's column, Japanese label, English label and unit, the last two
    by `label` (the slice's label_en). An English label that two indicators of one table would share is left empty: it would not say which."""
    rows = []
    for stats_id, p in profiles.items():
        english = [label(ja) for ja in p["labels"]]
        twice = {
            en for en, _ in english if en is not None and sum(1 for e, _ in english if e == en) > 1
        }
        for n, (code, ja, (en, unit)) in enumerate(
            zip(p["indicators"], p["labels"], english, strict=True), start=1
        ):
            rows.append(
                {
                    "indicator_code": code,
                    "stats_id": stats_id,
                    "column_no": n,
                    "label_ja": ja,
                    "label_en": None if en in twice else en,
                    "unit": unit,
                }
            )
    return rows


def staged_indicators(lookup, staged=None):
    """{column of the staging model: indicator code} from the lookup rows, for `staged` ({column: (stats_id, English label)}; STAGED of
    T001162 by default); a label missing is left out."""
    staged = staged or STAGED
    by_label = {
        (r["stats_id"], r["label_en"]): r["indicator_code"] for r in lookup if r["label_en"]
    }
    return {col: by_label[key] for col, key in staged.items() if key in by_label}


# ---- the load, through dlt -----------------------------------------------------------------------------------------------------------
# As the ingestion pilot (dt/ingest/national_holidays.py, #1173, decision 0059) and the KSJ railway slice (dt/ingest/ksj_railway.py, #1217):
# dlt writes the rows, with no SQL of ours; every table is replaced by insert-from-staging, all or nothing per table; the schema contract is
# frozen, and Platform's migration (migrate_202612161600) owns the DDL. A data table's resource reads the files one at a time, so the
# national load never holds the whole table in memory.
DATASET = "public_data"
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
PIPELINE = "estat_econ_census_2021"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
# Written out, as STATS names them (a unit test holds the two equal): the module does nothing at import but define names.
DATA_TABLES = ("estat_econ_census_2021_mesh500_industry", "estat_econ_census_2021_mesh500_size")
TABLES = DATA_TABLES + (LOOKUP,)
STATS_OF = {DATA_TABLES[0]: INDUSTRY, DATA_TABLES[1]: SIZE}


def _col(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, naming itself; a precision of 16 on bigint is PostgreSQL's smallint."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


def _mesh_columns():
    return _columns(
        _col("mesh_code", "text"),
        _col("survey_year", "bigint", precision=16),
        _col("indicator_code", "text"),
        _col("value", "bigint", nullable=True),
        _col("suppressed", "bool"),
        _col("source_id", "text"),
        _col("source_sha256", "text"),
        _col("load_batch_id", "bigint"),
        _col("_dlt_load_id", "text"),
        _col("_dlt_id", "text"),
    )


def _lookup_columns():
    return _columns(
        _col("indicator_code", "text"),
        _col("stats_id", "text"),
        _col("column_no", "bigint", precision=16),
        _col("label_ja", "text"),
        _col("label_en", "text", nullable=True),
        _col("unit", "text", nullable=True),
        _col("_dlt_load_id", "text"),
        _col("_dlt_id", "text"),
    )


def columns_of(data_tables, lookup) -> "dict[str, dict[str, TColumnSchema]]":
    """The columns dlt writes to each table of a slice, in the order its migration creates them; the last two are dlt's own (the load and
    the row)."""
    return {t: _mesh_columns() for t in data_tables} | {lookup: _lookup_columns()}


# Every relation a load touches: dlt's own four, which came with the pilot's migrate_202612152330, and each slice's tables with their staging
# copies, which the slice's own migration creates (migrate_202612161600 for this one).
DLT_RELATIONS = (
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}._dlt_version",
)


def relations_of(tables):
    """Each table of public_data, then its staging copy, then dlt's own."""
    return (
        tuple(f"{DATASET}.{t}" for t in tables)
        + tuple(f"{STAGING_SCHEMA}.{t}" for t in tables)
        + DLT_RELATIONS
    )


def privileges_of(tables):
    """dlt reads and appends to every relation, and empties each table and its staging copy with TRUNCATE (insert-from-staging)."""
    rels = relations_of(tables)
    return [(r, p) for r in rels for p in ("SELECT", "INSERT")] + [
        (r, "TRUNCATE") for r in rels[: 2 * len(tables)]
    ]


COLUMNS = columns_of(DATA_TABLES, LOOKUP)
RELATIONS = relations_of(TABLES)
PRIVILEGES = privileges_of(TABLES)


class Slice:
    """What the helpers need of one e-Stat mesh-statistics slice to read, fetch and load it; everything else is the same for every slice. A
    slice is a subclass that sets every name below, used as a namespace and never instantiated, so that defining one runs nothing at import."""

    name: str  # dlt's pipeline and schema name, the module's name under dt/ingest/, and the loader's name in messages and metadata
    stats: dict  # {stats_id: {table, source_id, dataset_name}}
    data_tables: tuple  # the tables STATS names, written out, in its order
    lookup: str  # the indicator lookup
    tables: tuple  # data_tables, then lookup
    stats_of: dict  # {data table: stats_id}
    raw_dir: tuple  # under data/, untracked, pinned in data/MANIFEST.yaml
    survey_year: int
    survey_date: str
    edition: str
    provider: str  # metadata.source_catalog's provider and category
    category: str
    attribution: str  # the credit the source asks for, verbatim
    staged: dict  # {column of the slice's staging model: (stats_id, English label)}
    label: Callable  # the slice's label_en: published Japanese label -> (English label, unit)
    landed_sql: str  # the rows each table holds from dlt load %(load)s, as 'table=count' pairs in the order of `tables`


def items(table, scanned, batch_id, sl=None):
    """The rows dlt loads into a data table, one list per file: each file's rows (from scan) with the source, the file's sha256 and the batch."""
    sl = sl or ECON
    source_id, b = sl.stats[sl.stats_of[table]]["source_id"], int(batch_id)
    for _, sha, _, _, rows in scanned:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise Refused("sha256 is not plain")
        yield [
            {**r, "source_id": source_id, "source_sha256": sha, "load_batch_id": b} for r in rows
        ]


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


def schema(pipeline=PIPELINE, columns=None):
    """dlt's schema with every table already in it, complete: a frozen contract refuses a table new to the schema, and these are the migration's.
    `columns` ({table: {column: hint}}, COLUMNS by default) names the tables; another e-Stat loader (estat_municipal_stats) passes its own."""
    import dlt
    from dlt.common.schema.utils import new_table

    columns = COLUMNS if columns is None else columns
    s = dlt.Schema(pipeline)
    for t in columns:
        s.update_table(
            new_table(
                t, write_disposition="replace", columns=list(copy.deepcopy(columns[t]).values())
            )
        )
    return s


def source(data, pipeline=PIPELINE, columns=None):
    """The dlt source: one resource per table of `data` ({table: rows, or an iterable of lists of rows}), each replaced whole, under a frozen
    schema contract; the tables are `columns`' (COLUMNS by default) and `data` must hold every one."""
    import dlt

    columns = COLUMNS if columns is None else columns
    if set(data) != set(columns):
        raise Refused(
            f"the load needs every table: missing {sorted(set(columns) - set(data))}, unexpected {sorted(set(data) - set(columns))}"
        )

    @dlt.source(
        schema=schema(pipeline, columns), schema_contract="freeze"
    )  # the source's name is its schema's, `pipeline`
    def estat_source():
        return [
            dlt.resource(
                data[t],
                name=t,
                table_name=t,
                write_disposition="replace",
                columns=copy.deepcopy(columns[t]),
                schema_contract="freeze",
            )
            for t in columns
        ]

    return estat_source()


def run(data, destination, pipelines_dir, pipeline=PIPELINE, columns=None):
    """Load `data` ({table: rows}) through dlt and return dlt's load id; dlt's working state goes to `pipelines_dir`, telemetry is off. The
    pipeline and its tables are this module's unless another e-Stat loader names its own."""
    import os

    os.environ["RUNTIME__DLTHUB_TELEMETRY"] = "false"
    import dlt

    p = dlt.pipeline(
        pipeline_name=pipeline,
        destination=destination,
        dataset_name=DATASET,
        pipelines_dir=str(pipelines_dir),
    )
    info = p.run(source(data, pipeline, columns))
    info.raise_on_failed_jobs()
    (load_id,) = info.loads_ids
    return load_id


# ---- the files on disk -----------------------------------------------------------------------------------------------------------------
def file_name(stats_id, code, published=True):
    return f"tbl{stats_id}_{code}.{'zip' if published else 'none'}"


def fetch(root, client=None, codes=FIRST_LEVEL, now=None, sl=None):
    """Download each table's file of each first-level mesh in `codes` that is not on disk yet, in sequence, into the slice's folder
    (data/estat/econ_census_2021/ for this one); an answer with no zip is kept as an empty .none file. Writes retrieval.json with the codes
    that returned nothing. Returns that record."""
    import urllib.error

    from dt.ingest import polite_http

    sl = sl or ECON
    client = client or polite_http.PoliteClient(gap=GAP_SECONDS)
    base = root.joinpath("data", *sl.raw_dir)
    none: dict[str, list[str]] = {}
    for stats_id in sl.stats:
        folder = base / stats_id
        folder.mkdir(parents=True, exist_ok=True)
        for code in codes:
            got, empty = (
                folder / file_name(stats_id, code),
                folder / file_name(stats_id, code, published=False),
            )
            if not got.exists() and not empty.exists():
                try:
                    body, _ = client.get(FILE_URL.format(stats_id=stats_id, code=code))
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise
                    body = b""
                except RuntimeError as e:  # the client's refusal of an empty body or a page: e-Stat's answer when it has no file
                    if not str(e).endswith(("empty body", "an HTML page, not the declared file")):
                        raise
                    body = b""
                if body.startswith(b"PK"):
                    got.write_bytes(body)
                else:
                    empty.write_bytes(b"")
            if empty.exists():
                none.setdefault(stats_id, []).append(code)
    record = {
        "retrieved_at": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
        "user_agent": polite_http.USER_AGENT,
        "file_url": FILE_URL,
        "first_level_meshes": len(codes),
        "none_published": none,
    }
    (base / "retrieval.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def read(root, verify=None, sl=None, codes=None):
    """{stats_id: (files [(code, raw zip)], none [code])} from the slice's folder: every first-level mesh of `codes` (FIRST_LEVEL) must have
    its zip or its .none, and every file must be pinned (`verify(path)` raises otherwise; the manifest's check by default)."""
    sl = sl or ECON
    if verify is None:
        from dt.ingest import flow_source_hash as fsh

        manifest = fsh.load_manifest(root)

        def verify(path):
            return fsh.verified_sha256(path, root, manifest)

    base = root.joinpath("data", *sl.raw_dir)
    out = {}
    for stats_id in sl.stats:
        files, none, missing = [], [], []
        for code in codes or FIRST_LEVEL:
            got, empty = (
                base / stats_id / file_name(stats_id, code),
                base / stats_id / file_name(stats_id, code, published=False),
            )
            if got.exists():
                verify(got)
                files.append((code, got.read_bytes()))
            elif empty.exists():
                verify(empty)
                none.append(code)
            else:
                missing.append(code)
        if missing:
            raise SystemExit(
                f"[{sl.name}] {stats_id}: not fetched for {', '.join(missing)}; run --fetch, then pin the files"
            )
        out[stats_id] = (files, none)
    return out


def summary(profiles, none, sl=None):
    """The lines --check prints: per table its meshes, rows, suppressed cells and the codes with no file; the national totals of the staged
    indicators, and the staged columns whose label no indicator carries; the indicators with no English label."""
    sl = sl or ECON
    lines = []
    lookup = lookup_rows(profiles, sl.label)
    for stats_id, p in profiles.items():
        lines.append(
            f"{stats_id}: {p['meshes']} meshes, {len(p['indicators'])} indicators, {p['rows']} rows, {p['suppressed']} suppressed; "
            f"none published for {len(none[stats_id])}: {' '.join(none[stats_id]) or '-'}"
        )
    found = staged_indicators(lookup, sl.staged)
    for col, code in found.items():
        stats_id = sl.staged[col][0]
        lines.append(f"{stats_id} {col} ({code}): {profiles[stats_id]['totals'].get(code, 0)}")
    # A staged column no indicator's label matches: the staging model's column would be empty, the published label is not the one expected.
    if set(sl.staged) - set(found):
        lines.append(f"staged, no indicator: {' '.join(c for c in sl.staged if c not in found)}")
    unlabelled = [r["indicator_code"] for r in lookup if r["label_en"] is None]
    lines.append(f"no English label: {' '.join(unlabelled) or '-'}")
    return lines


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
CATALOGUE_SQL = """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, %s, %s, 'public', %s, %s, %s, %s, %s, 'zip (CSV member) per first-level mesh', %s, %s, %s, 'cp932', %s, %s, %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now()
"""
RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', %s, %s, %s, 'partial', %s, %s) RETURNING ingestion_id"
)
BATCH_DONE_SQL = "UPDATE metadata.raw_ingestion SET rows_loaded = %s, status = 'success', notes = notes || ' ' || %s WHERE ingestion_id = %s"
# The rows each table holds from dlt load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'estat_econ_census_2021_mesh500_industry' t, count(*) n FROM public_data.estat_econ_census_2021_mesh500_industry "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'estat_econ_census_2021_mesh500_size', count(*) FROM public_data.estat_econ_census_2021_mesh500_size "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 3, 'estat_econ_census_2021_indicator', count(*) FROM public_data.estat_econ_census_2021_indicator WHERE _dlt_load_id = %(load)s"
    ") c"
)


def catalogue_params(stats_id, n_files, n_bytes, none, retrieved, sl=None):
    """The bound values of CATALOGUE_SQL for one table."""
    sl = sl or ECON
    item = sl.stats[stats_id]
    return [
        item["source_id"],
        item["dataset_name"],
        sl.provider,
        sl.category,
        PAGE.format(stats_id=stats_id),
        FILE_URL.format(stats_id=stats_id, code="<first-level mesh>"),
        f"{LICENSE} ({TERMS_URL}); attribution: {sl.attribution}; processed: reshaped to one row per mesh and indicator, "
        "suppressed values kept as a flag",
        f"survey date {sl.survey_date}",
        f"tbl{stats_id}_<first-level mesh>.zip ({n_files} files)",
        "data/" + "/".join((*sl.raw_dir, stats_id)) + "/",
        int(n_bytes),
        str(retrieved),
        sl.name,
        f"edition {sl.edition}; JIS half mesh (500 m), JGD2011; none published for {len(none)} first-level meshes: {' '.join(none) or '-'}",
    ]


def raw_ingestion_params(table, n_files, git, sl=None):
    """The bound values of RAW_INGESTION_SQL for one data table."""
    sl = sl or ECON
    source_id = sl.stats[sl.stats_of[table]]["source_id"]
    return [source_id, table, f"dt/ingest/{sl.name}.py", git, sl.name, f"{n_files} files"]


def expected_landed(counts, sl=None):
    """What the slice's landed_sql answers when `counts` ({table: rows}) landed."""
    return ",".join(f"{t}={counts[t]}" for t in (sl or ECON).tables)


def preflight(query, relations=RELATIONS, privileges=PRIVILEGES, name=PIPELINE):
    """Stop before any write unless every relation of the load exists and the session's role holds the privileges on them (`query` is
    dt.db.text); RELATIONS and PRIVILEGES by default, another e-Stat loader's own when it passes them (a slice's are relations_of and
    privileges_of its tables)."""
    missing = query(MISSING_SQL, params=[list(relations)]).strip()
    if missing:
        raise SystemExit(
            f"[{name}] missing: {missing}; they arrive with Platform's migrations, never from this loader"
        )
    lacking = query(
        UNPRIVILEGED_SQL, params=[[r for r, _ in privileges], [p for _, p in privileges]]
    ).strip()
    if lacking:
        raise SystemExit(
            f"[{name}] the session's role does not hold: {lacking}; a grant is Platform's, by migration"
        )


def retrieval(root, sl=None):
    """The record --fetch wrote beside the files (pinned with them), or SystemExit."""
    sl = sl or ECON
    p = root.joinpath("data", *sl.raw_dir, "retrieval.json")
    if not p.is_file():
        raise SystemExit(f"[{sl.name}] no retrieval record at {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def main(argv=None):
    """`--fetch` downloads the files not on disk yet (no database; pin them afterwards). `--check` (the default) reads and profiles the pinned
    files and prints the counts and the national totals, with no database. `--load` also writes, with ALLOW_DB_WRITE=1, over the session's
    DSN. Run as `dt.ingest.estat_econ_census_2021:main` (orchestration/pgdt_pins.call)."""
    return operate(ECON, argv)


def operate(sl, argv=None, codes=None):
    """A slice's main: --fetch, --check or --load, as main says, over the first-level meshes `codes` (FIRST_LEVEL)."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit(f"[{sl.name}] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    root = pathlib.Path(__file__).resolve().parents[2]
    codes = codes or FIRST_LEVEL
    if "--fetch" in argv:
        record = fetch(root, codes=codes, sl=sl)
        print(
            f"[{sl.name}] fetched; none published: {record['none_published']}; pin with governance/data_manifest.py --write"
        )
        return 0
    pinned = read(root, sl=sl, codes=codes)
    profiles = {s: profile(s, files, sl.survey_year) for s, (files, _) in pinned.items()}
    none = {s: n for s, (_, n) in pinned.items()}
    for line in summary(profiles, none, sl):
        print(f"[{sl.name}] " + line)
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

    lock.acquire_for_process(sl.name)
    preflight(db.text, relations_of(sl.tables), privileges_of(sl.tables), sl.name)
    retrieved = retrieval(root, sl)["retrieved_at"][:10]
    for stats_id, (files, n) in pinned.items():
        db.execute(
            CATALOGUE_SQL,
            params=catalogue_params(
                stats_id, len(files), sum(len(raw) for _, raw in files), n, retrieved, sl
            ),
        )
    batch = {}
    for t, stats_id in sl.stats_of.items():
        found = re.search(
            r"\d+",
            db.text(
                RAW_INGESTION_SQL,
                params=raw_ingestion_params(t, len(pinned[stats_id][0]), git, sl),
            ),
        )
        if not found:
            raise SystemExit(f"[{sl.name}] no batch id for {t}")
        batch[t] = found.group(0)
        flow_reload.track_batch(
            db.text, batch[t]
        )  # a batch that does not finish is marked 'failed' on the way out
    lookup = lookup_rows(profiles, sl.label)
    data = {
        t: items(t, scan(s, pinned[s][0], sl.survey_year), batch[t], sl)
        for t, s in sl.stats_of.items()
    } | {sl.lookup: lookup}
    counts = {t: profiles[s]["rows"] for t, s in sl.stats_of.items()} | {sl.lookup: len(lookup)}
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(data, destination, work, sl.name, columns_of(sl.data_tables, sl.lookup))
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal
            raise SystemExit(f"[{sl.name}] the load failed: {str(e)[:600]}") from e
    landed = db.text(sl.landed_sql, params={"load": load_id}).strip()
    if landed != expected_landed(counts, sl):
        raise SystemExit(
            f"[{sl.name}] dlt load {load_id}: landed {landed}, expected {expected_landed(counts, sl)}"
        )
    for t in sl.data_tables:
        db.execute(BATCH_DONE_SQL, params=[counts[t], "dlt_load_id=" + load_id, int(batch[t])])
        flow_reload.batch_succeeded(batch[t])
    print(f"[{sl.name}] dlt load {load_id}: " + "; ".join(f"{t} {counts[t]}" for t in sl.tables))
    return 0


class ECON(Slice):
    """The 2021 Economic Census slice."""

    name = PIPELINE
    stats = STATS
    data_tables = DATA_TABLES
    lookup = LOOKUP
    tables = TABLES
    stats_of = STATS_OF
    raw_dir = RAW_DIR
    survey_year = SURVEY_YEAR
    survey_date = SURVEY_DATE
    edition = EDITION
    provider = "MIC and METI (e-Stat)"
    category = "economy"
    attribution = ATTRIBUTION
    staged = STAGED
    label = label_en
    landed_sql = LANDED_SQL
