"""promotion_gate (#1178): the challenger's evaluation run against the champion's, on a SQLite MLflow in a temporary folder, with
synthetic series whose KPIs of `all` are known by hand. No real data, network or server."""

import math

import numpy as np
import pandas as pd
import pytest

from dt.validate import evaluation_harness as H
from dt.validate import evaluation_mlflow as M
from dt.validate import promotion_gate as G

mlflow = pytest.importorskip("mlflow")

HOURS = pd.date_range("2024-04-01", periods=8760, freq="h")
T = np.arange(len(HOURS))
BIG = 10.0 + 3.0 * np.sin(
    2 * np.pi * T / 24
)  # its metered mean outweighs SMALL's tenfold: every `all` figure is BIG's
SMALL = 1.0 + 0.3 * np.sin(2 * np.pi * T / 24)
WIGGLE = np.sin(
    2 * np.pi * T / 12
)  # orthogonal to the daily cycle over whole days, mean zero over each month
CAPACITY = pd.Series({"big": 50.0, "small": 50.0})
PROTOCOL = "synthetic-protocol"


def frames(big_estimate, truth_scale=1.0):
    """(estimate, truth, capacity): `small` is 20 % over with a 12-hour wiggle in every scoring, so the champion's intervals have width."""
    truth = pd.DataFrame({"big": BIG * truth_scale, "small": SMALL}, index=HOURS)
    estimate = pd.DataFrame(
        {"big": big_estimate, "small": 1.2 * SMALL + 0.05 * WIGGLE}, index=HOURS
    )
    return estimate, truth, CAPACITY


def scored(big_estimate, model_uri, truth_scale=1.0):
    est, tru, cap = frames(big_estimate, truth_scale)
    return M.evaluate(
        est, tru, cap, model_uri=model_uri, protocol=PROTOCOL, dataset_name="synthetic-fy2024"
    ).run_id


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    """One SQLite store for the module, with a toy registered model of two versions (`@champion` 1, `@challenger` 2) and the evaluation
    runs: the champion 10 % over, a challenger 5 % over, a challenger equal to the champion, and one exact but for a 12-hour wiggle,
    which halves the hourly error and costs correlation."""
    folder = tmp_path_factory.mktemp("mlflow")
    before = mlflow.get_tracking_uri()
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("MLFLOW_DISABLE_TELEMETRY", "true")  # nothing leaves the host from a unit test
        mlflow.set_tracking_uri(f"sqlite:///{(folder / 'mlflow.db').as_posix()}")
        exp = mlflow.create_experiment(
            "promotion", artifact_location=(folder / "artifacts").as_uri()
        )
        mlflow.set_experiment(experiment_id=exp)
        client = mlflow.MlflowClient()
        client.create_registered_model("toy")
        for _ in range(2):
            client.create_model_version("toy", source=(folder / "artifacts" / "toy").as_uri())
        client.set_registered_model_alias("toy", "champion", "1")
        client.set_registered_model_alias("toy", "challenger", "2")
        runs = {
            "champion": scored(1.1 * BIG, "models:/toy@champion"),
            "better": scored(1.05 * BIG, "models:/toy@challenger"),
            "equal": scored(1.1 * BIG, "runs:/equal/model"),
            "wiggle": scored(BIG + 0.5 * WIGGLE, "runs:/wiggle/model"),
        }
        try:
            yield client, exp, runs
        finally:
            mlflow.set_tracking_uri(before)


def metrics(client, run_id):
    return client.get_run(run_id).data.metrics


# ---------------------------------------------------------------- the metrics and the tolerance rule


def test_the_primary_and_the_guardrails_are_the_harness_kpis():
    assert G.PRIMARY == "hourly_error_rate_pct" and G.PRIMARY_GREATER_IS_BETTER is False
    assert [name for name, _ in G.GUARDRAILS] == list(H.NAMES[1:])
    assert dict(G.GUARDRAILS) == {name: better for name, _, better in H.KPIS[1:]}
    assert G.GREATER_IS_BETTER["correlation"] is True


