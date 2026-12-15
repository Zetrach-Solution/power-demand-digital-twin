#!/usr/bin/env python3
"""Area capture on a representative month against METI 6-1: a read-only report.

This module once wrote lab_data.estimation_run.t2_capture_pct. That column is what
dt/publish/gen_key_numbers.py publishes as `capture_fy2024` in docs/key_numbers.json.
It no longer writes anything, and it refuses if asked to (SharedFieldWriteRefused).

Why. The published capture has one producer: dt/validate/coverage_reconcile.py,
written onto the published runs by dt/validate/publish_capture.py and read by
gen_key_numbers.py. Its basis is FY2024 annual: estimated net over the published
stage2_pvaware runs (lab_data.estimated_demand, fiscal_year 2024) divided by EGC high- plus
low-voltage sales (public_data.area_demand_by_voltage). This module's basis differs
on every axis:
  numerator    the mean over every hour of lab_data.estimated_demand, the older table;
  denominator  METI 6-1 area demand (public_data.meti_demand_stats, which includes
               extra-high-voltage customers) for one representative month
               (2024-08; 2025-02 for Hokkaido);
  target rows  every run of the area whose id does not end in _winter, published runs
               included.
Run as it was, it overwrote the published runs' values with figures on that other
basis, and the next key_numbers regeneration would have published them. Found in
the validator's facts check on Zetrach-Solution/power-grid-dt-history#383 (2026-10-19).

What it still does: print the representative-month ratio per area, for comparison
only. That figure is not `capture_fy2024` and must not be quoted as it.
"""

import csv
import sys

import numpy as np
import pandas as pd

from dt import db as _db  # noqa: E402

# The column the published capture lives in, and its one producer.
SHARED_FIELD = "lab_data.estimation_run.t2_capture_pct"
PUBLISHED_BASIS = (
    "FY2024 annual, published stage2_pvaware runs over EGC high+low sales "
    "(dt/validate/coverage_reconcile.py via dt/validate/publish_capture.py)"
)
THIS_BASIS = (
    "representative month (2024-08; Hokkaido 2025-02), lab_data.estimated_demand "
    "over METI 6-1 area demand"
)


class SharedFieldWriteRefused(RuntimeError):
    """Raised before any database access when asked to write the published capture column."""


def refuse_write():
    raise SharedFieldWriteRefused(
        f"t2_capture writes nothing. {SHARED_FIELD} is published as capture_fy2024 and has one "
        f"producer: {PUBLISHED_BASIS}. This module's basis is {THIS_BASIS}, which differs. "
        "Refresh the column with dt/validate/publish_capture.py, not with this module."
    )


# Area demand source: METI 6-1 (net area demand) by prefecture, summed to each area.
# One month per area stands in for the representative week (see the docstring).
# The prefecture names are matched against municipality_name in the table.
# cjk-ok-begin: data
AREA_PREFS = {
    "HOKKAIDO": ["北海道"],
    "TOHOKU": ["青森", "岩手", "宮城", "秋田", "山形", "福島", "新潟"],
    "TEPCO": ["東京", "神奈川", "埼玉", "千葉", "茨城", "栃木", "群馬", "山梨"],
    "CHUBU": ["愛知", "岐阜", "三重", "長野", "静岡"],
    "HOKURIKU": ["富山", "石川", "福井"],
    "KANSAI": ["大阪", "京都", "兵庫", "奈良", "和歌山", "滋賀"],
    "CHUGOKU": ["鳥取", "島根", "岡山", "広島", "山口"],
    "SHIKOKU": ["徳島", "香川", "愛媛", "高知"],
    "KYUSHU": ["福岡", "佐賀", "長崎", "熊本", "大分", "宮崎", "鹿児島"],
    "OKINAWA": ["沖縄"],
}
# cjk-ok-end
AREA_SOURCES = {
    U: dict(
        kind="meti_area", prefs=p, month=("2025-02-01" if U == "HOKKAIDO" else "2024-08-01")
    )  # FY2024 throughout: Hokkaido uses winter (2025-02), every other area summer (2024-08)
    for U, p in AREA_PREFS.items()
}
# Tohoku only: an example that keeps the electricity forecast page CSV (exact, measured) for cross-checking:
DENKI = {
    "TOHOKU": dict(
        kind="denki_csv", path="data/tohoku/raw/eria_jukyu_202408.csv", week="2024-08-01"
    )
}


WINTER_RUNS = "%\\_winter"  # the LIKE pattern of a winter run id: ends in a literal `_winter`


def psql(s):
    """psql -c with the statement `s`, already bound (dt.db.bind)."""
    p = _db.psql(["-tA", "-F", "|", "-c", s], capture_output=True)
    return p.stdout.decode("utf-8", "replace")


