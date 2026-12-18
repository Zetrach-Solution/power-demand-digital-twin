"""evaluation_harness (#1100): each KPI, the reverse-flow mask, the population rule and the load-weighted median on synthetic series; the
MLflow logging and adapter of evaluation_mlflow; and parity with the reference evaluator on its own data, where that data is on the host."""

import contextlib
import json
import pathlib
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from dt import paths
from dt.validate import evaluation_harness as H
from dt.validate import evaluation_mlflow as M

HOURS = pd.date_range("2024-04-01", periods=8760, freq="h")
T = np.arange(len(HOURS))


def frames(series, capacity):
    """(estimate, truth, capacity) from {substation: (x, y)}."""
    est = pd.DataFrame({k: x for k, (x, _) in series.items()}, index=HOURS)
    tru = pd.DataFrame({k: y for k, (_, y) in series.items()}, index=HOURS)
    return est, tru, pd.Series(capacity, dtype=float)


def daily(level=10.0, swing=3.0):
    return level + swing * np.sin(2 * np.pi * T / 24)


# ---------------------------------------------------------------- the load-weighted median


def test_the_weighted_median_is_where_the_cumulative_weight_first_reaches_half():
    assert H.weighted_median([3.0, 1.0, 2.0], [1, 1, 1]) == 2.0
    assert H.weighted_median([1.0, 2.0, 3.0], [1, 1, 10]) == 3.0
    assert (
        H.weighted_median([1.0, 2.0], [1, 1]) == 1.0
    )  # exactly half reached at the first value: no interpolation
    assert (
        H.weighted_median([1.0, np.nan, 5.0, 9.0], [1, 100, 1, 1]) == 5.0
    )  # a NaN value and its weight are left out
    assert np.isnan(H.weighted_median([np.nan], [1.0]))
    assert np.isnan(H.weighted_median([], []))


# ---------------------------------------------------------------- evaluation hours


def test_a_reverse_flow_hour_removes_itself_and_five_hours_either_side():
    y = np.full((48, 1), 4.0)
    y[20, 0] = -1.0
    y[40, 0] = np.nan
    keep = H.evaluation_hours(y)[:, 0]
    assert not keep[15:26].any()
    assert keep[:15].all() and keep[26:40].all() and keep[41:].all()
    assert not keep[40]  # no truth, not counted, and no episode around it


def test_a_zero_hour_is_reverse_flow_and_the_window_stops_at_the_edges():
    y = np.full((20, 2), 1.0)
    y[0, 0] = 0.0
    y[19, 1] = -2.0
    keep = H.evaluation_hours(y)
    assert not keep[:6, 0].any() and keep[6:, 0].all()
    assert not keep[14:, 1].any() and keep[:14, 1].all()


# ---------------------------------------------------------------- the eight KPIs on one substation


def kpis(x, y):
    keep = H.evaluation_hours(y[:, None])[:, 0]
    return H.substation_kpis(x, y, keep, (HOURS.year * 100 + HOURS.month).to_numpy())


def test_a_ten_percent_overestimate_scores_ten_percent_on_every_rate():
    y = daily()
    k = kpis(1.1 * y, y)
    for name in (
        "hourly_error_rate_pct",
        "monthly_error_rate_pct",
        "annual_error_rate_pct",
        "peak_error_rate_pct",
    ):
        assert k[name] == pytest.approx(10.0, rel=1e-12)
    assert k["correlation"] == pytest.approx(1.0, rel=1e-12)
    assert k["annual_absolute_error_mw"] == pytest.approx(0.1 * y.mean(), rel=1e-12)
    assert k["peak_absolute_error_mw"] == pytest.approx(0.1 * np.percentile(y, 99), rel=1e-12)
    assert k["hourly_absolute_error_mw"] == pytest.approx(0.1 * np.median(y), rel=1e-12)


