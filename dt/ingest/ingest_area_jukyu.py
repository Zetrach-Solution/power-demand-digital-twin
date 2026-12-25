#!/usr/bin/env python3
"""Load one fiscal year of one utility's area supply-and-demand record CSVs (from its electricity forecast page) into
public_data.occto_supply_demand (area demand and PV output) and public_data.pv_curtailment (PV output and PV output
curtailment), one schema for all ten areas (P1).
The layouts differ slightly between utilities (TEPCO: a yearly area-YYYY.csv in 10 MWh units with a three-row header;
Tohoku: a monthly eria_jukyu file in MW averages with a one-row header; others: one DATE_TIME column), but all share the
date and time, the area demand column and the PV columns. Headers are found by their words and the unit is detected,
which absorbs the differences.
Year-scoped: `--fiscal-year N` is required. Only the rows of April N to March N+1 (Japan time) are kept, and one psql
script in one transaction replaces that year's rows of this area in both tables and nothing else, so a load of FY N+1
leaves FY N as it is. A file with no curtailment column, or a year whose curtailment rows are data of record (FY2024,
RECORD_CURTAILMENT_YEARS), leaves public_data.pv_curtailment untouched. Uses no LT_true
(these are published area totals). The engine reads the curtailment column alone (decision 0006).
Held files: from FY2024 on, every utility publishes one file a month, eria_jukyu_<YYYYMM>_<NN>.csv, NN the area code (AREA). Named
with no file, a utility's twelve held files of the year are taken from data/_area_jukyu/ (`year_files`), with or without a <utility>_
prefix; a missing month is refused, by name, before any database call. `held_years` is the release watcher's `held` rule, one utility at
a time (#1764): a utility's year is released when its own area holds the twelve months, whatever the other areas hold.
Run by pgdt_load_area_supply (orchestration/pgdt_loaders.py): `--fetch` first, then `--fiscal-year N` with the utilities a release event
or a person names.
Landing (`--fetch`, #1755), which is not loading, and reads no database: the five pages of LISTINGS link months as static anchors; every month
that has ended (Tokyo time) and is not held is fetched through dt/ingest/polite_http.py, kept only when every row falls in its month, and
written once under its published name with a .json retrieval record (sha256, url, page, headers). A page of TEMPLATE_SINCE (Hokuriku, which
links the newest month alone) is a URL template: every month from its first month up to the newest one the page links takes the newest
link's URL with the month replaced in the file name, so the newest month is read from the page on every run. A page that fails, or a
templated page that links no file of its area, is named and the other pages go on; the exit is non-zero when a page failed or a file was
refused. Four utilities build their month selectors in script, so their markup holds no anchor, and are read by machine another way.
FILE_INDEX is the machine-readable file list a page's script loads, each entry with its reader. Chubu's JSON (_archives): each fiscal
year's eria_jukyu_<FY>.zip, selected by file name, is fetched once when it holds an ended month not held, and only its members
eria_jukyu_<YYYYMM>_<NN>.csv of that year and area, with no directory part and under MEMBER_MAX_BYTES, are landed; the record adds
archive_url, archive_sha256 and member. Kansai's filelist.json (_kansai_files) and Kyushu's eria_jukyu_nendo_list.csv (_kyushu_files) name
each month's file: every ended month not held is fetched from the URL its list gives, a name of another area or outside its row's fiscal
year being left out. MONTH_TEMPLATE (Chugoku) is the fixed file URL its page's script builds: every ended month from the first month on is
requested. All kinds land a month alike (the month check, the layout check, write-once). An ended month that is not yet out (a non-200
answer to a template, or a month its list or its year's archive lacks) is printed and not refused when it is the newest ended month, and
refused otherwise. One utility has none of these: TEPCO's page answers HTTP 403 to an automated read.
Schema drift (#1865): each file's layout (Layout: the anchor columns, whether the PV and curtailment columns are found, the unit, the slot
and the Kyushu slot-end label) is compared with the last accepted one. At landing, a month whose layout differs from its utility's newest
held month before it is refused by name and writes nothing; at load, an area's year whose months do not share one layout exits before any
database call. A change is accepted in a pull request: confirm that the parser reads the new layout, then add (utility, YYYYMM) with the
reason to ACCEPTED_LAYOUT_CHANGES; that month is compared with nothing earlier and becomes the baseline.
Product: none fits (searched dlt schema contracts in freeze mode, dbt model contracts, pandera and Great Expectations). All four check
the parsed table's columns, types and values; the drift here lives in the CSV's header before parsing: a lost PV or curtailment column
reaches the table as a NULL column of the right type, and a move to 10 MW units or 60-minute slots gives values of the right type and a
plausible range. The header words and the time column, which this parser already reads, name the unit, the slot and the lost column,
so the check is the parser's own Layout compared with the last accepted one.
Pattern: a frozen schema contract at the landing (bronze) layer with an explicit, reviewed evolution step (dlt's freeze mode, the
schema clause of a data contract).
Usage: python ingest_area_jukyu.py --fetch
       python ingest_area_jukyu.py --fiscal-year N <area_name> <csv...>
       (e.g. python ingest_area_jukyu.py --fiscal-year 2025 tepco data/_area_jukyu/tepco_area-2025.csv)
       python ingest_area_jukyu.py --fiscal-year N <area_name...>   (each area's twelve held monthly files)"""

import argparse
import csv
import io
import pathlib
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from typing import NamedTuple

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:  # at the filesystem root: fail, do not spin (IWA-66)
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt import db as _db

