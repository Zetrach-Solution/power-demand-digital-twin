"""The promotion gate (decision 0080 point 4, #1178): a challenger's evaluation run against the champion's, on one primary metric and seven
guardrails, by MLflow's `validate_evaluation_results` and a `MetricThreshold` per metric. It decides and records; it moves no alias.

    from dt.validate import promotion_gate as G

    result = G.gate("<challenger evaluation run id>", "<champion evaluation run id>")
    result.passed, result.run_id, result.margins

or, as a task (`pgdt_pins.task("promotion_gate", "dt.validate.promotion_gate:main", ..., args="<challenger> <champion>")`): exit 0 when
the gate passes, 1 when it fails, 2 when it refuses the comparison.

The runs are those `dt/validate/evaluation_mlflow.evaluate` writes. The gate refuses (ValueError) two runs that do not share their tags
`kpi_set`, `evaluation_protocol` and `evaluation_set_digest`, or whose registered evaluation sets differ in name or version (SET_TAGS, the
tags `evaluation_set.tags` sets; with `baseline_run_id`, the baseline's too), or that lack one of the eight KPIs, or a champion that lacks a
guardrail's bootstrap interval. `evaluation_set_digest` is the full-content hash of the evaluation set without the estimate: the input dataset's own
digest hashes the estimate column as well, so it differs between any two models and cannot tell whether they were judged on one truth.

The metrics, named from `evaluation_harness.KPIS` with its direction, never retyped:
- the primary metric is the first KPI, the hourly error rate. The challenger passes when it is strictly better than the champion's;
- the other seven KPIs are guardrails. A lower-is-better guardrail may not exceed the champion's value plus its tolerance; a
  greater-is-better one (the correlation) may not fall below the champion's value minus its tolerance.

The tolerance rule (decision 0026 point 4: a change to it is a visible diff, and `tests/unit/test_promotion_gate.py` pins it): **a guardrail's
tolerance is half the width of the champion's bootstrap confidence interval for that KPI**, `(<kpi>_ci_high - <kpi>_ci_low) / 2`, read
from the champion's run at gate time. It is derived from the champion's own sampling uncertainty over stations (the harness's `bootstrap`),
never configured and never fitted to a score (discipline 5). A champion whose interval has zero width (every station alike) gives a zero
tolerance: the challenger may not be worse at all.

`MetricThreshold` in MLflow 3.18.1, read in its source: `threshold` is an absolute bound, `<=` when lower is better and `>=` when greater
is better; `min_absolute_change` and `min_relative_change` ask the candidate to *improve* on the baseline by at least that much, and
`min_absolute_change` must be positive, so neither can express "no worse than the champion by more than a tolerance". Every threshold
here is therefore a `threshold`, computed from the champion's values. The primary's is the next float below the champion's value (above,
were greater better), `math.nextafter`, which makes the inclusive comparison a strict one; a tie does not pass.

The gate run, one per call, in the experiment of the challenger's run: the thresholds as `promotion_gate/thresholds.json` (`log_dict`);
the tags `challenger_run_id`, `champion_run_id` and `promotion_gate` (`passed` or `failed`); per KPI the metrics `challenger_<kpi>`,
`champion_<kpi>` and `margin_<kpi>`, the margin being the challenger's distance to its threshold, positive on the good side. The gate
decides on the figures of `all` only. Every other figure of both runs, the intervals and the strata (`capacity_t*_`, `season_*`, a caller's
strata), is copied beside the decision as `challenger_<key>` and `champion_<key>`, reported and not gated: decision 0080 never reports a
KPI as one pooled figure alone. When the challenger run's `model_uri` tag names a registered model version (`models:/<name>/<version>`
or `models:/<name>@<alias>`), that version gets the tags `validation_status` (`validated` on a pass, `rejected` on a failure) and `promotion_gate_run_id`: the verdict is the promotion
recommendation, recorded on the version and acted on only by an approved release.

The comparison report (decision 0080 point 4, #1101) is two artifacts of the gate run, written from its own metrics (each threshold is
logged too, as `threshold_<kpi>`), so every number in them is a metric of the gate run (in the table to the 10 decimal places pandas'
`to_json`, which `log_table` uses, keeps): `promotion_gate/comparison.json` (`log_table`),
one row per KPI figure of either run, `all` and every stratum, with the KPI, the stratum, the champion's and the challenger's value, and
for the gated figures of `all` the threshold and the margin; and `promotion_gate/report.md`: the verdict, the two versions (the runs'
`model_name` and `model_version` tags, else their `model_uri`) and runs, where the challenger's output came from (the shadow run its
evaluation run's tag `estimate_run_id` names, else predicted in the evaluation run), the evaluation set `name@version` and its digest, the baseline,
the challenger's `in_sample`, the regressions and the cleared known failures. The report carries no figure.

The characterization baseline (decision 0082 point 1, #1240). With `baseline_run_id`, the challenger's run is also compared with the
baseline run by `characterization.compare` (the challenger's run carries its invariants and golden samples, `characterization.characterize`;
`byte_identical` for a change claimed byte-identical). A regression, an invariant that passed on the baseline and fails or a golden-sample
difference, fails the gate as a broken guardrail does. The gate run then also records the tag `baseline_run_id`, per invariant the metric
`baseline_invariant_<name>` beside the challenger's, the metric `baseline_regressions` (their count) and the regressions in
`promotion_gate/regressions.txt`. A known failure of the baseline that still fails is not a regression; one that now passes is named in the
tag `cleared_pending_promotion` (`<invariant>:<issue>`, comma-separated), and clears only when the challenger is promoted.
"""