def test_the_tolerance_is_half_the_champions_interval():
    """The rule, pinned (decision 0026 point 4): a change to it fails here."""
    assert G.TOLERANCE_RULE == "half the width of the champion's bootstrap confidence interval"
    champion = {}
    for i, name in enumerate(H.NAMES, start=1):
        champion[name] = float(i)
        champion[f"{name}_ci_low"], champion[f"{name}_ci_high"] = i - 0.25 * i, i + 0.75 * i
    assert G.tolerances(champion) == {name: 0.5 * i for i, name in enumerate(H.NAMES[1:], start=2)}
    bounds = G.limits(champion)
    assert bounds["hourly_error_rate_pct"] == math.nextafter(1.0, -math.inf)
    assert bounds["monthly_error_rate_pct"] == 2.0 + 1.0
    assert bounds["peak_absolute_error_mw"] == 7.0 + 3.5
    assert bounds["correlation"] == 8.0 - 4.0
    del champion["correlation_ci_low"]
    with pytest.raises(ValueError, match="correlation_ci_low"):
        G.tolerances(champion)


def test_every_threshold_is_an_absolute_threshold_in_the_kpis_direction():
    champion = {name: 1.0 for name in H.NAMES}
    champion.update({f"{name}_ci_low": 0.9 for name in H.NAMES})
    champion.update({f"{name}_ci_high": 1.1 for name in H.NAMES})
    for name, t in G.thresholds(champion).items():
        assert t.min_absolute_change is None and t.min_relative_change is None
        assert t.greater_is_better is G.GREATER_IS_BETTER[name]
        assert t.threshold == pytest.approx(G.limits(champion)[name])


def _validates(champion, challenger):
    from mlflow.models import EvaluationResult
    from mlflow.models.evaluation.validation import ModelValidationFailedException

    try:
        mlflow.validate_evaluation_results(
            G.thresholds(champion),
            EvaluationResult(challenger, {}, run_id="x"),
            EvaluationResult(champion, {}, run_id="y"),
        )
        return True
    except ModelValidationFailedException:
        return False


def test_correlation_may_rise_but_not_fall_beyond_its_tolerance():
    champion = {name: 5.0 for name in H.NAMES} | {"correlation": 0.90}
    for name in H.NAMES:
        champion[f"{name}_ci_low"] = champion[f"{name}_ci_high"] = champion[name]
    champion["correlation_ci_low"], champion["correlation_ci_high"] = 0.88, 0.92  # tolerance 0.02
    challenger = dict(champion, hourly_error_rate_pct=4.0)
    assert _validates(champion, dict(challenger, correlation=0.99))  # higher is better
    assert _validates(champion, dict(challenger, correlation=0.885))  # within the tolerance
    assert not _validates(champion, dict(challenger, correlation=0.87))  # beyond it
    assert not _validates(
        champion, dict(challenger, annual_error_rate_pct=5.01)
    )  # a zero tolerance: no worse at all
    assert _validates(champion, dict(challenger, annual_error_rate_pct=4.0))


def test_the_net_flow_below_zero_group_is_an_ungated_stratum():
    key = f"{H.BELOW_ZERO}_hourly_absolute_error_mw"
    assert G._figure(key) == ("hourly_absolute_error_mw", H.BELOW_ZERO)
    assert G._figure(f"{H.BELOW_ZERO}_station_hours") is None
    (row,) = G.comparison({f"champion_{key}": 0.5, f"challenger_{key}": 0.4})
    assert row["stratum"] == H.BELOW_ZERO and not row["gated"] and row["threshold"] is None


# ---------------------------------------------------------------- the gate on evaluation runs


