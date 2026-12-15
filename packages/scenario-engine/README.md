# pddt-scenario-engine

The scenario platform's spec, modification-type contract and modification types (decision 0081,
`docs/decisions/0081-the-scenario-platform.md`). Import name: `pddt_scenarios`. A pure Python package: no Airflow, MLflow or API, and
Iceberg only behind the optional `lake` extra.

- `ScenarioSpec` (`pddt_scenarios.spec`): a base case (a registered model through its MLflow alias, `champion` by default, and a weather
  year), an ordered list of modifications (a discriminated union on `type` over the installed modification types) and parameters.
  `spec_json_schema()` is its JSON Schema; `spec_hash()` is the SHA-256 of its RFC 8785 canonical JSON.
- The modification-type contract (`pddt_scenarios.contract`): a pydantic model plus one function, `apply(base_case, spec) -> delta`,
  registered as a `ModificationType` in the entry-point group `pddt.scenarios` under the name of its `type`.
- `BaseCase` and `Delta` (`pddt_scenarios.base_case`): frozen dataclasses of 8,760 hourly numpy values per station (net flow, demand,
  PV in kW) and the operating capacity in kVA.
- `run(base_case, spec)` (`pddt_scenarios.engine`): the spec's modifications applied in order, each to the base case as modified by the
  ones before it, composed into one delta with scenario-level KPIs. The order matters because D1 curtails the last PV in first.
- D1, added PV (`pddt_scenarios.d1_added_pv`, entry point `add_pv`).
- D2, added load (`pddt_scenarios.d2_added_load`, entry point `add_load`): a flat load or one shaped by the base case's demand, with
  forward overload hours and energy above the operating margin (`OPERATING_MARGIN` in `pddt_scenarios.base_case`, shared with D1).
- D3, added storage (`pddt_scenarios.d3_added_storage`, entry point `add_storage`): a power in kW at a stated duration and round-trip
  efficiency, dispatched by a stated rule (charge from reverse flow, discharge into forward flow in hours without PV, in layers of power
  so that a larger store charges at least as much in every hour); `dispatch` gives its hourly flow and state of charge. It changes the
  net flow only.

A new modification type is a module with its model and `apply`, an entry point in `pyproject.toml`, a row in the tests' `EMPTY` table
(the empty-delta identity), property-based tests of its own metamorphic property, and its glossary row.

```bash
uv pip install -p .venv/bin/python -r requirements_lock.txt                        # pydantic, numpy, rfc8785, Hypothesis, pytest; PyIceberg, SQLAlchemy
uv pip install -p .venv/bin/python -e packages/scenario-engine --no-deps
.venv/bin/python -m pytest -q packages/scenario-engine
```

The tests use synthetic series only.

## Scenario results in Apache Iceberg

`pddt_scenarios.lake`, behind the extra `lake` (PyIceberg with PyArrow; both already in the lock), holds the scenario results as Iceberg
tables (decision 0081 points 1 and 2) in the namespace `scenario`:

- `scenario_version`: spec hash, parent hash, canonical spec JSON, organisation, created at, registered by. Append-only.
- `scenario_result_hourly`: version, run, station, hour (from 0) and the three delta series of `Delta` in kW. Partitioned by version and
  run (identity), sorted by station and hour.
- `scenario_result_kpi`: version, run, station, KPI name and value, partitioned like the hourly table.

Each table carries fixed Iceberg field ids and a `comment` property naming decision 0081. The functions take any PyIceberg `Catalog`:

- `ensure_tables(catalog)` creates the namespace and the tables where they are missing.
- `register(catalog, spec, org, parent=None)` registers a spec under its hash and returns the hash; a hash already there is returned and
  nothing is written. A parent must be registered first.
- `write_result(catalog, version, run, deltas)` appends one run's deltas of a registered version and returns the hourly table's new
  snapshot id. A station is written once per run.
- `read_result(catalog, version, run, snapshot_id=None)` reads them back as `Delta`s, at the current snapshot or at an earlier one.

Iceberg commits one table at a time, so `write_result` appends the KPIs first and names the KPI snapshot in the hourly snapshot's
summary (`pddt.kpi-snapshot-id`); a read at an hourly snapshot reads the KPIs that went with it. The append-only check of `register` and
the one-station-per-run check of `write_result` read before they write: two writers at once can both pass them.

The tests run on PyIceberg's `SqlCatalog` over SQLite in a temporary folder and reach no network and no database server. On ESI the same
functions take the Polaris REST catalog (#459). Snapshot expiry and retention are not set here (decision 0081 point 6).
