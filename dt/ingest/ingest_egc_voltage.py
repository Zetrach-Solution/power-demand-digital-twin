#!/usr/bin/env python3
"""Load one fiscal year of electricity sales by voltage class and utility area, from the Electricity and Gas Market Surveillance Commission's
(EGC) monthly electricity trading report, into public_data.area_demand_by_voltage. `--fiscal-year N` names the year and is required (#1418).

The twelve held workbooks are data/electricity_survey/egc/egc_fy<N>_<YYYY-MM>.xlsx, April N to March N+1 (`workbooks`). The block read is
total electricity sales (the former regulated retailers and the new entrants already summed, in MWh), stored in GWh. A workbook is refused,
by name, unless it holds exactly the ten areas with the three voltage classes each, every value finite and not negative; when its first rows
state a month, that month must be the one its name gives; two workbooks of the year with the same bytes are refused.

Check mode is the default: it parses the year, prints each month and area, compares them with the stored rows of the year, and writes
nothing. `--load` writes, and is refused without ALLOW_DB_WRITE=1: one partition per run, the year's range of year_month deleted and copied
in one transaction (`load_script`), so another year is unchanged and a failed copy leaves the year as it was.
Source: https://www.egc.meti.go.jp/info/business/report/results.html (public; no leak)"""

import argparse
import hashlib
import math
import os
import pathlib
import re
import sys
import unicodedata

import openpyxl

from dt import db as _db
from dt.ingest.release_check import fiscal_years

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data" / "electricity_survey" / "egc"
SHEET = "\u8ca9\u58f2\u96fb\u529b\u91cf"  # the sales sheet, "electricity sales"
# cjk-ok-begin: data
AREA = {
    "北海道": "HOKKAIDO",
    "東北": "TOHOKU",
    "東京": "TEPCO",
    "中部": "CHUBU",
    "北陸": "HOKURIKU",
    "関西": "KANSAI",
    "中国": "CHUGOKU",
    "四国": "SHIKOKU",
    "九州": "KYUSHU",
    "沖縄": "OKINAWA",
}
SOURCE = "EGC電力取引の状況"
# cjk-ok-end
# the total-sales block (former regulated retailers plus new entrants): extra-high voltage = col 15,
# high voltage = col 16, low voltage total = col 17
COLS = {"extra_high": 15, "high": 16, "low": 17}
HEAD_ROWS = 5  # the title rows read for a stated month
# A month stated as "<year> year <month> month", not followed by a day (a publication date is not the report's month); the Reiwa year is
# turned into a western one by the release watcher's era rule (release_check.fiscal_years), never a second converter.
_MONTH = r"\s*\u5e74\s*(\d{1,2})\s*\u6708(?!\s*\d{1,2}\s*\u65e5)"
REIWA_YEAR = r"\u4ee4\u548c\s*(\d{1,2}|\u5143)"
REIWA_MONTH = re.compile(REIWA_YEAR + _MONTH)
WESTERN_MONTH = re.compile(r"(\d{4})" + _MONTH)
COPY_SQL = (
    "COPY public_data.area_demand_by_voltage(utility,year_month,voltage_class,demand_gwh,source) "
    "FROM STDIN WITH (FORMAT text)"
)
STORED_SQL = (
    "SELECT utility, year_month::text, voltage_class, demand_gwh FROM public_data.area_demand_by_voltage "
    "WHERE year_month>=%s AND year_month<=%s ORDER BY 2, 1, 3"
)


class Refused(ValueError):
    """A workbook, or a pair of them, the loader will not load; the message names the file."""


def months(fy):
    """The first days of the fiscal year's twelve months, April to March."""
    fy = int(fy)
    return [f"{fy + (m < 4)}-{m:02d}-01" for m in (*range(4, 13), *range(1, 4))]


def month_range(fy):
    """The first and the last year_month of fiscal year `fy`."""
    ms = months(fy)
    return ms[0], ms[-1]


def workbooks(fy):
    """(year_month, file name) of the fiscal year's twelve held workbooks."""
    return [(ym, f"egc_fy{int(fy)}_{ym[:7]}.xlsx") for ym in months(fy)]


def _list(folder):
    return list(folder.iterdir()) if folder.is_dir() else []


def held_years(folder=FOLDER, listing=None):
    """The fiscal years N, ascending, whose twelve workbooks in `workbooks(N)` are all held in `folder`: the release watcher's `held` rule
    for EGC (dt/ingest/release_check.py). `listing(folder)` lists the folder's files (the tests pass their own)."""
    folder = pathlib.Path(folder)
    names = {pathlib.Path(f).name for f in (listing or _list)(folder)}
    years = {
        int(m.group(1)) for n in names if (m := re.fullmatch(r"egc_fy(\d{4})_\d{4}-\d{2}\.xlsx", n))
    }
    return [fy for fy in sorted(years) if all(name in names for _, name in workbooks(fy))]


def stated_month(head):
    """The month the title rows state, as YYYY-MM-01, or None when they state none."""
    for row in head:
        for cell in row:
            if not isinstance(cell, str):
                continue
            text = unicodedata.normalize("NFKC", cell)
            if m := REIWA_MONTH.search(text):
                year = fiscal_years(m.group(0), REIWA_YEAR, "reiwa")[0]
            elif m := WESTERN_MONTH.search(text):
                year = int(m.group(1))
            else:
                continue
            return f"{year}-{int(m.group(2)):02d}-01"
    return None