import argparse
import math
import sys
from dataclasses import dataclass, field

import pandas as pd

from dt.registry import model_registry as R
from dt.validate import evaluation_harness as H

PRIMARY, _, PRIMARY_GREATER_IS_BETTER = H.KPIS[0]
GUARDRAILS = tuple((name, better) for name, _, better in H.KPIS[1:])
GREATER_IS_BETTER = {name: better for name, _, better in H.KPIS}
TOLERANCE_RULE = "half the width of the champion's bootstrap confidence interval"

PASSED, FAILED = "passed", "failed"
THRESHOLDS_FILE = "promotion_gate/thresholds.json"
FAILURES_FILE = "promotion_gate/failures.txt"
REGRESSIONS_FILE = "promotion_gate/regressions.txt"
COMPARISON_FILE = "promotion_gate/comparison.json"
REPORT_FILE = "promotion_gate/report.md"
COMPARISON_COLUMNS = ("kpi", "stratum", "champion", "challenger", "threshold", "margin", "gated")
TABLE_DECIMALS_TOLERANCE = (
    1e-10  # log_table writes JSON through pandas' to_json, which keeps 10 decimal places
)
CLEARED_TAG = "cleared_pending_promotion"
# The tags an evaluation run of a registered version carries (dt/validate/challenger.py, `score`), read into the report when present.
MODEL_NAME_TAG, MODEL_VERSION_TAG, IN_SAMPLE_TAG = "model_name", "model_version", "in_sample"
ESTIMATE_RUN_TAG = "estimate_run_id"  # the shadow run whose output the evaluation run scored
_BATCH = 1000  # MLflow's log_batch takes at most 1,000 metrics a call


@dataclass
class GateResult:
    """The gate's decision: `passed`, the gate run's id, each KPI's threshold and margin, MLflow's failure message (empty on a pass), and
    the registered model version tagged (`<name>/<version>`), if any."""

    passed: bool
    run_id: str
    thresholds: dict[str, float]
    margins: dict[str, float]
    message: str = ""
    model_version: str | None = None
    challenger: dict[str, float] = field(default_factory=dict)
    champion: dict[str, float] = field(default_factory=dict)
    regressions: list[str] = field(default_factory=list)
    cleared: dict[str, str] = field(default_factory=dict)


def tolerances(champion_metrics):
    """{guardrail: tolerance}: half the width of the champion's bootstrap interval of the KPI. ValueError when an interval is missing."""
    missing = [
        f"{name}_ci_{end}"
        for name, _ in GUARDRAILS
        for end in ("low", "high")
        if f"{name}_ci_{end}" not in champion_metrics
    ]
    if missing:
        raise ValueError(f"the champion's run lacks the intervals {missing}")
    return {
        name: (
            float(champion_metrics[f"{name}_ci_high"]) - float(champion_metrics[f"{name}_ci_low"])
        )
        / 2
        for name, _ in GUARDRAILS
    }


def limits(champion_metrics):
    """{KPI: the bound the challenger's value is held to}: the primary's next float on the good side of the champion's value, each
    guardrail's champion value moved by its tolerance towards the bad side."""
    tol = tolerances(champion_metrics)
    out = {
        PRIMARY: math.nextafter(
            float(champion_metrics[PRIMARY]), math.inf if PRIMARY_GREATER_IS_BETTER else -math.inf
        )
    }
    for name, better in GUARDRAILS:
        value = float(champion_metrics[name])
        out[name] = value - tol[name] if better else value + tol[name]
    return out


