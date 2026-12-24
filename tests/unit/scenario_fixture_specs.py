"""The scenario specs the shared fixtures hold (tests/fixtures/scenario_*_cases.json): every list of modifications in them, as a spec at
one station and the published weather year, the order cases' accepted ones among them. A test of the spec pins their hashes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from dt.core.fiscal_calendar import fiscal_year_hours
from pddt_scenarios.spec import PUBLISHED_WEATHER_YEAR, ScenarioSpec

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_SIZES = {
    "add_pv": {"size_kw": 1},
    "add_load": {"size_kw": 1},
    "add_storage": {"power_kw": 1, "duration_h": 1},
}


def with_schedule(part: dict[str, Any]) -> dict[str, Any]:
    """A schedule store's plan where a fixture's part names the dispatch and no plan (#1968): charge in the first hour of each day and
    discharge in the second, over the published weather year's hours; nothing for any other part."""
    if part.get("dispatch") != "schedule" or "schedule_kw" in part:
        return {}
    day = [1.0, -1.0] + [0.0] * 22
    return {"schedule_kw": day * (fiscal_year_hours(PUBLISHED_WEATHER_YEAR) // 24)}


def _lists(node: Any, without: str | None = None) -> Iterator[list[dict[str, Any]]]:
    if isinstance(node, dict):
        if without is not None and without in str(node.get("name", "")):
            return
        if node.get("accepted") is not False:
            for key in ("modifications", "parts"):
                parts = node.get(key)
                # a list of parts, not a list of a run's KPI rows by part (which carry `kpi`)
                if isinstance(parts, list) and all("type" in p and "kpi" not in p for p in parts):
                    yield parts
        for value in node.values():
            yield from _lists(value, without)
    elif isinstance(node, list):
        for value in node:
            yield from _lists(value, without)


def fixture_specs(without: str | None = None) -> list[ScenarioSpec]:
    """Every accepted list of modifications in the fixtures, in file and document order, each part at station S1 with a size of 1 where
    it names none; with `without`, none of a case whose name holds it."""
    specs = []
    for path in sorted(FIXTURES.glob("scenario_*_cases.json")):
        for parts in _lists(json.loads(path.read_text(encoding="utf-8")), without):
            mods = [
                {"station_id": "S1"} | _SIZES.get(p["type"], {}) | p | with_schedule(p)
                for p in parts
            ]
            specs.append(
                ScenarioSpec.model_validate(
                    {
                        "base_case": {"model_name": "m", "weather_year": PUBLISHED_WEATHER_YEAR},
                        "modifications": mods,
                    }
                )
            )
    return specs