def test_the_synthetic_scorings_are_the_hand_values(store):
    client, _, runs = store
    champion, better = metrics(client, runs["champion"]), metrics(client, runs["better"])
    assert champion["hourly_error_rate_pct"] == pytest.approx(10.0, rel=1e-9)
    assert better["hourly_error_rate_pct"] == pytest.approx(5.0, rel=1e-9)
    assert champion["annual_absolute_error_mw"] == pytest.approx(0.1 * BIG.mean(), rel=1e-9)
    assert champion["correlation"] == pytest.approx(1.0) == better["correlation"]
    wiggle = metrics(client, runs["wiggle"])
    assert wiggle["correlation"] == pytest.approx(math.sqrt(4.5 / (4.5 + 0.125)), rel=1e-6)
    assert wiggle["annual_error_rate_pct"] == pytest.approx(0.0, abs=1e-9)


def test_a_better_challenger_passes_and_the_gate_run_records_it(store):
    client, exp, runs = store
    result = G.gate(runs["better"], runs["champion"])
    assert result.passed and result.message == ""
    assert all(m >= 0 for m in result.margins.values())
    assert result.margins["hourly_error_rate_pct"] == pytest.approx(5.0, rel=1e-9)
    run = client.get_run(result.run_id)
    assert run.info.experiment_id == exp and run.info.status == "FINISHED"
    assert run.data.tags["promotion_gate"] == "passed"
    assert run.data.tags["challenger_run_id"] == runs["better"]
    assert run.data.tags["champion_run_id"] == runs["champion"]
    logged = run.data.metrics
    champion = metrics(client, runs["champion"])
    for name in H.NAMES:
        assert logged[f"challenger_{name}"] == result.challenger[name]
        assert logged[f"champion_{name}"] == champion[name]
        assert logged[f"margin_{name}"] == pytest.approx(result.margins[name])
    # the strata and intervals are reported beside the decision
    assert logged["challenger_capacity_t1_hourly_error_rate_pct"] == pytest.approx(
        metrics(client, runs["better"])["capacity_t1_hourly_error_rate_pct"]
    )
    assert "champion_season_winter_correlation_ci_high" in logged
    saved = mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/{G.THRESHOLDS_FILE}")
    assert set(saved) == set(H.NAMES)
    assert (
        saved["hourly_error_rate_pct"]["role"] == "primary"
        and saved["hourly_error_rate_pct"]["strict"]
    )
    assert saved["correlation"]["threshold"] == pytest.approx(
        champion["correlation"]
        - (champion["correlation_ci_high"] - champion["correlation_ci_low"]) / 2
    )


def test_a_challenger_no_better_on_the_primary_fails(store):
    client, _, runs = store
    tie = G.gate(runs["equal"], runs["champion"])
    assert not tie.passed and "hourly_error_rate_pct" in tie.message  # strictly below: a tie fails
    worse = G.gate(runs["champion"], runs["better"])
    assert not worse.passed and worse.margins["hourly_error_rate_pct"] == pytest.approx(-5.0)
    assert client.get_run(worse.run_id).data.tags["promotion_gate"] == "failed"
    assert G.main([runs["champion"], runs["better"]]) == 1
    assert G.main([runs["better"], runs["champion"]]) == 0


def test_a_broken_guardrail_fails_a_challenger_better_on_the_primary(store):
    client, _, runs = store
    result = G.gate(runs["wiggle"], runs["champion"])
    assert result.margins["hourly_error_rate_pct"] > 0  # better on the primary
    tol = G.tolerances(metrics(client, runs["champion"]))["correlation"]
    assert tol > 0
    assert result.margins["correlation"] < -tol  # beyond its tolerance by more than the tolerance
    assert not result.passed
    assert "correlation" in result.message and "hourly_error_rate_pct" not in result.message


