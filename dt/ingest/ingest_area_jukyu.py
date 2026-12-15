#!/usr/bin/env python3
"""Load each utility's area supply-and-demand record CSV (from its electricity forecast page) into
public_data.occto_supply_demand, one schema for all.
Hourly net demand (area demand) and PV generation actuals for all ten areas in one schema (P1).
The layouts differ slightly between utilities (TEPCO: a yearly area-YYYY.csv in 10 MWh units with a three-row header;
Tohoku: a monthly eria_jukyu file in MW averages with a one-row header), but all share DATE, TIME, the area demand
column and the PV actuals column. Headers are found by their words and the unit is detected, which absorbs the
differences.
Idempotent: the area_code's rows are deleted before the load. Uses no LT_true (these are published area totals: net
demand and PV actuals).
Usage: python ingest_area_jukyu.py <area_name> <csv...>   (e.g. python ingest_area_jukyu.py tepco data/_area_jukyu/tepco_area-2023.csv)"""

import csv
import io
import pathlib
import re
import sys
from datetime import datetime, timedelta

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


def parse(path):
    out = _parse_text(open(path, encoding="cp932", errors="replace").read())
    if not out:
        # Since the FY2024 guideline revision some utilities publish UTF-8 (Tokyo). Retry as UTF-8 only when cp932
        # gave no rows (no effect on the existing layouts).
        out = _parse_text(open(path, encoding="utf-8-sig", errors="replace").read())
    return out


def _parse_text(raw):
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
        return []
    hdr = rows[hi]
    joined = _merge_headers(rows, hi)
    dem = _find_demand_col(joined)
    pv = _find_pv_col(joined)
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
        pvv = ""
        if pv is not None and pv < len(r):
            s = str(r[pv]).replace(",", "").strip()
            if s not in _NULLS:
                try:
                    pvv = f"{float(s) * mult:.1f}"
                except Exception:
                    pvv = ""
        out.append((ts, f"{dm:.1f}", pvv))
    # The Kyushu layout (slot-end labels) shifts back one slot to the slot start, matching the other utilities
    if has_end_label and len(out) >= 2:
        step = min(
            (b[0] - a[0] for a, b in zip(out, out[1:], strict=False) if b[0] > a[0]),
            default=timedelta(minutes=30),
        )
        out = [(ts - step, dm, pvv) for ts, dm, pvv in out]
    return [(ts.strftime("%Y-%m-%d %H:%M:%S"), dm, pvv) for ts, dm, pvv in out]


DELETE_AREA_SQL = "DELETE FROM public_data.occto_supply_demand WHERE area_code=%s;"


def db(sql, stdin=None):
    a = ["-v", "ON_ERROR_STOP=1", "-c", sql]
    if stdin is None:
        a = a[:-2] + ["-c", sql]
    p = _db.psql(
        a, input=stdin.encode("utf-8") if stdin else None, strict=True, capture_output=True
    )
    return (p.stdout + p.stderr).decode("utf-8", "replace")


if __name__ == "__main__":
    name = sys.argv[1].lower()
    files = sys.argv[2:]
    # The utilities' area files carry no redistribution right, so Git tracks none of them (data/_area_jukyu/ sits in the private data
    # root). Stop before the DELETE below when a named file is absent, and name each one.
    missing = [f for f in files if not pathlib.Path(f).exists()]
    if not files or missing:
        sys.exit(
            "[input] "
            + (
                f"required input missing: {', '.join(missing)}; restore the private data root with "
                "python governance/data_manifest.py --restore-private"
                if missing
                else "name the area and at least one CSV file"
            )
        )
    ac = AREA[name]
    allrows = []
    for f in files:
        allrows += parse(f)
    # drop duplicate timestamps (the last one wins)
    seen = {}
    for ts, dm, pv in allrows:
        seen[ts] = (ts, dm, pv)
    rows = list(seen.values())
    db(_db.bind(DELETE_AREA_SQL, [ac]))
    tsv = "\n".join("\t".join([str(ac), ts, dm, (pv if pv else r"\N")]) for ts, dm, pv in rows)
    out = _db.psql(
        [
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "COPY public_data.occto_supply_demand(area_code,ts,demand_mw,pv_actual_mw) FROM STDIN WITH (FORMAT text, NULL '\\N')",
        ],
        input=(tsv + "\n").encode("utf-8"),
        strict=True,
        capture_output=True,
    )
    msg = (out.stdout + out.stderr).decode("utf-8", "replace").strip()
    n_pv = sum(1 for _, _, pv in rows if pv)
    print(
        f"{name}(area {ac}): {len(rows)} rows loaded (PV not null {n_pv}) {msg.splitlines()[-1] if msg else ''}"
    )
