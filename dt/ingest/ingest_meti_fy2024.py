#!/usr/bin/env python3
"""Load one fiscal year of METI's municipal tables: demand (table 6-1) and reverse flow (table 6-2), from the held
workbooks data/meti_demand/6-1-N.xlsx and 6-2-N.xlsx. `--fiscal-year N` names the year and is required (#1418).

The caliber of the existing FY2023 rows was worked out from them and is followed exactly: 6-1 demand = the total
(column 5); 6-2 demand = the total reverse flow (column 12) and pv_reverse = solar (column 8).
municipality_name is '<prefecture> <municipality>', utility is 'JAPAN', municipality_code is ''.
Idempotent, one partition per run: only the year's range (N-04 to N+1-03) is deleted and copied, the two in one
transaction, so another year is unchanged and a failed copy leaves the year as it was."""

import argparse
import csv
import io
import pathlib
import re
import sys

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[2])
from dt import db as _db

# cjk-ok-begin: data
PREF = {
    "北海道",
    "青森県",
    "岩手県",
    "宮城県",
    "秋田県",
    "山形県",
    "福島県",
    "茨城県",
    "栃木県",
    "群馬県",
    "埼玉県",
    "千葉県",
    "東京都",
    "神奈川県",
    "新潟県",
    "富山県",
    "石川県",
    "福井県",
    "山梨県",
    "長野県",
    "岐阜県",
    "静岡県",
    "愛知県",
    "三重県",
    "滋賀県",
    "京都府",
    "大阪府",
    "兵庫県",
    "奈良県",
    "和歌山県",
    "鳥取県",
    "島根県",
    "岡山県",
    "広島県",
    "山口県",
    "徳島県",
    "香川県",
    "愛媛県",
    "高知県",
    "福岡県",
    "佐賀県",
    "長崎県",
    "熊本県",
    "大分県",
    "宮崎県",
    "鹿児島県",
    "沖縄県",
}
# cjk-ok-end


def q(sql):
    return (
        _db.psql(["-tAc", sql], strict=True, capture_output=True)
        .stdout.decode("utf-8", "replace")
        .strip()
    )


def num(x):
    if x is None:
        return None
    m = re.search(r"-?\d+\.?\d*", str(x).replace(",", ""))
    return float(m.group()) if m else None


def ym_of(sheet):
    m = re.match(r"^(\d{4})\.(\d{1,2})$", sheet.strip())
    return f"{m.group(1)}-{int(m.group(2)):02d}-01" if m else None


COPY_SQL = "COPY public_data.meti_demand_stats(utility,year_month,municipality_code,municipality_name,demand_mwh,pv_reverse_mwh,table_source) FROM STDIN WITH (FORMAT csv)"


def workbooks(fy):
    """(table_source, file name, demand column, PV column) of the fiscal year's two held workbooks."""
    fy = int(fy)
    return [("6-1", f"6-1-{fy}.xlsx", 5, None), ("6-2", f"6-2-{fy}.xlsx", 12, 8)]


FOLDER = pathlib.Path(ROOT) / "data" / "meti_demand"


def held_years(folder=FOLDER, listing=None):
    """The fiscal years N, ascending, whose workbooks in `workbooks(N)` are all held in `folder`: the release watcher's `held` rule
    for METI (dt/ingest/release_check.py). `listing(folder)` lists the folder's files (the tests pass their own)."""
    folder = pathlib.Path(folder)
    if listing is None:
        listing = lambda f: list(f.iterdir()) if f.is_dir() else []  # noqa: E731
    names = {pathlib.Path(f).name for f in listing(folder)}
    years = {int(m.group(1)) for n in names if (m := re.fullmatch(r"6-[12]-(\d{4})\.xlsx", n))}
    return [fy for fy in sorted(years) if all(name in names for _, name, _, _ in workbooks(fy))]


def month_range(fy):
    """The first and the last year_month of fiscal year `fy`: April to March."""
    fy = int(fy)
    return f"{fy}-04-01", f"{fy + 1}-03-01"


def delete_sql(fy):
    lo, hi = month_range(fy)  # built from int(fy) alone: no text reaches the statement
    return f"DELETE FROM public_data.meti_demand_stats WHERE table_source IN ('6-1','6-2') AND year_month>='{lo}' AND year_month<='{hi}';"  # noqa: S608


def load_script(fy, csv_text):
    """The year's replacement as one psql script: the DELETE and the COPY in one transaction."""
    return f"BEGIN;\n{delete_sql(fy)}\n{COPY_SQL};\n{csv_text}\\.\nCOMMIT;\n"


def main(argv=None):
    """The load: everything this script did at import. Importing it now does none of it (Zetrach-Solution/power-grid-dt-history#979)."""
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument(
        "--fiscal-year", type=int, required=True, help="the fiscal year to load, April to March"
    )
    fy = p.parse_args(argv).fiscal_year
    lo, hi = month_range(fy)
    rows = []
    for src, fp, dem_col, pv_col in workbooks(fy):
        wb = openpyxl.load_workbook(f"{ROOT}/data/meti_demand/{fp}", read_only=True)
        for sh in wb.sheetnames:
            ym = ym_of(sh)
            if not ym or not (ym >= lo and ym <= hi):
                continue  # the year named only
            for r in wb[sh].iter_rows(values_only=True):
                if not r or len(r) <= dem_col:
                    continue
                pref = str(r[1]).strip() if r[1] else ""
                city = str(r[2]).strip() if len(r) > 2 and r[2] else ""
                if pref not in PREF or not city or "計" in city:  # cjk-ok: data
                    continue
                dem = num(r[dem_col])
                pv = num(r[pv_col]) if pv_col is not None else None
                if dem is None:
                    continue
                rows.append(
                    ("JAPAN", ym, "", f"{pref} {city}", dem, pv if pv is not None else "", src)
                )
        wb.close()
        print(f"[{src}] {fp}: {sum(1 for x in rows if x[6] == src):,} rows")
    # idempotent: the year's range only, DELETE then COPY in one transaction
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in rows:
        w.writerow(r)
    p = _db.psql(
        ["-v", "ON_ERROR_STOP=1"],
        input=load_script(fy, buf.getvalue()).encode(),
        capture_output=True,
    )
    if p.returncode:
        print("load err:", p.stderr.decode("utf-8", "replace")[:400])
        sys.exit(1)
    # check: totals by fiscal year (the guard is an unchanged row count of every other year)
    print("\n===== check =====")
    print("by table_source and fiscal year: rows / total demand GWh / total PV reverse flow GWh:")
    print(
        q("""SELECT table_source,
  'FY' || extract(year FROM year_month - interval '3 months') fy,
  count(*), round(sum(demand_mwh)/1000)::text, coalesce(round(sum(pv_reverse_mwh)/1000)::text,'-')
  FROM public_data.meti_demand_stats WHERE table_source IN ('6-1','6-2') GROUP BY 1,2 ORDER BY 1,2""")
    )


if __name__ == "__main__":
    main()
