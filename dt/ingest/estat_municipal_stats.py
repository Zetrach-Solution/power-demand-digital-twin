"""Three municipal statistics from e-Stat's file downloads, loaded through dlt: housing stock (2023) and manufacturing (2020 and 2025).

Sources, e-Stat file downloads (FILE_URL, by statInfId and fileKind), under the Government of Japan Standard Terms of Use 2.0, compatible with
CC BY 4.0 (https://www.e-stat.go.jp/terms-of-use): no consent, no login, no API key; each dataset is credited with its own ATTRIBUTION and the
processing is stated.
  - housing_2023: the 2023 Housing and Land Survey (Statistics Bureau), basic tabulation on dwellings and households, six workbooks by
    municipality (occupancy; structure and construction period; type, structure and storeys; size; energy-saving equipment; buildings). Survey
    date 2023-10-01. A sample survey: the figures are the publisher's estimates, and only the municipalities it tabulates are in it.
  - manufactures_2020: the 2020 Census of Manufactures (METI), regional tables, the sheet by municipality and industry major group (JSIC
    two-digit code), establishments with 4 or more persons. Money figures are for calendar 2019, counts as of 2020-06-01. Its notes PDF is
    fetched and pinned with it, not parsed.
  - manufacturing_2025: the 2025 Economic Structure Survey, manufacturing establishments (MIC and METI), the regional reference table by
    municipality and industry major group, ALL establishments. Money figures are for calendar 2024, counts as of 2025-06-01.
The 2020 census covers establishments with 4 or more persons and the 2025 survey all establishments: the two are not directly comparable.

The files. `--fetch` asks e-Stat for each workbook (and the notes PDF) not on disk yet, in sequence through the project's one polite client
(dt/ingest/polite_http.py), and keeps them under data/estat/municipal_stats/, untracked, as `<statInfId>.xlsx` (or `.pdf`), with retrieval.json
beside them. The operator then pins every file in data/MANIFEST.yaml (governance/data_manifest.py --write); `--check` and `--load` read only
pinned files.

The layout of each sheet is configured (LAYOUT, per file), never guessed: the sheet, the header rows whose cells label each value column, the
first data row, the column of the municipality code and the first value column; for manufacturing the column of the industry code; for a
housing sheet with more than one row per municipality, the column that classifies the rows. Reading refuses, naming the row and column, a code
cell that is not a five-digit municipality code, a row above the first data row that already holds one, a value column with no label, a
repeated key, a blank row that splits the data, and a cell that is neither a number nor a suppression mark. A layout carries the date it was
checked against the published workbook (`checked`); `--load` refuses a file whose layout was never checked, so a configuration nobody has
looked at the real file for cannot load. `--check` prints each file's labels and counts for that look.

What lands, in public_data (one dlt resource per table, each replaced whole):
  estat_housing_2023_municipality              one row per (municipality_code, indicator_code)
  estat_manufactures_2020_municipality         one row per (municipality_code, industry_code, indicator_code)
  estat_manufacturing_2025_municipality        the same
      columns: municipality_code (five digits, as published, of the survey's own vintage: never remapped here), municipality_code_vintage (the
      date the codes are of), reference_period (the date or calendar year the figure is for), [industry_code], indicator_code
      (`<statInfId>_<column>`, or `<statInfId>_<row class>_<column>`), value (null when suppressed), suppressed, mark (the publisher's mark of
      a suppressed cell, X or a dash), and the provenance (source_id, the workbook's sha256, the batch)
  estat_housing_2023_indicator, estat_manufactures_2020_indicator, estat_manufacturing_2025_indicator
      one lookup per dataset: one row per indicator (dimension `indicator`: its workbook, column, the published Japanese label, an English
      label, the unit and the reference period) and, for manufacturing, one per industry code (dimension `industry`)
Processing, as the terms ask us to state it: the published tables are turned into one row per municipality, (industry,) and indicator; a
suppressed cell (X, or a dash, as the source marks it) is a null value with the flag set and the mark kept, never imputed; the English labels
and units are ours. Rows of the national and prefecture totals are kept as published, beside the municipalities: a sum over rows double counts.

Not here: remapping the municipality codes across vintages, and any use of these tables by the estimate.
"""

import datetime as dt
import io
import json
import re
import unicodedata
from typing import TYPE_CHECKING, Any

from dt.ingest import (
    estat_econ_census_2021 as ec,
)  # e-Stat's terms, the dlt destination, schema, source and run, the preflight: one copy

if TYPE_CHECKING:  # dlt is imported where the load runs; --check needs none of it
    from dlt.common.schema.typing import TColumnSchema

Refused = ec.Refused
LICENSE, TERMS_URL = ec.LICENSE, ec.TERMS_URL

# ---- the sources -----------------------------------------------------------------------------------------------------------------------
FILE_URL = "https://www.e-stat.go.jp/stat-search/file-download?statInfId={stat_inf_id}&fileKind={file_kind}"
RAW_DIR = ("estat", "municipal_stats")  # under data/, untracked, pinned in data/MANIFEST.yaml
GAP_SECONDS = 6.0  # between two requests to e-Stat, as the economic census loader keeps it


def layout(header_rows, first_data_row, code_col, first_value_col, **options):
    """How one published sheet is read, a dict: configured per file, never guessed. Rows are numbered from 1 and columns are letters, as a
    spreadsheet shows them. `header_rows` are the rows whose cells, joined, label a value column (a merged cell labels every column it spans,
    and nothing else); the value columns run from `first_value_col` to `last_value_col` (None: the last column with a label or a value).
    The options: `sheet` (None: the workbook's only sheet); `industry_col` (manufacturing), the two-digit industry code, perhaps followed by
    its name, or the total; `row_class_col` (housing), what classifies the rows of one municipality; `code_filled_down`, an empty code cell
    read as the code above; `checked`, the date this layout was checked against the published workbook, None until someone has."""
    return {
        "header_rows": tuple(header_rows),
        "first_data_row": first_data_row,
        "code_col": code_col,
        "first_value_col": first_value_col,
        "sheet": None,
        "last_value_col": None,
        "industry_col": None,
        "row_class_col": None,
        "code_filled_down": False,
        "checked": None,
    } | options


def _file(stat_inf_id, file_kind, topic, layout):
    return {"stat_inf_id": stat_inf_id, "file_kind": file_kind, "topic": topic, "layout": layout}


