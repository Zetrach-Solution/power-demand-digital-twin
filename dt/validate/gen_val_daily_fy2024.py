#!/usr/bin/env python3
"""Generate the FY2024 whole-year daily-mean series for the validation tab (explorer v5.1).

Replaces: the old output/validation/*_val_ts.json (representative weeks we/wt, some whole-year ye/yt; the
  forecast was the legacy estimate).
Generates: for every ground-truth station {yd_e, yd_t} = 365 FY2024 daily means (est = v5, truth = the
  validation table), with hourly r and APE computed again.
  mq: TEPCO = station (the official full set) / the others from truth_completeness (complete -> station, else partial).
      KYUSHU is fixed at partial throughout: its measurements are a 22 kV cut, and substation actuals are not
      published (established 2026-07-17).
  aggregate rows: for TOHOKU and HOKKAIDO the daily means of the sum over (truth stations that have an estimate)
      are added as an overall-balance row (keyed by its Japanese label, below).
Output: output/validation/val_daily_fy2024.json

Per-station scoring (masking, inclusion, measurement quality, APE, r, peaks) lives
in `dt/validate/station_scores.py`, shared with `h0_rescore.py` so that the map and
the H0 re-score cannot drift apart (IWA-67). `--out PATH` writes elsewhere, for
equivalence checks; the default output is unchanged.
"""

import argparse
import json
import pathlib
import sys

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
_R = pathlib.Path(__file__).resolve()
while not (_R / "pyproject.toml").exists():
    if _R.parent == _R:
        raise RuntimeError("repository root (pyproject.toml) not found above " + __file__)
    _R = _R.parent
from dt.engine.estimate.v6_5 import IDX, REGIONS, ROOT, norm2, qdf
from dt.validate.station_scores import iter_scored, load_completeness, load_estimate, load_truth

_ap = argparse.ArgumentParser()
_ap.add_argument("--out", default=f"{ROOT}/output/validation/val_daily_fy2024.json")
OUT = pathlib.Path(_ap.parse_args().out)
DAYS = pd.date_range("2024-04-01", periods=365, freq="D")
day_idx = ((IDX - pd.Timestamp("2024-04-01")).days).values  # hour -> day number


def daily(x):
    """8760 h -> 365 daily means (null for a day with fewer than 12 valid hours)"""
    out = []
    for d in range(365):
        m = (day_idx == d) & np.isfinite(x)
        out.append(round(float(x[m].mean()), 2) if m.sum() >= 12 else None)
    return out


_MASKED = {"rows": 0, "stations": 0}

# load the estimate for every station (station x 8760, long -> wide, one area at a time)
print("[1] loading the v5 estimate ...", flush=True)
res = {}
compmap = load_completeness()  # fixed order, IWA-139 freeze (station_scores.py)
pref = qdf(
    "SELECT utility, name, coalesce(pref,'') FROM canonical.haihen_roster", ["u", "nm", "pref"]
)
pref["key"] = pref.nm.map(norm2)
prefmap = {(r.u, r.key): r.pref for _, r in pref.iterrows()}

for U in REGIONS:
    tw = load_truth(U)  # ground truth, wide
    if tw is None:
        print(f"  {U}: no ground truth, skipped")
        continue
    ew = load_estimate(U, tw.columns, run_prefix="stage2_pvaware")
    n = 0
    agg_e = np.zeros(len(IDX))
    agg_t = np.zeros(len(IDX))
    agg_m = np.ones(len(IDX), bool)
    n_agg = 0
    # masking of physical outliers (ground truth only; the raw table is unchanged) happens inside iter_scored
    for k, e, _t0, t, m, s in iter_scored(U, tw, ew, compmap, _MASKED):
        res[f"{U}|{k}"] = dict(
            yd_e=daily(e),
            yd_t=daily(np.where(np.isfinite(t), t, np.nan)),
            r=s["r"],
            ape=s["ape"],
            mq=s["mq"],
            reg=U,
            bid=k,
            pref=prefmap.get((U, k), ""),
            em=s["em"],
            pk=s["pk"],
            pkm=s["pkm"],
            spk=s["spk"],
            wpk=s["wpk"],
            lfe=s["lfe"],
            lft=s["lft"],
        )
        n += 1
        agg_e += np.where(np.isfinite(e), e, 0)
        agg_t += np.where(np.isfinite(t), t, 0)
        agg_m &= m
        n_agg += 1
    if U in ("TOHOKU", "HOKKAIDO") and n_agg >= 10:
        ae = np.where(agg_m, agg_e, np.nan)
        at = np.where(agg_m, agg_t, np.nan)
        mm = np.isfinite(ae) & np.isfinite(at)
        r = float(np.corrcoef(ae[mm], at[mm])[0, 1]) if mm.sum() > 1000 else None
        res[f"{U}|総量収支"] = dict(  # cjk-ok: data
            yd_e=daily(ae),
            yd_t=daily(at),
            r=round(r, 3) if r else None,
            ape=round(
                abs(float(ae[mm].mean()) - float(at[mm].mean())) / float(at[mm].mean()) * 100, 1
            ),
            mq="aggregate",
            reg=U,
            bid="総量収支",  # cjk-ok: data
            pref="",
            em=round(float(ae[mm].mean()), 1),
        )
    print(
        f"  {U}: {n} stations (mq=station {sum(1 for v in res.values() if v['reg'] == U and v['mq'] == 'station')})",
        flush=True,
    )

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(res, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
mb = OUT.stat().st_size / 1e6
st = sum(1 for v in res.values() if v["mq"] == "station")
pt = sum(1 for v in res.values() if v["mq"] == "partial")
print(
    f"\n[output] {OUT.name}  {len(res)} entries (station {st} / partial {pt} / aggregate {len(res) - st - pt})  {mb:.1f}MB"
)
print(
    f"[outlier mask] physically impossible ground-truth values set to NaN: {_MASKED['rows']} hours / {_MASKED['stations']} stations (the raw table is unchanged; the estimate is not affected)"
)