AREA = {
    "hokkaido": 1,
    "tohoku": 2,
    "tepco": 3,
    "tokyo": 3,
    "chubu": 4,
    "hokuriku": 5,
    "kansai": 6,
    "chugoku": 7,
    "shikoku": 8,
    "kyushu": 9,
    "okinawa": 10,
}

# cjk-ok-begin: data; hyphens, full-width minus, U+2212 and the like
_NULLS = ("", "-", "－", "ー", "−", "‐", "—", "ｰ")
# cjk-ok-end


def _is_demand(s):
    s = str(s)
    # "area demand", "area demand actuals", "demand actuals", or a cell holding only "demand" (Chugoku layout)
    return ("エリア需要" in s) or ("需要実績" in s) or (s.strip() == "需要")  # cjk-ok: data


def _find_demand_col(joined):
    # joined[i] = the header words of column i (header rows above and below already joined). The specific terms
    # win; failing them, a cell holding only "demand".
    for i, j in enumerate(joined):
        if ("エリア需要" in j) or ("需要実績" in j) or ("総需要" in j):  # cjk-ok: data
            return i
    for i, j in enumerate(joined):
        if j.strip() == "需要":  # cjk-ok: data
            return i
    return None


def _merge_headers(rows, hi):
    # The composite header: the anchor (DATE/TIME) row hi joined column by column with one row above and two below.
    band = [rows[k] for k in (hi - 1, hi, hi + 1, hi + 2) if 0 <= k < len(rows)]
    ncol = max((len(r) for r in band), default=0)
    joined = []
    for i in range(ncol):
        parts = [str(r[i]).strip() for r in band if i < len(r) and str(r[i]).strip()]
        joined.append(" ".join(parts))
    return joined


def _find_pv_col(joined):
    # A PV column labelled as actuals wins (avoiding the curtailment and output-control columns).
    SUPPRESS = ("抑制", "制御")  # cjk-ok: data
    for i, j in enumerate(joined):
        # cjk-ok-begin: data
        if "太陽光" in j and ("実績" in j or "発電" in j) and not any(s in j for s in SUPPRESS):
            # cjk-ok-end
            return i
    # Kansai layout: parent header PV, child header actuals, the left column (the PV column that is not curtailment)
    for i, j in enumerate(joined):
        if "太陽光" in j and not any(s in j for s in SUPPRESS):  # cjk-ok: data
            return i
    return None


# The header words as escapes, so this file adds no CJK character (tests/unit/test_english_only_markers.py)
PV = (  # "solar"
    "\N{CJK UNIFIED IDEOGRAPH-592A}\N{CJK UNIFIED IDEOGRAPH-967D}\N{CJK UNIFIED IDEOGRAPH-5149}"
)
CURTAIL = (
    "\N{CJK UNIFIED IDEOGRAPH-6291}\N{CJK UNIFIED IDEOGRAPH-5236}",
    "\N{CJK UNIFIED IDEOGRAPH-5236}\N{CJK UNIFIED IDEOGRAPH-5FA1}",
)  # "curtailment", "control"
# "wind": its curtailment column is not the PV one
WIND = "\N{CJK UNIFIED IDEOGRAPH-98A8}\N{CJK UNIFIED IDEOGRAPH-529B}"


def _find_curtail_col(joined, pv):
    """The PV curtailment column: one whose header names PV and curtailment; failing that (Kansai layout, the parent
    header PV over the left child alone), the column right of the PV column when its header names curtailment."""
    for i, j in enumerate(joined):
        if PV in j and any(s in j for s in CURTAIL):
            return i
    if pv is not None and pv + 1 < len(joined):
        j = joined[pv + 1]
        if any(s in j for s in CURTAIL) and WIND not in j:
            return pv + 1
    return None


def _number(s, mult):
    s = str(s).replace(",", "").strip()
    if s in _NULLS:
        return ""
    try:
        return f"{float(s) * mult:.1f}"
    except ValueError:
        return ""


class Layout(NamedTuple):
    """A file's layout as the parser reads it. The encoding is recorded and drift() never compares it: a move to UTF-8 is
    harmless. A NamedTuple, not a dataclass, so importing the module calls nothing (tests/unit/test_flow_followups.py)."""

    anchor: str  # "DATE,TIME" or "DATE_TIME"
    pv: bool
    curtailment: bool
    multiplier: float  # 1.0 (MW) or 10.0 (10 MW)
    # the most common step between consecutive rows; None with fewer than two rows
    slot_minutes: int | None
    slot_end: bool  # TIME labels the slot end (Kyushu, 24:00)
    encoding: str = "cp932"


# The layout changes accepted in a merged pull request, {(utility as public_data.pv_curtailment names it, "YYYYMM"): reason}: the month
# is compared with nothing earlier, at landing and at load, and becomes the baseline.
ACCEPTED_LAYOUT_CHANGES: dict[tuple[str, str], str] = {}

_UNITS = {1.0: "MW", 10.0: "10 MW"}


def drift(old, new):
    """The compared fields of Layout that differ between `old` and `new`, in words; a slot of None compares equal to any."""
    out = []
    if old.anchor != new.anchor:
        out.append(f"anchor changed from {old.anchor} to {new.anchor}")
    for word, a, b in (("PV", old.pv, new.pv), ("curtailment", old.curtailment, new.curtailment)):
        if a != b:
            out.append(f"{word} column {'lost' if a else 'gained'}")
    if old.multiplier != new.multiplier:
        out.append(
            f"unit changed from {_UNITS.get(old.multiplier, old.multiplier)} to {_UNITS.get(new.multiplier, new.multiplier)}"
        )
    if None not in (old.slot_minutes, new.slot_minutes) and old.slot_minutes != new.slot_minutes:
        out.append(f"slot changed from {old.slot_minutes} to {new.slot_minutes} minutes")
    if old.slot_end != new.slot_end:
        out.append(f"time label changed to the slot {'end' if new.slot_end else 'start'}")
    return out


