# pddt-scenario-engine

The scenario platform's spec, modification-type contract and modification types (decision 0081,
`docs/decisions/0081-the-scenario-platform.md`). Import name: `pddt_scenarios`. A pure Python package: no Airflow, Iceberg, MLflow or API.

- `ScenarioSpec` (`pddt_scenarios.spec`): a base case (a registered model through its MLflow alias, `champion` by default, and a weather
  year), an ordered list of modifications (a discriminated union on `type` over the installed modification types) and parameters.
  `spec_json_schema()` is its JSON Schema; `spec_hash()` is the SHA-256 of its RFC 8785 canonical JSON.
- The modification-type contract (`pddt_scenarios.contract`): a pydantic model plus one function, `apply(base_case, spec) -> delta`,
  registered as a `ModificationType` in the entry-point group `pddt.scenarios` under the name of its `type`.
- `BaseCase` and `Delta` (`pddt_scenarios.base_case`): frozen dataclasses of 8,760 hourly numpy values per station (net flow, demand,
  PV in kW) and the operating capacity in kVA.
- D1, added PV (`pddt_scenarios.d1_added_pv`, entry point `add_pv`).

A new modification type is a module with its model and `apply`, an entry point in `pyproject.toml`, a row in the tests' `EMPTY` table
(the empty-delta identity), property-based tests of its own metamorphic property, and its glossary row.

```bash
uv pip install -p .venv/bin/python -r requirements_lock.txt                        # pydantic, numpy, rfc8785, Hypothesis, pytest
uv pip install -p .venv/bin/python -e packages/scenario-engine --no-deps
.venv/bin/python -m pytest -q packages/scenario-engine
```

The tests use synthetic series only.
