#!/usr/bin/env python3
"""Load one fiscal year of CHUGOKU's, SHIKOKU's, KYUSHU's and CHUBU's power-flow actuals into public_data.flow_measured as
published (no estimation, no interpolation): `--fiscal-year N` names the year, with no default (#1418), and the utility names
follow it. FY2024 is read from the directories in REGIONS; any other year from its declaration in data/flow_sources.yaml.
(1) apply the migrate_002 DDL (a partitioned table); (2) turn each utility's raw files of the year from wide to long, values
unchanged; (3) record a batch in metadata.raw_ingestion per (utility, fiscal year); (4) create the utility x fiscal-year
leaf partitions; (5) register table_doc and column_catalog; (6) check: sha256 against the manifest, rows = devices x
hours, the share of missing (NULL) values.
CSV in the Tohoku layout: row 1 = number, row 2 = voltage (line) / primary voltage (transformer), row 3 = line name
(line) / secondary voltage (transformer), row 4 = positive direction (line) / substation name (transformer), data from
row 5.
CHUBU xlsx: one sheet per voltage; row 1 = number, row 2 = voltage, row 3 = line name, row 4 = from and to ends, data
from row 5. A missing value (a dash or an empty cell) becomes NULL; thousands separators are removed."""

import csv
import datetime
import glob
import json
import os
import re
import subprocess
import sys

import openpyxl

ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[2])
from dt import db as _db
from dt.ingest import flow_reload
from dt.ingest import flow_source_hash as _fsh


def psql(sql, params=None):
    """Run one statement; `params` are bound into it by dt.db.bind (a sequence for %s, a mapping for %(name)s)."""
    p = _db.psql(["-v", "ON_ERROR_STOP=1", "-tAc", _db.bind(sql, params)], capture_output=True)
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    return p.stdout.decode("utf-8", "replace").strip()


def fy_of(ts):  # the Japanese fiscal year starts in April (January to March are the year before)
    return ts.year if ts.month >= 4 else ts.year - 1


_num = re.compile(r"^-?\d+(\.\d+)?$")


def val(x):
    """A raw value as a float, or None when missing. Thousands separators are removed; a dash (U+2212, full-width or
    any of the others below) or an empty cell is missing; '-138' is a negative number."""
    if x is None:
        return None
    s = str(x).strip().replace(",", "").replace(" ", "")
    if s in ("", "−", "－", "—", "ー", "-", "‐", "―", "･"):  # cjk-ok: data
        return None
    return float(s) if _num.match(s) else None


def header_row(rows):
    """The index of the header row holding the line-number or substation-number header, found rather than assumed
    (leading blank rows and unit rows shift it)."""
    for i, r in enumerate(rows[:12]):
        if r and r[0] and re.search(r"(送電線|変電所)No", str(r[0])):  # cjk-ok: data
            return i
    return 1


def parse_tohoku_csv(fp, scope):
    """A CSV in the Tohoku layout -> [(equip_type, col_idx, no, name, kv, kv_sec, dir, [(ts,val)...])]"""
    with open(
        fp, encoding="cp932", errors="replace"
    ) as f:  # code page 932, as ingest_flow_measured_rest.py reads
        rows = list(csv.reader(f))
    h = header_row(rows)
    is_tr = "変電所No" in str(rows[h][0])  # cjk-ok: data
    hdr_no, hdr2, hdr3, hdr4 = rows[h], rows[h + 1], rows[h + 2], rows[h + 3]
    data = rows[h + 4 :]
    ncol = len(hdr_no)
    out = []
    for c in range(1, ncol):
        no = hdr_no[c].strip() if c < len(hdr_no) else ""
        if not no:
            continue
        if is_tr:
            kv = val(hdr2[c]) if c < len(hdr2) else None
            kv_sec = val(hdr3[c]) if c < len(hdr3) else None
            name = hdr4[c].strip() if c < len(hdr4) else ""
            direction = None
            etype = "transformer"
        else:
            kv = val(hdr2[c]) if c < len(hdr2) else None
            kv_sec = None
            name = hdr3[c].strip() if c < len(hdr3) else ""
            direction = hdr4[c].strip() if c < len(hdr4) else ""
            etype = "line"
        series = []
        for r in data:
            if not r or not r[0].strip():
                continue
            m = re.match(r"(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})", r[0].strip())
            if not m:
                continue
            y, mo, d, h, mi = map(int, m.groups())
            # no normalisation of 24:00 and the like: both conventions, 0:00 to 23:00 and 1:00 to the next 0:00, are kept as written
            try:
                ts = datetime.datetime(y, mo, d, h if h < 24 else 0, mi) + (
                    datetime.timedelta(days=1) if h >= 24 else datetime.timedelta()
                )
            except ValueError:
                continue
            series.append((ts, val(r[c]) if c < len(r) else None))
        out.append(
            (
                etype,
                c,
                no,
                name,
                int(kv) if kv else None,
                int(kv_sec) if kv_sec else None,
                direction,
                series,
            )
        )
    return out


def parse_chubu_xlsx(fp, scope):
    wb = openpyxl.load_workbook(fp, read_only=True)
    out = []
    for sh in wb.sheetnames:
        ws = wb[sh]
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append(list(r))
            if len(rows) > 8785:
                break
        if len(rows) < 6:
            continue
        h = header_row(rows)
        is_tr = "変電所No" in str(rows[h][0] or "")  # cjk-ok: data
        hdr_no, hdr2, hdr3, hdr4 = rows[h], rows[h + 1], rows[h + 2], rows[h + 3]
        data = rows[h + 4 :]
        ncol = len(hdr_no)
        for c in range(1, ncol):
            no = str(hdr_no[c]).strip() if c < len(hdr_no) and hdr_no[c] is not None else ""
            if not no or no == "None":
                continue
            if is_tr:
                kv = val(hdr2[c])
                kv_sec = val(hdr3[c])
                name = str(hdr4[c] or "").strip()
                direction = None
                etype = "transformer"
            else:
                kv = val(hdr2[c])
                kv_sec = None
                name = str(hdr3[c] or "").strip()
                direction = str(hdr4[c] or "").strip()
                etype = "line"
            series = []
            for r in data:
                if not r or r[0] is None:
                    continue
                t = r[0]
                ts = t if isinstance(t, datetime.datetime) else None
                if ts is None:
                    m = re.match(
                        r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s+(\d{1,2}):(\d{2})", str(t).strip()
                    )
                    if not m:
                        continue
                    y, mo, d, h, mi = map(int, m.groups())
                    ts = datetime.datetime(y, mo, d, h, mi)
                ts = ts.replace(
                    minute=0, second=0, microsecond=0
                )  # removes Excel serial float drift (values unchanged; only the time label is normalised)
                series.append((ts, val(r[c]) if c < len(r) else None))
            out.append(
                (
                    etype,
                    c,
                    no,
                    name,
                    int(kv) if kv else None,
                    int(kv_sec) if kv_sec else None,
                    direction,
                    f"{sh}#{c}",
                    series,
                )
            )
    wb.close()
    return out


