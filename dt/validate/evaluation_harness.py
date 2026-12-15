"""The evaluation harness: an hourly estimate's eight KPIs against measured truth, the same code for every engine (#1100).

The project lead's ruling of #1100: the estimate is judged on the eight accuracy KPIs, and CV-RMSE is retired as a KPI. Every engine, a
reconstruction engine, a blackbox model or a forecaster, is scored by this module and nothing else, so a challenger and the champion differ only in
their estimate. The definitions are those of the reference evaluator (its section "Evaluation design"); `tests/unit/test_evaluation_harness.py`
holds them to it to 1e-12 on its own data.

Inputs. `estimate` and `truth` are wide frames, hours x substations in MW, on a contiguous hourly DatetimeIndex (the truth's index is the calendar;
the estimate is aligned to it). `capacity` is the transformer capacity in MW indexed by substation; its index is the candidate population. Matching
the truth's series to the engine's stations (names, banks, bridge keys) is the caller's work and happens before this module: the harness scores
frames, it reads no database and no file.

Population. A candidate is scored when truth and estimate are both finite on at least MIN_HOURS hours and the truth's mean over those hours, its
metered mean, is at least MIN_MEAN_MW. A candidate whose metered mean exceeds its capacity is not a distribution substation's load and is
reported as dropped. A missing capacity (NaN) drops nothing, as in the reference evaluator, where the comparison is false on NaN.

Evaluation hours. Reverse-flow episodes are removed: every hour with metered flow <= 0, and the EPISODE_HOURS hours on either side of it. Hours
with no truth do not count.

The eight KPIs, per substation over its evaluation hours (x estimate, y truth):
  hourly_error_rate_pct      median over hours of |x - y| / y, in percent
  monthly_error_rate_pct     the same on the monthly means (median over the months)
  annual_error_rate_pct      |mean(x) - mean(y)| / mean(y), in percent
  peak_error_rate_pct        |Q99(x) - Q99(y)| / Q99(y), in percent
  hourly_absolute_error_mw   median over hours of |x - y|
  annual_absolute_error_mw   |mean(x) - mean(y)|
  peak_absolute_error_mw     |Q99(x) - Q99(y)|
  correlation                Pearson correlation of the hourly series
The peak and correlation need at least MIN_HOURS evaluation hours. Each KPI is summarised over the substations by its load-weighted median,
weights = metered mean.

The entry point, which returns the eight values and n (`substations`, the scored population):

    from dt.validate import evaluation_harness as H
    result = H.score(estimate, truth, capacity)            # result["all"]["hourly_error_rate_pct"], result["substations"], result["per_substation"]

This module does not import MLflow and runs without it. Logging the result to an MLflow run, and the optional custom metrics of MLflow's
classic evaluation API, are in `dt/validate/evaluation_mlflow.py`.

Truth is read here to score only; nothing in this module feeds an estimate.
"""

import numpy as np
import pandas as pd

# hours with both series finite; also the evaluation hours the peak and correlation need
MIN_HOURS = 3000
MIN_MEAN_MW = 0.5  # metered mean below which a series is not scored
EPISODE_HOURS = 5  # hours removed on either side of a reverse-flow hour
PEAK_QUANTILE = 99  # the peak is this percentile of the hourly series

# (name, label, greater is better), in the reference evaluator's order
KPIS = (
    ("hourly_error_rate_pct", "Hourly error rate (%)", False),
    ("monthly_error_rate_pct", "Monthly error rate (%)", False),
    ("annual_error_rate_pct", "Annual error rate (%)", False),
    ("peak_error_rate_pct", "Peak error rate (%)", False),
    ("hourly_absolute_error_mw", "Hourly absolute error (MW)", False),
    ("annual_absolute_error_mw", "Annual absolute error (MW)", False),
    ("peak_absolute_error_mw", "Peak absolute error (MW)", False),
    ("correlation", "Correlation", True),
)
NAMES = tuple(name for name, _, _ in KPIS)


def weighted_median(values, weights):
    """The value at which the cumulative weight of the sorted values first reaches half the total. NaN values are left out; NaN when none is left."""
    v = np.asarray(values, float)
    ok = np.isfinite(v)
    v, w = v[ok], np.asarray(weights, float)[ok]
    if not len(v):
        return float("nan")
    o = np.argsort(v, kind="mergesort")
    cw = np.cumsum(w[o])
    return float(v[o][np.searchsorted(cw, 0.5 * cw[-1])])


def evaluation_hours(y):
    """Hours x substations, True where an hour counts: metered > 0 and outside every reverse-flow episode."""
    y = np.asarray(y, float)
    valid = np.isfinite(y)
    nonpos = valid & (y <= 0.0)
    near = nonpos.copy()
    for s in range(1, EPISODE_HOURS + 1):
        near[s:] |= nonpos[:-s]
        near[:-s] |= nonpos[s:]
    return valid & (y > 0.0) & ~near


def _period_errors(x, y, period):
    """(median relative error in percent, median absolute error) over the periods' means. A NaN estimate hour is left out of its period's mean.
    The means are pandas' grouped means, as in the reference evaluator: their compensated sum is what holds the results to its own within 1e-12."""
    d = pd.DataFrame(dict(p=period, x=x, y=y)).groupby("p", sort=True).mean()
    return _errors(d.x.to_numpy(float), d.y.to_numpy(float))


def _errors(xm, ym):
    a = np.abs(xm - ym)
    pos = ym > 0
    return (
        100.0 * float(np.median(a[pos] / ym[pos])) if pos.any() else float("nan"),
        float(np.median(a)) if len(a) else float("nan"),
    )