# A workbook (a dict): its statInfId and fileKind, what it tabulates in English, and its layout. A dataset (a dict): its tables, source id,
# names, attribution, the date its municipality codes are of (code_vintage), what a count is as of (count_period), the calendar year of a
# money figure (money_period), the unit of a money figure (money_unit) or a housing figure (default_unit) where its label names none, its
# coverage, its workbooks, and (notes) the (statInfId, fileKind) of documents fetched and pinned, not parsed.
# The layouts below are written from the issue (#1226); the job that wrote them had no network, so none is `checked` yet (the docstring).
_HOUSING_LAYOUT = layout((9, 10, 11), 12, "A", "C")
_MANUFACTURING_LAYOUT = layout((5, 6), 7, "A", "E", industry_col="C", code_filled_down=True)
# The verbatim credits, as escapes so that no literal CJK character is in the code (the language rule). In English, in order: 'Source: Statistics
# Bureau, MIC, "2023 Housing and Land Survey" (e-Stat), processed by us'; 'Source: METI, "2020 Census of Manufactures" (e-Stat), processed by us';
# 'Source: MIC and METI, "2025 Economic Structure Survey (manufacturing establishments)" (e-Stat), processed by us'.
ATTRIBUTION_HOUSING = (
    "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u7d71\u8a08\u5c40\u300c\u4ee4\u548c5\u5e74\u4f4f\u5b85\u30fb\u571f\u5730\u7d71\u8a08\u8abf\u67fb\u300d"
    "\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
ATTRIBUTION_MANUFACTURES_2020 = (
    "\u51fa\u5178\uff1a\u7d4c\u6e08\u7523\u696d\u7701\u300c2020\u5e74\u5de5\u696d\u7d71\u8a08\u8abf\u67fb\u300d"
    "\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
ATTRIBUTION_MANUFACTURING_2025 = (
    "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u30fb\u7d4c\u6e08\u7523\u696d\u7701\u300c2025\u5e74\u7d4c\u6e08\u69cb\u9020\u5b9f\u614b\u8abf\u67fb"
    "\uff08\u88fd\u9020\u696d\u4e8b\u696d\u6240\u8abf\u67fb\uff09\u300d\uff08e-Stat\uff09\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
SHEET_2020 = (
    "\u5730" + "3000"
)  # the regional table's sheet by municipality and industry major group, as the issue names it

HOUSING, MANUFACTURES_2020, MANUFACTURING_2025 = (
    "housing_2023",
    "manufactures_2020",
    "manufacturing_2025",
)
DATASETS: dict[str, dict[str, Any]] = {
    HOUSING: dict(
        key=HOUSING,
        table="estat_housing_2023_municipality",
        lookup="estat_housing_2023_indicator",
        source_id="estat_housing_land_2023",
        dataset_name="2023 Housing and Land Survey, basic tabulation on dwellings and households, by municipality",
        publisher="Statistics Bureau, Ministry of Internal Affairs and Communications, via e-Stat",
        attribution=ATTRIBUTION_HOUSING,
        code_vintage="2023-10-01",
        count_period="2023-10-01",
        money_period=None,
        money_unit=None,
        default_unit="dwellings",
        coverage="a sample survey: the publisher's estimates, for the municipalities it tabulates",
        files=(
            _file("000040209842", 0, "dwellings by occupancy", _HOUSING_LAYOUT),
            _file(
                "000040209854", 0, "dwellings by structure and construction period", _HOUSING_LAYOUT
            ),
            _file("000040209857", 0, "dwellings by type, structure and storeys", _HOUSING_LAYOUT),
            _file("000040209867", 0, "dwellings by size", _HOUSING_LAYOUT),
            _file("000040209891", 0, "dwellings by energy-saving equipment", _HOUSING_LAYOUT),
            _file("000040209909", 0, "buildings", _HOUSING_LAYOUT),
        ),
        notes=(),
    ),
    MANUFACTURES_2020: dict(
        key=MANUFACTURES_2020,
        table="estat_manufactures_2020_municipality",
        lookup="estat_manufactures_2020_indicator",
        source_id="estat_census_manufactures_2020",
        dataset_name="2020 Census of Manufactures, regional tables, by municipality and industry major group (4 or more persons)",
        publisher="Ministry of Economy, Trade and Industry, via e-Stat",
        attribution=ATTRIBUTION_MANUFACTURES_2020,
        code_vintage="2020-06-01",
        count_period="2020-06-01",
        money_period="2019",
        money_unit="10,000 yen",
        default_unit=None,
        coverage="establishments with 4 or more persons",
        files=(
            _file(
                "000032115236",
                0,
                "establishments, employees and money figures by municipality and industry major group",
                _MANUFACTURING_LAYOUT | {"sheet": SHEET_2020},
            ),
        ),
        notes=(("000032115234", 2),),
    ),
    MANUFACTURING_2025: dict(
        key=MANUFACTURING_2025,
        table="estat_manufacturing_2025_municipality",
        lookup="estat_manufacturing_2025_indicator",
        source_id="estat_econ_structure_manufacturing_2025",
        dataset_name="2025 Economic Structure Survey, manufacturing establishments, regional reference table, by municipality and industry "
        "major group (all establishments)",
        publisher="Ministry of Internal Affairs and Communications and Ministry of Economy, Trade and Industry, via e-Stat",
        attribution=ATTRIBUTION_MANUFACTURING_2025,
        code_vintage="2025-06-01",
        count_period="2025-06-01",
        money_period="2024",
        money_unit="million yen",
        default_unit=None,
        coverage="all establishments",
        files=(
            _file(
                "000040480531",
                0,
                "establishments, employees and money figures by municipality and industry major group",
                _MANUFACTURING_LAYOUT,
            ),
        ),
        notes=(),
    ),
}
MANUFACTURING = (MANUFACTURES_2020, MANUFACTURING_2025)
COMPARABILITY = (
    "The 2020 Census of Manufactures covers establishments with 4 or more persons, the 2025 Economic Structure Survey all establishments: "
    "the two are not directly comparable."
)

# ---- the cells -------------------------------------------------------------------------------------------------------------------------
# The publisher's marks of a suppressed cell (read with NFKC): X, and a dash in its several forms. Both are null with the flag, never imputed.
SUPPRESSED = ("X", "-", "\u2010", "\u2014", "\u2015", "\u2212")
_NUMBER = re.compile(r"-?[0-9][0-9,]*(?:\.[0-9]+)?")
_NEGATIVE = ("\u25b3", "\u25b2")  # a triangle before a number is a minus sign in these tables
_CODE = re.compile(r"([0-9]{5})(?:[^0-9].*)?")
_INDUSTRY = re.compile(r"([0-9]{2})(?:[^0-9](.*))?")
# The labels of the all-manufacturing row: 'total', 'sum', 'all', 'manufacturing total', 'manufacturing'. Its industry_code is 00.
INDUSTRY_TOTAL = "00"
_TOTAL_LABELS = (
    "\u8a08",
    "\u5408\u8a08",
    "\u7dcf\u6570",
    "\u88fd\u9020\u696d\u8a08",
    "\u88fd\u9020\u696d",
)


def compact(text):
    """A label for matching: NFKC, with every space removed."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def _str(cell):
    return "" if cell is None else str(cell).strip()


def value_of(cell, where):
    """(value, suppressed, mark) of one cell: a number, or a suppression mark. Anything else, an empty cell included, is refused."""
    if isinstance(cell, bool):
        raise Refused(f"{where}: {cell!r} is not a number")
    if isinstance(cell, int | float):
        return float(cell), False, None
    t = unicodedata.normalize("NFKC", _str(cell))
    if t in SUPPRESSED:
        return None, True, t
    sign = 1.0
    if t[:1] in _NEGATIVE:
        sign, t = -1.0, t[1:].strip()
    if _NUMBER.fullmatch(t):
        return sign * float(t.replace(",", "")), False, None
    raise Refused(f"{where}: {cell!r} is neither a number nor a suppression mark {SUPPRESSED}")


def code_of(cell):
    """The five-digit municipality code a cell holds (a number is zero-padded), or None."""
    if isinstance(cell, int) and not isinstance(cell, bool) and 0 <= cell < 100000:
        return f"{cell:05d}"
    m = _CODE.fullmatch(unicodedata.normalize("NFKC", _str(cell)))
    return m.group(1) if m else None


def industry_of(cell, where):
    """(industry code, its published name or None): a two-digit code, perhaps followed by the name, or the all-manufacturing row (00)."""
    if isinstance(cell, int) and not isinstance(cell, bool) and 0 <= cell < 100:
        return f"{cell:02d}", None
    t = unicodedata.normalize("NFKC", _str(cell))
    m = _INDUSTRY.fullmatch(t)
    if m:
        return m.group(1), (m.group(2) or "").strip() or None
    if compact(t) in _TOTAL_LABELS:
        return INDUSTRY_TOTAL, _str(cell)
    raise Refused(
        f"{where}: {cell!r} is neither a two-digit industry code nor the manufacturing total"
    )


def _col(letter):
    from openpyxl.utils import column_index_from_string

    return column_index_from_string(letter) - 1


def sheet_rows(raw, sheet, where):
    """The sheet's rows as lists of cell values: the named sheet, or the workbook's only one. Refused unless the file is an xlsx workbook."""
    if not raw.startswith(b"PK"):
        raise Refused(f"{where}: not an xlsx workbook")
    import openpyxl

    try:  # not read-only: a merged range is only known to a full workbook (these tables are a few megabytes)
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    except Exception as e:  # openpyxl's own errors for a damaged workbook
        raise Refused(f"{where}: not a readable xlsx workbook: {e}") from e
    try:
        names = list(wb.sheetnames)
        if sheet is None and len(names) != 1:
            raise Refused(
                f"{where}: the layout names no sheet and the workbook has {len(names)}: {names}"
            )
        if sheet is not None and sheet not in names:
            raise Refused(f"{where}: no sheet {sheet!r}; the workbook has {names}")
        ws = wb[sheet or names[0]]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        for m in (
            ws.merged_cells.ranges
        ):  # every cell of a merged range reads as its top-left cell, as the sheet shows it
            top = rows[m.min_row - 1][m.min_col - 1]
            for n in range(m.min_row, m.max_row + 1):
                for j in range(m.min_col, m.max_col + 1):
                    rows[n - 1][j - 1] = top
        return rows
    finally:
        wb.close()


def _cell(rows, n, j):
    """The cell of row n (from 1) and column index j (from 0), or None past the row's end."""
    r = rows[n - 1] if 0 < n <= len(rows) else []
    return r[j] if j < len(r) else None


def column_labels(rows, layout, where):
    """[(column letter, (label parts))] of the value columns: each column's header cells, top to bottom, a merged cell read in every column
    it spans (sheet_rows). Refused where a value column has no label."""
    from openpyxl.utils import get_column_letter

    first = _col(layout["first_value_col"])
    if layout["last_value_col"]:
        last = _col(layout["last_value_col"])
    else:  # the last column with a label or a value, so that a value under no label is refused, not dropped
        data = []
        for n in range(layout["first_data_row"], len(rows) + 1):
            if not any(_str(c) for c in rows[n - 1]):
                break
            data.append(n)
        labelled = [
            j
            for n in (*layout["header_rows"], *data)
            for j in range(first, len(rows[n - 1]) if n <= len(rows) else 0)
            if _str(_cell(rows, n, j))
        ]
        if not labelled:
            raise Refused(
                f"{where}: no label in header rows {layout['header_rows']} from column {layout['first_value_col']}"
            )
        last = max(labelled)
    out = []
    for j in range(first, last + 1):
        parts = [t for t in (_str(_cell(rows, n, j)) for n in layout["header_rows"]) if t]
        parts = [
            t for k, t in enumerate(parts) if k == 0 or t != parts[k - 1]
        ]  # a label merged down over two header rows counts once
        if not parts:
            raise Refused(
                f"{where}: value column {get_column_letter(j + 1)} has no label in header rows {layout['header_rows']}"
            )
        out.append((get_column_letter(j + 1), tuple(parts)))
    return out


def parse(ds, f, raw):
    """(indicators, industries, rows) of one workbook of dataset `ds`: indicators {code: (column no, label parts)}, industries {code: published
    name or None} (manufacturing), rows one per municipality, (industry,) and indicator, as the docstring's columns."""
    where = f"{ds['key']} {f['stat_inf_id']}"
    layout = f["layout"]
    rows = sheet_rows(raw, layout["sheet"], where)
    columns = column_labels(rows, layout, where)
    code_j = _col(layout["code_col"])
    if layout["first_data_row"] - 1 >= 1 and code_of(
        _cell(rows, layout["first_data_row"] - 1, code_j)
    ):
        raise Refused(
            f"{where}: row {layout['first_data_row'] - 1}, above the configured first data row, already holds a code in column {layout['code_col']}"
        )
    manufacturing = ds["key"] in MANUFACTURING
    if manufacturing != bool(layout["industry_col"]):
        raise Refused(
            f"{where}: an industry column is configured for manufacturing, and only there"
        )
    indicators: dict[str, tuple[int, tuple[str, ...]]] = {}
    industries: dict[str, str | None] = {}
    classes: dict[str, int] = {}
    out, seen = [], set()
    code = None
    end = len(rows)
    for n in range(layout["first_data_row"], len(rows) + 1):
        if not any(_str(c) for c in rows[n - 1]):
            end = n
            break
        cell = _cell(rows, n, code_j)
        if layout["code_filled_down"] and not _str(cell) and code:
            pass
        else:
            code = code_of(cell)
            if not code:
                raise Refused(
                    f"{where} row {n}: {cell!r} in column {layout['code_col']} is not a five-digit municipality code"
                )
        key: tuple = (code,)
        prefix = f["stat_inf_id"]
        if manufacturing:
            industry, name = industry_of(
                _cell(rows, n, _col(layout["industry_col"])),
                f"{where} row {n} column {layout['industry_col']}",
            )
            if (
                industry != INDUSTRY_TOTAL
                and industries.get(industry) not in (None, name)
                and name is not None
            ):
                raise Refused(
                    f"{where} row {n}: industry {industry} is named {name!r} here and {industries[industry]!r} above"
                )
            industries[industry] = industries.get(industry) or name
            key += (industry,)
        row_class = None
        if layout["row_class_col"]:
            row_class = _str(_cell(rows, n, _col(layout["row_class_col"])))
            if not row_class:
                raise Refused(f"{where} row {n}: no row class in column {layout['row_class_col']}")
            classes.setdefault(row_class, len(classes) + 1)
            prefix = f"{f['stat_inf_id']}_{classes[row_class]:02d}"
        full = key + ((row_class,) if row_class else ())
        if full in seen:
            raise Refused(f"{where} row {n}: {' '.join(full)} repeats")
        seen.add(full)
        for no, (letter, parts) in enumerate(columns, start=1):
            indicator = f"{prefix}_{no:03d}"
            indicators.setdefault(indicator, (no, ((row_class,) if row_class else ()) + parts))
            value, suppressed, mark = value_of(
                _cell(rows, n, _col(letter)), f"{where} row {n} column {letter}"
            )
            r = {
                "municipality_code": code,
                "municipality_code_vintage": ds["code_vintage"],
                "reference_period": None,
            }
            if manufacturing:
                r["industry_code"] = key[1]
            out.append(
                r
                | {
                    "indicator_code": indicator,
                    "value": value,
                    "suppressed": suppressed,
                    "mark": mark,
                }
            )
    for n in range(
        end + 1, len(rows) + 1
    ):  # what follows a blank row is notes: a code there means the blank row split the data
        if code_of(_cell(rows, n, code_j)) and any(_str(c) for c in rows[n - 1][code_j + 1 :]):
            raise Refused(
                f"{where} row {n}: a municipality code after the blank row {end}: the data are split"
            )
    if not out:
        raise Refused(f"{where}: no data rows from row {layout['first_data_row']}")
    periods = {code: period_of(ds, parts, where) for code, (_, parts) in indicators.items()}
    for r in out:
        r["reference_period"] = periods[r["indicator_code"]]
    return indicators, industries, out


# ---- the English labels and the units ------------------------------------------------------------------------------------------------
# The measures of the manufacturing tables, by their Japanese term: (English, unit kind). A count is as of the survey date, a money figure for the
# calendar year before it. The terms, in order: establishments, employees, total cash wages, raw material costs etc., value of manufactured
# goods shipments etc., gross value added, value added, value of production, total investment in tangible fixed assets.
MEASURES = {
    "\u4e8b\u696d\u6240\u6570": ("establishments", "establishments"),
    "\u5f93\u696d\u8005\u6570": ("employees", "persons"),
    "\u73fe\u91d1\u7d66\u4e0e\u7dcf\u984d": ("total cash wages", "money"),
    "\u539f\u6750\u6599\u4f7f\u7528\u984d\u7b49": ("raw material costs etc.", "money"),
    "\u88fd\u9020\u54c1\u51fa\u8377\u984d\u7b49": (
        "value of manufactured goods shipments etc.",
        "money",
    ),
    "\u7c97\u4ed8\u52a0\u4fa1\u5024\u984d": ("gross value added", "money"),
    "\u4ed8\u52a0\u4fa1\u5024\u984d": ("value added", "money"),
    "\u751f\u7523\u984d": ("value of production", "money"),
    "\u6709\u5f62\u56fa\u5b9a\u8cc7\u7523\u6295\u8cc7\u7dcf\u984d": (
        "total investment in tangible fixed assets",
        "money",
    ),
}
_MILLION_YEN, _TEN_THOUSAND_YEN = "\u767e\u4e07\u5186", "\u4e07\u5186"
_UNIT_NOTE = re.compile(
    r"[(\[][^()\[\]]*[)\]]"
)  # a unit in brackets after a label, such as (10,000 yen) in Japanese
# The housing terms, by their Japanese label: total; total dwellings; dwellings; households; occupied; unoccupied; vacant; temporary
# residents only; under construction; owned; rented; public rented; UR or public corporation rented; private rented; issued; detached;
# tenement; apartment; other; wooden; fire-proofed wooden; non-wooden; reinforced concrete; steel frame; exclusively for living; combined with
# shops etc.; with solar power generation equipment; with solar water heaters; with double sash or multi-layered glass windows; with
# energy-saving equipment; floor area; floor area per dwelling; buildings; not reported.
HOUSING_TERMS = {
    "\u7dcf\u6570": "total",
    "\u4f4f\u5b85\u7dcf\u6570": "dwellings, total",
    "\u4f4f\u5b85\u6570": "dwellings",
    "\u4e16\u5e2f\u6570": "households",
    "\u5c45\u4f4f\u4e16\u5e2f\u3042\u308a": "occupied",
    "\u5c45\u4f4f\u4e16\u5e2f\u306a\u3057": "unoccupied",
    "\u7a7a\u304d\u5bb6": "vacant",
    "\u4e00\u6642\u73fe\u5728\u8005\u306e\u307f": "occupied by temporary residents only",
    "\u5efa\u7bc9\u4e2d": "under construction",
    "\u6301\u3061\u5bb6": "owned",
    "\u501f\u5bb6": "rented",
    "\u516c\u55b6\u306e\u501f\u5bb6": "rented, public",
    "\u90fd\u5e02\u518d\u751f\u6a5f\u69cb\u30fb\u516c\u793e\u306e\u501f\u5bb6": "rented, Urban Renaissance Agency or public corporation",
    "\u6c11\u55b6\u501f\u5bb6": "rented, private",
    "\u7d66\u4e0e\u4f4f\u5b85": "issued by employers",
    "\u4e00\u6238\u5efa": "detached house",
    "\u9577\u5c4b\u5efa": "tenement house",
    "\u5171\u540c\u4f4f\u5b85": "apartment house",
    "\u305d\u306e\u4ed6": "other",
    "\u6728\u9020": "wooden",
    "\u9632\u706b\u6728\u9020": "fire-proofed wooden",
    "\u975e\u6728\u9020": "non-wooden",
    "\u9244\u7b4b\u30fb\u9244\u9aa8\u30b3\u30f3\u30af\u30ea\u30fc\u30c8\u9020": "reinforced concrete",
    "\u9244\u9aa8\u9020": "steel frame",
    "\u5c02\u7528\u4f4f\u5b85": "exclusively for living",
    "\u5e97\u8217\u305d\u306e\u4ed6\u306e\u4f75\u7528\u4f4f\u5b85": "combined with shops etc.",
    "\u592a\u967d\u5149\u3092\u5229\u7528\u3057\u305f\u767a\u96fb\u6a5f\u5668\u3042\u308a": "with solar power generation equipment",
    "\u592a\u967d\u71b1\u3092\u5229\u7528\u3057\u305f\u6e29\u6c34\u6a5f\u5668\u7b49\u3042\u308a": "with solar water heaters",
    "\u4e8c\u91cd\u30b5\u30c3\u30b7\u53c8\u306f\u8907\u5c64\u30ac\u30e9\u30b9\u306e\u7a93\u3042\u308a": "with double sash or multi-layered glass windows",
    "\u7701\u30a8\u30cd\u30eb\u30ae\u30fc\u8a2d\u5099\u7b49\u3042\u308a": "with energy-saving equipment",
    "\u5ef6\u3079\u9762\u7a4d": "floor area",
    "1\u4f4f\u5b85\u5f53\u305f\u308a\u5ef6\u3079\u9762\u7a4d": "floor area per dwelling",
    "\u5efa\u7269\u6570": "buildings",
    "\u4e0d\u8a73": "not reported",
}
# A housing label that names its unit: households, floor area (square metres), floor area per dwelling, buildings, dwellings.
HOUSING_UNITS = (
    ("\u4e16\u5e2f\u6570", "households"),
    ("1\u4f4f\u5b85\u5f53\u305f\u308a\u5ef6\u3079\u9762\u7a4d", "square metres per dwelling"),
    ("\u5ef6\u3079\u9762\u7a4d", "square metres"),
    ("\u5efa\u7269\u6570", "buildings"),
    ("\u4f4f\u5b85", "dwellings"),
)
# Construction periods and storeys: 'built <year> or earlier', '<year> to <year>', '<n> storeys', '<n> to <m> storeys', '<n> storeys or more'.
_YEAR = "\u5e74"
_BEFORE = "\u5e74\u4ee5\u524d"
_STOREYS = "\u968e\u5efa"
_OR_MORE = "\u4ee5\u4e0a"
_TOTAL_PARTS = {"\u8a08": "total", "\u5408\u8a08": "total", "\u7dcf\u6570": "total"}


def _bare(part):
    """A label part for matching: compact, with a unit in brackets after it dropped."""
    return _UNIT_NOTE.sub("", compact(part))


def housing_part_en(part):
    """The English of one housing label part, or None where the terms above do not cover it."""
    t = _bare(part)
    if t in HOUSING_TERMS:
        return HOUSING_TERMS[t]
    m = re.fullmatch(rf"([0-9]{{4}}){_BEFORE}", t)
    if m:
        return f"built {m.group(1)} or earlier"
    m = re.fullmatch(rf"([0-9]{{4}})~([0-9]{{4}}){_YEAR}", t.replace("\u301c", "~"))
    if m:
        return f"built {m.group(1)} to {m.group(2)}"
    m = re.fullmatch(rf"([0-9]+)(?:~([0-9]+))?{_STOREYS}({_OR_MORE})?", t.replace("\u301c", "~"))
    if m:
        a, b, more = m.groups()
        n = f"{a} to {b}" if b else a
        return f"{n} storey{'s' if b or a != '1' or more else ''}{' or more' if more else ''}"
    return None


def measure_of(parts):
    """(Japanese term, (English, unit kind)) of the manufacturing measure a label names, the longest term first; None where it names none."""
    label = compact("".join(parts))
    for term in sorted(MEASURES, key=len, reverse=True):
        if term in label:
            return term, MEASURES[term]
    return None


def label_en(ds, parts):
    """(English label, unit) of one indicator from its Japanese label parts; the English is None where a part is not covered."""
    if ds["key"] in MANUFACTURING:
        found = measure_of(parts)
        if not found:
            return None, None
        term, (en, kind) = found
        label = compact("".join(parts))
        unit = kind
        if kind == "money":
            unit = (
                "million yen"
                if _MILLION_YEN in label
                else "10,000 yen"
                if _TEN_THOUSAND_YEN in label
                else ds["money_unit"]
            )
        rest = [_bare(p) for p in parts if _bare(p) and _bare(p) != term]
        if any(r not in _TOTAL_PARTS for r in rest):
            return None, unit
        return en + (", total" if rest else ""), unit
    english = [housing_part_en(p) for p in parts]
    label = compact("".join(parts))
    unit = next((u for term, u in HOUSING_UNITS if term in label), ds["default_unit"])
    if any(e is None for e in english):
        return None, unit
    return ", ".join(english), unit


def period_of(ds, parts, where):
    """The reference period of an indicator: a money figure's calendar year, else the survey date. A manufacturing column that names no
    measure the loader knows is refused: its period would be a guess."""
    if ds["key"] not in MANUFACTURING:
        return ds["count_period"]
    found = measure_of(parts)
    if not found:
        raise Refused(
            f"{where}: the column {' / '.join(parts)!r} names no measure the loader knows"
        )
    return ds["money_period"] if found[1][1] == "money" else ds["count_period"]


# The English names of the industry major groups of manufacturing (JSIC two-digit codes 09 to 32), and our code for the total.
INDUSTRIES_EN = {
    INDUSTRY_TOTAL: "manufacturing, total",
    "09": "food",
    "10": "beverages, tobacco and feed",
    "11": "textile products",
    "12": "lumber and wood products, except furniture",
    "13": "furniture and fixtures",
    "14": "pulp, paper and paper products",
    "15": "printing and allied industries",
    "16": "chemical and allied products",
    "17": "petroleum and coal products",
    "18": "plastic products, except otherwise classified",
    "19": "rubber products",
    "20": "leather tanning, leather products and fur skins",
    "21": "ceramic, stone and clay products",
    "22": "iron and steel",
    "23": "non-ferrous metals and products",
    "24": "fabricated metal products",
    "25": "general-purpose machinery",
    "26": "production machinery",
    "27": "business oriented machinery",
    "28": "electronic parts, devices and electronic circuits",
    "29": "electrical machinery, equipment and supplies",
    "30": "information and communication electronics equipment",
    "31": "transportation equipment",
    "32": "miscellaneous manufacturing industries",
}


# ---- what the files hold ---------------------------------------------------------------------------------------------------------------
def sha256(raw):
    return ec.sha256(raw)


def scan(ds, files):
    """(file, sha256, indicators, industries, rows) of each workbook of a dataset, in turn; `files` is [(File, raw)]."""
    for f, raw in files:
        indicators, industries, rows = parse(ds, f, raw)
        yield f, sha256(raw), indicators, industries, rows


def _number(v):
    return int(v) if v is not None and float(v).is_integer() else v


def national(rows, indicator, industry=None):
    """(figure, where from) of one indicator: the national row (code 00000) as published; else the sum of the prefecture rows (code <nn>000);
    else (None, why). Never a sum of municipalities: wards and their designated city are both in the tables."""
    mine = [
        r
        for r in rows
        if r["indicator_code"] == indicator and (industry is None or r["industry_code"] == industry)
    ]
    whole = [r for r in mine if r["municipality_code"] == "00000"]
    if whole:
        return (
            (_number(whole[0]["value"]), "national row")
            if not whole[0]["suppressed"]
            else (None, "national row suppressed")
        )
    prefectures = [r for r in mine if r["municipality_code"].endswith("000")]
    if prefectures and not any(r["suppressed"] for r in prefectures):
        return _number(
            sum(r["value"] for r in prefectures)
        ), f"sum of {len(prefectures)} prefecture rows"
    return None, "no national row, and no prefecture rows without a suppressed one"


def profile(ds, files):
    """What a dataset's workbooks hold: {files: [{stat_inf_id, rows, municipalities, indicators, suppressed, national}], lookup, rows}."""
    out, lookup, n_rows = [], [], 0
    industries: dict[str, str | None] = {}
    for f, _, indicators, found, rows in scan(ds, files):
        n_rows += len(rows)
        for code, name in found.items():
            industries[code] = industries.get(code) or name
        for code, (no, parts) in indicators.items():
            en, unit = label_en(ds, parts)
            lookup.append(
                {
                    "dimension": "indicator",
                    "code": code,
                    "stat_inf_id": f["stat_inf_id"],
                    "column_no": no,
                    "label_ja": " / ".join(parts),
                    "label_en": en,
                    "unit": unit,
                    "reference_period": period_of(ds, parts, f["stat_inf_id"]),
                }
            )
        headline = list(indicators) if ds["key"] in MANUFACTURING else list(indicators)[:1]
        figures = {
            code: national(rows, code, INDUSTRY_TOTAL if ds["key"] in MANUFACTURING else None)
            for code in headline
        }
        out.append(
            {
                "stat_inf_id": f["stat_inf_id"],
                "rows": len(rows),
                "municipalities": len({r["municipality_code"] for r in rows}),
                "indicators": len(indicators),
                "suppressed": sum(1 for r in rows if r["suppressed"]),
                "national": figures,
            }
        )
    for code in sorted(industries):
        lookup.append(
            {
                "dimension": "industry",
                "code": code,
                "stat_inf_id": None,
                "column_no": None,
                "label_ja": industries[code],
                "label_en": INDUSTRIES_EN.get(code),
                "unit": None,
                "reference_period": None,
            }
        )
    if not n_rows:
        raise Refused(f"{ds['key']}: no file, or no rows")
    return {"files": out, "lookup": lookup, "rows": n_rows}


def summary(profiles):
    """The lines --check prints: per workbook its rows, municipalities, indicators and suppressed cells, and the national figure of its first
    indicator (manufacturing: of every measure, all industries), labelled; then the indicators with no English label."""
    lines = []
    for key, p in profiles.items():
        labels = {r["code"]: r for r in p["lookup"] if r["dimension"] == "indicator"}
        for f in p["files"]:
            lines.append(
                f"{key} {f['stat_inf_id']}: {f['rows']} rows, {f['municipalities']} codes, {f['indicators']} indicators, "
                f"{f['suppressed']} suppressed"
            )
            for code, (figure, how) in f["national"].items():
                r = labels[code]
                lines.append(
                    f"{key} {code} {r['label_en'] or r['label_ja']} ({r['unit'] or '-'}, {r['reference_period']}): {figure} ({how})"
                )
        unlabelled = [r["code"] for r in p["lookup"] if r["label_en"] is None]
        lines.append(f"{key}: {p['rows']} rows; no English label: {' '.join(unlabelled) or '-'}")
    return lines


# ---- the load, through dlt -----------------------------------------------------------------------------------------------------------
# As the economic census loader (dt/ingest/estat_econ_census_2021.py, #1219), whose schema, source, run and destination this module calls with
# its own tables: dlt writes the rows, with no SQL of ours; every table is replaced by insert-from-staging, all or nothing per table; the
# schema contract is frozen, and Platform's migration (migrate_202612162000) owns the DDL.
DATASET, STAGING_SCHEMA = ec.DATASET, ec.STAGING_SCHEMA
PIPELINE = "estat_municipal_stats"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
# Written out, as DATASETS names them (a unit test holds the two equal): the module does nothing at import but define names.
DATA_TABLES = (
    "estat_housing_2023_municipality",
    "estat_manufactures_2020_municipality",
    "estat_manufacturing_2025_municipality",
)
LOOKUPS = (
    "estat_housing_2023_indicator",
    "estat_manufactures_2020_indicator",
    "estat_manufacturing_2025_indicator",
)
TABLES = DATA_TABLES + LOOKUPS
DATASET_OF = {
    DATA_TABLES[0]: HOUSING,
    DATA_TABLES[1]: MANUFACTURES_2020,
    DATA_TABLES[2]: MANUFACTURING_2025,
    LOOKUPS[0]: HOUSING,
    LOOKUPS[1]: MANUFACTURES_2020,
    LOOKUPS[2]: MANUFACTURING_2025,
}


def _c(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, as the economic census loader's _col builds it (local: the module calls it at import, and an import calls
    nothing of another module); a precision of 16 on bigint is PostgreSQL's smallint."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


def _data_columns(industry):
    return _columns(
        _c("municipality_code", "text"),
        _c("municipality_code_vintage", "text"),
        _c("reference_period", "text"),
        *((_c("industry_code", "text"),) if industry else ()),
        _c("indicator_code", "text"),
        _c("value", "double", nullable=True),
        _c("suppressed", "bool"),
        _c("mark", "text", nullable=True),
        _c("source_id", "text"),
        _c("source_sha256", "text"),
        _c("load_batch_id", "bigint"),
        _c("_dlt_load_id", "text"),
        _c("_dlt_id", "text"),
    )


def _lookup_columns():
    return _columns(
        _c("dimension", "text"),
        _c("code", "text"),
        _c("stat_inf_id", "text", nullable=True),
        _c("column_no", "bigint", nullable=True, precision=16),
        _c("label_ja", "text", nullable=True),
        _c("label_en", "text", nullable=True),
        _c("unit", "text", nullable=True),
        _c("reference_period", "text", nullable=True),
        _c("_dlt_load_id", "text"),
        _c("_dlt_id", "text"),
    )


# The columns dlt writes to each table, in the order the migration creates them; the last two are dlt's own (the load and the row).
COLUMNS: "dict[str, dict[str, TColumnSchema]]" = {
    DATA_TABLES[0]: _data_columns(industry=False),
    DATA_TABLES[1]: _data_columns(industry=True),
    DATA_TABLES[2]: _data_columns(industry=True),
    LOOKUPS[0]: _lookup_columns(),
    LOOKUPS[1]: _lookup_columns(),
    LOOKUPS[2]: _lookup_columns(),
}
DLT_RELATIONS = ec.DLT_RELATIONS
RELATIONS = (
    tuple(f"{DATASET}.{t}" for t in TABLES)
    + tuple(f"{STAGING_SCHEMA}.{t}" for t in TABLES)
    + DLT_RELATIONS
)
TRUNCATED = RELATIONS[: 2 * len(TABLES)]
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")] + [
    (r, "TRUNCATE") for r in TRUNCATED
]


def items(table, scanned, batch_id):
    """The rows dlt loads into a data table, one list per workbook: its rows with the source, the workbook's sha256 and the batch."""
    source_id, b = DATASETS[DATASET_OF[table]]["source_id"], int(batch_id)
    for _, sha, _, _, rows in scanned:
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise Refused("sha256 is not plain")
        yield [
            {**r, "source_id": source_id, "source_sha256": sha, "load_batch_id": b} for r in rows
        ]


def run(data, destination, pipelines_dir):
    """Load `data` ({table: rows}) through dlt, with the economic census loader's run, and return dlt's load id."""
    return ec.run(data, destination, pipelines_dir, pipeline=PIPELINE, columns=COLUMNS)


# ---- the files on disk -----------------------------------------------------------------------------------------------------------------
def file_name(stat_inf_id, file_kind):
    return f"{stat_inf_id}.{'pdf' if file_kind == 2 else 'xlsx'}"


def documents():
    """[(dataset key, statInfId, fileKind)] of every file fetched and pinned: the workbooks, then the notes."""
    out = []
    for ds in DATASETS.values():
        out += [(ds["key"], f["stat_inf_id"], f["file_kind"]) for f in ds["files"]]
        out += [(ds["key"], sid, kind) for sid, kind in ds["notes"]]
    return out


def fetch(root, client=None, now=None):
    """Download every file of documents() not on disk yet, in sequence, into data/estat/municipal_stats/; writes retrieval.json. Returns it."""
    from dt.ingest import polite_http

    client = client or polite_http.PoliteClient(gap=GAP_SECONDS)
    base = root.joinpath("data", *RAW_DIR)
    base.mkdir(parents=True, exist_ok=True)
    for _, sid, kind in documents():
        path = base / file_name(sid, kind)
        if not path.exists():
            body, _ = client.get(FILE_URL.format(stat_inf_id=sid, file_kind=kind))
            if kind == 0 and not body.startswith(b"PK"):
                raise Refused(f"{sid}: e-Stat answered with something other than an xlsx workbook")
            path.write_bytes(body)
    record = {
        "retrieved_at": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
        "user_agent": polite_http.USER_AGENT,
        "file_url": FILE_URL,
        "files": [file_name(sid, kind) for _, sid, kind in documents()],
    }
    (base / "retrieval.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def read(root, verify=None):
    """{dataset key: [(File, raw)]} from data/estat/municipal_stats/: every file of documents() must be there and pinned (`verify(path)`
    raises otherwise; the manifest's check by default). The notes are verified, not returned."""
    if verify is None:
        from dt.ingest import flow_source_hash as fsh

        manifest = fsh.load_manifest(root)

        def verify(path):
            return fsh.verified_sha256(path, root, manifest)

    base = root.joinpath("data", *RAW_DIR)
    missing = [
        file_name(sid, kind)
        for _, sid, kind in documents()
        if not (base / file_name(sid, kind)).is_file()
    ]
    if missing:
        raise SystemExit(
            f"[{PIPELINE}] not fetched: {', '.join(missing)}; run --fetch, then pin the files"
        )
    out: dict[str, list] = {}
    for key, sid, kind in documents():
        path = base / file_name(sid, kind)
        verify(path)
        if kind == 0:
            (f,) = [f for f in DATASETS[key]["files"] if f["stat_inf_id"] == sid]
            out.setdefault(key, []).append((f, path.read_bytes()))
    return out


def unchecked():
    """The statInfIds whose layout has not been checked against the published workbook."""
    return [
        f["stat_inf_id"]
        for ds in DATASETS.values()
        for f in ds["files"]
        if not f["layout"]["checked"]
    ]


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
CATALOGUE_SQL = """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, %s, %s, 'public', 'economy', %s, %s, %s, %s, 'xlsx', %s, %s, %s, NULL, %s, 'estat_municipal_stats', %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now()
"""
RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', %s, 'dt/ingest/estat_municipal_stats.py', %s, 'partial', 'estat_municipal_stats', %s) "
    "RETURNING ingestion_id"
)
BATCH_DONE_SQL = ec.BATCH_DONE_SQL
# The rows each table holds from dlt load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'estat_housing_2023_municipality' t, count(*) n FROM public_data.estat_housing_2023_municipality "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'estat_manufactures_2020_municipality', count(*) FROM public_data.estat_manufactures_2020_municipality "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 3, 'estat_manufacturing_2025_municipality', count(*) FROM public_data.estat_manufacturing_2025_municipality "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 4, 'estat_housing_2023_indicator', count(*) FROM public_data.estat_housing_2023_indicator WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 5, 'estat_manufactures_2020_indicator', count(*) FROM public_data.estat_manufactures_2020_indicator "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 6, 'estat_manufacturing_2025_indicator', count(*) FROM public_data.estat_manufacturing_2025_indicator "
    "WHERE _dlt_load_id = %(load)s"
    ") c"
)


def catalogue_params(ds, n_bytes, retrieved):
    """The bound values of CATALOGUE_SQL for one dataset."""
    ids = ", ".join(f["stat_inf_id"] for f in ds["files"])
    period = f"municipality codes as of {ds['code_vintage']}; counts as of {ds['count_period']}" + (
        f"; money figures for calendar {ds['money_period']}" if ds["money_period"] else ""
    )
    notes = f"statInfId {ids}; {ds['coverage']}; municipality codes of the survey's own vintage, not remapped"
    if ds["key"] in MANUFACTURING:
        notes += "; " + COMPARABILITY
    return [
        ds["source_id"],
        ds["dataset_name"],
        ds["publisher"],
        FILE_URL.format(stat_inf_id="<statInfId>", file_kind="<fileKind>"),
        FILE_URL.format(stat_inf_id="<statInfId>", file_kind=0),
        f"{LICENSE} ({TERMS_URL}); attribution: {ds['attribution']}; processed: reshaped to one row per municipality and indicator, "
        "suppressed values kept as a flag",
        period,
        ", ".join(file_name(f["stat_inf_id"], f["file_kind"]) for f in ds["files"]),
        "data/" + "/".join(RAW_DIR) + "/",
        int(n_bytes),
        str(retrieved),
        notes,
    ]


def expected_landed(counts):
    """What LANDED_SQL answers when `counts` ({table: rows}) landed."""
    return ",".join(f"{t}={counts[t]}" for t in TABLES)


def retrieval(root):
    """The record --fetch wrote beside the files (pinned with them), or SystemExit."""
    p = root.joinpath("data", *RAW_DIR, "retrieval.json")
    if not p.is_file():
        raise SystemExit(f"[{PIPELINE}] no retrieval record at {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def main(argv=None):
    """`--fetch` downloads the files not on disk yet (no database; pin them afterwards). `--check` (the default) reads and profiles the pinned
    workbooks and prints the counts, the national figures and the labels, with no database. `--load` also writes, with ALLOW_DB_WRITE=1, over
    the session's DSN, and only when every layout has been checked. Run as `dt.ingest.estat_municipal_stats:main`."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit(
            f"[{PIPELINE}] --load writes the database; set ALLOW_DB_WRITE=1 to mean it"
        )
    if "--load" in argv and unchecked():
        raise SystemExit(
            f"[{PIPELINE}] the layouts of {', '.join(unchecked())} have not been checked against the published workbooks; run --check, "
            "look at the labels it prints against the workbook, and record the date in the layout's `checked`"
        )
    root = pathlib.Path(__file__).resolve().parents[2]
    if "--fetch" in argv:
        record = fetch(root)
        print(
            f"[{PIPELINE}] fetched {len(record['files'])} files; pin them with governance/data_manifest.py --write"
        )
        return 0
    pinned = read(root)
    profiles = {key: profile(DATASETS[key], files) for key, files in pinned.items()}
    for line in summary(profiles):
        print(f"[{PIPELINE}] " + line)
    if "--load" not in argv:
        return 0
    import subprocess
    import tempfile

    destination = (
        ec.postgres_destination()
    )  # stops here, before any write, when the session has no DSN
    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process(PIPELINE)
    ec.preflight(db.text, RELATIONS, PRIVILEGES, PIPELINE)
    retrieved = retrieval(root)["retrieved_at"][:10]
    for key, files in pinned.items():
        db.execute(
            CATALOGUE_SQL,
            params=catalogue_params(DATASETS[key], sum(len(raw) for _, raw in files), retrieved),
        )
    batch = {}
    for t in DATA_TABLES:
        ds = DATASETS[DATASET_OF[t]]
        found = re.search(
            r"\d+",
            db.text(
                RAW_INGESTION_SQL,
                params=[ds["source_id"], t, git, f"{len(pinned[ds['key']])} workbooks"],
            ),
        )
        if not found:
            raise SystemExit(f"[{PIPELINE}] no batch id for {t}")
        batch[t] = found.group(0)
        flow_reload.track_batch(
            db.text, batch[t]
        )  # a batch that does not finish is marked 'failed' on the way out
    data = {
        t: items(t, scan(DATASETS[DATASET_OF[t]], pinned[DATASET_OF[t]]), batch[t])
        for t in DATA_TABLES
    } | {t: profiles[DATASET_OF[t]]["lookup"] for t in LOOKUPS}
    counts = {t: profiles[DATASET_OF[t]]["rows"] for t in DATA_TABLES} | {
        t: len(profiles[DATASET_OF[t]]["lookup"]) for t in LOOKUPS
    }
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(data, destination, work)
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal
            raise SystemExit(f"[{PIPELINE}] the load failed: {str(e)[:600]}") from e
    landed = db.text(LANDED_SQL, params={"load": load_id}).strip()
    if landed != expected_landed(counts):
        raise SystemExit(
            f"[{PIPELINE}] dlt load {load_id}: landed {landed}, expected {expected_landed(counts)}"
        )
    for t in DATA_TABLES:
        db.execute(BATCH_DONE_SQL, params=[counts[t], "dlt_load_id=" + load_id, int(batch[t])])
        flow_reload.batch_succeeded(batch[t])
    print(f"[{PIPELINE}] dlt load {load_id}: " + "; ".join(f"{t} {counts[t]}" for t in TABLES))
    return 0