def thresholds(champion_metrics):
    """{KPI: MetricThreshold} for `mlflow.validate_evaluation_results`, from the champion's run metrics (`limits`)."""
    from mlflow.models import MetricThreshold

    return {
        name: MetricThreshold(threshold=bound, greater_is_better=GREATER_IS_BETTER[name])
        for name, bound in limits(champion_metrics).items()
    }


def margin(name, value, bound):
    """The challenger's distance to its bound, positive on the good side."""
    return value - bound if GREATER_IS_BETTER[name] else bound - value


COMPARABLE_TAGS = ("kpi_set", "evaluation_protocol", "evaluation_set_digest")
# The registered evaluation set's name and version (dt/validate/evaluation_set.py, #1254): two runs on different versions are refused; a run
# scored before any set was registered carries neither, and is comparable only with another such run.
SET_TAGS = ("evaluation_set", "evaluation_set_version")


def same_set(run, other, roles=("challenger", "champion")):
    """ValueError unless the two runs carry the same SET_TAGS (both absent counts as the same)."""
    for tag in SET_TAGS:
        a, b = run.data.tags.get(tag), other.data.tags.get(tag)
        if a != b:
            raise ValueError(f"the runs differ in {tag}: {roles[0]} {a!r}, {roles[1]} {b!r}")


def comparable(challenger, champion):
    """ValueError unless the two runs share the tags COMPARABLE_TAGS and SET_TAGS and both log all eight KPIs."""
    for tag in COMPARABLE_TAGS:
        a, b = challenger.data.tags.get(tag), champion.data.tags.get(tag)
        if a is None or b is None or a != b:
            raise ValueError(f"the runs differ in {tag}: challenger {a!r}, champion {b!r}")
    same_set(challenger, champion)
    for role, run in (("challenger", challenger), ("champion", champion)):
        missing = [name for name in H.NAMES if name not in run.data.metrics]
        if missing:
            raise ValueError(f"the {role}'s run lacks the KPIs {missing}")


def _model_version(client, model_uri):
    """The registered model version a `models:/` URI names, or None."""
    from mlflow.exceptions import MlflowException

    if not model_uri or not model_uri.startswith("models:/"):
        return None
    ref = model_uri[len("models:/") :]
    try:
        if "@" in ref:
            name, alias = ref.split("@", 1)
            return client.get_model_version_by_alias(name, alias)
        name, _, version = ref.rpartition("/")
        return client.get_model_version(name, version) if name and version.isdigit() else None
    except MlflowException:
        return None


def _figure(key):
    """(KPI, stratum) of a run metric that is a KPI's point figure (`<kpi>` of `all`, `<stratum>_<kpi>`), or None (intervals, counts,
    invariants)."""
    if key in H.NAMES:
        return key, "all"
    for name in H.NAMES:
        if key.endswith(f"_{name}"):
            return name, key[: -len(name) - 1]
    return None


def _number(value):
    return None if value is None else float(value)  # as the gate run logs it


def comparison(figures):
    """The comparison table, one row per KPI figure of either run (COMPARISON_COLUMNS), every number read from the gate run's `figures`:
    `champion_<key>`, `challenger_<key>`, and for the gated figures of `all` `threshold_<kpi>` and `margin_<kpi>`. A figure one run lacks
    is None."""
    keys = {k.split("_", 1)[1] for k in figures if k.startswith(("champion_", "challenger_"))}
    rows = []
    for key in sorted(keys):
        found = _figure(key)
        if found is None:
            continue
        kpi, stratum = found
        gated = stratum == "all"
        rows.append(
            {
                "kpi": kpi,
                "stratum": stratum,
                "champion": _number(figures.get(f"champion_{key}")),
                "challenger": _number(figures.get(f"challenger_{key}")),
                "threshold": _number(figures.get(f"threshold_{kpi}")) if gated else None,
                "margin": _number(figures.get(f"margin_{kpi}")) if gated else None,
                "gated": gated,
            }
        )
    return rows


def _model(run):
    """The registered version an evaluation run scored, `<name> version <n>`, or its `model_uri`."""
    tags = run.data.tags
    if MODEL_NAME_TAG in tags and MODEL_VERSION_TAG in tags:
        return f"{tags[MODEL_NAME_TAG]} version {tags[MODEL_VERSION_TAG]}"
    return tags.get("model_uri", "no registered version")