# The publisher's header for a line number and for a transformer's substation number, as escapes (the language
# ratchet): "transmission line No" and "substation No". The FY2024 files put it in column A, the files before them in
# column D (the combined layout) or column B (FY2023's 77 kV-and-below sheets).
_CHUBU_NO = re.compile("(\u9001\u96fb\u7dda|\u5909\u96fb\u6240)No")
_CHUBU_TR_NO = "\u5909\u96fb\u6240No"


def parse_chubu_combined_xlsx(fp, scope):
    """CHUBU's workbooks before FY2024, each holding both voltage tiers of one equipment type as sheets of one file
    (FY2024 splits the tiers into files). Two sheet layouts, told apart by the column of the number header:
    - column D (the combined layout, FY2018 to FY2023): the number row; for lines, a row naming the substation at the
      measuring end; then one row per hour, with the date in column A on the day's first row only (carried down), the
      hour's start time in column B, its end time in column D and the values from column E. The timestamp is the date
      and the start time, the label FY2024 gives the same hour. The measuring end is the reference of the flow's sign,
      so it is kept as the direction; the layout has no name, kV or secondary kV row, and those stay empty;
    - column B (FY2023's 77 kV-and-below sheets): the FY2024 layout one column to the right, read as parse_chubu_xlsx
      reads it.
    A sheet without a number header is not data. Same output as parse_chubu_xlsx.
    FY2022 and FY2023 date each day after the first by a formula (=A9+1), so the workbook is read for the values the
    publisher's own save cached: every one of those formulas has one (2026-10-30, 364 or 365 per sheet), each a day
    after the last. A cell in column A that is neither a date nor empty stops the parse rather than being skipped."""
    wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
    out = []
    for sh in wb.sheetnames:
        rows = []
        for r in wb[sh].iter_rows(values_only=True):
            rows.append(list(r))
            if len(rows) > 8800:
                break
        hit = [
            (i, k)
            for i, r in enumerate(rows[:12])
            for k in range(min(4, len(r)))
            if isinstance(r[k], str) and _CHUBU_NO.search(r[k])
        ]
        if not hit:
            continue
        h, k = hit[0]
        is_tr = _CHUBU_TR_NO in rows[h][k]
        etype = "transformer" if is_tr else "line"
        if k == 3:
            start = next(
                (
                    i
                    for i in range(h + 1, len(rows))
                    if rows[i] and isinstance(rows[i][0], datetime.datetime)
                ),
                None,
            )
            ends = (
                rows[h + 1]
                if start == h + 2 and not is_tr and isinstance(rows[h + 1][3], str)
                else None
            )
            if start != h + 1 + (ends is not None):
                raise ValueError(
                    f"{os.path.basename(fp)} sheet {sh!r}: rows {h + 1}..{start} between the number header "
                    f"and the first date are not the layout's measuring-end row"
                )
            data, day, stamps = rows[start:], None, []
            for i, r in enumerate(data, start):
                if r and isinstance(r[0], datetime.datetime):
                    day = r[0].date()
                elif r and r[0] is not None:
                    raise ValueError(
                        f"{os.path.basename(fp)} sheet {sh!r} row {i + 1}: column A holds {r[0]!r}, not a date"
                    )
                t = r[1] if len(r) > 1 else None
                stamps.append(
                    datetime.datetime.combine(day, t) if isinstance(t, datetime.time) else None
                )
            for c in range(4, len(rows[h])):
                no = str(rows[h][c]).strip() if rows[h][c] is not None else ""
                if not no:
                    continue
                end = (
                    str(ends[c]).strip()
                    if ends is not None and c < len(ends) and ends[c] is not None
                    else None
                )
                series = [
                    (ts, val(r[c]) if c < len(r) else None)
                    for ts, r in zip(stamps, data, strict=False)
                    if ts is not None
                ]
                out.append((etype, c, no, "", None, None, end, f"{sh}#{c}", series))
        else:
            hdr_no, hdr2, hdr3, hdr4 = rows[h], rows[h + 1], rows[h + 2], rows[h + 3]
            for c in range(k + 1, len(hdr_no)):
                no = str(hdr_no[c]).strip() if hdr_no[c] is not None else ""
                if not no:
                    continue
                if is_tr:
                    kv = val(hdr2[c])
                    kv_sec = val(hdr3[c])
                    name = str(hdr4[c] or "").strip()
                    direction = None
                else:
                    kv = val(hdr2[c])
                    kv_sec = None
                    name = str(hdr3[c] or "").strip()
                    direction = str(hdr4[c] or "").strip()
                series = [
                    (
                        r[k].replace(minute=0, second=0, microsecond=0),
                        val(r[c]) if c < len(r) else None,
                    )
                    for r in rows[h + 4 :]
                    if len(r) > k and isinstance(r[k], datetime.datetime)
                ]
                out.append(
                    (
                        etype,
                        c,
                        no,
                        name,
                        int(kv) if kv else None,
                        int(kv_sec) if kv_sec else None,
                        direction,
                        f"{sh}#{c}",
                        series,
                    )
                )
    wb.close()
    return out


