#!/usr/bin/env python3
"""v5R, the reconciled delivery layer (proposal 4, 2026-07-18): the product for use. A separate run with a separate role from
the blind v5.

Design (two products):
  v5  (stage2_pvaware_fy2024_*) = the evidence: no EGC, METI or OCCTO injected; every validation claim is made on it.
  v5R (v5r_reconciled_fy2024_*) = the product for use: each area-by-month level is aligned with EGC (high + low) after
      meter-reading reconciliation (the industry's benchmarking, reconciliation to control totals). Calling v5R's accuracy
      "validated" against EGC or METI is forbidden: once an examiner statistic enters the input, it can no longer examine.
      Confidence is inherited from v5's blind scores and the identities.
Method: factor(u,m) = EGC_hl(u,m) x multiplier beta(u) / sum v5_net(u,m).
  beta(u) is not the middle of the physical band, 1.05 (sending end = sales end x distribution losses), but the TEPCO
  calibration against truth already shown, 1.035, applied nationally.
  For the meter-reading calendar the denominator is EGC_cal(m), turned back to calendar months with alpha(u)
  (alpha from examiner_harmonized_fy2024.csv).
  The split within the area and the hourly shape stay those of v5 (the identity gross = net + PV holds: PV is unchanged and
  gross is rebuilt).
Output (design change of 2026-07-20): the factor table `lab_data.v5r_monthly_factor` (120 rows) and a **view**,
      `lab_data.estimated_demand_fy2024_v5r`.
  Before: a 9.4 GB materialised table, now retired. The reason is **consistency**, not size:
      v5R = v5 x monthly factor is a deterministic derived quantity, so a materialised copy **goes stale silently** each time
      v5 is persisted again (v5 was regenerated several times that day, so the danger was real).
      A view always agrees with v5, and the factors can be audited as text.
      Note: a full scan is computed on every read, but the decision layer reads canonical.station_features, so nothing suffers.
"""

import pathlib as _pl

_R = _pl.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
import io
import json
import pathlib
import subprocess
import sys

import pandas as pd

from dt import db as _db

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    _R = _R.parent
from dt.engine.estimate.v6_5 import REGIONS, ROOT


def q(sql):
    p = _db.psql(
        ["-A", "-F", "|", "-tc", sql],
        options="-c max_parallel_workers_per_gather=0",
        capture_output=True,
    )
    if p.returncode:
        print("ERR:", p.stderr.decode("utf-8", "replace")[:300])
        sys.exit(1)
    s = p.stdout.decode("utf-8", "replace")
    return pd.read_csv(io.StringIO(s), sep="|", header=None) if s.strip() else pd.DataFrame()


def psql(sql):
    p = _db.psql(["-tAc", sql], capture_output=True)
    if p.returncode:
        print("SQL ERR:", p.stderr.decode("utf-8", "replace")[:300])
        sys.exit(1)
    return p.stdout.decode("utf-8", "replace").strip()


BETA = 1.035  # sending end / sales end (calibrated on TEPCO truth, applied nationally; documented as v5R's explicit assumption)
MONTHS = [
    "2024-04",
    "2024-05",
    "2024-06",
    "2024-07",
    "2024-08",
    "2024-09",
    "2024-10",
    "2024-11",
    "2024-12",
    "2025-01",
    "2025-02",
    "2025-03",
]
harm = pd.read_csv(f"{ROOT}/artifacts/out/examiner_harmonized_fy2024.csv").set_index("utility")

GIT = (
    subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, cwd=ROOT)
    .stdout.decode()
    .strip()
)
TS = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")