def substation_kpis(x, y, keep, month):
    """The eight KPIs of one substation: x and y its hourly estimate and truth, keep its evaluation hours, month a label per hour."""
    xs, ys = np.asarray(x, float)[keep], np.asarray(y, float)[keep]
    out = {}
    out["hourly_error_rate_pct"], out["hourly_absolute_error_mw"] = _errors(xs, ys)
    out["monthly_error_rate_pct"], _ = _period_errors(xs, ys, np.asarray(month)[keep])
    out["annual_error_rate_pct"], out["annual_absolute_error_mw"] = _period_errors(
        xs, ys, np.zeros(len(xs), int)
    )
    if len(ys) >= MIN_HOURS and ys.max() > 0:
        qy, qx = np.percentile(ys, PEAK_QUANTILE), np.percentile(xs, PEAK_QUANTILE)
        out["peak_error_rate_pct"] = 100.0 * abs(qx - qy) / max(qy, 1e-9)
        out["peak_absolute_error_mw"] = abs(qx - qy)
        out["correlation"] = (
            float(np.corrcoef(ys, xs)[0, 1]) if ys.std() > 0 and xs.std() > 0 else float("nan")
        )
    else:
        out["peak_error_rate_pct"] = out["peak_absolute_error_mw"] = out["correlation"] = float(
            "nan"
        )
    return {name: out[name] for name in NAMES}


def calendar(truth):
    """The truth's index, refused unless it is a contiguous hourly DatetimeIndex."""
    hours = truth.index
    if not isinstance(hours, pd.DatetimeIndex) or (
        len(hours) > 1 and not (hours[1:] - hours[:-1] == pd.Timedelta(hours=1)).all()
    ):
        raise ValueError(
            "truth needs a contiguous hourly DatetimeIndex: the reverse-flow window counts hours by position"
        )
    return hours


def per_substation(estimate, truth, capacity):
    """(scored, dropped): one row per scored substation with its metered mean, capacity, evaluation hours and eight KPIs; and the candidates
    dropped because their metered mean exceeds their capacity. Substations are in sorted key order."""
    hours = calendar(truth)
    if capacity.index.has_duplicates:
        raise ValueError("capacity holds a substation more than once")
    keys = sorted(capacity.index)
    X = estimate.reindex(index=hours, columns=keys).to_numpy(float)
    Y = truth.reindex(columns=keys).to_numpy(float)
    cap = capacity.reindex(keys).to_numpy(float)
    rows: list[tuple] = []
    over: list[tuple] = []
    for j, k in enumerate(keys):
        m = np.isfinite(Y[:, j]) & np.isfinite(X[:, j])
        if m.sum() < MIN_HOURS:
            continue
        mt = float(np.mean(Y[m, j]))
        if mt < MIN_MEAN_MW:
            continue
        (over if mt > cap[j] else rows).append((j, k, mt, cap[j]))
    month = (hours.year * 100 + hours.month).to_numpy()
    cols = [j for j, _, _, _ in rows]
    keep = evaluation_hours(Y[:, cols])
    scored = pd.DataFrame(
        [
            dict(
                substation=k,
                metered_mw=mt,
                capacity_mw=c,
                evaluation_hours=int(keep[:, i].sum()),
                **substation_kpis(X[:, j], Y[:, j], keep[:, i], month),
            )
            for i, (j, k, mt, c) in enumerate(rows)
        ],
        columns=["substation", "metered_mw", "capacity_mw", "evaluation_hours", *NAMES],
    )
    dropped = pd.DataFrame(
        [dict(substation=k, metered_mw=mt, capacity_mw=c) for _, k, mt, c in over],
        columns=["substation", "metered_mw", "capacity_mw"],
    )
    return scored, dropped


def summarise(scored):
    """{KPI name: load-weighted median} over the rows of `scored`."""
    w = scored["metered_mw"].to_numpy(float)
    return {name: weighted_median(scored[name].to_numpy(float), w) for name in NAMES}


def score(estimate, truth, capacity, strata=None):
    """The harness's result: {substations, series_dropped_over_capacity, all: {KPI: value}, <stratum>: {substations, KPI: value}, ...,
    per_substation, dropped}. `strata`, optional, maps a substation to a label (for example its class); each label gets its own summary."""
    scored, dropped = per_substation(estimate, truth, capacity)
    out = {
        "substations": int(len(scored)),
        "series_dropped_over_capacity": int(len(dropped)),
        "all": summarise(scored),
    }
    if strata is not None:
        labels = scored["substation"].map(strata)
        scored = scored.assign(stratum=labels)
        for label in sorted(labels.dropna().unique()):
            s = scored[labels == label]
            out[label] = {"substations": int(len(s)), **summarise(s)}
    out["per_substation"] = scored
    out["dropped"] = dropped
    return out


def _kpi(name):
    def kpi(estimate, truth, capacity):
        return score(estimate, truth, capacity)["all"][name]

    kpi.__name__ = kpi.__qualname__ = name
    kpi.__doc__ = f"{dict((n, label) for n, label, _ in KPIS)[name]}: its load-weighted median over the scored substations."
    return kpi


hourly_error_rate_pct = _kpi("hourly_error_rate_pct")
monthly_error_rate_pct = _kpi("monthly_error_rate_pct")
annual_error_rate_pct = _kpi("annual_error_rate_pct")
peak_error_rate_pct = _kpi("peak_error_rate_pct")
hourly_absolute_error_mw = _kpi("hourly_absolute_error_mw")
annual_absolute_error_mw = _kpi("annual_absolute_error_mw")
peak_absolute_error_mw = _kpi("peak_absolute_error_mw")
correlation = _kpi("correlation")
