#!/usr/bin/env python3
"""Demand reconciliation (the explorer's data tab: the front of the macro check).

Basis: the FY2024 whole year (2024-04 to 2025-03), area mean MW. The earlier method (representative weeks scaled
by 744 h, a caplf coalesce, mixed anchor months) is retired entirely: one whole-year basis removes the
conversion notes themselves.

The caliber, triangulated (TEPCO FY2024 measurements, checked 2026-07-18):
  METI 6-1 total demand (extra-high voltage included, sales end)  257,837 GWh ~ EGC all voltages 263,622 GWh
      (2.2% apart: two independent statistics corroborate each other)
  OCCTO sending end 281,142 / EGC sales end 263,622 = 1.066 (transmission and distribution losses of 6.6%,
      physically the right order)
  our sum of net 194.4 TWh / EGC (high + low voltage) 195.4 TWh = 99.5% (agrees with the v6 point estimate)
What the columns are:
  ground truth (public statistics): EGC (high + low) = demand served through distribution substations = the
      validation denominator / EGC (extra-high) = large customers supplied directly (the true source; the
      derived value is retired) / METI 6-1 total = reference (extra-high voltage included) / OCCTO = sending-end
      actuals (losses included, its own caliber)
  our estimate: sum of substation net / gross / PV (estimated_demand, fiscal_year 2024, the v5 three-way split)
  reference only: METI 6-2 PV reverse flow (TEPCO 2024-08 measured reverse flow above generation, a physical
      contradiction: the column's caliber is unexplained, so it is not compared)
"""

import json
import pathlib
import sys