def parse(path, ym):
    """(rows, stated month) of one workbook: (utility, year_month, voltage_class, GWh rounded to 3 decimals), the ten areas by three classes."""
    path = pathlib.Path(path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if SHEET not in wb.sheetnames:
            raise Refused(f"{path.name}: no sales sheet")
        table = [tuple(r) for r in wb[SHEET].iter_rows(values_only=True)]
    finally:
        wb.close()
    stated = stated_month(table[:HEAD_ROWS])
    if stated is not None and stated != ym:
        raise Refused(f"{path.name}: its first rows state {stated[:7]}, its name {ym[:7]}")
    found = {}
    for r in table:
        utility = AREA.get(str(r[0]).strip()) if r and r[0] is not None else None
        if utility is None:
            continue
        if utility in found:
            raise Refused(f"{path.name}: {utility} appears twice")
        values = {}
        for cls, c in COLS.items():
            v = r[c] if len(r) > c else ""
            try:
                x = float(v)
            except (TypeError, ValueError):
                raise Refused(f"{path.name}: {utility} {cls} is not a number ({v!r})") from None
            if not math.isfinite(x) or x < 0:
                raise Refused(
                    f"{path.name}: {utility} {cls} is {x}, not a finite value of at least 0"
                )
            values[cls] = round(x / 1000.0, 3)  # MWh -> GWh
        found[utility] = values
    missing = [u for u in AREA.values() if u not in found]
    if missing:
        raise Refused(
            f"{path.name}: holds {len(found)} of the ten areas; missing {', '.join(missing)}"
        )
    return [(u, ym, cls, found[u][cls]) for u in AREA.values() for cls in COLS], stated


def read_year(fy, folder=FOLDER):
    """(rows, {year_month: stated month}) of the fiscal year's twelve workbooks; Refused when one is missing or refused, or two share bytes."""
    folder = pathlib.Path(folder)
    rows: list[tuple[str, str, str, float]] = []
    stated: dict[str, str | None] = {}
    seen: dict[str, str] = {}
    for ym, name in workbooks(fy):
        path = folder / name
        if not path.is_file():
            raise Refused(f"{name}: not held in {folder}")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha in seen:
            raise Refused(f"{seen[sha]} and {name} have the same bytes (sha256 {sha[:12]})")
        seen[sha] = name
        got, stated[ym] = parse(path, ym)
        rows += got
    return rows, stated


def delete_sql(fy):
    lo, hi = month_range(fy)  # built from int(fy) alone: no text reaches the statement
    return f"DELETE FROM public_data.area_demand_by_voltage WHERE year_month>='{lo}' AND year_month<='{hi}';"  # noqa: S608


def load_script(fy, rows):
    """The year's replacement as one psql script: the DELETE and the COPY in one transaction."""
    tsv = "".join("\t".join((u, ym, cls, str(g), SOURCE)) + "\n" for u, ym, cls, g in rows)
    return f"BEGIN;\n{delete_sql(fy)}\n{COPY_SQL};\n{tsv}\\.\nCOMMIT;\n"


def differing_months(rows, stored):
    """The year_months whose rows differ between the parsed `rows` and the `stored` ones, each (utility, year_month, class, GWh)."""

    def by_month(rs):
        out: dict[str, dict[tuple[str, str], float]] = {}
        for u, ym, cls, g in rs:
            out.setdefault(ym, {})[(u, cls)] = round(float(g), 3)
        return out

    a, b = by_month(rows), by_month(stored)
    return sorted(ym for ym in set(a) | set(b) if a.get(ym) != b.get(ym))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--fiscal-year", type=int, required=True, help="the fiscal year, April to March")
    p.add_argument("--load", action="store_true", help="write the year (needs ALLOW_DB_WRITE=1)")
    args = p.parse_args(argv)
    if args.load and os.environ.get("ALLOW_DB_WRITE") != "1":  # before anything is read
        raise SystemExit("[egc] --load writes the database; set ALLOW_DB_WRITE=1 to mean it")
    fy = args.fiscal_year
    try:
        rows, stated = read_year(fy)
    except Refused as e:
        raise SystemExit(f"[egc] refused: {e}") from None
    for ym in months(fy):
        said = f"states {stated[ym][:7]}" if stated[ym] else "month not stated"
        print(f"[egc] {ym[:7]} ({said})")
        for u in AREA.values():
            g = {cls: v for uu, m, cls, v in rows if uu == u and m == ym}
            print(f"  {u:9} " + "  ".join(f"{cls}={g[cls]:.3f} GWh" for cls in COLS))
    if not args.load:
        lo, hi = month_range(fy)
        differ = differing_months(rows, _db.rows(STORED_SQL, params=[lo, hi]))
        print(
            f"[egc] FY{fy}: "
            + (
                "equal to the stored rows"
                if not differ
                else "differs from the stored rows in " + ", ".join(m[:7] for m in differ)
            )
        )
        return 0
    from dt.db import lock as _dblock

    _dblock.acquire_for_process("ingest_egc_voltage")  # held until the process exits
    out = _db.psql(
        ["-v", "ON_ERROR_STOP=1"], input=load_script(fy, rows).encode("utf-8"), capture_output=True
    )
    if out.returncode:
        print("[egc] load failed:", out.stderr.decode("utf-8", "replace")[:400], file=sys.stderr)
        return 1
    print(f"[egc] FY{fy}: loaded {len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