def report(passed, challenger, champion, *, baseline_run_id, regressions, cleared, message):
    """The gate's report in Markdown: the verdict, both versions and runs, the evaluation set, the baseline, `in_sample`, the regressions
    and the cleared known failures. No figure: those are `COMPARISON_FILE`'s."""
    tags = challenger.data.tags
    the_set = (
        f"{tags['evaluation_set']}@{tags['evaluation_set_version']}"
        if all(t in tags for t in SET_TAGS)
        else "no registered evaluation set"
    )
    lines = [
        f"# Promotion gate: {PASSED if passed else FAILED}",
        "",
        "The verdict is the promotion recommendation; promotion itself is an approved release (decision 0080 point 4).",
        "",
        f"- Challenger: {_model(challenger)}, evaluation run `{challenger.info.run_id}`",
        "- Challenger's output: "
        + (
            f"shadow run `{tags[ESTIMATE_RUN_TAG]}`"
            if ESTIMATE_RUN_TAG in tags
            else "predicted in the evaluation run"
        ),
        f"- Champion: {_model(champion)}, evaluation run `{champion.info.run_id}`",
        f"- Evaluation set: `{the_set}`, digest `{tags['evaluation_set_digest']}`",
        f"- Baseline: {f'run `{baseline_run_id}`' if baseline_run_id else 'none'}",
        f"- In-sample: {tags.get(IN_SAMPLE_TAG, 'not recorded')}",
        f"- Figures: `{COMPARISON_FILE}`",
        "",
        "## Regressions against the baseline",
        "",
        *([f"- {r}" for r in regressions] or ["None."]),
        "",
        "## Known failures cleared pending promotion",
        "",
        *([f"- {n} ({i})" for n, i in cleared.items()] or ["None."]),
    ]
    if message:
        lines += ["", "## Failed thresholds", "", "```", message, "```"]
    return "\n".join(lines) + "\n"


