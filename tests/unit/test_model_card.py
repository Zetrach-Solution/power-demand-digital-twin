"""dt/registry/model_card.py: the run model card of a fixture run (plain objects shaped as MLflow's `Run`; nothing here is real data)."""

import json
import re
from types import SimpleNamespace as NS

import pytest

from dt.registry import model_card as MC
from dt.validate import evaluation_harness as H

COMMIT = "0123456789abcdef0123456789abcdef01234567"
TAGS = {
    "model_name": "m-candidates", "model_version": "3", "model_alias": "challenger", "image_digest": "sha256:" + "ab" * 32,
    "mlflow.source.git.commit": COMMIT, "engine": "m", "environment": "dev", "promotable": "false", "dag_run_id": "none",
    "input_snapshot_sha256": "ef" * 32, "kpi_in_sample": "true", "kpi_source_run_id": "e" * 32, "estimate_outputs": "pending",
}
PARAMS = {"fiscal_year": "2024", "areas": "TEPCO,KANSAI", "model_version": "3"}
KPIS = {name: float(i) / 10 + 0.07 for i, name in enumerate(H.NAMES, 1)}
DERIVED = {"calibration_area_load_factor_recomputed": 0.413}
INPUTS = {"s.parquet": "sha256:" + "cd" * 32, "truth/t.parquet": "sha256:" + "9a" * 32}
OUTPUTS = {"hourly_TEPCO.parquet": {"sha256": "sha256:" + "11" * 32, "rows": 17}, "derived_TEPCO.json": {"sha256": "sha256:" + "22" * 32, "rows": None}}
VERSION_TAGS = {"git_sha": COMMIT, "image_digest": TAGS["image_digest"], "input_snapshot_sha256": "5a" * 32, "dbt_manifest_sha256": "6b" * 32,
                "validation_status": "validated", "promotion_gate_run_id": "d" * 32}
OLD_VERSION_TAGS = {"git_sha": COMMIT, "image_digest": TAGS["image_digest"]}
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")


def run(metrics=None, tags=TAGS):
    inputs = [NS(dataset=NS(name=n, digest=d[7:39]), tags=[NS(key="digest", value=d)]) for n, d in INPUTS.items()]
    return NS(info=NS(run_id="f" * 32), data=NS(tags=dict(tags), params=PARAMS, metrics=dict({**KPIS, **DERIVED} if metrics is None else metrics)),
              inputs=NS(dataset_inputs=inputs))


def test_every_section_and_every_value_of_the_run_appears():
    text, facts = MC.render(run(), VERSION_TAGS, OUTPUTS)
    assert text.splitlines()[0] == "Every value on this card is this estimate run's own, read from its MLflow run: none is a published figure."
    headings = re.findall(r"^## (.+)$", text, re.M)
    assert headings == ["Model details", "Data", "Evaluation", "Fit", "Monitoring", "Intended use", "Out-of-scope use", "Limitations", "Governance"]
    for value in (*KPIS.values(), *DERIVED.values()):
        assert f"`{value!r}`" in text
    for name in (*KPIS, *DERIVED):
        assert f"| {name} |" in text
    for name, digest in INPUTS.items():
        assert f"| `{name}` | `{digest}` |" in text
    assert f"| input_snapshot_sha256 | `{TAGS['input_snapshot_sha256']}` |" in text and "| kpi_in_sample | `true` |" in text
    assert "in-sample: their scoring holds the calibration area, TEPCO" in text
    for tag in ("input_snapshot_sha256", "dbt_manifest_sha256"):
        assert f"| version_{tag} | `{VERSION_TAGS[tag]}` |" in text
    for tag in ("validation_status", "promotion_gate_run_id"):
        assert f"| version_{tag} | `{VERSION_TAGS[tag]}` |" in text and facts["model_details"][f"version_{tag}"] == VERSION_TAGS[tag]
    assert f"{MC.REPOSITORY}/blob/{COMMIT}/docs/MODEL_CARD.md#out-of-scope-use" in text
    assert facts["monitoring"] == {"output_tests": "passed", "output_tests_selector": "tag:estimate_outputs", "files": 2, "rows": 17}
    assert facts["evaluation"]["kpis"] == KPIS and facts["fit"] == DERIVED and json.loads(json.dumps(facts)) == facts


def test_a_kpi_the_run_lacks_is_shown_absent_never_zero():
    lacking = H.NAMES[0]
    text, facts = MC.render(run({k: v for k, v in KPIS.items() if k != lacking}), VERSION_TAGS)
    assert f"| {lacking} | not recorded |" in text and facts["evaluation"]["kpis"][lacking] is None
    assert "| output tests (check_outputs) | not recorded |" in text and facts["monitoring"]["files"] is None
    assert "## Fit\n\nThe quantities" in text and "\nnot recorded\n" in text  # no derived quantity: absent, not an empty table
    out_of_sample = MC.render(run(tags={**TAGS, "kpi_in_sample": "false"}), VERSION_TAGS)[0]
    assert "in-sample" not in out_of_sample.replace("kpi_in_sample", "")


def test_a_version_registered_before_its_data_was_recorded_reads_not_recorded():
    text, facts = MC.render(run(), OLD_VERSION_TAGS, OUTPUTS)
    for tag in ("input_snapshot_sha256", "dbt_manifest_sha256"):
        assert f"| version_{tag} | not recorded |" in text and facts["data"][f"version_{tag}"] is None
    for tag in ("validation_status", "promotion_gate_run_id"):
        assert f"| version_{tag} | not recorded |" in text and facts["model_details"][f"version_{tag}"] is None


@pytest.mark.parametrize("outputs", [OUTPUTS, None])
def test_no_number_is_typed_every_one_comes_from_the_run(outputs):
    text, _ = MC.render(run(), VERSION_TAGS, outputs)
    fixture = json.dumps([TAGS, PARAMS, KPIS, DERIVED, INPUTS, outputs, VERSION_TAGS, "f" * 32])
    derived_from_outputs = {"2", "17"} if outputs else set()  # the file count and the row total of `outputs.json`
    allowed = set(NUMBER.findall(fixture)) | derived_from_outputs
    assert set(NUMBER.findall(text)) <= allowed