# KYUSHU before FY2024: the publisher's td_<token> files. Labels as escapes (the language rule); in English:
# _KY_LINE_NO "transmission line No" (full-width), _KY_SUB_NO "substation No" (full-width, and "No."), _KY_AREA "grid
# area", _KY_KV "voltage", _KY_KV1 and _KY_KV2 "primary voltage" and "secondary voltage" (two spellings each),
# _KY_LINE_NAME "transmission line name", _KY_SUB_NAME "substation name" and "substation", _KY_DIR "flow direction",
# _KY_DOWN the arrow between a flow's two ends written one above the other, _KY_RIGHT the arrow FY2024's files write.
_KY_LINE_NO = ("\u9001\u96fb\u7dda\uff2e\uff4f",)
_KY_SUB_NO = ("\u5909\u96fb\u6240\uff2e\uff4f", "\u5909\u96fb\u6240No.")
_KY_AREA = "\u96fb\u529b\u7cfb\u7d71\u5206\u5272\u30a8\u30ea\u30a2"
_KY_KV = ("\u96fb\u5727",)
_KY_KV1 = ("\u96fb\u5727\u4e00\u6b21", "\u4e00\u6b21\u96fb\u5727(kV)")
_KY_KV2 = ("\u96fb\u5727\u4e8c\u6b21", "\u4e8c\u6b21\u96fb\u5727(kV)")
_KY_LINE_NAME = ("\u9001\u96fb\u7dda\u540d",)
_KY_SUB_NAME = ("\u5909\u96fb\u6240\u540d", "\u5909\u96fb\u6240")
_KY_DIR, _KY_DOWN, _KY_RIGHT = "\u6f6e\u6d41\u65b9\u5411", "\u2193", "\u2192"
_KY_CSV_TS = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2}) (\d{1,2}):00$")
_KY_XLSX_TS = re.compile(r"^(\d{2})/(\d{2})/(\d{2}) (\d{2})$")


def _ky_text(x):
    """A header cell as text: a whole number without its '.0', anything else stripped."""
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x).strip() if x is not None else ""


def parse_kyushu_td(fp):
    """KYUSHU's files before FY2024, published under td_<token> names: a workbook of one sheet for the backbone (FY2021
    to FY2023, lines or transformers) and a csv for the local system (FY2022 and FY2023, lines or substations). Same
    output as parse_tohoku_csv: [(etype, col, no, name, kv, kv_sec, direction, series)].

    The header is a block of rows labelled in column A above the first hour. The labels, not the positions, say what
    each row is, because the layout differs by year. FY2023's transformer workbook spans a substation's number and name
    over its transformers, so a column with no number but a voltage is a transformer of the substation before it, and
    takes that number and name, as FY2024's own file repeats them; a column with neither is not a device. A line's number is the publisher's grid area followed by its number where the file has an area row, as
    FY2024's local file writes it (line numbers repeat across areas). A line's direction is the "flow direction" row
    and the two unlabelled rows under it (an arrow, then the far end), written from-arrow-to as FY2024's files write it.

    Hours: the csv writes "YYYY/M/D H:00" from 0:00; the workbook writes "YY/MM/DD HH" from 01 to 24, the hour ending,
    kept as written (24 is the next day's 0:00, as parse_tohoku_csv keeps 24:00), so a workbook year spills its last
    hour into the next leaf. A row below the header that is neither an hour nor blank stops the parse, and so does a
    header that lacks a number, voltage or name row, a column that is no device but holds a value, or a value beyond
    the header's columns: nothing in the file is dropped without a word."""
    base = os.path.basename(fp)
    if fp.endswith(".xlsx"):
        wb = openpyxl.load_workbook(fp, read_only=True, data_only=True)
        if len(wb.sheetnames) != 1:
            raise ValueError(f"{base}: {len(wb.sheetnames)} sheets where one was expected")
        rows = [list(r) for r in wb[wb.sheetnames[0]].iter_rows(values_only=True)]
        wb.close()
        stamp = _KY_XLSX_TS
    else:
        with open(fp, encoding="cp932") as f:
            rows = list(csv.reader(f))
        stamp = _KY_CSV_TS
    a = [_ky_text(r[0]) if r else "" for r in rows]
    first = next((i for i, x in enumerate(a) if stamp.match(x)), None)
    if first is None:
        raise ValueError(f"{base}: no hour in column A")
    label = {}
    for i in range(first):
        if a[i]:
            label.setdefault(a[i], i)

    def row(names):
        hits = [label[n] for n in names if n in label]
        return rows[hits[0]] if hits else None

    no_row, etype = row(_KY_LINE_NO), "line"
    if no_row is None:
        no_row, etype = row(_KY_SUB_NO), "transformer"
    kv_row = row(_KY_KV) if etype == "line" else row(_KY_KV1)
    kv2_row = row(_KY_KV2) if etype == "transformer" else None
    name_row = row(_KY_LINE_NAME) if etype == "line" else row(_KY_SUB_NAME)
    area_row = row((_KY_AREA,)) if etype == "line" else None
    if no_row is None or kv_row is None or name_row is None:
        raise ValueError(f"{base}: no device number, voltage or name row above the first hour")
    d = label.get(_KY_DIR)
    ends = None
    if etype == "line":
        if d is None or d + 2 >= first or a[d + 1] or a[d + 2]:
            raise ValueError(
                f"{base}: the flow direction is not a labelled row and two unlabelled rows under it"
            )
        ends = rows[d : d + 3]
    stamps = []
    for i in range(first, len(rows)):
        if not a[i] and not any(_ky_text(x) for x in rows[i][1:]):
            stamps.append(None)
            continue
        m = stamp.match(a[i])
        if not m:
            raise ValueError(f"{base} row {i + 1}: {a[i]!r} where an hour belongs")
        y, mo, dd, h = (int(g) for g in m.groups())
        if stamp is _KY_XLSX_TS:
            y += 2000
            if not 1 <= h <= 24:
                raise ValueError(f"{base} row {i + 1}: hour {h} is outside 01 to 24")
        stamps.append(datetime.datetime(y, mo, dd) + datetime.timedelta(hours=h))

    def cell(r, c):
        return r[c] if r is not None and c < len(r) else None

    out, no, name = [], "", ""
    width = max(len(r) for r in rows[:first])
    # a value no header column names would be lost without a word (the Reviewer on Zetrach-Solution/power-grid-dt-history#968): refuse it
    beyond = [i + 1 for i in range(first, len(rows)) if any(_ky_text(x) for x in rows[i][width:])]
    if beyond:
        raise ValueError(f"{base} row {beyond[0]}: a value beyond the header's {width} columns")
    for c in range(1, width):
        kv = val(cell(kv_row, c))
        if kv is None and not _ky_text(cell(no_row, c)):
            held = [i + 1 for i in range(first, len(rows)) if _ky_text(cell(rows[i], c))]
            if held:  # a column that is no device must hold no value either
                raise ValueError(
                    f"{base} column {c}: no number and no voltage, but {len(held):,} rows hold a value "
                    f"(first at row {held[0]})"
                )
            continue  # no device here: a column with a number is one, with a voltage or without
        if _ky_text(
            cell(no_row, c)
        ):  # (FY2023's "other company's equipment" has none, as in FY2024's file)
            no, name = _ky_text(cell(no_row, c)), _ky_text(cell(name_row, c))
            if area_row is not None:
                no = _ky_text(cell(area_row, c)) + no
        elif not no:
            raise ValueError(f"{base} column {c}: a device with no number and none before it")
        direction = None
        if ends is not None:
            fr, arrow, to = (_ky_text(cell(ends[k], c)) for k in range(3))
            if arrow != _KY_DOWN:
                raise ValueError(
                    f"{base} column {c}: {arrow!r} where the direction's arrow belongs"
                )
            direction = f"{fr}{_KY_RIGHT}{to}"
        kv2 = val(cell(kv2_row, c)) if kv2_row is not None else None
        series = [
            (ts, val(cell(rows[i], c)))
            for ts, i in zip(stamps, range(first, len(rows)), strict=False)
            if ts is not None
        ]
        out.append(
            (
                etype,
                c,
                no,
                name,
                int(kv) if kv else None,
                int(kv2) if kv2 else None,
                direction,
                series,
            )
        )
    return out