def parse(path):
    """(ts, demand MW, PV MW or "", curtailment MW or "") rows of one file, ts the interval start in Japan time; the
    curtailment is None on every row of a file with no curtailment column."""
    return parse_bytes(pathlib.Path(path).read_bytes())


def parse_bytes(body):
    """parse() of a file's bytes, as fetched."""
    return read_bytes(body)[0]


def read_bytes(body):
    """(rows, Layout) of a file's bytes: the rows of parse(), and the layout they were read with (None when no header is found)."""
    out, layout = _parse_text(body.decode("cp932", errors="replace"), "cp932")
    if not out:
        # Since the FY2024 guideline revision some utilities publish UTF-8 (Tokyo). Retry as UTF-8 only when cp932
        # gave no rows (no effect on the existing layouts).
        utf8 = _parse_text(body.decode("utf-8-sig", errors="replace"), "utf-8")
        if utf8[0] or layout is None:
            out, layout = utf8
    return out, layout


def _parse_text(raw, encoding):
    head = raw[:200]
    mult = (
        10.0 if ("万kWh" in head or "万ｋW" in head or "万kW" in head) else 1.0  # cjk-ok: data
    )  # 10 MW(h) units -> MW (x10) / MW average or MWh/h -> x1
    rows = list(csv.reader(io.StringIO(raw)))

    # Find the anchor row: one holding DATE and TIME columns or a single DATE_TIME column (the demand label may sit
    # on a row above or below)
    hi = None
    dt_single = None
    for i, r in enumerate(rows):
        cells = [str(c).strip() for c in r]
        has_dt_pair = "DATE" in cells and "TIME" in cells
        has_dt_one = any(c.upper() == "DATE_TIME" for c in cells)
        if has_dt_pair or has_dt_one:
            # take the row only when the composite header finds a demand column (avoids false hits)
            if _find_demand_col(_merge_headers(rows, i)) is not None:
                hi = i
                dt_single = has_dt_one and not has_dt_pair
                break
    if hi is None:
        return [], None
    hdr = rows[hi]
    joined = _merge_headers(rows, hi)
    dem = _find_demand_col(joined)
    pv = _find_pv_col(joined)
    cur = _find_curtail_col(joined, pv)
    if dt_single:
        di = next(i for i, c in enumerate(hdr) if str(c).strip().upper() == "DATE_TIME")
        ti = di
    else:
        di = next(i for i, c in enumerate(hdr) if str(c).strip() == "DATE")
        ti = next(i for i, c in enumerate(hdr) if str(c).strip() == "TIME")

    # Data start: from the row after the header, only rows whose first cell is a date (sub-header rows are not
    # dates, so they are skipped)
    out = []
    # Kyushu layout: TIME is the slot end (0:30 first, 24:00 last); detected by a 24:00
    has_end_label = False
    for r in rows[hi + 1 :]:
        if len(r) <= max(di, ti, dem):
            continue
        if dt_single:
            dt = str(r[di]).strip()
            m = re.match(r"(\d{4}/\d{1,2}/\d{1,2})[ 　]+(\d{1,2}:\d{2})", dt)
            if not m:
                continue
            d, tm = m.group(1), m.group(2)
        else:
            d, tm = str(r[di]).strip(), str(r[ti]).strip()
            if re.match(r"\d{8}$", d):  # Kyushu layout: DATE=YYYYMMDD
                d = f"{d[:4]}/{d[4:6]}/{d[6:8]}"
            if not re.match(r"\d{4}/\d{1,2}/\d{1,2}$", d):
                continue
            # a TIME of HH:MM:SS is cut to HH:MM
            mt = re.match(r"(\d{1,2}:\d{2})(:\d{2})?$", tm)
            if not mt:
                continue
            tm = mt.group(1)
        plus_day = False
        if tm.startswith("24:"):  # Kyushu layout: 24:00 = 0:00 of the next day (slot end)
            tm = "0" + tm[2:]
            plus_day = True
            has_end_label = True
        try:
            ts = datetime.strptime(f"{d} {tm}", "%Y/%m/%d %H:%M")
            if plus_day:
                ts += timedelta(days=1)
            dm = float(str(r[dem]).replace(",", "")) * mult
        except Exception:
            continue
        pvv = _number(r[pv], mult) if pv is not None and pv < len(r) else ""
        cut = None if cur is None else (_number(r[cur], mult) if cur < len(r) else "")
        out.append((ts, f"{dm:.1f}", pvv, cut))
    # The Kyushu layout (slot-end labels) shifts back one slot to the slot start, matching the other utilities
    if has_end_label and len(out) >= 2:
        step = min(
            (b[0] - a[0] for a, b in zip(out, out[1:], strict=False) if b[0] > a[0]),
            default=timedelta(minutes=30),
        )
        out = [(ts - step, dm, pvv, cut) for ts, dm, pvv, cut in out]
    steps = Counter(
        int((b[0] - a[0]).total_seconds() // 60) for a, b in zip(out, out[1:], strict=False)
    )
    layout = Layout(
        anchor="DATE_TIME" if dt_single else "DATE,TIME",
        pv=pv is not None,
        curtailment=cur is not None,
        multiplier=mult,
        slot_minutes=steps.most_common(1)[0][0] if steps else None,
        slot_end=has_end_label,
        encoding=encoding,
    )
    return [(ts.strftime("%Y-%m-%d %H:%M:%S"), dm, pvv, cut) for ts, dm, pvv, cut in out], layout


# The ts columns are timestamptz and the files' times are Japan time: the script sets the zone, so the year's bounds and
# the copied times are read alike, whatever the server's own zone.
DELETE_AREA_SQL = (
    "DELETE FROM public_data.occto_supply_demand WHERE area_code=%s AND ts >= %s AND ts < %s;"
)
DELETE_CURTAILMENT_SQL = (
    "DELETE FROM public_data.pv_curtailment WHERE utility=%s AND ts >= %s AND ts < %s;"
)
AREA_COPY_SQL = "COPY public_data.occto_supply_demand(area_code,ts,demand_mw,pv_actual_mw) FROM STDIN WITH (FORMAT text, NULL '\\N')"
CURTAILMENT_COPY_SQL = "COPY public_data.pv_curtailment(utility,ts,pv_actual_mw,pv_curtail_mw) FROM STDIN WITH (FORMAT text, NULL '\\N')"


# The fiscal years whose public_data.pv_curtailment rows are data of record: written by a producer that is only in the
# pre-migration archive, they feed the published estimate, and this parser has not been checked against them
# (docs/MODEL_CARD.md). The loader writes no curtailment row of such a year; it may write that year's area rows.
RECORD_CURTAILMENT_YEARS = frozenset({2024})


def utility(name):
    """The utility as public_data.pv_curtailment names it: TEPCO for Tokyo, else the area's name in capitals."""
    return "TEPCO" if AREA[name] == 3 else name.upper()


def year_bounds(fy):
    """[start, end) of fiscal year N, April N to March N+1, as dates."""
    return date(int(fy), 4, 1), date(int(fy) + 1, 4, 1)


def in_year(rows, fy):
    """The rows of fiscal year N, one per interval start (a repeated start: the last file's row wins)."""
    start, end = (d.isoformat() for d in year_bounds(fy))
    seen = {}
    for row in rows:
        if start <= row[0][:10] < end:
            seen[row[0]] = row
    return [seen[ts] for ts in sorted(seen)]


FOLDER = _R / "data" / "_area_jukyu"
# A published monthly file's name, eria_jukyu_<YYYYMM>_<NN>.csv, as held: verbatim or after a <utility>_ prefix
PUBLISHED = re.compile(r"(?:[a-z]+_)?eria_jukyu_(\d{6})_(\d{2})\.csv")
AREA_CODES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)  # the codes of AREA, 01 to 10


