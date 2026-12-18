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

Intervals and strata (decision 0080 point 4, #1146). Each figure carries a percentile bootstrap confidence interval over stations
(`bootstrap`: stations resampled with replacement, the load-weighted median recomputed), and is reported per stratum as well as pooled:

    report = H.report(estimate, truth, capacity, strata=layer)   # report["figures"]["all"]["hourly_error_rate_pct_ci_low"], ...

`report["figures"]` holds `all`, each label of `strata` (the caller's map, for example the measurement layer), the capacity terciles
`capacity_t1` (smallest) to `capacity_t3`, and the seasons `season_spring` to `season_winter`. The area is a call of its own, one per area.
A season's figures are the eight KPIs recomputed over that season's evaluation hours, on the full year's population and weights; the
peak and correlation then need the share of MIN_HOURS that the season's share of the calendar gives (`per_substation`'s `within`).

The hours of measured net flow below zero, which the evaluation hours leave out, are scored as a group of their own, `net_flow_below_zero`
(#1291, the glossary's "net-flow-below-zero hours (scoring)"): each station's hours with finite truth strictly below zero, on the full year's
population and weights (`per_substation`'s `below_zero`). Only BELOW_ZERO_KPIS are defined there; the other six are NaN. The group holds the
stations with at least one such hour, and its figures carry `station_hours` beside `substations`. It is always reported, empty or not.

This module does not import MLflow and runs without it. Logging the result to an MLflow run, and the optional custom metrics of MLflow's
classic evaluation API, are in `dt/validate/evaluation_mlflow.py`.

Truth is read here to score only; nothing in this module feeds an estimate.
"""

import math

import numpy as np
import pandas as pd
from scipy import stats

# hours with both series finite; also the evaluation hours the peak and correlation need
MIN_HOURS = 3000
MIN_MEAN_MW = 0.5  # metered mean below which a series is not scored
EPISODE_HOURS = 5  # hours removed on either side of a reverse-flow hour
PEAK_QUANTILE = 99  # the peak is this percentile of the hourly series

# the station bootstrap of decision 0080 point 4: resamples, two-sided confidence level, and the seed that makes an interval reproducible
N_RESAMPLES = 2000
CONFIDENCE = 0.95
SEED = 1146

# the seasons of decision 0080 point 4: meteorological seasons, whose middle months are the glossary's seasonal sample days
SEASONS = {
    "spring": (3, 4, 5),
    "summer": (6, 7, 8),
    "autumn": (9, 10, 11),
    "winter": (12, 1, 2),
}
TERCILES = ("capacity_t1", "capacity_t2", "capacity_t3")  # smallest capacity first
# the group of the hours of measured net flow below zero (#1291), and the KPIs defined over them
BELOW_ZERO = "net_flow_below_zero"
BELOW_ZERO_KPIS = ("hourly_absolute_error_mw", "annual_absolute_error_mw")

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


def substation_kpis(x, y, keep, month, min_hours=MIN_HOURS):
    """The eight KPIs of one substation: x and y its hourly estimate and truth, keep its evaluation hours, month a label per hour. The peak
    and correlation need min_hours evaluation hours."""
    xs, ys = np.asarray(x, float)[keep], np.asarray(y, float)[keep]
    out = {}
    out["hourly_error_rate_pct"], out["hourly_absolute_error_mw"] = _errors(xs, ys)
    out["monthly_error_rate_pct"], _ = _period_errors(xs, ys, np.asarray(month)[keep])
    out["annual_error_rate_pct"], out["annual_absolute_error_mw"] = _period_errors(
        xs, ys, np.zeros(len(xs), int)
    )
    if len(ys) and len(ys) >= min_hours and ys.max() > 0:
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


def per_substation(estimate, truth, capacity, within=None, below_zero=False):
    """(scored, dropped): one row per scored substation with its metered mean, capacity, evaluation hours and eight KPIs; and the candidates
    dropped because their metered mean exceeds their capacity. Substations are in sorted key order.

    `within`, optional, is a boolean per hour of the calendar (a season): the KPIs are computed over the evaluation hours inside it, after
    the reverse-flow window has run over the whole calendar. The population and the metered mean stay the whole calendar's, and the peak
    and correlation need MIN_HOURS scaled by the share of the calendar inside `within`, rounded up.

    `below_zero`: the hours scored are those of finite truth below zero (inside `within`, if given) instead of the evaluation hours, and
    only BELOW_ZERO_KPIS are computed; the other six are NaN."""
    hours = calendar(truth)
    min_hours = MIN_HOURS
    if within is not None:
        within = np.asarray(within, bool)
        if within.shape != (len(hours),):
            raise ValueError("within needs one flag per hour of the truth's calendar")
        min_hours = math.ceil(MIN_HOURS * int(within.sum()) / len(hours))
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
    if below_zero:
        with np.errstate(invalid="ignore"):
            keep = Y[:, cols] < 0.0  # NaN compares false
    else:
        keep = evaluation_hours(Y[:, cols])
    if within is not None:
        keep &= within[:, None]

    def kpis(i, j):
        out = substation_kpis(X[:, j], Y[:, j], keep[:, i], month, min_hours)
        if below_zero:
            out = {name: out[name] if name in BELOW_ZERO_KPIS else float("nan") for name in NAMES}
        return out

    scored = pd.DataFrame(
        [
            dict(
                substation=k,
                metered_mw=mt,
                capacity_mw=c,
                evaluation_hours=int(keep[:, i].sum()),
                **kpis(i, j),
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
    per_substation, dropped}. `strata`, optional, maps a substation to a label (for example its class); each label gets its own summary.
    It may also be a function of the scored rows that returns that map, such as `capacity_terciles`."""
    scored, dropped = per_substation(estimate, truth, capacity)
    out = {
        "substations": int(len(scored)),
        "series_dropped_over_capacity": int(len(dropped)),
        "all": summarise(scored),
    }
    if strata is not None:
        if callable(strata):
            strata = strata(scored)
        labels = scored["substation"].map(strata)
        scored = scored.assign(stratum=labels)
        for label in sorted(labels.dropna().unique()):
            s = scored[labels == label]
            out[label] = {"substations": int(len(s)), **summarise(s)}
    out["per_substation"] = scored
    out["dropped"] = dropped
    return out


# ---------------------------------------------------------------- intervals and strata (decision 0080 point 4)


def _weighted_median_along(values, weights, axis=-1):
    """`weighted_median` along an axis, for finite values: the batched statistic `bootstrap` hands to SciPy."""
    v, w = np.moveaxis(values, axis, -1), np.moveaxis(weights, axis, -1)
    o = np.argsort(v, axis=-1, kind="mergesort")
    v = np.take_along_axis(v, o, axis=-1)
    cw = np.cumsum(np.take_along_axis(w, o, axis=-1), axis=-1)
    i = np.sum(
        cw < 0.5 * cw[..., -1:], axis=-1
    )  # the first position where the cumulative weight reaches half
    return np.take_along_axis(v, i[..., None], axis=-1)[..., 0]


def bootstrap(per_substation, kpi=NAMES, n_resamples=N_RESAMPLES, confidence=CONFIDENCE, seed=SEED):
    """{KPI name: (low, high)}: the percentile bootstrap confidence interval of each KPI's load-weighted median over the rows of
    `per_substation`, by `scipy.stats.bootstrap` with paired resampling of (value, metered mean), stations drawn with replacement.

    `kpi` is one name or several. A station whose KPI is NaN is left out of that KPI's resampling, as it is of its median. One station
    gives the zero-width interval (its value, its value), which is what every resample of it is; none gives (NaN, NaN). Each KPI draws
    from its own generator seeded with `seed`, so an interval does not depend on which other KPIs are asked for."""
    names = (kpi,) if isinstance(kpi, str) else tuple(kpi)
    weights = per_substation["metered_mw"].to_numpy(float)
    out = {}
    for name in names:
        v = per_substation[name].to_numpy(float)
        ok = np.isfinite(v)
        v, w = v[ok], weights[ok]
        if len(v) < 2:
            point = float(v[0]) if len(v) else float("nan")
            out[name] = (point, point)
            continue
        ci = stats.bootstrap(
            (v, w),
            _weighted_median_along,
            n_resamples=n_resamples,
            vectorized=True,
            paired=True,
            confidence_level=confidence,
            method="percentile",
            rng=np.random.default_rng(seed),
        ).confidence_interval
        out[name] = (float(ci.low), float(ci.high))
    return out


def capacity_terciles(scored):
    """{substation: `capacity_t1` | `capacity_t2` | `capacity_t3`} over the rows of `scored`, by transformer capacity, smallest first. The
    stations are ranked by capacity, ties in key order, and cut into three groups whose sizes differ by at most one. A station without a
    capacity is in no tercile."""
    cap = scored.set_index("substation")["capacity_mw"].astype(float).dropna()
    order = cap.sort_values(kind="mergesort").index
    tercile = np.arange(len(order)) * 3 // max(len(order), 1)
    return pd.Series(np.asarray(TERCILES)[tercile], index=order).sort_index()


def season(hours):
    """The season of each hour of a DatetimeIndex: a label of SEASONS."""
    of_month = {m: label for label, months in SEASONS.items() for m in months}
    return np.array([of_month[m] for m in hours.month], dtype=object)


def figures(scored, n_resamples=N_RESAMPLES, confidence=CONFIDENCE, seed=SEED):
    """{substations, KPI: value, KPI_ci_low, KPI_ci_high} over the rows of `scored`: the summary with its bootstrap intervals."""
    point = summarise(scored)
    ci = bootstrap(scored, NAMES, n_resamples, confidence, seed)
    out: dict[str, float] = {"substations": int(len(scored))}
    for name in NAMES:
        out[name] = point[name]
        out[f"{name}_ci_low"], out[f"{name}_ci_high"] = ci[name]
    return out


def report(
    estimate,
    truth,
    capacity,
    strata=None,
    n_resamples=N_RESAMPLES,
    confidence=CONFIDENCE,
    seed=SEED,
):
    """Decision 0080 point 4's report for one area: {substations, series_dropped_over_capacity, figures: {group: `figures`}}. The groups
    are `all`; each label of `strata` (optional, a map as in `score`, for example the measurement layer); the capacity terciles; each
    season with hours in the calendar, `season_<name>`; and BELOW_ZERO, with `station_hours`. The point values of `all` and of the caller's strata are `score`'s."""
    result = score(estimate, truth, capacity, strata)
    scored = result["per_substation"]
    groups = {"all": scored}
    if strata is not None:
        groups.update(
            (label, scored[scored.stratum == label])
            for label in sorted(scored.stratum.dropna().unique())
        )
    terciles = scored["substation"].map(capacity_terciles(scored))
    for label in TERCILES:
        if label in groups:
            raise ValueError(f"the stratum label {label!r} is a capacity tercile's")
        groups[label] = scored[terciles == label]
    of_hour = season(calendar(truth))
    for name in SEASONS:
        if (of_hour == name).any():
            label = f"season_{name}"
            if label in groups:
                raise ValueError(f"the stratum label {label!r} is a season's")
            groups[label], _ = per_substation(estimate, truth, capacity, within=of_hour == name)
    if BELOW_ZERO in groups:
        raise ValueError(f"the stratum label {BELOW_ZERO!r} is the net-flow-below-zero group's")
    below, _ = per_substation(estimate, truth, capacity, below_zero=True)
    groups[BELOW_ZERO] = below = below[below.evaluation_hours > 0]
    out = {label: figures(rows, n_resamples, confidence, seed) for label, rows in groups.items()}
    out[BELOW_ZERO]["station_hours"] = int(below.evaluation_hours.sum())
    return {
        "substations": result["substations"],
        "series_dropped_over_capacity": result["series_dropped_over_capacity"],
        "figures": out,
    }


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
