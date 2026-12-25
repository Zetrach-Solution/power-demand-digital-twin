"""The What-if results reference (`docs/product/guides/what-if-results.md`, #2152) and what a scenario run serves agree both ways.

Each worked request (`docs/product/guides/what-if-examples/*.json`) is a valid `ScenarioSpec`, by the model and by the API contract's
JSON Schema, which this test reads and never writes. Run as the run job runs a station (`job._with_curve`: `engine.run` with its
sensitivities and the storage sizing hint) on synthetic base cases, the examples emit only KPI names the page's table has a row for, and
every row is emitted by some example. Every copy row the table names is a row of `docs/product/copy/headroom.md`, read only.

Each table of the page's "Result files" part names, in order, the columns of the tuple its heading names in `dt.api.scenario_export`, the
tuples the API writes the four files with. Its copy rows are rows of `headroom.md` and `workbench.md`, read only.
"""

from __future__ import annotations

import importlib
import json
import re
from functools import cache
from pathlib import Path

import jsonschema
import pytest
import yaml

from dt.api import scenario_export
from pddt_scenarios.base_case import BaseCase
from pddt_scenarios.engine import ONE_AT_A_TIME, SWEEP_KPIS
from pddt_scenarios.job import _with_curve, station_spec
from pddt_scenarios.spec import PUBLISHED_WEATHER_YEAR, ScenarioSpec
from tests.unit.scenario_strategies import tile_day

REPO = Path(__file__).resolve().parents[2]
PAGE = REPO / "docs" / "product" / "guides" / "what-if-results.md"
EXAMPLES = sorted((PAGE.parent / "what-if-examples").glob("*.json"))
COPY = REPO / "docs" / "product" / "copy" / "headroom.md"
WORKBENCH = REPO / "docs" / "product" / "copy" / "workbench.md"
OPENAPI = REPO / "dt" / "api" / "openapi.yaml"

_PV_DAY = [0.0] * 6 + [200, 600, 1000, 1300, 1400, 1400, 1400, 1300, 1000, 600, 200] + [0.0] * 7
_DEMAND_DAY = [600.0] * 7 + [1000.0] * 10 + [1500.0] * 4 + [800.0] * 3


def _base_case(station: str, overloaded: bool) -> BaseCase:
    """A synthetic year: midday reverse flow under the margin, or, overloaded, a forward flow above it in every hour, so the storage
    sizing hint finds no room to recharge (`storage_hint.recharge_short_kwh`)."""
    pv = tile_day(_PV_DAY)
    demand = tile_day([2500.0] * 24 if overloaded else _DEMAND_DAY)
    return BaseCase(station, demand - pv, demand, pv, 1000.0 if overloaded else 2000.0)


def _section(heading: str) -> str:
    """The page's `## <heading>` section, up to the next `## ` heading."""
    text = PAGE.read_text(encoding="utf-8")
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : None if end < 0 else end]


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table() -> list[tuple[list[str], str]]:
    """The reference table's rows (the `## Reference` section alone): the KPI names of the first cell, and the copy row cell."""
    rows = []
    for line in _section("Reference").splitlines():
        if line.startswith("| `"):
            cells = _cells(line)
            rows.append((re.findall(r"`([^`]+)`", cells[0]), cells[-1]))
    return rows


def _file_tables() -> dict[str, list[str]]:
    """Each `### ...` table under `## Result files`: the column tuple its heading names, and the column names of its rows' first cells."""
    tables: dict[str, list[str]] = {}
    current = None
    for line in _section("Result files").splitlines():
        if line.startswith("### "):
            named = re.findall(r"`dt\.api\.scenario_export\.([A-Z_]+)`", line)
            assert len(named) == 1, line
            current = named[0]
            tables[current] = []
        elif line.startswith("| `"):
            column = re.fullmatch(r"`([^`]+)`", _cells(line)[0])
            assert current is not None and column, line
            tables[current].append(column[1])
    return tables


def _pattern(name: str) -> str:
    """A served KPI name as the table writes it: a part's position as `<i>`, a sensitivity's point as `<percent>` and its KPI as `<kpi>`."""
    name = re.sub(r"^\d+\.", "<i>.", name)
    prefix, _, rest = name.partition(".")
    point, _, kpi = rest.partition(".")
    if prefix in {"sweep"} | {one.prefix for one in ONE_AT_A_TIME} and kpi in SWEEP_KPIS:
        return f"{prefix}.{'<percent>' if point.isdigit() else point}.<kpi>"
    return name


