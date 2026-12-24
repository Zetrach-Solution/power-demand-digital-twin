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


ARBITRAGE_DAY = [5.0, 5.0] + [15.0] * 16 + [30.0, 30.0] + [15.0] * 4
"""The price curve's day the readers give an arbitrage store that names none (#2048): cheap in hours 0 and 1, dear in 18 and 19."""


def with_schedule(part: dict[str, Any]) -> dict[str, Any]:
    """A schedule store's plan where a fixture's part names the dispatch and no plan (#1968): charge in the first hour of each day and
    discharge in the second, over the published weather year's hours; an arbitrage store's price curve alike (#2048), `ARBITRAGE_DAY`
    every day; nothing for any other part."""
    days = fiscal_year_hours(PUBLISHED_WEATHER_YEAR) // 24
    if part.get("dispatch") == "arbitrage" and "price_yen_per_kwh" not in part:
        return {"price_yen_per_kwh": ARBITRAGE_DAY * days}
    if part.get("dispatch") != "schedule" or "schedule_kw" in part:
        return {}
    day = [1.0, -1.0] + [0.0] * 22
    return {"schedule_kw": day * days}


def _lists(node: Any, without: tuple[str, ...] = ()) -> Iterator[list[dict[str, Any]]]:
    if isinstance(node, dict):
        if any(word in str(node.get("name", "")) for word in without):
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


def fixture_specs(without: tuple[str, ...] = ()) -> list[ScenarioSpec]:
    """Every accepted list of modifications in the fixtures, in file and document order, each part at station S1 with a size of 1 where
    it names none; with `without`, none of a case whose name holds one of its words."""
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