def gate(
    challenger_run_id, champion_run_id, *, baseline_run_id=None, byte_identical=False, client=None
):
    """Hold the challenger's evaluation run to the champion's, and to the characterization baseline when `baseline_run_id` is given, and
    record the decision in a gate run (see the module's docstring). Returns a GateResult; a failed gate does not raise. ValueError when
    the runs are not comparable."""
    import mlflow
    from mlflow import MlflowClient
    from mlflow.entities import Metric
    from mlflow.models import EvaluationResult
    from mlflow.models.evaluation.validation import ModelValidationFailedException

    from dt.validate import characterization as C

    client = client or MlflowClient()
    challenger, champion = client.get_run(challenger_run_id), client.get_run(champion_run_id)
    comparable(challenger, champion)
    if baseline_run_id:
        same_set(challenger, client.get_run(baseline_run_id), ("challenger", "baseline"))
    against = (
        C.compare(challenger_run_id, baseline_run_id, byte_identical, client=client)
        if baseline_run_id
        else None
    )
    ours, theirs = dict(challenger.data.metrics), dict(champion.data.metrics)
    bounds = limits(theirs)
    tol = tolerances(theirs)
    try:
        mlflow.validate_evaluation_results(
            thresholds(theirs),
            EvaluationResult({n: ours[n] for n in H.NAMES}, {}, run_id=challenger_run_id),
            EvaluationResult({n: theirs[n] for n in H.NAMES}, {}, run_id=champion_run_id),
        )
        passed, message = True, ""
    except ModelValidationFailedException as exc:
        passed, message = False, exc.message
    margins = {n: margin(n, ours[n], bounds[n]) for n in H.NAMES}
    regressions = against.regressions if against else []
    cleared = against.cleared if against else {}
    passed = passed and not regressions
    baseline_tags = {}
    if against:
        baseline_tags["baseline_run_id"] = baseline_run_id
        if cleared:
            baseline_tags[CLEARED_TAG] = ",".join(f"{n}:{i}" for n, i in cleared.items())

    run = client.create_run(
        challenger.info.experiment_id,
        run_name="promotion-gate",
        tags={
            "challenger_run_id": challenger_run_id,
            "champion_run_id": champion_run_id,
            "promotion_gate": PASSED if passed else FAILED,
            **{tag: challenger.data.tags[tag] for tag in COMPARABLE_TAGS},
            **{tag: challenger.data.tags[tag] for tag in SET_TAGS if tag in challenger.data.tags},
            **baseline_tags,
        },
    )
    gate_id = run.info.run_id
    client.log_dict(
        gate_id,
        {
            n: {
                "role": "primary" if n == PRIMARY else "guardrail",
                "greater_is_better": GREATER_IS_BETTER[n],
                "champion": theirs[n],
                "tolerance": tol.get(n),
                "tolerance_rule": None if n == PRIMARY else TOLERANCE_RULE,
                "threshold": bounds[n],
                "strict": n == PRIMARY,
            }
            for n in H.NAMES
        },
        THRESHOLDS_FILE,
    )
    if message:
        client.log_text(gate_id, message, FAILURES_FILE)
    if regressions:
        client.log_text(gate_id, "\n".join(regressions) + "\n", REGRESSIONS_FILE)
    figures = {f"challenger_{k}": v for k, v in ours.items()}
    figures.update({f"champion_{k}": v for k, v in theirs.items()})
    figures.update({f"margin_{n}": v for n, v in margins.items()})
    figures.update({f"threshold_{n}": v for n, v in bounds.items()})
    if against:
        base = client.get_run(baseline_run_id).data.metrics
        figures.update({f"baseline_invariant_{n}": base[f"invariant_{n}"] for n in C.INVARIANTS})
        figures["baseline_regressions"] = len(regressions)
    stamp = run.info.start_time
    entries = [Metric(k, float(v), stamp, 0) for k, v in sorted(figures.items())]
    for i in range(0, len(entries), _BATCH):
        client.log_batch(gate_id, metrics=entries[i : i + _BATCH])
    client.log_table(
        gate_id,
        pd.DataFrame(comparison(figures), columns=list(COMPARISON_COLUMNS)),
        COMPARISON_FILE,
    )
    client.log_text(
        gate_id,
        report(
            passed,
            challenger,
            champion,
            baseline_run_id=baseline_run_id,
            regressions=regressions,
            cleared=cleared,
            message=message,
        ),
        REPORT_FILE,
    )
    client.set_terminated(gate_id)

    version = _model_version(client, challenger.data.tags.get("model_uri"))
    if version is not None:
        status = R.VALIDATED if passed else R.REJECTED
        client.set_model_version_tag(version.name, version.version, R.VALIDATION_TAG, status)
        client.set_model_version_tag(version.name, version.version, R.GATE_RUN_TAG, gate_id)
    return GateResult(
        passed=passed,
        run_id=gate_id,
        thresholds=bounds,
        margins=margins,
        message=message,
        model_version=None if version is None else f"{version.name}/{version.version}",
        challenger={n: ours[n] for n in H.NAMES},
        champion={n: theirs[n] for n in H.NAMES},
        regressions=list(regressions),
        cleared=dict(cleared),
    )


def main(argv=None):
    """The gate as a task: 0 when it passes, 1 when it fails, 2 when it refuses the comparison."""
    parser = argparse.ArgumentParser(
        prog="dt.validate.promotion_gate",
        description="Hold a challenger's evaluation run to the champion's (decision 0080 point 4).",
    )
    parser.add_argument("challenger_run_id")
    parser.add_argument("champion_run_id")
    parser.add_argument(
        "--baseline", help="the characterization baseline's run id (decision 0082 point 1)"
    )
    parser.add_argument(
        "--byte-identical",
        action="store_true",
        help="with --baseline: compare the golden samples exactly",
    )
    args = parser.parse_args(argv)
    try:
        result = gate(
            args.challenger_run_id,
            args.champion_run_id,
            baseline_run_id=args.baseline,
            byte_identical=args.byte_identical,
        )
    except ValueError as exc:
        print(f"promotion gate refused: {exc}", file=sys.stderr)
        return 2
    print(f"promotion gate {PASSED if result.passed else FAILED}: gate run {result.run_id}")
    for name in H.NAMES:
        print(
            f"  {name}: challenger {result.challenger[name]:.6g}, champion {result.champion[name]:.6g}, "
            f"threshold {result.thresholds[name]:.6g}, margin {result.margins[name]:+.6g}"
        )
    if result.message:
        print(result.message)
    for line in result.regressions:
        print(f"  regression against the baseline: {line}")
    for name, issue in result.cleared.items():
        print(f"  known failure {name} ({issue}) passes: cleared pending promotion")
    return 0 if result.passed else 1
