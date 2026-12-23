"""The run model card (docs/GLOSSARY.md): one complete estimate run's card, rendered from its MLflow run alone (decision 0080 point 8,
decision 0084 point 3), as a model card generated from the tracking store per run (Mitchell et al.; SageMaker and Vertex AI model cards).

`record` (`dt/registry/estimate_job.py`) logs it beside the run's outputs as `model_card.md` and `model_card.json`; `python -m dt estimate-run
card --run RUN` prints an older run's and writes nothing. Its sections follow `docs/MODEL_CARD.md`'s headings. Every value is read from the
run (its tags, params, metrics, logged inputs and `outputs.json`) or from its registered version's tags; none is typed here, and none is a
published figure (discipline 2). A fact the run does not hold is shown as "not recorded", never as zero. The sections that do not change
per run (intended and out-of-scope use, limitations, governance) are links to the model's own card at the run's commit, never copies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from dt.registry import model_registry, tracking

REPOSITORY = "https://github.com/Zetrach-Solution/power-demand-digital-twin"  # orchestration/pgdt_pins.py REPOSITORY
STATIC_CARD = "docs/MODEL_CARD.md"
OUTPUTS_ARTIFACT, MARKDOWN_ARTIFACT, JSON_ARTIFACT = (
    "outputs.json",
    "model_card.md",
    "model_card.json",
)
NOT_RECORDED = "not recorded"
LINKED = {
    "Intended use": "intended-use",
    "Out-of-scope use": "out-of-scope-use",
    "Limitations": "limitations",
    "Governance": "governance",
}


def _facts(
    run: Any, version_tags: Mapping[str, str], outputs: Mapping[str, Any] | None
) -> dict[str, Any]:
    from dt.validate import challenger

    tags, params, metrics = run.data.tags, run.data.params, run.data.metrics
    kpi_names = tracking._kpi_names()
    inputs = [
        {
            "name": i.dataset.name,
            "digest": next((t.value for t in i.tags if t.key == "digest"), None)
            or i.dataset.digest,
        }
        for i in (run.inputs.dataset_inputs if run.inputs else [])
    ]
    rows = None if outputs is None else [v.get("rows") for v in outputs.values()]
    return {
        "model_details": {
            "registered_model": tags.get(model_registry.MODEL_NAME_TAG),
            "version": tags.get(model_registry.MODEL_VERSION_TAG),
            "alias": tags.get("model_alias"),
            "image_digest": tags.get("image_digest"),
            "git_commit": tags.get(tracking.GIT_TAG),
            "version_image_digest": version_tags.get("image_digest"),
            "version_git_sha": version_tags.get("git_sha"),
            "version_validation_status": version_tags.get(model_registry.VALIDATION_TAG),
            "version_promotion_gate_run_id": version_tags.get(model_registry.GATE_RUN_TAG),
            "engine": tags.get("engine"),
            "environment": tags.get("environment"),
            "promotable": tags.get("promotable"),
            "mlflow_run_id": run.info.run_id,
            "dag_run_id": tags.get("dag_run_id"),
        },
        "data": {
            "fiscal_year": params.get("fiscal_year"),
            "areas": params.get("areas"),
            "inputs": inputs,
            "input_snapshot_sha256": tags.get(challenger.INPUT_SNAPSHOT_TAG),
            "version_input_snapshot_sha256": version_tags.get(model_registry.INPUT_SNAPSHOT_TAG),
            "version_dbt_manifest_sha256": version_tags.get(model_registry.MANIFEST_TAG),
        },
        "evaluation": {
            "kpis": {k: metrics.get(k) for k in kpi_names},
            "kpi_in_sample": tags.get("kpi_in_sample"),
            "kpi_source_run_id": tags.get("kpi_source_run_id"),
        },
        "fit": {k: v for k, v in sorted(metrics.items()) if k not in kpi_names},
        "monitoring": {
            "output_tests": None if outputs is None else "passed",
            "output_tests_selector": "tag:estimate_outputs",
            "files": None if outputs is None else len(outputs),
            "rows": None if rows is None else sum(r for r in rows if r is not None),
        },
    }


def _cell(value: Any) -> str:
    return NOT_RECORDED if value is None or value == "" else f"`{value}`"


def _table(rows: Mapping[str, Any]) -> list[str]:
    return ["| | value |", "|---|---|", *(f"| {k} | {_cell(v)} |" for k, v in rows.items()), ""]


def render(
    run: Any, version_tags: Mapping[str, str], outputs: Mapping[str, Any] | None = None
) -> tuple[str, dict[str, Any]]:
    """The card of `run` (an MLflow `Run`) as Markdown and as the same facts in JSON. `version_tags` are its registered version's tags;
    `outputs` is the run's `outputs.json` (each output file's sha256 and rows), None when the run has none."""
    facts = _facts(run, version_tags, outputs)
    d, data, ev, mon = (
        facts["model_details"],
        facts["data"],
        facts["evaluation"],
        facts["monitoring"],
    )
    commit = d["git_commit"]
    lines = [
        "Every value on this card is this estimate run's own, read from its MLflow run: none is a published figure.",
        "",
        f"# Run model card: {_cell(d['registered_model'])} version {_cell(d['version'])}",
        "",
        "## Model details",
        "",
        *_table(d),
        "## Data",
        "",
        *_table({k: v for k, v in data.items() if k != "inputs"}),
        "| input | digest |",
        "|---|---|",
        *(f"| `{i['name']}` | {_cell(i['digest'])} |" for i in data["inputs"]),
        *([] if data["inputs"] else [f"| {NOT_RECORDED} | |"]),
        "",
        "## Evaluation",
        "",
        *_table(ev["kpis"]),
        *_table({k: ev[k] for k in ("kpi_in_sample", "kpi_source_run_id")}),
    ]
    if ev["kpi_in_sample"] == "true":
        lines += [
            f"These KPIs are in-sample: their scoring holds the calibration area, {tracking.IN_SAMPLE_AREA}, whose metered flows the "
            "model was fitted on, so they measure fit, not generalisation (the model card's challenger limitations).",
            "",
        ]
    lines += [
        "## Fit",
        "",
        "The quantities this run derived from data: computed and recorded, never configured.",
        "",
        *(_table(facts["fit"]) if facts["fit"] else [NOT_RECORDED, ""]),
        "## Monitoring",
        "",
        *_table(
            {
                "output tests (check_outputs)": mon["output_tests"],
                "dbt selector": mon["output_tests_selector"],
                f"output files ({OUTPUTS_ARTIFACT})": mon["files"],
                "output rows": mon["rows"],
            }
        ),
    ]
    for heading, anchor in LINKED.items():
        target = (
            f"[{STATIC_CARD}, {heading}]({REPOSITORY}/blob/{commit}/{STATIC_CARD}#{anchor})"
            if commit
            else NOT_RECORDED
        )
        lines += [f"## {heading}", "", f"The model's own card at this run's commit: {target}.", ""]
    facts["links"] = {
        heading: f"{REPOSITORY}/blob/{commit}/{STATIC_CARD}#{anchor}" if commit else None
        for heading, anchor in LINKED.items()
    }
    return "\n".join(lines), facts


def card(run_id: str, client: Any) -> tuple[str, dict[str, Any]]:
    """Read the run, its registered version's tags and its `outputs.json`, and render its card. Reads only; writes nothing."""
    import mlflow

    run = client.get_run(run_id)
    name, version = (
        run.data.tags.get(k)
        for k in (model_registry.MODEL_NAME_TAG, model_registry.MODEL_VERSION_TAG)
    )
    version_tags = (
        dict(client.get_model_version(name, version).tags or {}) if name and version else {}
    )
    held = {a.path for a in client.list_artifacts(run_id)}
    outputs = (
        mlflow.artifacts.load_dict(f"{run.info.artifact_uri}/{OUTPUTS_ARTIFACT}")
        if OUTPUTS_ARTIFACT in held
        else None
    )
    return render(run, version_tags, outputs)