@cache
def _served() -> dict[str, frozenset[str]]:
    """Each example's served KPI names as patterns, over its stations and both synthetic base cases."""
    out = {}
    for path in EXAMPLES:
        spec = ScenarioSpec.model_validate_json(path.read_text(encoding="utf-8"))
        stations = sorted({m.station_id for m in spec.modifications})
        out[path.name] = frozenset(
            _pattern(k)
            for s in stations
            for overloaded in (False, True)
            for k in _with_curve(_base_case(s, overloaded), station_spec(spec, s)).kpis
        )
    return out


def test_there_are_five_to_eight_examples_and_none_dispatches_arbitrage():
    assert 5 <= len(EXAMPLES) <= 8
    for path in EXAMPLES:
        assert '"arbitrage"' not in path.read_text(encoding="utf-8"), path.name


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_each_example_is_a_valid_spec_by_the_model_and_by_the_api_contract(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    spec = ScenarioSpec.model_validate(data)
    assert spec.base_case.weather_year == PUBLISHED_WEATHER_YEAR
    contract = yaml.safe_load(OPENAPI.read_text(encoding="utf-8"))
    # The contract's references are anchored in the document (`#/components/schemas/ScenarioSpec/$defs/X`): validate from its root.
    validator = jsonschema.Draft202012Validator(contract | {"$ref": "#/components/schemas/ScenarioSpec"})
    assert not list(validator.iter_errors(data))


def test_every_kpi_an_example_emits_has_a_row():
    documented = {n for names, _ in _table() for n in names}
    for name, served in _served().items():
        assert served <= documented, (name, sorted(served - documented))


def test_every_row_is_emitted_by_some_example():
    served = frozenset().union(*_served().values())
    stale = [n for names, _ in _table() for n in names if n not in served]
    assert not stale


def test_every_copy_row_the_table_names_is_a_row_of_the_copy():
    keys = set(re.findall(r"^\| (What-if, [^|]+?) \|", COPY.read_text(encoding="utf-8"), re.MULTILINE))
    for names, cell in _table():
        rows = re.findall(r'"(What-if, [^"]+)"', cell)
        assert rows or cell == "none", names
        assert set(rows) <= keys, (names, sorted(set(rows) - keys))


def test_the_page_shows_every_example_and_each_json_block_is_one():
    text = PAGE.read_text(encoding="utf-8")
    files = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in EXAMPLES}
    for name in files:
        assert f"what-if-examples/{name})" in text, name
    for block in re.findall(r"```json\n(.*?)```", text, re.DOTALL):
        assert json.loads(block) in files.values()


def test_every_code_symbol_the_page_names_exists():
    text = PAGE.read_text(encoding="utf-8")
    named = re.findall(r"`(pddt_scenarios\.[a-z0-9_]+|dt\.api\.scenario_export)\.([A-Za-z_]+)`", text)
    assert {m for m, _ in named} >= {"dt.api.scenario_export"}
    for module, symbol in named:
        assert hasattr(importlib.import_module(module), symbol), (module, symbol)


def test_each_result_file_table_names_its_columns_in_order():
    """Both ways: no column the API writes lacks a row, and no row names a column the file does not have."""
    tables = _file_tables()
    assert list(tables) == ["COLUMNS", "COMPARE_COLUMNS", "HOURLY_COLUMNS", "HOURLY_COMPARE_COLUMNS"]
    for tuple_name, documented in tables.items():
        assert documented == list(getattr(scenario_export, tuple_name)), tuple_name


def test_every_copy_row_the_result_files_name_is_a_row_of_the_copy():
    part = _section("Result files")
    keys = set(re.findall(r"^\| (What-if, [^|]+?) \|", COPY.read_text(encoding="utf-8"), re.MULTILINE))
    named = set(re.findall(r'"(What-if, [^"]+)"', part.replace("\n", " ")))
    assert named
    assert named <= keys, sorted(named - keys)
    assert '"Series export, sign"' in part
    assert re.search(r"^\| Series export, sign \|", WORKBENCH.read_text(encoding="utf-8"), re.MULTILINE)