def fiscal_months(fy):
    """The twelve months of fiscal year N, April N to March N+1, as YYYYMM."""
    fy = int(fy)
    return [f"{fy + (m < 4)}{m:02d}" for m in (*range(4, 13), *range(1, 4))]


def _list(folder):
    return list(folder.iterdir()) if folder.is_dir() else []


def _held(folder, listing):
    """{(YYYYMM, area code): path} of the published monthly files the folder holds."""
    out = {}
    for f in (listing or _list)(pathlib.Path(folder)):
        if m := PUBLISHED.fullmatch(pathlib.Path(f).name):
            out[(m.group(1), int(m.group(2)))] = pathlib.Path(f)
    return out


def year_files(fy, name, folder=FOLDER, listing=None):
    """(files, missing months) of one area's fiscal year N in `folder`: its held monthly files, April to March, and the months
    (YYYY-MM) it lacks."""
    held, ac = _held(folder, listing), AREA[name]
    files = [held[(ym, ac)] for ym in fiscal_months(fy) if (ym, ac) in held]
    missing = [f"{ym[:4]}-{ym[4:]}" for ym in fiscal_months(fy) if (ym, ac) not in held]
    return files, missing


def held_years(folder=FOLDER, listing=None, utility=None):
    """The fiscal years N, ascending, for which the area of `utility` (any case; with none, every area 01 to 10) has its twelve monthly
    files in `folder`: the release watcher's `held` rule for the area supply-demand records (dt/ingest/release_check.py), one row per
    utility. `listing(folder)` lists the folder's files (the tests pass their own); the listing is flat, so a year held in a subfolder is
    not reported."""
    codes = AREA_CODES if utility is None else (AREA[utility.lower()],)
    held = _held(folder, listing)
    years = {int(ym[:4]) - (int(ym[4:]) < 4) for ym, ac in held if ac in codes}
    return [
        fy
        for fy in sorted(years)
        if all((ym, ac) in held for ym in fiscal_months(fy) for ac in codes)
    ]


# ---- the fetch: landing, not loading ---------------------------------------------------------
# The pages that link eria_jukyu_<YYYYMM>_<NN>.csv files as static anchors (read 2026-12-23, #1755): every month, or, for a page of
# TEMPLATE_SINCE, the newest month alone.
LISTINGS = {
    "hokkaido": "https://www.hepco.co.jp/network/con_service/public_document/supply_demand_results/index.html",
    "tohoku": "https://setsuden.nw.tohoku-epco.co.jp/download.html",
    "shikoku": "https://www.yonden.co.jp/nw/supply_demand/data_download.html",
    "okinawa": "https://www.okiden.co.jp/business-support/service/supply-and-demand/",
    "hokuriku": "https://www.rikuden.co.jp/nw/denki-yoho/results_jyukyu.html",
}
# The pages whose newest link is a URL template, and the first month it fills (listed(since=...)). Hokuriku: its page links only the
# newest month and sends March 2024 and earlier to another page (read 2026-12-23), and FY2024 is the first year of one file a month.
TEMPLATE_SINCE = {"hokuriku": "202404"}
ARCHIVE = re.compile(r"eria_jukyu_(\d{4})\.zip")
MEMBER_MAX_BYTES = 32 * 2**20  # a month of 30-minute rows is well under 1 MB
LINKED = re.compile(r"eria_jukyu_(\d{6})_(\d{2})\.csv")
FETCH_METHOD = "ingest_area_jukyu --fetch"


