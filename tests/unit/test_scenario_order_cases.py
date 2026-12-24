"""The shared order-of-parts vectors (#1857), tests/fixtures/scenario_order_cases.json, held to the API's rule: each case through `ScenarioSpec` is accepted
or refused as the file says, and a refusal names the case's position and rule. The web form's `orderProblems` (web/src/data/scenarioOrder.ts) runs the same
file in web/src/regions/whatif/order.test.ts, so the form and the API cannot drift apart unseen."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pddt_scenarios.spec import ScenarioSpec
from tests.unit.scenario_fixture_specs import with_schedule

CASES = json.loads((Path(__file__).parents[1] / "fixtures" / "scenario_order_cases.json").read_text(encoding="utf-8"))["cases"]
BASE_CASE = {"model_name": "estimate", "weather_year": 2024}
# In-range sizes of each type, so only the order can refuse a case.
SIZES = {
    "add_pv": {"size_kw": 500},
    "add_load": {"size_kw": 500, "profile": "flat"},
    "add_storage": {"power_kw": 300, "duration_h": 2},
}
# The words of the validator's message for each rule, with the case's position.
REFUSAL = {
    "pv_after_store": "modification {position} adds PV after the",
    "capture_without_pv": "modification {position} is a capture store with no add_pv before it",
    "second_capture": "modification {position} is a second capture store",
}


def _spec(parts: list[dict[str, str]]) -> dict[str, object]:
    return {"base_case": BASE_CASE, "modifications": [{"station_id": "s1", **SIZES[p["type"]], **p} | with_schedule(p) for p in parts]}


def test_the_cases_cover_every_rule_and_the_accepted_orders_the_brief_names():
    assert {c["rule"] for c in CASES if not c["accepted"]} == set(REFUSAL)
    assert {"PV, peak shave", "PV, capture", "load, PV, capture", "PV, reverse flow, PV", "a single PV"} <= {c["name"] for c in CASES}
    # a schedule store adds no rule of its own (#1968): before a PV, and before a capture store that has its PV
    assert {"schedule, PV", "PV, schedule, capture"} <= {c["name"] for c in CASES if c["accepted"]}
    # an arbitrage store takes the peak-shaving rule (#2048): after its PV, never before one
    assert "PV, arbitrage" in {c["name"] for c in CASES if c["accepted"]}
    assert "arbitrage, PV" in {c["name"] for c in CASES if not c["accepted"]}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_each_case_is_accepted_or_refused_as_the_file_says(case: dict[str, object]):
    parts = case["parts"]
    assert isinstance(parts, list)
    if case["accepted"]:
        ScenarioSpec.model_validate(_spec(parts))
        return
    with pytest.raises(ValidationError, match=REFUSAL[str(case["rule"])].format(position=case["position"])):
        ScenarioSpec.model_validate(_spec(parts))