def check_scope_matches_type(fn, scope, parsed):
    """Refuse a file whose declared scope disagrees with the equipment_type the parser derived
    from the sheet content. CHUBU_SCOPE (in scope_of) is a hand-maintained declaration, and a
    declaration can be typed wrong, so it is checked against the data -- in BOTH directions:
    a line file mapped to a '_tr' scope, and a transformer file mapped to a line scope (the
    defect this change exists to prevent: rule_80's transformers landing as line-scope). A
    device with a secondary voltage must be a transformer in any case."""
    for item in parsed:
        etype, kv_sec = item[0], item[5]
        if scope.endswith("_tr") != (etype == "transformer"):
            raise AssertionError(
                f"{fn}: scope={scope!r} but the parser found equipment_type={etype!r}"
            )
        if kv_sec is not None and etype != "transformer":
            raise AssertionError(
                f"{fn}: voltage_kv_sec={kv_sec} set but equipment_type={etype!r} "
                f"(only transformers carry a secondary voltage)"
            )


def selected_utilities(argv, regions):
    """Utilities named on the command line (empty = all of this script's regions). Anything else,
    including an unknown name, is refused: a typo must not silently load nothing or everything."""
    names = [a.upper() for a in argv if not a.startswith("--")]
    unknown = [n for n in names if n not in regions]
    if unknown:
        raise SystemExit(f"[fy2024] unknown utility {unknown}; this script loads {sorted(regions)}")
    return names


def schema_step(table_exists, rebuild, names, empty=False):
    """What to do with db/migrate_002_flow_measured.sql, whose first statement is
    DROP TABLE public_data.flow_measured CASCADE: it drops EVERY utility's data and the views over it
    (v_flow_canon, flow_estimation_input, flow_lt_truth), and this script loads only four utilities.
      table absent                     -> create it
      utility names given              -> never touch the schema; load only those utilities
      no names, table exists, no flag  -> refuse: there is no implicit reload of everything
      --rebuild-schema                 -> only on an EMPTY table, and never together with a name"""
    if rebuild and names:
        raise SystemExit(
            "[fy2024] --rebuild-schema rebuilds the table for every utility; it cannot be combined with a utility name"
        )
    if rebuild:
        if not table_exists:
            return "create"
        if not empty:
            raise SystemExit(
                "[fy2024] --rebuild-schema refuses: public_data.flow_measured holds rows"
            )
        return "drop-and-create"
    if not table_exists:
        return "create"
    if not names:
        raise SystemExit(
            "[fy2024] public_data.flow_measured exists: name the utilities to load "
            "(e.g. CHUBU); a run with no names would reload four utilities at once"
        )
    return "skip"


REBUILT_VIEWS = ("public_data.flow_estimation_input", "validation.flow_lt_truth")
RESTORE_COLUMN_SQL = (
    "ALTER TABLE public_data.flow_measured "
    "ADD COLUMN IF NOT EXISTS is_lt_truth boolean NOT NULL DEFAULT false"
)
# views (and materialized views) that depend on flow_measured, other than flow_measured's own partitions
DEPENDENTS_SQL = """SELECT DISTINCT n.nspname || '.' || c.relname
  FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid JOIN pg_class c ON c.oid = r.ev_class
  JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE d.refobjid = 'public_data.flow_measured'::regclass AND c.relkind IN ('v', 'm')
   AND c.oid <> d.refobjid ORDER BY 1"""


def rebuild_blockers(dependents):
    """--rebuild-schema's DROP ... CASCADE takes every dependent view with the table. Only the two
    views migrate_004 defines can be recreated from this repository; any other dependent (canonical.
    v_flow_canon is defined nowhere in the repository) would be lost for good, so refuse."""
    extra = sorted(set(dependents) - set(REBUILT_VIEWS))
    if extra:
        raise SystemExit(
            "[fy2024] --rebuild-schema refuses: "
            + ", ".join(extra)
            + " depend(s) on flow_measured "
            "and cannot be recreated from this repository; the DROP ... CASCADE would remove them"
        )


# area -> its files (scope = system tier); the sha256 comes from the manifest
# The line above is the anchor tests/unit/test_flow_reload.py cuts this file at: change the two together.