def _archives(text, index, code=None):
    """{"FY": url} of the eria_jukyu_<FY>.zip entries of a file-index JSON, selected by file name, each path resolved against `index`.
    `code` is not read: _members checks each member's area."""
    import json
    import urllib.parse

    entries = json.loads(text)
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ValueError("not a list of file entries")
    out: dict[str, str] = {}
    for e in entries:
        if m := ARCHIVE.fullmatch(str(e.get("filename", ""))):
            out.setdefault(m.group(1), urllib.parse.urljoin(index, str(e.get("path", ""))))
    return out


def _month_files(pairs, index, code):
    """{"YYYYMM": url} of (fiscal year, file name) pairs: each name of LINKED of area `code` whose month falls in its fiscal year,
    resolved against `index`. Any other name (another area, a "-" cell) is left out."""
    import urllib.parse

    out: dict[str, str] = {}
    for fy, name in pairs:
        m = LINKED.fullmatch(name)
        if m and int(m.group(2)) == code and m.group(1) in fiscal_months(fy):
            out.setdefault(m.group(1), urllib.parse.urljoin(index, name))
    return out


def _kansai_files(text, index, code):
    """{"YYYYMM": url} of Kansai's filelist.json: {"date", "latest": [{"year", "list"}], "past": [...]}, `year` the fiscal year and
    each list item {name, label, size}; every list of `latest` and `past` is read."""
    import json

    doc = json.loads(text)
    groups = (
        [g for k in ("latest", "past") for g in (doc.get(k) or [])] if isinstance(doc, dict) else []
    )
    if not groups or not all(
        isinstance(g, dict) and str(g.get("year", "")).isdigit() and isinstance(g.get("list"), list)
        for g in groups
    ):
        raise ValueError("not a file list of {year, list} groups under latest and past")
    pairs = [
        (int(g["year"]), str(i.get("name", "")))
        for g in groups
        for i in g["list"]
        if isinstance(i, dict)
    ]
    return _month_files(pairs, index, code)


def _kyushu_files(text, index, code):
    """{"YYYYMM": url} of Kyushu's eria_jukyu_nendo_list.csv: no header, one row a fiscal year, its four leading digits (the rest of the
    cell is not read) and twelve cells for April to March, each a file name or "-"."""
    pairs = []
    for row in csv.reader(io.StringIO(text.lstrip("\ufeff"))):
        if not row:
            continue
        if len(row) != 13 or not (m := re.match(r"\d{4}", row[0])):
            raise ValueError(f"a row of {len(row)} cells is not a fiscal year and twelve months")
        pairs += [(int(m.group()), c.strip()) for c in row[1:]]
    return _month_files(pairs, index, code)


# The publishers' machine-readable file lists: (list URL, first month, reader of its body). Chubu (read 2026-12-24, #1990): the JSON its
# page loads, a list of {category, year, month, order, filename, path, size, ext}, with one eria_jukyu_<FY>.zip per fiscal year (_archives:
# {FY: zip url}). Kansai (read 2026-12-25): the filelist.json its page's data-json-path names (_kansai_files). Kyushu (read 2026-12-25): the
# csv/eria_jukyu_nendo_list.csv its js/jukyu.js reads (_kyushu_files). Both give {YYYYMM: file url}. From 202504 for all three: their FY2024
# is held and its curtailment rows are of record (RECORD_CURTAILMENT_YEARS), so it is never landed again.
FILE_INDEX = {
    "chubu": (
        "https://powergrid.chuden.co.jp/denkiyoho/resource/php/getFilesInfo.php",
        "202504",
        _archives,
    ),
    "kansai": (
        "https://www.kansai-td.co.jp/interchange/denkiyoho/area-performance/filelist.json",
        "202504",
        _kansai_files,
    ),
    "kyushu": (
        "https://www.kyuden.co.jp/td_area_jukyu/csv/eria_jukyu_nendo_list.csv",
        "202504",
        _kyushu_files,
    ),
}
# The fixed monthly file URLs a page's script builds, and the first month. Chugoku: js/script_eriajukyu_1.js on its page builds
# sys/eria_jukyu_<YYYYMM>_07.csv; its FY2024 is held flat, so only the months after it are requested.
MONTH_TEMPLATE = {
    "chugoku": ("https://www.energia.co.jp/nw/jukyuu/sys/eria_jukyu_{ym}_07.csv", "202404")
}


def _ended_months(since, current):
    """The months YYYYMM from `since` up to, not including, `current`."""
    out, y, mo = [], int(since[:4]), int(since[4:])
    while (ym := f"{y}{mo:02d}") < current:
        out.append(ym)
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return out


def _not_200(e):
    """Whether a fetch error is the publisher's non-200 answer (polite_http's "HTTP <status>", or urllib's HTTPError)."""
    import urllib.error

    return isinstance(e, urllib.error.HTTPError) or bool(re.search(r"HTTP \d{3}$", str(e)))