for U in REGIONS:
    alpha = float(harm.at[U, "alpha"])
    egc = q(
        _db.bind(
            """SELECT to_char(year_month,'YYYY-MM'),
        sum(demand_gwh)*1000.0/max(extract(epoch FROM (year_month+interval '1 month')-year_month)/3600.0)
        FROM public_data.area_demand_by_voltage WHERE utility=%s AND voltage_class IN ('high','low')
        AND year_month>='2024-04-01' AND year_month<'2025-04-01' GROUP BY 1 ORDER BY 1""",
            [U],
        )
    )
    egc.columns = ["ym", "mw"]
    g = egc.set_index("ym")["mw"].reindex(MONTHS).astype(float)
    # Meter-reading month back to calendar month. Solving EGC_cal(m) ~ (EGC(m+1) - a*EGC_cal(m))/(1 - a) recursively is
    # unstable, so the forward mix is inverted in its simple form: cal(m) = (1-a)*raw(m) + a*raw(m+1) (half a month ahead)
    g_cal = g.copy()
    for i, _m in enumerate(MONTHS):
        g_cal.iloc[i] = (1 - alpha) * g.iloc[i] + alpha * (
            g.iloc[i + 1] if i + 1 < 12 else g.iloc[i]
        )
    BASE_RUN = f"stage2_pvaware_fy2024_{U.lower()}"
    est = q(
        _db.bind(
            """SELECT to_char(ts,'YYYY-MM'), sum(demand_net_mw)/count(DISTINCT ts)
        FROM lab_data.estimated_demand_fy2024 WHERE utility=%s AND run_id=%s
        GROUP BY 1 ORDER BY 1""",
            [U, BASE_RUN],
        )
    )
    est.columns = ["ym", "mw"]
    e = est.set_index("ym")["mw"].reindex(MONTHS).astype(float)
    fac = (BETA * g_cal / e).round(4)
    print(
        f"{U:9} α={alpha} factor: {fac.min():.3f}..{fac.max():.3f} (median {fac.median():.3f})",
        flush=True,
    )
    # Built in SQL in one pass (station x hour: monthly factor on net, PV unchanged, gross = net + PV rebuilt)
    RID = f"v5r_reconciled_fy2024_{U.lower()}"
    psql("""CREATE TABLE IF NOT EXISTS lab_data.v5r_monthly_factor(
        utility text NOT NULL, ym text NOT NULL, factor double precision NOT NULL,
        run_id text NOT NULL, alpha double precision, beta double precision,
        computed_at timestamptz DEFAULT now(), PRIMARY KEY (utility, ym))""")
    psql(_db.bind("DELETE FROM lab_data.v5r_monthly_factor WHERE utility=%s", [U]))
    vals = _db.sql.SQL(",").join([_db.sql.SQL("(%s,%s,%s,%s,%s,%s)")] * len(MONTHS))
    psql(
        _db.bind(
            _db.sql.SQL(
                "INSERT INTO lab_data.v5r_monthly_factor(utility,ym,factor,run_id,alpha,beta) VALUES {}"
            ).format(vals),
            [v for m in MONTHS for v in (U, m, fac[m], RID, alpha, BETA)],
        )
    )
    n = psql(_db.bind("SELECT count(*) FROM lab_data.v5r_monthly_factor WHERE utility=%s", [U]))
    # cjk-ok-begin: data   (the method, sources and warning are stored in the run register's params as written)
    params = json.dumps(
        {
            "base_run": BASE_RUN,
            "method": "区域×月 水準調和: factor=1.035×EGC_cal(高+低)/Σv5net·局内配分/時刻形状/PVはv5のまま·gross=net+PV再構成",
            "beta": BETA,
            "alpha_meter_calendar": alpha,
            "injected_sources": ["EGC販売統計(高+低·検針調和)", "OCCTO(αの推定にのみ)"],
            "WARNING": "本runはEGC/METIを入力に含む=これらでの検証claim禁止。信頼度はv5盲検成績から継承。",
        },
        ensure_ascii=False,
    )
    # cjk-ok-end
    # cjk-ok-begin: data   (the notes value is stored in the run row as written)
    psql(
        _db.bind(
            """INSERT INTO lab_data.estimation_run
        (run_id, utility, method, period_start, period_end, params, git_commit, created_by, created_at,
         is_published, notes, season, fy, engine, level_method)
      VALUES (%s,%s,'v5r_reconciled','2024-04-01','2025-03-31',%s::jsonb,
        %s,current_user,%s, false,
        '使用力産品(調和層)。証明力はv5(stage2_pvaware)を参照。','fullyear','FY2024',
        'build_v5r_reconciled.py','v5_monthly_reconciled_to_EGC_cal')
      ON CONFLICT (run_id) DO UPDATE SET params=EXCLUDED.params, git_commit=EXCLUDED.git_commit,
        created_at=EXCLUDED.created_at""",
            [RID, U, params, GIT, TS],
        )
    )
    # cjk-ok-end
    print(f"  → {RID}: {n} monthly factors registered")

# ── As a view: v5R = v5 x monthly factor (not materialised, so it cannot go stale when v5 is regenerated) ──
psql("DROP TABLE IF EXISTS lab_data.estimated_demand_fy2024_v5r")
psql("DROP VIEW IF EXISTS lab_data.estimated_demand_fy2024_v5r")
psql("""CREATE VIEW lab_data.estimated_demand_fy2024_v5r AS
SELECT f.run_id, e.utility, e.station_id, e.ts,
       round((e.demand_net_mw * f.factor)::numeric, 3)::double precision AS demand_net_mw,
       round((e.demand_net_mw * f.factor + e.pv_mw)::numeric, 3)::double precision AS demand_gross_mw,
       e.pv_mw, e.src
FROM lab_data.estimated_demand_fy2024 e
JOIN lab_data.v5r_monthly_factor f
  ON f.utility = e.utility AND f.ym = to_char(e.ts,'YYYY-MM')
WHERE e.run_id LIKE 'stage2_pvaware_fy2024_%'""")
# cjk-ok-begin: data   (the view's comment is stored in the database catalogue as written)
psql("""COMMENT ON VIEW lab_data.estimated_demand_fy2024_v5r IS
  'v5R調和交付層(使用力産品)= v5 × lab_data.v5r_monthly_factor。2026-07-20に9.4GBの実体化表から
   ビューへ変更(v5再持久化時の静かな陳腐化を構造的に排除·常にv5と整合)。
   ★EGC/METIを入力に含むため本ビューでの検証claimは禁止(信頼度はv5盲検版から継承)。'""")
# cjk-ok-end
print("  → view redefined (the materialised table is retired)")

print(
    "\n[done] v5R for every area = factor table + view (always consistent with v5, not materialised)"
)