REGIONS = {
    "CHUGOKU": ("data/chugoku/raw/fy2024", "2024_07", "csv"),
    "SHIKOKU": ("data/shikoku/raw/fy2024", "2024_08", "csv"),
    "KYUSHU": ("data/kyushu/raw/fy2024", "2024_09", "csv"),
    "CHUBU": ("data/chubu/raw/fy2024", "FY2024", "xlsx"),
}
# provenance for metadata.source_catalog (the official sources); the provider names are the publishers' own
# cjk-ok-begin: data
PROVIDERS = {
    "CHUGOKU": (
        "中国電力ネットワーク",
        "https://www.energia.co.jp/nw/service/retailer/keitou/access/",
        "https://web.archive.org/web/2025id_/https://www.energia.co.jp/nw/service/retailer/keitou/access/csv/ (the live page now serves _2025_07; the Wayback original is used)",
    ),
    "SHIKOKU": (
        "四国電力送配電",
        "https://www.yonden.co.jp/nw/line_access/data.html",
        "https://www.yonden.co.jp/nw/assets/line_access/ (past data, live page)",
    ),
    "KYUSHU": (
        "九州電力送配電",
        "https://www.kyuden.co.jp/td_service_wheeling_rule-document_disclosure.html",
        "https://www.kyuden.co.jp/var/rev0/0870/ (past data, live page)",
    ),
    "CHUBU": (
        "中部電力パワーグリッド",
        "https://powergrid.chuden.co.jp/goannai/hatsuden_kouri/takuso_kyokyu/rule/",
        "https://powergrid.chuden.co.jp/resource/goannai/hatsuden_kouri/takuso_kyokyu/rule/ "
        "(FY2024, live page; rule_82/83 = local system 154kV, rule_79/80 = backbone system 275/500kV)",
    ),
}
# cjk-ok-end
from dt.ingest import flow_declaration as _decl


def scope_of(fn):
    # KYUSHU before FY2024: td_<token> files, whose token says nothing (and is matched first, so a token that happens
    # to contain 'kikan' or 'local' cannot take a FY2024 scope). The workbooks are the backbone and the csv files
    # the local system (parse_kyushu_td); the type is in the equipment_id already. A scope of their own, without a
    # year or a token, that no FY2024 scope (kikan00, local00) can collide with.
    m = re.fullmatch(r"td_[A-Za-z0-9]+\.(xlsx|csv)", fn)
    if m:
        return "td_kikan" if m.group(1) == "xlsx" else "td_local"
    m = re.search(r"(kikan\d*|local\d*)", fn)
    if m:
        return m.group(1)
    # CHUBU publishes two tiers under the same '*.xls[xm]' glob: rule_82/83 (154kV,
    # the local system of the grid information disclosure) and rule_79/80 (275/500kV, the backbone system, IWA-flow-chubu-kikan).
    # A filename-substring heuristic ("83" in fn) worked while only two files existed;
    # it silently mislabels rule_80's transformers as "line" once a third file arrives
    # with no "83" in its name. Declared mapping instead of an inferred substring.
    # The scope is part of every equipment_id (`<scope>#<sheet>#<column>`), and the answer key is carried
    # across a reload by id. rule_82/83 were loaded before the backbone files existed, as `chubu_line` and
    # `chubu_tr`: renaming them to say "local" changed all 826 ids, so a reload could not carry the 58
    # flagged devices and the guard (rightly) refused it. Those two names are therefore frozen; only the
    # new files get new names.
    CHUBU_SCOPE = {
        "rule_82.xlsx": "chubu_line",
        "rule_83.xlsx": "chubu_tr",
        "rule_79.xlsm": "chubu_kikan_line",
        "rule_80.xlsm": "chubu_kikan_tr",
        # FY2025 publishes the FY2024 files' layout, one file per tier and type, and takes their scopes
        "rule_88.xlsm": "chubu_kikan_line",
        "rule_89.xlsm": "chubu_kikan_tr",
        "rule_91.xlsx": "chubu_line",
        "rule_92.xlsx": "chubu_tr",
        # FY2018 to FY2023 hold both tiers of one type in one file, in another layout
        # (parse_chubu_combined_xlsx): a scope of their own, named for the layout, not for a year
        **{f"rule_{n}.xlsx": "chubu_combined_line" for n in (29, 41, 44, 48, 59, 71, 74)},
        **{f"rule_{n}.xlsx": "chubu_combined_tr" for n in (30, 42, 45, 49, 60, 72, 75)},
    }
    if fn in CHUBU_SCOPE:
        return CHUBU_SCOPE[fn]
    # CHUGOKU's archive, FY2018 (the backbone) or FY2022 (the five prefectures) to FY2024, one file per tier. Each is
    # the FY2024 file of the same tier with earlier years prepended: the same column headers at the same positions
    # (the backbone line archive adds 4 retired circuits after FY2024's 45), and its FY2024 hours equal the loaded FY2024
    # file's in every matched column (2026-10-30, 12 files, every hour agreeing). So it takes that file's scope, and an
    # equipment_id names the same device in the archive's years as in FY2024.
    CHUGOKU_ARCHIVE_SCOPE = {
        "tyouryuujisseki2024_line.csv": "kikan00",
        "tyouryuujisseki2024_tr.csv": "kikan00",
        **{
            f"tyouryuujisseki2024_{k}_{p}.csv": s
            for p, s in (
                ("tori", "local10"),
                ("shima", "local20"),
                ("oka", "local30"),
                ("hiro", "local40"),
                ("yama", "local50"),
            )
            for k in ("line", "tr")
        },
    }
    if fn in CHUGOKU_ARCHIVE_SCOPE:
        return CHUGOKU_ARCHIVE_SCOPE[fn]
    # SHIKOKU before FY2024: line_chouryu_YYYY.csv and tr_chouryu_YYYY.csv (the backbone), and from FY2022 one pair per
    # prefecture, line_chouryu_<prefecture>_YYYY.csv. The scope is the name without the type and the year; the type is
    # in the equipment_id already. FY2022's Tokushima lines come in two halves whose columns differ (the second inserts
    # a line at position 117 and moves the six after it, under the same publisher numbers), so each half keeps its
    # months in its scope and one id never names two lines.
    m = re.fullmatch(r"(?:line|tr)_chouryu(?:_([a-z]+))?_20\d\d(?:(\d\d-\d\d))?\.csv", fn)
    if m:
        return "_".join(["chouryu"] + [g for g in m.groups() if g])
    raise ValueError(
        f"scope_of: unrecognised CHUBU file {fn!r} -- add it to CHUBU_SCOPE explicitly, "
        f"do not fall back to a guess"
    )