def _members(archive, code, fy):
    """{YYYYMM: (member name, bytes)} of a fiscal year's zip. Raises RuntimeError, naming the member, when one is not
    eria_jukyu_<YYYYMM>_<NN>.csv of fiscal year `fy` and area `code` with no directory part, repeats a month, or passes MEMBER_MAX_BYTES."""
    import zipfile

    out = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        for info in zf.infolist():
            m = LINKED.fullmatch(info.filename)
            if (
                not m
                or int(m.group(2)) != code
                or m.group(1) not in fiscal_months(fy)
                or m.group(1) in out
            ):
                raise RuntimeError(
                    f"member {info.filename!r} is not one month of FY{fy} of area {code:02d}"
                )
            if info.file_size > MEMBER_MAX_BYTES:
                raise RuntimeError(f"member {info.filename!r} is over {MEMBER_MAX_BYTES} bytes")
            with zf.open(info) as fh:
                body = fh.read(MEMBER_MAX_BYTES + 1)
            if len(body) > MEMBER_MAX_BYTES:
                raise RuntimeError(f"member {info.filename!r} is over {MEMBER_MAX_BYTES} bytes")
            out[m.group(1)] = (info.filename, body)
    return out


def listed(markup, page, code, foreign=None, since=None):
    """{"YYYYMM": url} of the monthly files of area `code` the page links, each href resolved against `page`. An href of another area's
    code, or a second file for one month, is left out and its name added to `foreign` when one is given. With `since` ("YYYYMM"), every
    month from `since` up to the newest one linked is added: the newest month's URL with that month replaced in the file name alone. A
    linked month keeps its own URL."""
    import urllib.parse

    import lxml.html

    out: dict[str, str] = {}
    for a in lxml.html.fromstring(markup).iter("a"):
        url = urllib.parse.urljoin(page, a.get("href") or "")
        name = urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1]
        if not (m := LINKED.fullmatch(name)):
            continue
        if int(m.group(2)) != code or out.setdefault(m.group(1), url) != url:
            if foreign is not None:
                foreign.append(f"{name} ({url})")
    if since and out:
        newest = max(out)
        parts = urllib.parse.urlsplit(out[newest])
        head, name = parts.path.rsplit("/", 1)
        y, mo = int(since[:4]), int(since[4:])
        while (ym := f"{y}{mo:02d}") < newest:
            path = f"{head}/{name.replace(f'eria_jukyu_{newest}_', f'eria_jukyu_{ym}_')}"
            out.setdefault(ym, urllib.parse.urlunsplit(parts._replace(path=path)))
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return out


def _month_refusal(rows, ym):
    if not rows:
        return "holds no row the parser reads"
    other = sorted({r[0][:7] for r in rows if r[0][:7].replace("-", "") != ym})
    return f"holds rows of {', '.join(other)}, not only {ym[:4]}-{ym[4:]}" if other else None


def _baseline(held, code, ym):
    """(YYYYMM, Layout) of the newest held month of area `code` before `ym` whose file the parser reads, or (None, None)."""
    for hym, hc in sorted(held, reverse=True):
        if hc == code and hym < ym:
            try:
                rows, layout = read_bytes(held[(hym, hc)].read_bytes())
            except OSError:
                continue
            if rows:
                return hym, layout
    return None, None