def test_a_registered_version_is_tagged_and_no_alias_moves(store):
    client, _, runs = store
    result = G.gate(runs["better"], runs["champion"])
    assert result.model_version == "toy/2"
    tags = client.get_model_version("toy", "2").tags
    assert tags["validation_status"] == "validated" and tags["promotion_gate_run_id"] == result.run_id
    assert "promotion_gate" not in tags  # the verdict is the run's tag; the version carries its status
    failed = G.gate(runs["champion"], runs["better"])  # models:/toy@champion as the challenger, worse
    assert not failed.passed and failed.model_version == "toy/1"
    tags = client.get_model_version("toy", "1").tags
    assert tags["validation_status"] == "rejected" and tags["promotion_gate_run_id"] == failed.run_id
    found = client.search_model_versions("tags.validation_status = 'validated'")
    assert [(v.name, str(v.version)) for v in found] == [("toy", "2")]
    assert client.get_registered_model("toy").aliases == {"champion": 1, "challenger": 2}
    assert (
        G.gate(runs["equal"], runs["champion"]).model_version is None
    )  # a runs:/ URI names no version


# ---------------------------------------------------------------- the comparison report (#1101)


def test_every_number_of_the_comparison_table_is_a_metric_of_the_gate_run(store):
    client, _, runs = store
    result = G.gate(runs["wiggle"], runs["champion"])
    run = client.get_run(result.run_id)
    logged = run.data.metrics
    table = mlflow.load_table(G.COMPARISON_FILE, run_ids=[result.run_id])
    assert list(table.columns) == list(G.COMPARISON_COLUMNS)
    gated = table[table.gated]
    assert sorted(gated.kpi) == sorted(H.NAMES) and set(gated.stratum) == {"all"}
    assert {"capacity_t1", "season_winter"} <= set(
        table.stratum
    )  # the strata, reported and not gated
    assert table[~table.gated][["threshold", "margin"]].isna().all().all()
    assert logged["threshold_correlation"] == result.thresholds["correlation"]

    def same(value, metric):  # log_table writes JSON through pandas, to 10 decimal places
        return value == pytest.approx(logged[metric], rel=0, abs=G.TABLE_DECIMALS_TOLERANCE)

    for row in table.itertuples():
        key = row.kpi if row.stratum == "all" else f"{row.stratum}_{row.kpi}"
        assert same(row.champion, f"champion_{key}") and same(row.challenger, f"challenger_{key}")
        if row.gated:
            assert same(row.threshold, f"threshold_{row.kpi}") and same(
                row.margin, f"margin_{row.kpi}"
            )


def test_the_report_names_the_verdict_the_runs_and_the_failures_but_no_figure(store):
    client, _, runs = store
    result = G.gate(runs["wiggle"], runs["champion"])
    run = client.get_run(result.run_id)
    text = mlflow.artifacts.load_text(f"{run.info.artifact_uri}/{G.REPORT_FILE}")
    assert text.startswith("# Promotion gate: failed")
    assert runs["wiggle"] in text and runs["champion"] in text and "runs:/wiggle/model" in text
    assert "no registered evaluation set" in text and "Baseline: none" in text
    assert "## Failed thresholds" in text and "correlation" in text
    passed = G.gate(runs["better"], runs["champion"])
    text = mlflow.artifacts.load_text(
        f"{client.get_run(passed.run_id).info.artifact_uri}/{G.REPORT_FILE}"
    )
    assert text.startswith("# Promotion gate: passed") and "## Failed thresholds" not in text
    assert (
        "toy version" not in text and "models:/toy@challenger" in text
    )  # no model_name tags: the model_uri


def test_the_report_names_the_baseline_its_regressions_and_the_cleared_failures(store):
    client, exp, runs = store
    regressed = _with_invariants(
        client,
        scored(1.05 * BIG, "runs:/report-regressed/model"),
        pv_shapes_differ=True,
        pv_peak_within_capacity=False,
    )
    baseline = _baseline(client, exp)
    result = G.gate(regressed, runs["champion"], baseline_run_id=baseline)
    run = client.get_run(result.run_id)
    text = mlflow.artifacts.load_text(f"{run.info.artifact_uri}/{G.REPORT_FILE}")
    assert f"Baseline: run `{baseline}`" in text
    regressions = text.split("## Regressions against the baseline")[1].split("##")[0]
    assert "pv_peak_within_capacity" in regressions
    assert (
        "- pv_shapes_differ (#9999)" in text.split("## Known failures cleared pending promotion")[1]
    )