def test_an_offset_moves_the_absolute_errors_and_leaves_the_correlation():
    y = daily()
    k = kpis(y + 2.0, y)
    for name in ("hourly_absolute_error_mw", "annual_absolute_error_mw", "peak_absolute_error_mw"):
        assert k[name] == pytest.approx(2.0, rel=1e-12)
    assert k["annual_error_rate_pct"] == pytest.approx(200.0 / y.mean(), rel=1e-12)
    assert k["correlation"] == pytest.approx(1.0, rel=1e-12)


def test_hourly_noise_that_cancels_within_a_month_leaves_the_monthly_and_annual_rates_at_zero():
    y = np.full(len(HOURS), 10.0)
    x = y + np.where(T % 2 == 0, 1.0, -1.0)  # every month of FY2024 has an even number of hours
    k = kpis(x, y)
    assert k["hourly_error_rate_pct"] == pytest.approx(10.0, rel=1e-12)
    assert k["monthly_error_rate_pct"] == pytest.approx(0.0, abs=1e-12)
    assert k["annual_error_rate_pct"] == pytest.approx(0.0, abs=1e-12)


def test_the_monthly_rate_is_the_median_over_the_months():
    y = np.full(len(HOURS), 10.0)
    month = HOURS.month.to_numpy()
    x = y * np.where(
        np.isin(month, [4, 5, 6]), 1.5, np.where(np.isin(month, [7, 8, 9]), 1.2, 1.0)
    )  # three months at 50 %, three at 20 %, six at 0 %
    assert kpis(x, y)["monthly_error_rate_pct"] == pytest.approx(
        10.0, rel=1e-12
    )  # the mean of the 6th and 7th of 12 sorted


def test_a_flat_series_has_no_correlation_and_short_series_no_peak():
    y = daily()
    assert np.isnan(kpis(np.full(len(HOURS), 5.0), y)["correlation"])
    keep = np.zeros(len(HOURS), bool)
    keep[: H.MIN_HOURS - 1] = True
    k = H.substation_kpis(1.1 * y, y, keep, np.zeros(len(HOURS), int))
    assert (
        np.isnan(k["peak_error_rate_pct"])
        and np.isnan(k["peak_absolute_error_mw"])
        and np.isnan(k["correlation"])
    )
    assert k["hourly_error_rate_pct"] == pytest.approx(10.0, rel=1e-12)


def test_a_missing_estimate_hour_makes_the_hourly_median_nan_and_drops_out_of_the_monthly_mean():
    y = daily()
    x = 1.1 * y
    x[100] = np.nan
    k = kpis(x, y)
    assert np.isnan(k["hourly_error_rate_pct"])
    assert np.isfinite(k["monthly_error_rate_pct"]) and np.isfinite(k["annual_error_rate_pct"])


def test_the_reverse_flow_hours_are_not_scored():
    y = daily()
    x = 1.1 * y
    y_rev = y.copy()
    y_rev[1000] = -5.0
    x_rev = x.copy()
    x_rev[995:1006] = 1e6  # the estimate is wildly off only inside the episode
    assert kpis(x_rev, y_rev)["peak_error_rate_pct"] == pytest.approx(10.0, rel=1e-12)


# ---------------------------------------------------------------- the population rule and the summary


def test_the_population_rule():
    y = daily()
    short = y.copy()
    short[H.MIN_HOURS - 1 :] = np.nan
    est, tru, cap = frames(
        {
            "ok": (1.1 * y, y),
            "short": (1.1 * y, short),  # 2,999 hours with truth: not a candidate
            "small": (np.full(len(T), 0.4), np.full(len(T), 0.4)),  # metered mean below 0.5 MW
            "over": (y, y),  # metered mean 10 MW above its 8 MW capacity: dropped
            "nocap": (1.2 * y, y),  # missing capacity: kept, as in the reference evaluator
            "notruth": (y, np.full(len(T), np.nan)),
        },
        {"ok": 20, "short": 20, "small": 20, "over": 8, "nocap": np.nan, "notruth": 20},
    )
    r = H.score(est, tru, cap)
    assert list(r["per_substation"].substation) == ["nocap", "ok"]
    assert list(r["dropped"].substation) == ["over"]
    assert r["substations"] == 2 and r["series_dropped_over_capacity"] == 1
    assert r["per_substation"].metered_mw.tolist() == pytest.approx([y.mean(), y.mean()], rel=1e-12)
    assert (r["per_substation"].evaluation_hours == len(HOURS)).all()