def fetch(folder=FOLDER, client=None, now=None, listing=None):
    """Land every month each page of LISTINGS links that has ended (before the current month, Tokyo time) and `folder` does not hold,
    under its published name and with its retrieval record beside it, one request at a time through the polite client. A held month is
    never requested and no file is overwritten. A body whose rows do not all fall in its month (an HTML page, another month's CSV)
    writes nothing. Then the months of FILE_INDEX (Chubu's zip per fiscal year, Kansai's and Kyushu's monthly files) and of
    MONTH_TEMPLATE, landed alike. Returns (landed paths,
    refused files, failed pages, ignored hrefs and months not yet published)."""
    import hashlib
    import json
    import zipfile
    from zoneinfo import ZoneInfo

    if client is None:
        from dt.ingest.polite_http import PoliteClient

        client = PoliteClient()
    now = now or datetime.now(ZoneInfo("UTC"))
    current = now.astimezone(ZoneInfo("Asia/Tokyo")).strftime("%Y%m")
    folder = pathlib.Path(folder)
    held = _held(folder, listing)
    landed, refused, failed, ignored = [], [], [], []

    def land(name, ym, url, page, body, headers, **extra):
        code = AREA[name]
        path = folder / f"eria_jukyu_{ym}_{code:02d}.csv"
        rows, layout = read_bytes(body)
        if why := _month_refusal(rows, ym):
            refused.append(f"{path.name}: {url} {why}; nothing written")
            return
        if (utility(name), ym) not in ACCEPTED_LAYOUT_CHANGES:
            base_ym, base = _baseline(held, code, ym)
            if base is not None and (changed := drift(base, layout)):
                refused.append(
                    f"{path.name}: layout changed from the held {base_ym}: {', '.join(changed)}; nothing written"
                )
                return
        record = {
            "utility": name,
            "yyyymm": ym,
            "url": url,
            "page": page,
            "sha256": hashlib.sha256(body).hexdigest(),
            "size_bytes": len(body),
            "retrieved_at": now.isoformat(timespec="seconds"),
            "last_modified": headers.get("last-modified"),
            "etag": headers.get("etag"),
            "method": FETCH_METHOD,
            "layout": layout._asdict(),
            **extra,
        }
        if there := [p.name for p in (path, path.with_suffix(".json")) if p.exists()]:
            refused.append(f"{path.name}: {', '.join(there)} exists; nothing overwritten")
            return
        folder.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as fh:  # "x": a held file is never overwritten
            fh.write(body)
        with open(path.with_suffix(".json"), "x", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2)
        landed.append(path)
        held[(ym, code)] = path  # a month landed in this run is a baseline of the later ones

    for name, page in LISTINGS.items():
        code = AREA[name]
        try:
            markup, _ = client.get_page(page)
        except (RuntimeError, OSError) as e:
            failed.append(f"{name}: {page}: {e}")
            continue
        foreign: list[str] = []
        since = TEMPLATE_SINCE.get(name)
        months = listed(markup, page, code, foreign, since)
        if since and not months:
            failed.append(
                f"{name}: {page}: links no eria_jukyu file of area {code:02d}, so the template has no anchor"
            )
            continue
        ignored += [f"{name}: {f} is not one file of area {code:02d}" for f in foreign]
        for ym, url in sorted(months.items()):
            if ym >= current or (ym, code) in held:
                continue
            path = folder / f"eria_jukyu_{ym}_{code:02d}.csv"
            try:
                body, headers = client.get(url)
            except (RuntimeError, OSError) as e:
                refused.append(f"{path.name}: {e}")
                continue
            land(name, ym, url, page, body, headers)

    def not_out(ym, months, said):
        # the newest ended month may not be out yet: printed, not refused; any older month is refused
        if ym == months[-1]:
            ignored.append(f"{said}: the newest ended month, not yet published")
        else:
            refused.append(said)

    for name, (index, since, read) in FILE_INDEX.items():
        code, months = AREA[name], _ended_months(since, current)
        try:
            archives = read(client.get_page(index)[0], index, code)
        except (RuntimeError, OSError, ValueError) as e:
            failed.append(f"{name}: {index}: {e}")
            continue
        if (
            read is not _archives
        ):  # {YYYYMM: file url}: each month lands as a MONTH_TEMPLATE month does
            for ym in months:
                said = f"eria_jukyu_{ym}_{code:02d}.csv"
                if (ym, code) in held:
                    continue
                if (url := archives.get(ym)) is None:
                    not_out(ym, months, f"{said}: {index} lists no such file")
                    continue
                try:
                    body, headers = client.get(url)
                except (RuntimeError, OSError) as e:
                    refused.append(f"{said}: {e}")
                    continue
                land(name, ym, url, index, body, headers)
            continue
        for fy in sorted({int(ym[:4]) - (int(ym[4:]) < 4) for ym in months}):
            want = [ym for ym in fiscal_months(fy) if ym in months and (ym, code) not in held]
            if not want:
                continue
            if (url := archives.get(str(fy))) is None:
                # want[0] is the newest ended month only when it is the one month wanted
                not_out(
                    want[0],
                    months,
                    f"{name}: {index} lists no eria_jukyu_{fy}.zip for {', '.join(want)}",
                )
                continue
            try:
                archive, headers = client.get(url)
                members = _members(archive, code, fy)
            except (
                RuntimeError,
                OSError,
                ValueError,
                NotImplementedError,
                zipfile.BadZipFile,
            ) as e:
                refused.append(f"eria_jukyu_{fy}.zip: {url}: {e}; nothing written")
                continue
            sha = hashlib.sha256(archive).hexdigest()
            for ym in want:
                if ym not in members:
                    not_out(
                        ym, months, f"eria_jukyu_{ym}_{code:02d}.csv: {url} holds no such member"
                    )
                    continue
                member, body = members[ym]
                land(
                    name,
                    ym,
                    url,
                    index,
                    body,
                    headers,
                    archive_url=url,
                    archive_sha256=sha,
                    member=member,
                )

    for name, (template, since) in MONTH_TEMPLATE.items():
        code, months = AREA[name], _ended_months(since, current)
        for ym in months:
            if (ym, code) in held:
                continue
            url = template.format(ym=ym)
            try:
                body, headers = client.get(url)
            except (RuntimeError, OSError) as e:
                if _not_200(e):
                    not_out(ym, months, f"eria_jukyu_{ym}_{code:02d}.csv: {e}")
                else:
                    refused.append(f"eria_jukyu_{ym}_{code:02d}.csv: {e}")
                continue
            land(name, ym, url, template, body, headers)
    return landed, refused, failed, ignored


def _fetch_main(folder, listing, client, now):
    landed, refused, failed, ignored = fetch(folder, client, now, listing)
    for p in landed:
        print(f"[area-supply] landed {p.name} and its retrieval record")
    for line in ignored:
        print(f"[area-supply] ignored {line}", file=sys.stderr)
    for line in refused + failed:
        print(f"[area-supply] refused {line}", file=sys.stderr)
    return 1 if refused or failed else 0


def _null(v):
    return v if v else r"\N"


def writes_curtailment(fy, rows):
    """Whether the load writes public_data.pv_curtailment: the files have a curtailment column and the year's rows are
    not data of record (RECORD_CURTAILMENT_YEARS)."""
    return int(fy) not in RECORD_CURTAILMENT_YEARS and any(cut is not None for *_, cut in rows)


def load_script(name, fy, rows):
    """The year's replacement as one psql script in one transaction: this area's rows of fiscal year N in
    public_data.occto_supply_demand, and in public_data.pv_curtailment when writes_curtailment holds. No other year and
    no other area is touched."""
    ac, util = AREA[name], utility(name)
    start, end = (d.isoformat() for d in year_bounds(fy))
    parts = [
        "BEGIN;",
        "SET LOCAL TIME ZONE 'Asia/Tokyo';",
        _db.bind(DELETE_AREA_SQL, [ac, start, end]),
    ]
    parts += [
        AREA_COPY_SQL + ";",
        *("\t".join([str(ac), ts, dm, _null(pv)]) for ts, dm, pv, _ in rows),
        r"\.",
    ]
    if writes_curtailment(fy, rows):
        parts += [_db.bind(DELETE_CURTAILMENT_SQL, [util, start, end]), CURTAILMENT_COPY_SQL + ";"]
        parts += [
            *(
                "\t".join([util, ts, _null(pv), _null(cut)])
                for ts, _, pv, cut in rows
                if cut is not None
            ),
            r"\.",
        ]
    return "\n".join([*parts, "COMMIT;", ""])