def test_the_report_names_where_the_challengers_output_came_from(store):
    client, _, runs = store
    shadowed = scored(1.05 * BIG, "models:/toy@challenger")
    client.set_tag(shadowed, G.ESTIMATE_RUN_TAG, "shadow-1")
    for run_id, line in (
        (shadowed, "shadow run `shadow-1`"),
        (runs["better"], "predicted in the evaluation run"),
    ):
        gate = client.get_run(G.gate(run_id, runs["champion"]).run_id)
        text = mlflow.artifacts.load_text(f"{gate.info.artifact_uri}/{G.REPORT_FILE}")
        assert f"- Challenger's output: {line}\n" in text


# ---------------------------------------------------------------- the characterization baseline (decision 0082 point 1, #1240)


def _with_invariants(client, run_id, **passed):
    """The run with every invariant's metric logged: passing unless named False."""
    from dt.validate import characterization as C

    for name in C.INVARIANTS:
        client.log_metric(run_id, f"invariant_{name}", float(passed.get(name, True)))
    return run_id


def _baseline(client, exp):
    """A baseline run whose PV shape invariant is a known failure."""
    from dt.validate import characterization as C

    run = client.create_run(
        exp, tags={C.BASELINE_TAG: "true", "known_failure_pv_shapes_differ": "#9999"}
    )
    return _with_invariants(client, run.info.run_id, pv_shapes_differ=False)


def test_a_known_failure_still_failing_does_not_block_the_gate(store):
    client, exp, runs = store
    challenger = _with_invariants(
        client, scored(1.05 * BIG, "runs:/known/model"), pv_shapes_differ=False
    )
    baseline = _baseline(client, exp)
    result = G.gate(challenger, runs["champion"], baseline_run_id=baseline)
    assert result.passed and result.regressions == [] and result.cleared == {}
    run = client.get_run(result.run_id)
    assert run.data.tags["baseline_run_id"] == baseline and G.CLEARED_TAG not in run.data.tags
    assert run.data.metrics["baseline_regressions"] == 0
    assert run.data.metrics["baseline_invariant_pv_shapes_differ"] == 0


def test_an_invariant_that_passed_on_the_baseline_and_fails_blocks_the_gate(store):
    client, exp, runs = store
    challenger = _with_invariants(
        client,
        scored(1.05 * BIG, "runs:/regressed/model"),
        pv_shapes_differ=False,
        pv_peak_within_capacity=False,
    )
    result = G.gate(challenger, runs["champion"], baseline_run_id=_baseline(client, exp))
    assert all(m >= 0 for m in result.margins.values()), "better on every KPI"
    assert not result.passed and len(result.regressions) == 1
    assert "pv_peak_within_capacity" in result.regressions[0]
    run = client.get_run(result.run_id)
    assert run.data.tags["promotion_gate"] == "failed" and run.data.metrics["baseline_regressions"] == 1
    text = mlflow.artifacts.load_text(f"{run.info.artifact_uri}/{G.REGRESSIONS_FILE}")
    assert "pv_peak_within_capacity" in text


def test_a_known_failure_now_passing_is_tagged_cleared_pending_promotion(store):
    client, exp, runs = store
    challenger = _with_invariants(client, scored(1.05 * BIG, "runs:/cleared/model"))
    baseline = _baseline(client, exp)
    result = G.gate(challenger, runs["champion"], baseline_run_id=baseline)
    assert result.passed and result.cleared == {"pv_shapes_differ": "#9999"}
    assert client.get_run(result.run_id).data.tags[G.CLEARED_TAG] == "pv_shapes_differ:#9999"
    assert client.get_run(baseline).data.tags["known_failure_pv_shapes_differ"] == "#9999"
    assert G.main([challenger, runs["champion"], "--baseline", baseline]) == 0