def est_mean(utility):
    """Hourly mean of the summed distribution-substation estimate (the main run, i.e. not _winter) [MW].
    Hokkaido's main run is a winter one, so no season condition is applied: only the run_id suffix decides.
    Note: in areas with directed flows, transit stations carry part of the flow passing downstream, so a
    small, dense area with full coverage (Okinawa, Chugoku) can reach about 100% (the upper side).
    Keeping only terminal stations by motif was possible, but a motif means something different in each
    area and would over-correct (every TEPCO 6.6 kV station is terminal, yet its motif classes are another
    system). So the sum over all stations is taken, and above 100% is read as full coverage plus a small
    double count."""
    q = (
        "SELECT avg(s) FROM (SELECT ts, sum(demand_mw) s FROM lab_data.estimated_demand "
        "WHERE utility=%s AND run_id NOT LIKE %s GROUP BY ts) t"
    )
    v = psql(_db.bind(q, [utility, WINTER_RUNS])).strip()
    return float(v) if v else None


def area_mean_denki(path, week):
    """Electricity forecast page CSV -> mean area demand over the representative week [MW].
    The standard layout (DATE / TIME / area demand columns)."""
    with open(path, encoding="cp932", errors="replace") as f:
        rows = list(csv.reader(f))
    # cjk-ok-begin: data
    hi = next((i for i, r in enumerate(rows) if any("エリア需要" in str(c) for c in r)), None)
    # cjk-ok-end
    if hi is None:
        return None
    hdr = rows[hi]
    # cjk-ok-begin: data
    di = next((i for i, h in enumerate(hdr) if "DATE" in str(h).upper() or "日" in str(h)), 0)
    ti = next((i for i, h in enumerate(hdr) if "TIME" in str(h).upper() or "時" in str(h)), 1)
    ai = next((i for i, h in enumerate(hdr) if "エリア需要" in str(h)), None)
    # cjk-ok-end
    W0 = pd.Timestamp(week)
    W1 = W0 + pd.Timedelta(days=7)
    vals = []
    for r in rows[hi + 1 :]:
        if len(r) <= ai or not str(r[di]).strip():
            continue
        try:
            ts = pd.Timestamp(f"{r[di]} {r[ti]}")
        except Exception:
            continue
        if W0 <= ts < W1:
            try:
                vals.append(float(str(r[ai]).replace(",", "")))
            except Exception:
                pass
    return float(np.mean(vals)) if vals else None


def area_mean_occto(area_code, week):
    W0 = pd.Timestamp(week)
    q = "SELECT avg(area_demand_mwh) FROM raw_data.occto_area_demand WHERE area_code=%s AND ts>=%s AND ts<%s"
    v = psql(
        _db.bind(q, [area_code, str(W0.date()), str((W0 + pd.Timedelta(days=7)).date())])
    ).strip()
    return float(v) if v else None


def area_mean_meti(prefs, month):
    """meti_demand_stats (table_source 6-1, net area demand) summed over the prefectures -> monthly mean MW."""
    days = pd.Timestamp(month).days_in_month
    like = _db.sql.SQL(" OR ").join([_db.sql.SQL("municipality_name LIKE %s")] * len(prefs))
    q = _db.sql.SQL(
        "SELECT sum(demand_mwh) FROM public_data.meti_demand_stats "
        "WHERE table_source='6-1' AND year_month=DATE %s AND ({})"
    ).format(like)
    v = psql(_db.bind(q, [month, *(p + "%" for p in prefs)])).strip()
    return float(v) / (days * 24) if v else None


def main(argv=None):
    """Print the representative-month ratio per area. `--write` is refused before any
    database access; nothing else in this module writes."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--write" in argv:
        refuse_write()
    only = [a for a in argv if not a.startswith("-")] or list(AREA_SOURCES)
    print(f"basis: {THIS_BASIS}. Not capture_fy2024; {SHARED_FIELD} is not written.")
    for U in only:
        cfg = AREA_SOURCES[U]
        est = est_mean(U)
        if cfg["kind"] == "denki_csv":
            area = area_mean_denki(cfg["path"], cfg["week"])
        elif cfg["kind"] == "meti_area":
            area = area_mean_meti(cfg["prefs"], cfg["month"])
        else:
            area = area_mean_occto(cfg["area_code"], cfg["week"])
        if not est or not area:
            print(f"{U}: cannot compute (est={est}, area={area})")
            continue
        cap = round(100 * est / area)
        print(f"{U}: estimate sum {est:.0f} MW / area demand {area:.0f} MW -> {cap}% (not written)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