RESTORE = "restore the private data root with python governance/data_manifest.py --restore-private"


def _plan(fy, names, folder, listing):
    """[(area, files)] of the run: the area and the files a person named, or, when every name is an area, each area's twelve held
    files of the year (year_files). Exits, naming what is missing, before any database call."""
    words = [n.lower() for n in names]
    if all(w in AREA for w in words):
        plan, gaps = [], []
        for area in dict.fromkeys(words):
            files, missing = year_files(fy, area, folder, listing)
            plan.append((area, files))
            if missing:
                gaps.append(f"{area} (area {AREA[area]:02d}) lacks {', '.join(missing)}")
        if gaps:
            sys.exit(
                f"[input] FY{fy} is not held in {folder}: {'; '.join(gaps)}; nothing loaded. Land the months, or {RESTORE}"
            )
        return plan
    if words[0] not in AREA:
        sys.exit(f"[input] {names[0]} is not an area ({', '.join(sorted(AREA))})")
    # The utilities' area files carry no redistribution right, so Git tracks none of them (data/_area_jukyu/ sits in the private data
    # root). Stop before any database call when a named file is absent, and name each one.
    missing = [f for f in names[1:] if not pathlib.Path(f).exists()]
    if missing:
        sys.exit(f"[input] required input missing: {', '.join(missing)}; {RESTORE}")
    return [(words[0], names[1:])]


def main(argv=None, folder=FOLDER, listing=None, read=None, client=None, now=None):
    """`read(path)` parses one file (parse); `listing(folder)` lists the held files; `client` and `now` are the fetch's (the tests pass
    their own)."""
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument(
        "--fetch",
        action="store_true",
        help="land the listed months data/_area_jukyu/ lacks; no database",
    )
    p.add_argument(
        "--fiscal-year", type=int, help="the fiscal year, April to March (required to load)"
    )
    p.add_argument(
        "names",
        nargs="*",
        metavar="AREA [CSV...] | AREA...",
        help="an area and its CSV files, or areas alone: each one's twelve held monthly files of the year",
    )
    args = p.parse_args(argv)
    if args.fetch:
        if args.fiscal_year is not None or args.names:
            p.error("--fetch takes no --fiscal-year and no area: it lands files and loads nothing")
        return _fetch_main(folder, listing, client, now)
    if args.fiscal_year is None or not args.names:
        p.error("the arguments --fiscal-year and AREA are required to load")
    fy = args.fiscal_year
    plan, drifted = [], []
    for area, files in _plan(fy, args.names, folder, listing):
        rows, changed = _read_year(area, files, read)
        plan.append((area, in_year(rows, fy)))
        drifted += changed
    if drifted:
        sys.exit(
            f"[input] FY{fy}: the months do not share one layout: {'; '.join(drifted)}; nothing loaded. "
            "Accept a change in ACCEPTED_LAYOUT_CHANGES once the parser reads it"
        )
    empty = [area for area, rows in plan if not rows]
    if empty:
        sys.exit(
            f"[input] {', '.join(empty)}: the files hold no row of FY{fy} (April {fy} to March {fy + 1}); nothing loaded"
        )
    for area, rows in plan:
        _load(area, fy, rows)
    return 0


def _read_year(area, files, read):
    """(rows, drift) of one area's files: every file's rows, and each file whose layout differs from the year's first file (or the
    newest accepted month before it), named with the fields. A `read` the tests pass gives rows alone, so no layout is compared."""
    rows, base, drifted = [], None, []
    for f in files:
        if read:
            rows += read(f)
            continue
        got, layout = read_bytes(pathlib.Path(f).read_bytes())
        rows += got
        name = pathlib.Path(f).name
        m = PUBLISHED.fullmatch(name)
        if layout is None:
            continue
        if base is None or (m and (utility(area), m.group(1)) in ACCEPTED_LAYOUT_CHANGES):
            base = (name, layout)
        elif changed := drift(base[1], layout):
            drifted.append(f"{area} {name} differs from {base[0]}: {', '.join(changed)}")
    return rows, drifted


def _load(area, fy, rows):
    out = _db.psql(
        ["-v", "ON_ERROR_STOP=1"],
        input=load_script(area, fy, rows).encode("utf-8"),
        strict=True,
        capture_output=True,
    )
    msg = (out.stdout + out.stderr).decode("utf-8", "replace").strip()
    n_pv = sum(1 for r in rows if r[2])
    n_cut = sum(1 for r in rows if r[3] is not None) if writes_curtailment(fy, rows) else 0
    untouched = (
        f": FY{fy} curtailment rows are data of record, public_data.pv_curtailment left as it is"
        if fy in RECORD_CURTAILMENT_YEARS
        else ": no curtailment column, public_data.pv_curtailment left as it is"
    )
    print(
        f"{area}(area {AREA[area]}) FY{fy}: {len(rows)} rows loaded (PV not null {n_pv}, curtailment rows {n_cut}"
        + ("" if n_cut else untouched)
        + f") {msg.splitlines()[-1] if msg else ''}"
    )


if __name__ == "__main__":
    sys.exit(main())