def test_the_metered_weight_is_over_the_hours_where_both_series_are_finite():
    y = daily()
    x = 1.1 * y
    x[: len(T) // 2] = np.nan
    est, tru, cap = frames({"a": (x, y)}, {"a": 100})
    r = H.score(est, tru, cap)
    assert r["per_substation"].metered_mw.iloc[0] == pytest.approx(
        y[len(T) // 2 :].mean(), rel=1e-12
    )


def test_the_summary_is_load_weighted_and_split_by_stratum():
    rate = {"a": 1.0, "b": 2.0, "c": 3.0}
    level = {"a": 1.0, "b": 1.0, "c": 10.0}
    series = {
        k: ((1 + rate[k] / 100) * daily(level[k], 0.1 * level[k]), daily(level[k], 0.1 * level[k]))
        for k in rate
    }
    est, tru, cap = frames(series, {k: 100 for k in rate})
    r = H.score(est, tru, cap, strata={"a": "class1", "b": "class2", "c": "class2"})
    assert r["all"]["annual_error_rate_pct"] == pytest.approx(
        3.0, rel=1e-9
    )  # c carries 10 of the 12 MW
    assert r["class1"]["substations"] == 1 and r["class2"]["substations"] == 2
    assert r["class1"]["annual_error_rate_pct"] == pytest.approx(1.0, rel=1e-9)
    assert set(r["all"]) == set(H.NAMES)
    for name in H.NAMES:
        assert getattr(H, name)(est, tru, cap) == r["all"][name]


def test_a_calendar_with_a_gap_is_refused():
    y = daily()
    est, tru, cap = frames({"a": (y, y)}, {"a": 100})
    with pytest.raises(ValueError, match="contiguous hourly"):
        H.score(est.drop(index=HOURS[5]), tru.drop(index=HOURS[5]), cap)


# ---------------------------------------------------------------- intervals and strata (decision 0080 point 4, #1146)


def stations(n, seed=3):
    """A scored frame of n synthetic stations: random KPI values and metered means."""
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        dict(
            substation=[f"s{i:03d}" for i in range(n)],
            metered_mw=rng.uniform(0.5, 30.0, n),
            capacity_mw=rng.uniform(5.0, 80.0, n),
            **{name: rng.gamma(2.0, 5.0, n) for name in H.NAMES},
        )
    )


def test_the_batched_weighted_median_is_the_weighted_median():
    rng = np.random.default_rng(11)
    v, w = rng.normal(size=(50, 17)), rng.uniform(0.5, 5.0, (50, 17))
    w[:, 3] = 40.0  # a heavy station
    batched = H._weighted_median_along(v, w)
    assert batched.tolist() == [H.weighted_median(v[i], w[i]) for i in range(50)]
    assert H._weighted_median_along(v.T, w.T, axis=0).tolist() == batched.tolist()


def test_the_bootstrap_interval_contains_the_point_value_and_a_seed_reproduces_it():
    rows = stations(40)
    point = H.summarise(rows)
    ci = H.bootstrap(rows)
    assert set(ci) == set(H.NAMES)
    for name in H.NAMES:
        low, high = ci[name]
        assert low <= point[name] <= high and low < high, name
    assert H.bootstrap(rows) == ci
    assert H.bootstrap(rows, "correlation") == {"correlation": ci["correlation"]}
    assert H.bootstrap(rows, seed=H.SEED + 1) != ci
    narrow = H.bootstrap(rows, "correlation", confidence=0.5)["correlation"]
    assert ci["correlation"][0] <= narrow[0] <= narrow[1] <= ci["correlation"][1]


def test_one_station_gives_a_zero_width_interval_and_none_gives_nan():
    rows = stations(1)
    for name, (low, high) in H.bootstrap(rows).items():
        assert low == high == rows[name].iloc[0]
    assert all(np.isnan(lo) and np.isnan(hi) for lo, hi in H.bootstrap(stations(0)).values())


def test_a_station_with_a_nan_kpi_is_left_out_of_that_kpis_resampling():
    rows = stations(30)
    with_nan = pd.concat(
        [rows, rows.iloc[:1].assign(substation="nan", metered_mw=500.0, correlation=np.nan)]
    )
    assert H.bootstrap(with_nan, "correlation") == H.bootstrap(rows, "correlation")


def test_the_capacity_terciles_split_evenly_smallest_first():
    rows = stations(9)
    t = H.capacity_terciles(rows)
    assert list(t.index) == sorted(rows.substation)
    assert t.value_counts().to_dict() == {label: 3 for label in H.TERCILES}
    cap = rows.set_index("substation").capacity_mw
    assert cap[t == "capacity_t1"].max() < cap[t == "capacity_t2"].min()
    assert cap[t == "capacity_t2"].max() < cap[t == "capacity_t3"].min()
    sizes = H.capacity_terciles(stations(10)).value_counts()
    assert sorted(sizes) == [3, 3, 4]
    rows.loc[0, "capacity_mw"] = np.nan
    assert rows.substation[0] not in H.capacity_terciles(rows).index


def test_the_seasons_are_the_meteorological_seasons():
    labels = H.season(HOURS)
    assert set(labels) == set(H.SEASONS)
    assert labels[0] == "spring"  # 1 April 2024
    assert labels[HOURS.get_loc(pd.Timestamp("2024-12-01"))] == "winter"
    assert labels[HOURS.get_loc(pd.Timestamp("2025-03-01"))] == "spring"


def seasonal():
    """One substation 10 % over in spring, 20 % in summer, 30 % in autumn and 40 % in winter."""
    y = daily()
    factor = {"spring": 1.1, "summer": 1.2, "autumn": 1.3, "winter": 1.4}
    x = y * np.array([factor[s] for s in H.season(HOURS)])
    return frames({"a": (x, y)}, {"a": 100})


def test_a_seasons_kpis_are_recomputed_over_its_hours_on_the_full_years_population():
    est, tru, cap = seasonal()
    whole, _ = H.per_substation(est, tru, cap)
    for name, rate in (("spring", 10.0), ("summer", 20.0), ("autumn", 30.0), ("winter", 40.0)):
        within = H.season(HOURS) == name
        rows, _ = H.per_substation(est, tru, cap, within=within)
        assert rows.metered_mw.tolist() == whole.metered_mw.tolist()
        assert rows.evaluation_hours.iloc[0] == within.sum()
        for kpi in ("hourly_error_rate_pct", "annual_error_rate_pct", "peak_error_rate_pct"):
            assert rows[kpi].iloc[0] == pytest.approx(rate, rel=1e-9), (name, kpi)
        assert rows.correlation.iloc[0] == pytest.approx(1.0, rel=1e-12)
    with pytest.raises(ValueError, match="one flag per hour"):
        H.per_substation(est, tru, cap, within=np.ones(10, bool))


def test_the_report_carries_intervals_per_stratum_and_leaves_the_point_values():
    est, tru, cap = synthetic()
    plain = H.score(est, tru, cap)
    rep = H.report(est, tru, cap, strata={"s0": "layer_a", "s1": "layer_b", "s2": "layer_b"})
    assert rep["substations"] == 3 and rep["series_dropped_over_capacity"] == 1
    assert set(rep["figures"]) == {
        "all",
        "layer_a",
        "layer_b",
        *H.TERCILES,
        *(f"season_{s}" for s in H.SEASONS),
        H.BELOW_ZERO,
    }
    alls = rep["figures"]["all"]
    for name in H.NAMES:
        assert alls[name] == plain["all"][name]
        assert alls[f"{name}_ci_low"] <= alls[name] <= alls[f"{name}_ci_high"]
    assert rep["figures"]["layer_b"]["substations"] == 2
    assert sum(rep["figures"][t]["substations"] for t in H.TERCILES) == 3
    assert all(rep["figures"][f"season_{s}"]["substations"] == 3 for s in H.SEASONS)
    with pytest.raises(ValueError, match="capacity tercile"):
        H.report(est, tru, cap, strata={"s0": "capacity_t1"})


def test_the_strata_of_score_may_be_a_function_of_the_scored_rows():
    est, tru, cap = synthetic()
    r = H.score(est, tru, cap, strata=H.capacity_terciles)
    assert sum(r[t]["substations"] for t in H.TERCILES) == r["substations"]


# ---------------------------------------------------------------- the hours of measured net flow below zero (#1291)


def below_zero_report(series, capacity):
    return H.report(*frames(series, capacity), n_resamples=50)["figures"]


def test_the_hours_below_zero_are_scored_as_their_own_group():
    y, x = daily(), 1.1 * daily()
    hours = np.arange(40) * 200 + 100
    y[hours], x[hours] = -2.0, -1.5
    g = below_zero_report({"s": (x, y)}, {"s": 20})[H.BELOW_ZERO]
    assert g["substations"] == 1 and g["station_hours"] == 40
    assert g["hourly_absolute_error_mw"] == pytest.approx(0.5, rel=1e-12)
    assert g["annual_absolute_error_mw"] == pytest.approx(0.5, rel=1e-12)
    others = [name for name in H.NAMES if name not in H.BELOW_ZERO_KPIS]
    assert len(others) == 6 and all(np.isnan(g[name]) for name in others)


def test_with_no_hour_below_zero_the_group_is_present_and_empty():
    g = below_zero_report({"s": (1.1 * daily(), daily())}, {"s": 20})[H.BELOW_ZERO]
    assert g["substations"] == 0 and g["station_hours"] == 0
    assert all(np.isnan(g[name]) for name in H.NAMES)


def test_a_zero_hour_is_in_no_group_and_a_hour_just_below_zero_is_in_the_new_one():
    y = daily()
    y[1000], y[3000] = 0.0, -0.1
    est, tru, cap = frames({"s": (1.1 * y, y)}, {"s": 20})
    g = H.report(est, tru, cap, n_resamples=50)["figures"][H.BELOW_ZERO]
    assert g["substations"] == 1 and g["station_hours"] == 1
    keep = H.evaluation_hours(y[:, None])[:, 0]
    assert not keep[995:1006].any() and not keep[2995:3006].any()
    assert H.score(est, tru, cap)["per_substation"].evaluation_hours.tolist() == [len(T) - 22]


def test_the_group_leaves_the_others_and_is_logged_with_its_prefix_and_no_rates():
    est, tru, cap = synthetic()
    rep = H.report(est, tru, cap, n_resamples=50)
    plain = H.score(est, tru, cap)
    assert {k: rep["figures"]["all"][k] for k in H.NAMES} == {k: plain["all"][k] for k in H.NAMES}
    g = rep["figures"][H.BELOW_ZERO]
    assert g["substations"] == 3 and 0 < g["station_hours"] <= 60
    metrics = M.report_metrics(rep)
    for key in ("hourly_absolute_error_mw", "substations", "station_hours"):
        assert f"{H.BELOW_ZERO}_{key}" in metrics
    assert not [k for k in metrics if k.startswith(H.BELOW_ZERO) and "error_rate_pct" in k]
    with pytest.raises(ValueError, match="net-flow-below-zero"):
        H.report(est, tru, cap, strata={"s0": H.BELOW_ZERO}, n_resamples=50)


# ---------------------------------------------------------------- MLflow


def synthetic():
    rng = np.random.default_rng(7)
    series = {}
    for i in range(4):
        y = daily(5.0 + 3 * i, 1.0 + i)
        y[rng.integers(0, len(T), 20)] = -1.0  # reverse-flow episodes
        x = y * (1 + 0.05 * (i + 1)) + rng.normal(0, 0.3, len(T))
        gap = rng.integers(0, len(T), 50)
        x[gap], y[gap] = (
            np.nan,
            np.nan,
        )  # hours with neither series (an estimate gap inside the truth would make the hourly median NaN)
        y[rng.integers(0, len(T), 50)] = np.nan
        series[f"s{i}"] = (x, y)
    return frames(series, {"s0": 30, "s1": 30, "s2": 30, "s3": 6})


def test_the_long_frame_scores_the_same_as_the_wide_frames():
    est, tru, cap = synthetic()
    long = M.to_long(est, tru, cap)
    assert list(long.columns) == ["substation", "hour", "capacity_mw", "estimate_mw", "truth_mw"]
    back = H.score(
        *M.from_long(long.estimate_mw, long.truth_mw, long.substation, long.hour, long.capacity_mw)
    )
    r = H.score(est, tru, cap)
    assert all(np.isfinite(v) for v in r["all"].values())
    assert back["all"] == r["all"]
    assert (
        back["substations"] == r["substations"] == 3 and back["series_dropped_over_capacity"] == 1
    )


def test_the_harness_runs_without_mlflow():
    code = "import sys; import dt.validate.evaluation_harness; sys.exit('mlflow' in sys.modules)"
    assert (
        subprocess.run(
            [sys.executable, "-c", code], cwd=pathlib.Path(__file__).resolve().parents[2]
        ).returncode
        == 0
    )


@pytest.fixture()
def experiment(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.setenv(
        "MLFLOW_DISABLE_TELEMETRY", "true"
    )  # nothing leaves the host from a unit test
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    return mlflow, mlflow.create_experiment(
        "harness", artifact_location=(tmp_path / "artifacts").as_uri()
    )


def test_the_result_is_logged_as_run_metrics(experiment):
    mlflow, exp = experiment
    est, tru, cap = synthetic()
    result = H.score(est, tru, cap)
    with mlflow.start_run(experiment_id=exp) as run:
        M.log_kpis(result)
    logged = mlflow.get_run(run.info.run_id).data.metrics
    assert set(logged) == {*H.NAMES, "substations", "series_dropped_over_capacity"}
    assert logged["substations"] == 3 and logged["series_dropped_over_capacity"] == 1
    for name in H.NAMES:
        assert logged[name] == pytest.approx(result["all"][name], rel=1e-12)


def test_the_report_is_logged_with_intervals_and_stratum_prefixes(experiment):
    mlflow, exp = experiment
    est, tru, cap = synthetic()
    result, rep = H.score(est, tru, cap), H.report(est, tru, cap)
    with mlflow.start_run(experiment_id=exp) as run:
        M.log_kpis(result, report=rep)
    logged = mlflow.get_run(run.info.run_id).data.metrics
    for name in H.NAMES:
        assert logged[name] == pytest.approx(result["all"][name], rel=1e-12)
        for end in ("ci_low", "ci_high"):
            assert logged[f"{name}_{end}"] == pytest.approx(rep["figures"]["all"][f"{name}_{end}"])
            assert logged[f"season_winter_{name}_{end}"] == pytest.approx(
                rep["figures"]["season_winter"][f"{name}_{end}"]
            )
        assert logged[f"capacity_t1_{name}"] == pytest.approx(rep["figures"]["capacity_t1"][name])
    assert logged["capacity_t2_substations"] == 1
    assert "all_substations" not in logged and "all_hourly_error_rate_pct" not in logged


def test_mlflow_models_evaluate_logs_the_eight_kpis(experiment):
    mlflow, exp = experiment
    est, tru, cap = synthetic()
    expected = H.score(est, tru, cap)["all"]
    with mlflow.start_run(experiment_id=exp) as run:
        result = mlflow.models.evaluate(
            data=M.to_long(est, tru, cap),
            predictions="estimate_mw",
            targets="truth_mw",
            extra_metrics=M.make_metrics(),
            evaluators="default",
        )
    logged = mlflow.get_run(run.info.run_id).data.metrics
    for name in H.NAMES:
        assert result.metrics[name] == expected[name]
        assert logged[name] == pytest.approx(expected[name], rel=1e-12)


@pytest.fixture()
def local_store(experiment):
    """The temporary SQLite store of `experiment`, set as the active experiment so that a run `evaluate` starts lands there. Not a `file:`
    URI: MLflow 3.18 refuses the file store unless MLFLOW_ALLOW_FILE_STORE opts out (decision 0080 point 1)."""
    mlflow, exp = experiment
    mlflow.set_experiment(experiment_id=exp)
    return mlflow


def by_hand():
    """Two substations whose summary is known by hand: `big` (10 MW) is 10 % over, `small` (1 MW) 2 MW over, so the load-weighted median
    of every KPI is `big`'s."""
    big, small = daily(10.0, 3.0), daily(1.0, 0.3)
    est, tru, cap = frames(
        {"big": (1.1 * big, big), "small": (small + 2.0, small)}, {"big": 50, "small": 50}
    )
    expected = {
        "hourly_error_rate_pct": 10.0,
        "monthly_error_rate_pct": 10.0,
        "annual_error_rate_pct": 10.0,
        "peak_error_rate_pct": 10.0,
        "hourly_absolute_error_mw": 0.1 * np.median(big),
        "annual_absolute_error_mw": 0.1 * big.mean(),
        "peak_absolute_error_mw": 0.1 * np.percentile(big, 99),
        "correlation": 1.0,
    }
    return est, tru, cap, expected


def test_evaluate_is_an_mlflow_evaluation_run_of_the_eight_kpis(local_store):
    mlflow = local_store
    est, tru, cap, by_hand_values = by_hand()
    harness = H.score(est, tru, cap)["all"]
    result = M.evaluate(
        est,
        tru,
        cap,
        model_uri="models:/synthetic@challenger",
        protocol="synthetic-protocol",
        dataset_name="synthetic-fy2024",
    )
    run = mlflow.get_run(result.run_id)
    assert mlflow.active_run() is None  # the run it started is ended
    for name in H.NAMES:
        assert harness[name] == pytest.approx(by_hand_values[name], rel=1e-9)
        assert result.metrics[name] == harness[name]
        assert run.data.metrics[name] == pytest.approx(harness[name], rel=1e-12)
    for name in H.NAMES:  # two stations: the intervals run from one station's value to the other's
        assert (
            run.data.metrics[f"{name}_ci_low"]
            <= harness[name]
            <= run.data.metrics[f"{name}_ci_high"]
        )
        assert f"season_summer_{name}" in run.data.metrics
    assert run.data.tags["kpi_set"] == M.kpi_set()
    assert run.data.tags["evaluation_protocol"] == "synthetic-protocol"
    assert run.data.tags["model_uri"] == "models:/synthetic@challenger"


def test_evaluate_logs_the_evaluation_set_with_its_full_content_digest(local_store):
    mlflow = local_store
    est, tru, cap, _ = by_hand()
    long = M.to_long(est, tru, cap)
    assert len(long) > 10_000  # beyond the rows MLflow's own digest reads
    with mlflow.start_run() as run:  # an active run is reused, not replaced
        M.evaluate(est, tru, cap, model_uri="runs:/abc/model", protocol="p", dataset_name="set")
    inputs = mlflow.get_run(run.info.run_id).inputs.dataset_inputs
    assert len(inputs) == 1
    logged = inputs[0].dataset
    assert logged.name == "set"
    assert logged.digest == M._content_hash(*(long[c] for c in long.columns))[: M.DIGEST_CHARS]
    late = est.copy()
    late.iloc[-1, -1] += 1.0  # the last row of the long frame
    assert M.evaluation_dataset(late, tru, cap, "set").digest != logged.digest


# ---------------------------------------------------------------- parity with the reference evaluator

_REFERENCE = paths.setting("PGDT_REFERENCE_EVALUATOR_DIR", required=False)  # read only
REFERENCE = pathlib.Path(_REFERENCE or "unset")
NEEDED = (
    []
    if _REFERENCE is None
    else [
        REFERENCE / "out" / "hourly_TEPCO.parquet",
        REFERENCE / "out" / "substations.csv",
        REFERENCE / "out" / "evaluation.json",
        REFERENCE / "out" / "evaluation_substations.csv",
        REFERENCE / "data" / "truth" / "tokyo_transformer_flows.parquet",
        REFERENCE / "substation_load" / "truth.py",
    ]
)


@contextlib.contextmanager
def reference_package():
    """Import the reference package for its truth reader only, writing no bytecode into its folder."""
    saved = sys.dont_write_bytecode, list(sys.path)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(REFERENCE))
    try:
        from substation_load.inputs import HOURS as REF_HOURS
        from substation_load.truth import Truth

        yield Truth, REF_HOURS
    finally:
        sys.dont_write_bytecode, sys.path[:] = saved
        for mod in [
            m for m in sys.modules if m == "substation_load" or m.startswith("substation_load.")
        ]:
            del sys.modules[mod]


@pytest.mark.skipif(
    not NEEDED or not all(p.exists() for p in NEEDED),
    reason="PGDT_REFERENCE_EVALUATOR_DIR is unset or lacks the evaluator's data",
)
def test_parity_with_the_reference_evaluation():
    out = REFERENCE / "out"
    subs = pd.read_csv(out / "substations.csv")
    subs = subs[subs.utility == "TEPCO"]
    capacity = subs.set_index("substation").capacity_mw
    keys = sorted(capacity.index)
    with reference_package() as (Truth, ref_hours):
        truth = pd.DataFrame(
            Truth(REFERENCE / "data" / "truth").hourly(keys), index=ref_hours, columns=keys
        )
    est = pd.read_parquet(
        out / "hourly_TEPCO.parquet", columns=["hour", "substation", "net_load_mw"]
    )
    estimate = est.pivot(index="hour", columns="substation", values="net_load_mw")
    strata = subs.set_index("substation").klass.map(lambda c: f"class{int(c)}")

    r = H.score(estimate, truth, capacity, strata=strata)

    published = json.loads((out / "evaluation.json").read_text(encoding="utf-8"))
    assert r["substations"] == published["substations"]
    assert r["series_dropped_over_capacity"] == published["series_dropped_over_capacity"]
    for group in ("all", "class1", "class2"):
        if group != "all":
            assert r[group]["substations"] == published[group]["substations"]
        for name in H.NAMES:
            assert abs(r[group][name] - published[group][name]) <= 1e-12, (group, name)

    per = pd.read_csv(out / "evaluation_substations.csv").set_index("substation")
    mine = r["per_substation"].set_index("substation")
    assert list(mine.index) == list(per.index)
    assert np.allclose(mine.metered_mw, per.metered_mw, rtol=0, atol=1e-12)
    for name in H.NAMES:
        assert np.allclose(mine[name], per[name], rtol=0, atol=1e-12, equal_nan=True), name
