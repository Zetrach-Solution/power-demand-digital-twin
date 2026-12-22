"""Accuracy in the calibration area (manuscript Section "Evaluation design").

Population. The published transformer flows of the Tokyo area are matched to the estimated
substations by name. A series is accepted as the load of a distribution substation if it has at
least 3,000 hours, an annual mean of at least 0.5 MW, and an annual mean that does not exceed the
substation's transformer capacity.

Evaluation hours H_i exclude reverse-flow episodes: every hour with metered load <= 0 together with
the five hours on either side of it.

Metrics per substation, over H_i:
  hourly error rate   median over hours of |x - y| / y
  monthly error rate  the same on the monthly means (median over the months)
  annual error rate   relative error of the annual mean
  peak error rate     |Q99(x) - Q99(y)| / Q99(y)
  hourly, annual and peak absolute errors (MW), and the Pearson correlation of the hourly series.
Each metric is summarized by its load-weighted median, weights = metered annual mean.
"""
from __future__ import annotations

import json
import pathlib

import numpy as np
import pandas as pd

from .config import CALIBRATION_AREA
from .truth import Truth

EPISODE_HOURS = 5
MIN_HOURS = 3000
MIN_MEAN_MW = 0.5
PEAK_QUANTILE = 99

METRICS = [("hourly_error_rate_pct", "Hourly error rate (%)"),
           ("monthly_error_rate_pct", "Monthly error rate (%)"),
           ("annual_error_rate_pct", "Annual error rate (%)"),
           ("peak_error_rate_pct", "Peak error rate (%)"),
           ("hourly_absolute_error_mw", "Hourly absolute error (MW)"),
           ("annual_absolute_error_mw", "Annual absolute error (MW)"),
           ("peak_absolute_error_mw", "Peak absolute error (MW)"),
           ("correlation", "Correlation")]


def weighted_median(v: np.ndarray, w: np.ndarray) -> float:
    """The value at which the cumulative weight of the sorted values first reaches half the total."""
    ok = np.isfinite(v)
    v, w = np.asarray(v)[ok], np.asarray(w, float)[ok]
    o = np.argsort(v, kind="mergesort")
    cw = np.cumsum(w[o])
    return float(v[o][np.searchsorted(cw, 0.5 * cw[-1])])


def evaluation_hours(y: np.ndarray) -> np.ndarray:
    """Hours x substations: True where the hour counts (metered > 0 and outside an episode)."""
    valid = np.isfinite(y)
    nonpos = valid & (y <= 0.0)
    near = nonpos.copy()
    for s in range(1, EPISODE_HOURS + 1):
        near[s:, :] |= nonpos[:-s, :]
        near[:-s, :] |= nonpos[s:, :]
    return valid & (y > 0.0) & ~near


def _rate(x, y, period):
    d = pd.DataFrame(dict(p=period, x=x, y=y)).groupby("p", sort=True).mean()
    xp, yp = d.x.to_numpy(float), d.y.to_numpy(float)
    a = np.abs(xp - yp)
    pos = yp > 0
    return (100.0 * float(np.median(a[pos] / yp[pos])) if pos.any() else np.nan,
            float(np.median(a)) if len(a) else np.nan)


def substation_metrics(x: np.ndarray, y: np.ndarray, keep: np.ndarray,
                       grid: pd.DatetimeIndex) -> dict:
    month = grid.strftime("%Y-%m").to_numpy()
    xs, ys = x[keep], y[keep]
    out = {}
    out["hourly_error_rate_pct"], out["hourly_absolute_error_mw"] = _rate(xs, ys, np.arange(len(xs)))
    out["monthly_error_rate_pct"], _ = _rate(xs, ys, month[keep])
    out["annual_error_rate_pct"], out["annual_absolute_error_mw"] = _rate(xs, ys,
                                                                         np.zeros(len(xs), int))
    if len(ys) >= MIN_HOURS and ys.max() > 0:
        qy, qx = np.percentile(ys, PEAK_QUANTILE), np.percentile(xs, PEAK_QUANTILE)
        out["peak_error_rate_pct"] = 100.0 * abs(qx - qy) / max(qy, 1e-9)
        out["peak_absolute_error_mw"] = abs(qx - qy)
        out["correlation"] = (float(np.corrcoef(ys, xs)[0, 1])
                              if ys.std() > 0 and xs.std() > 0 else np.nan)
    else:
        out["peak_error_rate_pct"] = out["peak_absolute_error_mw"] = out["correlation"] = np.nan
    return out