def test_a_challenger_without_invariants_is_refused_against_a_baseline(store):
    client, exp, runs = store
    with pytest.raises(ValueError, match="lacks the invariants"):
        G.gate(runs["better"], runs["champion"], baseline_run_id=_baseline(client, exp))


# ---------------------------------------------------------------- refusals


def test_the_evaluation_set_digest_follows_the_truth_not_the_estimate(store):
    client, _, runs = store
    champion, better = client.get_run(runs["champion"]), client.get_run(runs["better"])
    assert champion.data.tags["evaluation_set_digest"] == better.data.tags["evaluation_set_digest"]
    # the input dataset's own digest hashes the estimate column too: it cannot be the gate's test
    assert (
        champion.inputs.dataset_inputs[0].dataset.digest
        != better.inputs.dataset_inputs[0].dataset.digest
    )
    _, tru, cap = frames(BIG)
    assert M.evaluation_set_digest(tru, cap) == champion.data.tags["evaluation_set_digest"]
    late = tru.copy()
    late.iloc[-1, -1] += 1.0
    assert M.evaluation_set_digest(late, cap) != M.evaluation_set_digest(tru, cap)


def test_a_different_evaluation_set_is_refused(store):
    _, _, runs = store
    other = scored(1.05 * BIG * 1.001, "runs:/other/model", truth_scale=1.001)
    with pytest.raises(ValueError, match="evaluation_set_digest"):
        G.gate(other, runs["champion"])
    assert G.main([other, runs["champion"]]) == 2


@pytest.mark.parametrize("tag", ["kpi_set", "evaluation_protocol"])
def test_a_different_tag_is_refused(store, tag):
    client, _, runs = store
    run_id = scored(1.05 * BIG, "runs:/tagged/model")
    client.set_tag(run_id, tag, "something else")
    with pytest.raises(ValueError, match=tag):
        G.gate(run_id, runs["champion"])


def test_runs_on_different_versions_of_the_registered_set_are_refused(store):
    client, exp, runs = store
    one = scored(1.05 * BIG, "runs:/set-one/model")
    two = scored(1.1 * BIG, "runs:/set-two/model")
    for run_id, version in ((one, "1"), (two, "2")):
        client.set_tag(run_id, "evaluation_set", "evaluation_set")
        client.set_tag(run_id, "evaluation_set_version", version)
    with pytest.raises(ValueError, match="evaluation_set_version"):
        G.gate(one, two)
    with pytest.raises(ValueError, match="evaluation_set: challenger 'evaluation_set', champion None"):
        G.gate(one, runs["champion"])  # a run on a registered set against one on none
    assert G.main([one, two]) == 2
    client.set_tag(two, "evaluation_set_version", "1")
    result = G.gate(one, two)
    assert result.passed
    gate_tags = client.get_run(result.run_id).data.tags
    assert gate_tags["evaluation_set"] == "evaluation_set" and gate_tags["evaluation_set_version"] == "1"
    baseline = _baseline(client, exp)
    with pytest.raises(ValueError, match="challenger 'evaluation_set', baseline None"):
        G.gate(_with_invariants(client, one), two, baseline_run_id=baseline)


def test_a_missing_kpi_is_refused(store):
    client, _, runs = store
    source = client.get_run(runs["better"])
    with mlflow.start_run() as run:
        mlflow.set_tags({k: source.data.tags[k] for k in (*G.COMPARABLE_TAGS, "model_uri")})
        mlflow.log_metrics(
            {k: v for k, v in source.data.metrics.items() if k != "peak_error_rate_pct"}
        )
    with pytest.raises(ValueError, match="peak_error_rate_pct"):
        G.gate(run.info.run_id, runs["champion"])
    with pytest.raises(ValueError, match="champion"):
        G.gate(runs["champion"], run.info.run_id)