# The database is reached through dt.db (the target comes from DT_DB_CONTAINER, or from DT_DSN; no default inside a frozen bundle). It used to start psql in the container itself, as the superuser, and to return 0 for a query that failed; a failing query now stops.
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
sys.path.insert(0, str(_R))
from dt import db as _db  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# cjk-ok-begin: data   (prefecture names as stored in the statistics tables' prefecture column)
PREF = {
    "HOKKAIDO": ["北海道"],
    "TOHOKU": ["青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "新潟県"],
    "TEPCO": ["茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県", "山梨県"],
    "CHUBU": ["静岡県", "愛知県", "岐阜県", "三重県", "長野県"],
    "HOKURIKU": ["富山県", "石川県", "福井県"],
    "KANSAI": ["滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県"],
    "CHUGOKU": ["鳥取県", "島根県", "岡山県", "広島県", "山口県"],
    "SHIKOKU": ["徳島県", "香川県", "愛媛県", "高知県"],
    "KYUSHU": ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県"],
    "OKINAWA": ["沖縄県"],
}
# cjk-ok-end
OCC = {
    "HOKKAIDO": 1,
    "TOHOKU": 2,
    "TEPCO": 3,
    "CHUBU": 4,
    "HOKURIKU": 5,
    "KANSAI": 6,
    "CHUGOKU": 7,
    "SHIKOKU": 8,
    "KYUSHU": 9,
    "OKINAWA": 10,
}
Y0, Y1, H = "2024-04-01", "2025-04-01", 8760.0


# The run ids the estimate is read from, bound as a whole LIKE pattern.
PUBLISHED_RUNS = "stage2_pvaware%"


def q1(sql, params=None, d="0"):
    return float(_db.text(sql, params=params) or d)


out = {
    "basis": "FY2024 whole year (2024-04 to 2025-03), area mean MW, our estimate = v5 (estimated_demand, fiscal_year 2024)",
    "areas": {},
}
for u, prefs in PREF.items():
    meti = q1(
        """SELECT coalesce(round(sum(demand_mwh)/%s),0) FROM public_data.meti_demand_stats
        WHERE table_source='6-1' AND year_month>=%s AND year_month<%s
          AND split_part(municipality_name,' ',1) = ANY(%s)""",
        [H, Y0, Y1, prefs],
    )
    pvrev = q1(
        """SELECT coalesce(round(sum(pv_reverse_mwh)/%s),0) FROM public_data.meti_demand_stats
        WHERE table_source='6-2' AND year_month>=%s AND year_month<%s
          AND split_part(municipality_name,' ',1) = ANY(%s)""",
        [H, Y0, Y1, prefs],
    )

    def egc(cls, u=u):
        return q1(
            """SELECT coalesce(round(sum(demand_gwh)*1000/%s),0) FROM public_data.area_demand_by_voltage
            WHERE utility=%s AND voltage_class = ANY(%s) AND year_month>=%s AND year_month<%s""",
            [H, u, cls, Y0, Y1],
        )

    egc_hl, egc_xh = egc(["high", "low"]), egc(["extra_high"])
    occ = q1(
        "SELECT coalesce(round(avg(demand_mw)),0) FROM public_data.occto_supply_demand WHERE area_code=%s AND ts>=%s AND ts<%s",
        [OCC[u], Y0, Y1],
    )
    occp = q1(
        "SELECT coalesce(round(avg(pv_actual_mw)),0) FROM public_data.occto_supply_demand WHERE area_code=%s AND ts>=%s AND ts<%s",
        [OCC[u], Y0, Y1],
    )
    ours = q1(
        """SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(demand_net_mw) m
        FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND utility=%s AND run_id LIKE %s
        GROUP BY station_id) t""",
        [u, PUBLISHED_RUNS],
    )
    ourg = q1(
        """SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(demand_gross_mw) m
        FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND utility=%s AND run_id LIKE %s
        GROUP BY station_id) t""",
        [u, PUBLISHED_RUNS],
    )
    ourp = q1(
        """SELECT coalesce(round(sum(m)),0) FROM (SELECT avg(pv_mw) m
        FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND utility=%s AND run_id LIKE %s
        GROUP BY station_id) t""",
        [u, PUBLISHED_RUNS],
    )
    n_est = int(
        q1(
            "SELECT count(DISTINCT station_id) FROM lab_data.estimated_demand WHERE fiscal_year = 2024 AND utility=%s",
            [u],
        )
    )
    # PV macro check, an independent consistency check: the zero-fit regional series
    #   (lab_data.pv_regional_gen, built from FIT capacity and MSM weather without area PV
    #   actuals), curtailment removed, against OCCTO's area PV. Not a blind check in the
    #   protocol's sense (decision 0004 uses "blind" only for the monthly metric), and not
    #   fully independent: the curtailment it subtracts comes from the same area
    #   supply-demand files as the reference (decision 0006). It is not pv1 (decision 0013).
    zero_fit_pv = q1(
        """SELECT coalesce(round(avg(greatest(p.pv_potential_mw - coalesce(c.pv_curtail_mw,0),0))),0)
        FROM lab_data.pv_regional_gen p
        LEFT JOIN public_data.pv_curtailment_fy2024 c ON c.utility=p.utility AND c.ts=p.ts
        WHERE p.utility=%s AND p.ts>=%s AND p.ts<%s""",
        [u, Y0, Y1],
    )
    cap = round(100 * ours / egc_hl) if egc_hl > 0 else None
    out["areas"][u] = dict(
        our_net_mw=round(ours),
        our_gross_mw=round(ourg),
        our_pv_mw=round(ourp),
        n_est=n_est,
        egc_hl_mw=round(egc_hl),
        egc_xh_mw=round(egc_xh),
        meti_total_mw=round(meti),
        occto_mw=round(occ),
        occto_pv_mw=round(occp),
        pv_rev_mw=round(pvrev),
        zero_fit_pv_mw=round(zero_fit_pv),
        pv_check_pct=(round(100 * zero_fit_pv / occp) if occp > 0 else None),
        capture_pct=cap,
        # backward compatibility (the build contract, older consumers): the gold_capture fields alias capture; corrected is always False
        gold_capture_pct=cap,
        gold_capture_corr_pct=cap,
        corrected=False,
        dist_demand_mw=round(egc_hl),
        our_net_corr_mw=round(ours),
        meti_demand_mw=round(meti),
        meti_pv_rev_mw=round(pvrev),
        occto_demand_mw=round(occ),
        coverage_gap_mw=round(egc_xh),
    )

# monthly harmonised readings (examiner_harmonize.py's output, included when present; silently left out otherwise)
try:
    import csv as _csv
    import os as _os

    _p = _os.path.join(
        _os.path.dirname(_os.path.abspath(__file__)), "out", "examiner_harmonized_fy2024.csv"
    )
    with open(_p, encoding="utf-8-sig") as _f:
        for _r in _csv.DictReader(_f):
            _u = _r["utility"]
            if _u in out["areas"]:
                out["areas"][_u].update(
                    mcv_raw=float(_r["cv_raw12"]),
                    mcv_harm=float(_r["cv_harm11"]),
                    mcv_alpha=float(_r["alpha"]),
                )
except FileNotFoundError:
    pass

if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print(
            f"{'area':9} {'our_net':>8} {'EGC_hl':>8} {'capture':>6} {'EGC_xh':>8} {'METI':>8} {'OCCTO':>8}"
        )
        for u, a in out["areas"].items():
            print(
                f"{u:9} {a['our_net_mw']:>8} {a['egc_hl_mw']:>8} {str(a['capture_pct']) + '%':>6} "
                f"{a['egc_xh_mw']:>8} {a['meti_total_mw']:>8} {a['occto_mw']:>8}"
            )