def population(T: Truth, estimate: pd.DataFrame, substations: pd.DataFrame):
    """The metered substations and their hourly truth and estimate (hours of the truth's year x
    substations)."""
    keys = sorted(substations.substation)
    Y = T.hourly(keys)
    X = estimate.pivot(index="hour", columns="substation", values="net_load_mw").reindex(
        index=T.hours, columns=keys).to_numpy(float)
    cap = substations.set_index("substation").capacity_mw.reindex(keys).to_numpy(float)
    rows, dropped = [], []
    for j, k in enumerate(keys):
        m = np.isfinite(Y[:, j]) & np.isfinite(X[:, j])
        if m.sum() < MIN_HOURS or np.nanmean(Y[m, j]) < MIN_MEAN_MW:
            continue
        mt = float(np.mean(Y[m, j]))
        (dropped if mt > cap[j] else rows).append(dict(substation=k, column=j, metered_mw=mt,
                                                       capacity_mw=cap[j]))
    return pd.DataFrame(rows), pd.DataFrame(dropped), X, Y, keys


def evaluate(estimate_dir: pathlib.Path, truth_dir: pathlib.Path) -> dict:
    T = Truth(truth_dir)
    est = pd.read_parquet(estimate_dir / f"hourly_{CALIBRATION_AREA}.parquet")
    subs = pd.read_csv(estimate_dir / "substations.csv")
    subs = subs[subs.utility == CALIBRATION_AREA]
    pop, dropped, X, Y, keys = population(T, est, subs)
    cols = pop.column.to_numpy()
    X, Y = X[:, cols], Y[:, cols]
    keep = evaluation_hours(Y)
    klass = subs.set_index("substation").klass.reindex(pop.substation).to_numpy()
    rows = [dict(substation=k, klass=int(klass[j]), metered_mw=pop.metered_mw.iloc[j],
                 **substation_metrics(X[:, j], Y[:, j], keep[:, j], T.hours))
            for j, k in enumerate(pop.substation)]
    per = pd.DataFrame(rows)
    w = per.metered_mw.to_numpy()
    summary = {"substations": int(len(per)), "series_dropped_over_capacity": int(len(dropped)),
               "all": {m: weighted_median(per[m].to_numpy(), w) for m, _ in METRICS}}
    for c in (1, 2):
        s = per[per.klass == c]
        summary[f"class{c}"] = {"substations": int(len(s)),
                                **{m: weighted_median(s[m].to_numpy(), s.metered_mw.to_numpy())
                                   for m, _ in METRICS}}
    return dict(summary=summary, per_substation=per, dropped=dropped)


def main(estimate_dir, truth_dir):
    r = evaluate(pathlib.Path(estimate_dir), pathlib.Path(truth_dir))
    r["per_substation"].to_csv(pathlib.Path(estimate_dir) / "evaluation_substations.csv",
                               index=False, encoding="utf-8")
    (pathlib.Path(estimate_dir) / "evaluation.json").write_text(
        json.dumps(r["summary"], indent=1), encoding="utf-8")
    s = r["summary"]
    print(f"Calibration area: {s['substations']} metered substations "
          f"({s['series_dropped_over_capacity']} series above capacity removed); "
          f"load-weighted medians, reverse-flow episodes removed")
    for m, label in METRICS:
        print(f"  {label:28} {s['all'][m]:8.3f}   Class 1 ({s['class1']['substations']}) "
              f"{s['class1'][m]:8.3f}   Class 2 ({s['class2']['substations']}) {s['class2'][m]:8.3f}")
    return r