# CHUBU xlsx/xlsm files that Excel leaves behind while a workbook is open (e.g.
# '~$rule_79.xlsm') are not data and must never be picked up by a widened glob.
_EXCEL_LOCKFILE = re.compile(r"^~\$")

# The load's statements. Every value is bound (dt.db.bind through psql() above), never formatted into the text (#345);
# for the values a load passes, the bound text is the text the loader wrote before (tests/unit/test_flow_loader_binds.py).
# cjk-ok-begin: data
COLUMN_CATALOG_SQL = """INSERT INTO metadata.column_catalog(schema_name,table_name,column_name,description,unit,source,updated_at)
      VALUES('public_data','flow_measured',%s,%s,%s,'TSO系統情報公開',now())"""
# cjk-ok-end
SOURCE_CATALOG_SQL = """INSERT INTO metadata.source_catalog
      (source_id,dataset_name,provider,tier,category,official_url,download_url,license,data_period,
       original_format,file_name,local_path,file_size_bytes,encoding,download_date,registered_by,notes)
      VALUES(%(sid)s,%(dataset)s,%(provider)s,'public','flow',
        %(official_url)s,%(download_url)s,%(licence)s,%(period)s,
        %(format)s,%(file_name)s,%(local_path)s,%(n_bytes)s,%(encoding)s,
        %(download_date)s,'ingest_flow_measured_fy2024',
        'Source values kept as published (no estimation, no interpolation). From the live past-data and by-year pages (energia alone from the Wayback original). Every file''s full sha256 is in raw_ingestion.notes and checked against data/MANIFEST.yaml')
      ON CONFLICT (source_id) DO UPDATE SET download_url=EXCLUDED.download_url, license=EXCLUDED.license, notes=EXCLUDED.notes,
        registered_at=now()"""
RAW_INGESTION_SQL = """INSERT INTO metadata.raw_ingestion
      (source_id,target_schema,target_table,load_spec,loader_script,git_commit,status,loaded_by,notes)
      VALUES (%(sid)s,'public_data','flow_measured',
        %(spec)s::jsonb,
        'dt/ingest/ingest_flow_measured_fy2024.py',%(git)s,'partial','ingest_flow_measured_fy2024',
        %(notes)s) RETURNING ingestion_id"""
N_DEVICES_SQL = "SELECT count(DISTINCT equipment_id) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"
N_ROWS_SQL = "SELECT count(*) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s"
N_NULL_SQL = "SELECT count(*) FROM public_data.flow_measured WHERE utility=%s AND fiscal_year=%s AND flow_mw IS NULL"


def source_catalog_statement(
    *,
    sid,
    util,
    fy,
    provider,
    official_url,
    download_url,
    licence,
    formats,
    n_files,
    tag,
    local_path,
    n_bytes,
    file_format,
    download_date,
):
    """(query, params) of the source's metadata.source_catalog row."""
    return SOURCE_CATALOG_SQL, {
        "sid": sid,
        "dataset": f"{util} power-flow actuals (lines and transformers) FY{fy}",
        "provider": provider,
        "official_url": official_url,
        "download_url": download_url,
        "licence": licence,
        "period": f"FY{fy} ({fy}-04〜{fy + 1}-03)",
        "format": formats,
        "file_name": f"{n_files} files ({tag})",
        "local_path": local_path,
        "n_bytes": int(n_bytes),
        "encoding": "shift_jis" if file_format == "csv" else "xlsx",
        "download_date": str(download_date or "2026-07-16"),
    }


def raw_ingestion_statement(*, sid, spec, git, fy, shas):
    """(query, params) of the load's batch in metadata.raw_ingestion, status 'partial'."""
    return RAW_INGESTION_SQL, {
        "sid": sid,
        "spec": json.dumps(spec, ensure_ascii=False),
        "git": git,
        "notes": f"FY{fy} power-flow actuals, each utility's past data, sha256={shas}",
    }


