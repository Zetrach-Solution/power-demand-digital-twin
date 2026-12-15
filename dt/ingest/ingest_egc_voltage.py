#!/usr/bin/env python3
"""Electricity sales by voltage class and utility area, from the Electricity and Gas Market Surveillance
Commission's monthly electricity trading report, loaded into public_data.area_demand_by_voltage. It is the
independent check of distribution-level demand (high voltage plus low voltage).
The block used is total electricity sales (the former regulated retailers and the new entrants already summed,
in MWh).
Usage: python ingest_egc_voltage.py <xlsx> <YYYY-MM-01>
Source: https://www.egc.meti.go.jp/info/business/report/results.html (public; no leak)"""

import pathlib
import sys

import pandas as pd

_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:  # at the filesystem root: fail, do not spin (IWA-66)
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt import db as _db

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
# cjk-ok-end
# the total-sales block (former regulated retailers plus new entrants): extra-high voltage = col 15,
# high voltage = col 16, low voltage total = col 17
COLS = {"extra_high": 15, "high": 16, "low": 17}
DELETE_MONTH_SQL = "DELETE FROM public_data.area_demand_by_voltage WHERE year_month=%s;"
SALES_MW_SQL = (
    "SELECT coalesce(sum(demand_gwh),0)*1000/%s FROM public_data.area_demand_by_voltage "
    "WHERE utility=%s AND year_month=%s"
)
OCCTO_MW_SQL = (
    "SELECT coalesce(round(avg(demand_mw)),0) FROM public_data.occto_supply_demand "
    "WHERE area_code=%s AND ts>=%s AND ts<%s::date+interval '1 month'"
)


def main():
    xlsx, ym = sys.argv[1], sys.argv[2]
    df = pd.read_excel(xlsx, sheet_name="販売電力量", header=None)  # cjk-ok: data
    rows = []
    for i in range(len(df)):
        a = str(df.iat[i, 0]).strip()
        if a in AREA:
            for cls, c in COLS.items():
                try:
                    gwh = float(df.iat[i, c]) / 1000.0  # MWh → GWh
                except Exception:
                    continue
                rows.append((AREA[a], ym, cls, round(gwh, 3)))

    # idempotent load
    def db(sql, stdin=None):
        a = ["-v", "ON_ERROR_STOP=1"]
        a += ["-c", sql] if stdin is None else ["-c", sql]
        return _db.psql(
            a, input=stdin.encode("utf-8") if stdin else None, strict=True, capture_output=True
        )

    db(_db.bind(DELETE_MONTH_SQL, [ym]))
    # cjk-ok-begin: data
    tsv = "\n".join("\t".join([u, ym, cls, str(g), "EGC電力取引の状況"]) for u, ym2, cls, g in rows)
    # cjk-ok-end
    out = _db.psql(
        [
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "COPY public_data.area_demand_by_voltage(utility,year_month,voltage_class,demand_gwh,source) FROM STDIN WITH (FORMAT text)",
        ],
        input=(tsv + "\n").encode("utf-8"),
        strict=True,
        capture_output=True,
    )
    print(
        f"loaded {len(rows)} rows ({ym}):",
        (out.stdout + out.stderr).decode("utf-8", "replace").strip().splitlines()[-1],
    )
    # monthly cross-check: mean MW of (extra-high + high + low voltage) against the OCCTO area demand
    H = 24 * 31 if ym == "2023-08-01" else 24 * 30
    print("\nmonthly cross-check (sum over voltage classes, mean MW, against OCCTO area demand):")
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

    def q(sql):
        return (
            _db.psql(["-tAc", sql], strict=True, capture_output=True)
            .stdout.decode("utf-8", "replace")
            .strip()
        )

    for u in ["HOKKAIDO", "TOHOKU", "TEPCO", "KANSAI", "KYUSHU"]:
        tot = float(q(_db.bind(SALES_MW_SQL, [H, u, ym])))
        occ = float(q(_db.bind(OCCTO_MW_SQL, [OCC[u], ym, ym[:8] + "01"])) or 0)
        print(
            f"  {u:9} sales total={tot:6.0f}MW  OCCTO demand={occ:6.0f}MW  ratio={tot / occ:.2f}"
            if occ
            else f"  {u}: no OCCTO"
        )


if __name__ == "__main__":
    main()