def main():
    """The load: everything that reads sys.argv, takes the writer lock or touches the database. Importing the module does none of it (Zetrach-Solution/power-grid-dt-history#970)."""
    sys.stdout.reconfigure(encoding="utf-8")
    GIT = (
        subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True)
        .stdout.decode()
        .strip()
    )
    if not GIT:
        # metadata.raw_ingestion.git_commit asserts which code produced a batch; a batch
        # with no commit recorded is a provenance field that cannot see the code that ran
        # (IWA-155). Refuse rather than write one, the same way source_sha256 is non-optional.
        print("[ABORT] git rev-parse failed: refusing to write a batch with no git_commit recorded")
        sys.exit(1)
    _DIRTY = (
        subprocess.run(
            ["git", "-C", ROOT, "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    if _DIRTY:
        # a commit recorded for a tree that differs from it is not the code that ran
        print(
            "[ABORT] tracked files differ from HEAD; run from a clean tree at the commit to be recorded: "
            + _DIRTY.replace(chr(10), "; ")
        )
        sys.exit(1)
    _MANIFEST = _fsh.load_manifest(
        ROOT
    )  # data/MANIFEST.yaml: the committed fingerprint of the raw files
    # FY2024 is read from the directories above; any other year only from its declaration in data/flow_sources.yaml
    FY = _decl.fiscal_year_arg(sys.argv[1:])
    # --stage: the rows go to public_data.flow_measured_audit for the audit, and no DDL of flow_measured runs (dt/ingest/flow_publish.py publishes)
    STAGE = _decl.stage_arg(sys.argv[1:])

    # -- (1) apply the DDL --
    ONLY = selected_utilities(_decl.strip_fiscal_year_arg(sys.argv[1:]), REGIONS)
    from dt.db import lock as _dblock

    _dblock.acquire_for_process(
        "ingest_flow_measured_fy2024"
    )  # a reload excludes the gate and other writers (IWA-150)
    _exists = psql("SELECT to_regclass('public_data.flow_measured') IS NOT NULL") == "t"
    _empty = _exists and psql("SELECT NOT EXISTS (SELECT 1 FROM public_data.flow_measured)") == "t"
    _step = "stage" if STAGE else schema_step(_exists, "--rebuild-schema" in sys.argv, ONLY, _empty)
    if _step == "stage":
        print(
            "[DDL] --stage: the rows go to the audit table; flow_measured's schema is not touched"
        )
    elif _step == "skip":
        print(
            "[DDL] public_data.flow_measured exists: schema step skipped (it would drop every utility)"
        )
    else:
        print(f"[DDL] flow_measured: {_step}")
        if _step == "drop-and-create":
            rebuild_blockers([r for r in psql(DEPENDENTS_SQL).splitlines() if r])
        with open(f"{ROOT}/db/migrate_002_flow_measured.sql", encoding="utf-8") as f:
            _db.psql(
                ["-v", "ON_ERROR_STOP=1"], input=f.read().encode(), capture_output=True, check=True
            )
        # migrate_002 creates the table WITHOUT is_lt_truth, and no tracked migration adds it (the column
        # exists in the live database through an untracked ALTER); migrate_004 defines the two views over it.
        # A rebuilt table without them would break the reload guard and the estimating side's input view.
        psql(RESTORE_COLUMN_SQL)
        # The partitions are declared by migrate_074, not by the loader (decision 0061), so a rebuilt empty table
        # gets them from the same psql run, after migrate_004.
        with (
            open(f"{ROOT}/db/migrate_004_kyushu_datefix.sql", encoding="utf-8") as f,
            open(f"{ROOT}/db/migrate_074_flow_measured_partitions.sql", encoding="utf-8") as g,
        ):
            _db.psql(
                ["-v", "ON_ERROR_STOP=1"],
                input=(f.read() + "\n" + g.read()).encode(),
                capture_output=True,
                check=True,
            )
        _missing = [
            v for v in REBUILT_VIEWS if psql("SELECT to_regclass(%s) IS NOT NULL", [v]) != "t"
        ]
        if _missing:
            sys.exit(f"[fy2024] the schema rebuild did not restore {_missing}")
    for util, (reldir, tag, fmt) in REGIONS.items():
        if ONLY and util not in ONLY:
            continue
        exts = ("xlsx", "xlsm") if fmt == "xlsx" else (fmt,)
        files = sorted(
            fp
            for ext in exts
            for fp in glob.glob(f"{ROOT}/{reldir}/*.{ext}")
            if not _EXCEL_LOCKFILE.match(os.path.basename(fp))
        )
        files, _block, _ddate = _decl.files_for(util, FY, files, stage=STAGE)
        ul = util.lower()
        # full sha256 from the bytes on disk, checked against data/MANIFEST.yaml; a file the manifest does not
        # vouch for stops the load before anything is written
        file_sha = {fp: _fsh.verified_sha256(fp, ROOT, _MANIFEST) for fp in files}
        # register the source (source_catalog, official provenance): raw_ingestion's foreign key needs it
        prov, off_url, dl_url = PROVIDERS[util]
        if _block is not None:
            tag, reldir = _block.get("publication_tag") or f"FY{FY}", f"data/{_block['fetch_dir']}"
            off_url, dl_url = _block["official_page"], _block["download_base"]
        sid = f"tso_flow_{ul}_fy{FY}"
        # the publisher's terms as declared (page, read time, sha256, clause), never a string of the loader's own
        lic = _decl.licence(_decl.load(), util)
        tot_bytes = sum(os.path.getsize(fp) for fp in files)
        fmt_display = "/".join(sorted({os.path.splitext(fp)[1].lstrip(".") for fp in files})) or fmt
        psql(
            *source_catalog_statement(
                sid=sid,
                util=util,
                fy=FY,
                provider=prov,
                official_url=off_url,
                download_url=dl_url,
                licence=lic,
                formats=fmt_display,
                n_files=len(files),
                tag=tag,
                local_path=reldir,
                n_bytes=tot_bytes,
                file_format=fmt,
                download_date=_ddate,
            )
        )
        # record the batch (raw_ingestion): the old batch is deleted inside the reload's transaction, after it succeeds
        shas = ";".join(f"{os.path.basename(fp)}:{file_sha[fp]}" for fp in files)
        spec = {
            "utility": util,
            "fiscal_year": FY,
            "publication_tag": tag,
            "n_files": len(files),
            "period": f"{FY}-04-01..{FY + 1}-03-31",
            "fidelity": "raw wide→long·no estimation·no interpolation",
        }
        # the declared date corrections, in full: a corrected row's publisher label is its timestamp less shift_years
        _corr = _decl.date_corrections(_block)
        if _corr:
            spec["date_corrections"] = [
                {k: e[k] for k in _decl.CORRECTION_FIELDS} for e in _corr.values()
            ]
        bid_raw = psql(*raw_ingestion_statement(sid=sid, spec=spec, git=GIT, fy=FY, shas=shas))
        bid = re.search(r"\d+", bid_raw).group()
        flow_reload.track_batch(
            psql, bid
        )  # a batch that does not finish is marked 'failed' on the way out
        # parse and turn long
        rows_out = []
        # an archive spanning several years gives this load only this year's rows (flow_declaration.spans_years)
        archive, n_other_years = _decl.spans_years(_block), 0
        n_redated = 0
        for fp in files:
            fn = os.path.basename(fp)
            scope = scope_of(fn)
            sha = file_sha[fp]
            if scope.startswith("td_"):
                parsed = parse_kyushu_td(fp)  # KYUSHU before FY2024, workbooks included
            elif fmt != "xlsx":
                parsed = parse_tohoku_csv(fp, scope)
            elif scope.startswith("chubu_combined"):
                parsed = parse_chubu_combined_xlsx(fp, scope)
            else:
                parsed = parse_chubu_xlsx(fp, scope)
            parsed, n_moved = _decl.correct_dates(_block, fn, parsed)
            if n_moved:
                print(f"    {fn}: {n_moved:,} rows re-dated by the declared correction")
            n_redated += n_moved
            if fmt == "xlsx":
                check_scope_matches_type(fn, scope, parsed)
            for item in parsed:
                if fmt == "xlsx":
                    etype, cidx, no, name, kv, kv_sec, direction, eid_suffix, series = item
                    eid = f"{scope}#{eid_suffix}"
                else:
                    etype, cidx, no, name, kv, kv_sec, direction, series = item
                    eid = f"{scope}_{etype}#{cidx}"  # keeps a line and a transformer of the same scope apart
                for ts, v in series:
                    if archive and fy_of(ts) != FY:
                        n_other_years += 1
                        continue
                    rows_out.append(
                        (
                            util,
                            fy_of(ts),
                            etype,
                            eid,
                            ts.strftime("%Y-%m-%d %H:%M:%S"),
                            "" if v is None else repr(v),
                            no,
                            name,
                            "" if kv is None else kv,
                            "" if kv_sec is None else kv_sec,
                            direction or "",
                            scope,
                            fn,
                            tag,
                            sha,
                            bid,
                        )
                    )
        if _corr:
            print(f"    date corrections: {n_redated:,} rows re-dated in all")
        if n_other_years:
            print(f"    archive: {n_other_years:,} rows of its other years left to their own loads")
        # (eid, ts) duplicates removed: the source rarely repeats a timestamp; the first is kept, and the fact that the
        # source repeated one is kept in the notes
        # one row per (equipment_id, ts): FY2024 keeps the first; another year collapses a repeat only when it is identical
        dedup, ndup, dsha = flow_reload.collapse_duplicates(rows_out, FY)
        if ndup:
            print(f"    collapsed {ndup:,} repeated (equipment_id, ts) rows; sha256 {dsha}")
        rows_out = dedup
        # load: one transaction; only the leaves these rows belong to are replaced; the is_lt_truth set is
        # carried over and verified in both directions (dt/ingest/flow_reload.py); any difference rolls back
        # with --stage the rows go to the audit table and the batch stays 'partial' until the publish marks it
        years, n_flag = flow_reload.run_reload(
            _db,
            util,
            rows_out,
            FY,
            after_sql="" if STAGE else flow_reload.finish_sql(sid, bid, util),
            stage=STAGE,
        )
        flow_reload.batch_succeeded(bid)  # the reload committed the batch's success with the rows
        print(
            f"    reloaded FY{years}; {n_flag} flagged (fiscal_year, equipment_id) pairs carried and verified"
        )
        n_eq = psql(N_DEVICES_SQL, [util, FY])
        n_row = psql(N_ROWS_SQL, [util, FY])
        n_null = psql(N_NULL_SQL, [util, FY])
        print(
            f"  [{util}] batch#{bid} devices {n_eq} x rows {int(n_row):,} ({len(files)} files) missing NULL={n_null}"
        )

    # -- catalogue registration (table_doc / column_catalog) --
    cols = [
        ("utility", "text", "place dimension (TSO)"),
        ("fiscal_year", "int", "fiscal-year dimension (2024 = FY2024)"),
        ("equipment_type", "text", "line|transformer"),
        ("equipment_id", "text", "unique key (scope#column position)"),
        ("ts", "timestamptz", "valid time (the data's time)"),
        ("flow_mw", "numeric", "raw value [MW]; NULL = missing; nothing estimated"),
        ("equipment_no", "text", "line number / substation number (as published)"),
        ("equipment_name", "text", "line name / substation name (as published)"),
        ("voltage_kv", "int", "voltage / primary voltage"),
        ("voltage_kv_sec", "int", "secondary voltage (transformer)"),
        (
            "flow_positive_dir",
            "text",
            "positive flow direction from→to (where the sign comes from)",
        ),
        ("scope", "text", "system tier kikan/local"),
        ("source_file", "text", "source file name"),
        ("publication_tag", "text", "edition tag"),
        ("source_sha256", "text", "source file hash"),
        ("load_batch_id", "bigint", "raw_ingestion.ingestion_id"),
        ("ingested_at", "timestamptz", "load time (transaction time)"),
    ]
    # metadata.table_doc is a view (over table_catalog and column_catalog), so the rows go to the base column_catalog
    psql(
        "DELETE FROM metadata.column_catalog WHERE schema_name='public_data' AND table_name='flow_measured'"
    )
    for _i, (cn, _dt, desc) in enumerate(cols):
        psql(COLUMN_CATALOG_SQL, [cn, desc, "MW" if cn == "flow_mw" else ""])
    # the catalog row is left untouched if it exists: deleting and reinserting it would silently drop any column
    # added to it later (decision 0020's usage field, for one), and nothing here changes what it says
    # cjk-ok-begin: data
    psql("""INSERT INTO metadata.table_catalog(schema_name,table_name,description,source,sensitivity,update_freq,owner,notes,updated_at)
  SELECT 'public_data','flow_measured','TSO power-flow actuals (published measurements; partitioned LIST(utility) then RANGE(fiscal_year))',
    '各社系統情報公開 過去分','public','年次','PI','append-only; no estimation; full provenance; bitemporal. Succeeds utility_flow (the former table, unpartitioned).',now()
  WHERE NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name='public_data' AND table_name='flow_measured')""")
    # cjk-ok-end

    print("\n===== check =====")
    print(
        psql("""SET max_parallel_workers_per_gather=0;
  SELECT utility||' FY'||fiscal_year||': devices '||n_eq||' rows '||to_char(nr,'FM999,999,999')||' missing '||npct||'% period '||p1||'..'||p2
  FROM (SELECT utility, fiscal_year, count(DISTINCT equipment_id) n_eq, count(*) nr,
          round(100.0*count(*) FILTER(WHERE flow_mw IS NULL)/count(*),1) npct, min(ts)::date p1, max(ts)::date p2
        FROM public_data.flow_measured GROUP BY utility, fiscal_year) z ORDER BY utility, fiscal_year""")
    )
    print(
        "\npartitions:",
        psql(
            "SELECT count(*)||' leaves' FROM pg_class WHERE relname LIKE 'flow_measured%' AND relkind='r'"
        ),
    )
    print(
        "batches recorded:",
        psql(
            "SELECT string_agg(source_id||'('||rows_loaded||')',', ') FROM metadata.raw_ingestion WHERE target_table='flow_measured'"
        ),
    )


if __name__ == "__main__":
    main()
