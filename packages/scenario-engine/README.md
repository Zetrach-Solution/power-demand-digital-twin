# pddt-scenario-engine

The scenario platform's spec, modification-type contract and modification types (decision 0081,
`docs/decisions/0081-the-scenario-platform.md`). Import name: `pddt_scenarios`. A pure Python package: no Airflow or API, Iceberg only
in `pddt_scenarios.lake`, and MLflow only in `pddt_scenarios.tracking`. The run job, `pddt_scenarios.job`, is pure Python as well: the
Airflow DAG `scenario_run` calls its steps and it imports nothing of Airflow.

- `ScenarioSpec` (`pddt_scenarios.spec`): a base case (a registered model through its MLflow alias, `champion` by default, and a weather
  year), an ordered list of modifications (a discriminated union on `type` over the installed modification types) and parameters.
  `spec_json_schema()` is its JSON Schema; `spec_hash()` is the SHA-256 of its RFC 8785 canonical JSON.
- The modification-type contract (`pddt_scenarios.contract`): a pydantic model plus one function, `apply(base_case, spec) -> delta`,
  registered as a `ModificationType` in the entry-point group `pddt.scenarios` under the name of its `type`.
- `BaseCase` and `Delta` (`pddt_scenarios.base_case`): frozen dataclasses of hourly numpy values per station, one per hour of the published weather year (`HOURS`, from the calendar) (net flow, demand,
  PV in kW) and the operating capacity in kVA.
- `run(base_case, spec)` (`pddt_scenarios.engine`): the spec's modifications applied in order, each to the base case as modified by the
  ones before it, composed into one delta with scenario-level KPIs. The order matters because D1 curtails the last PV in first.
- D1, added PV (`pddt_scenarios.d1_added_pv`, entry point `add_pv`): reverse-flow hours and the added PV curtailed against the
  operating margin, last in, first out, and its firm size: the largest PV of its shape that the margin never curtails on its frame.
- D2, added load (`pddt_scenarios.d2_added_load`, entry point `add_load`): a flat load or one shaped by the base case's demand, with
  forward overload hours and energy above the operating margin (`OPERATING_MARGIN` in `pddt_scenarios.base_case`, shared with D1).
  Its connection is firm or flexible; a flexible load may name its non-firm share, the part that may be curtailed, and every load
  reports its firm size and the least non-firm share at which it adds no overload hour.
- D3, added storage (`pddt_scenarios.d3_added_storage`, entry point `add_storage`): a power in kW at a stated duration and round-trip
  efficiency, dispatched by a stated rule in one of five modes, the spec's `dispatch`: `reverse_flow`, the default (charge from reverse
  flow, discharge into forward flow in hours without PV, in layers of power so that a larger store charges at least as much in every
  hour; `dispatch` gives its hourly flow and state of charge), `peak_shave` (discharge above the operating margin, charge from the
  grid below it: the sizing hint's rule with a finite store; `peak_shave`), `capture` (curtailment capture: charge only from the
  added PV the frame already curtails, `BaseCase.pv_curtailed_kw`, discharge under the reverse margin; `capture`, which also reports
  `captured_energy_kwh` and `captured_share`), `schedule` (the developer's storage operating schedule, `schedule_kw`, one flow from
  the grid per hour of the weather year, charge positive, normalised to its largest magnitude times `power_kw` and clipped by the state
  of charge; `schedule`, which also reports `schedule_clipped_energy_kwh`, the target energy the state of charge refused), or
  `arbitrage` (arbitrage dispatch on the developer's price curve, `price_yen_per_kwh`, one price in yen per kWh per hour of the weather
  year: each day it plans `power_kw` in its `ceil(duration_h)` cheapest hours and `-power_kw` in its dearest, a pair kept only while
  `efficiency * dear > cheap`, then clipped by the state of charge as `schedule` is and by the operating margin both ways; `arbitrage`,
  which also reports `arbitrage_revenue_yen`, `arbitrage_revenue_unconstrained_yen` with no margin clip, their difference
  `arbitrage_revenue_lost_to_margin_yen` and `arbitrage_hours_limited`). An arbitrage store carries its own curve or takes the run's
  one curve, the spec's `price_yen_per_kwh`, never both: a run of many stations sends the curve once, `engine.run` puts it on each
  arbitrage store that carries none before applying it, and it counts once towards `CUSTOM_PROFILES_MAX`; a spec curve with no
  arbitrage store is refused, and an absent one is left out of the canonical JSON. With neither curve, the store trades the JEPX
  day-ahead area price of its station's area for the run's fiscal year (`BaseCase.area_price`, which `job.run_area` attaches from
  `BaseCaseSource.area_price`, `pub.area_price` in production); where JEPX prices no area (Okinawa) or the build serves none, the store
  is not dispatched and reports only `arbitrage_no_market_price` = 1. It changes the net flow only. A spec lists every `add_pv`
  before a peak-shaving, capture or arbitrage store, and holds at most one capture store, after an `add_pv`; a schedule store reads no
  flow of the frame and adds no order rule.
- The storage sizing hint (`pddt_scenarios.sizing`, not a modification type): `storage_hint(frame, efficiency)`, the battery that keeps a
  frame's year at or under the operating margin by a stated rule (discharge the excess, charge from the grid below the margin), at
  D3's default round-trip efficiency (`sizing.EFFICIENCY`). Its KPIs: `storage_hint.power_kw`, `storage_hint.energy_kwh` and
  `storage_hint.round_trip_efficiency`, or `storage_hint.recharge_short_kwh` and no sizes when the year's room cannot recharge the store.
  A run with D3 at the hinted sizes in `peak_shave` mode, listed last, reproduces the hint within rounding (`sizing.ROUNDING`).
  The same backward pass answers the inverse query, `storage_backed_firm_size(frame, shape, side, power_kw, energy_kwh, efficiency)`:
  the largest added PV or added load of a shape that a co-located store keeps uncurtailed and under the margin, bisected from the
  plain firm size (`base_case.firm_size`, D1's and D2's) to `sizing.TOLERANCE`. When a spec holds added storage, `engine.run` reports it
  for each added PV and added load as `<position>.<type>.storage_backed_firm_size_kw`, at the storage parts' summed power and energy
  and their lowest round-trip efficiency. On the PV side a run reproduces it: an `add_pv` of that size followed by D3 in `capture`
  mode at the same power, energy and efficiency captures all of the PV's curtailed energy within `sizing.ROUNDING`.

The package has no `pyproject.toml` of its own: the repository's root `pyproject.toml` lists `src/` among its package roots, so the
repository's `-e .` install (CLAUDE.md, the CI action setup-pgdt) installs `pddt_scenarios` from source with its dependencies from
`requirements_lock.txt`, and declares the entry-point group `pddt.scenarios`, the one place a modification type is registered.

A new modification type is a module with its model and `apply`, an entry point under `[project.entry-points."pddt.scenarios"]` in the
root `pyproject.toml`, a row in the tests' `EMPTY` table (the empty-delta identity), property-based tests of its own metamorphic property,
and its glossary row.

The tests are the repository's: `tests/unit/test_scenario_*.py`, with the shared Hypothesis strategies in
`tests/unit/scenario_strategies.py`, run by the unit job like any other. Hypothesis runs under the profile `unit` of `tests/conftest.py`;
`HYPOTHESIS_PROFILE=thorough` draws more examples.

```bash
.venv/bin/python -m pytest -q tests/unit/test_scenario_*.py
```

The tests use synthetic series only.

## Limits

Decision 0081 point 6 bounds a member's input (OWASP API4, unrestricted resource consumption). `pddt_scenarios.limits` declares every
limit once, each with its reason in its docstring, and `pddt_scenarios.spec` re-exports them. The pydantic models apply them: the length of
`modifications`, the count, names and string values of `parameters`, the model name and alias, each modification's `station_id` (the
register's identifier set) and each size in kW (finite, and at most `SIZE_KW_MAX`). The bounds are in `spec_json_schema()` as `maxItems`,
`maxProperties`, `propertyNames`, `maxLength`, `pattern` and `maximum`, so a client validating against the schema agrees with the server.

`run_cost(spec)` is the run cost: the spec's distinct stations times its modifications. `ScenarioSpec` refuses a spec over `RUN_COST_MAX`,
the one bound a JSON Schema cannot state. The largest valid spec's canonical JSON stays under `SPEC_JSON_BYTES_MAX`, which a test checks.
Validating through `ScenarioSpec` is the only check: the API calls it on a submitted spec, and `job.plan` calls it again when it claims the
row, so a stored spec over a bound added since fails its run at `plan`, with the bound in the row's error. No caller keeps a copy of a limit.

## Scenario results in Apache Iceberg

`pddt_scenarios.lake`, on PyIceberg with PyArrow (both in the lock), holds the scenario results as Iceberg
tables (decision 0081 points 1 and 2) in the namespace `scenario`:

- `scenario_version`: spec hash, parent hash, canonical spec JSON, organisation, created at, registered by. Append-only.
- `scenario_result_hourly`: version, run, station, hour (from 0) and the three delta series of `Delta` in kW. Partitioned by version and
  run (identity), sorted by station and hour.
- `scenario_result_kpi`: version, run, station, KPI name and value, partitioned like the hourly table.
- `base_case_headroom`: the base case's indicative headroom by published build (decision 0081 point 7), a reverse and a load row per station holding the rows of `dt.publish.headroom.plan_rows`; `write_headroom` writes a build once, `read_headroom` gives the plan back.

Each table carries fixed Iceberg field ids and a `comment` property naming decision 0081. The functions take any PyIceberg `Catalog`:

- `ensure_tables(catalog)` creates the namespace and the tables where they are missing.
- `register(catalog, spec, org, parent=None)` registers a spec under its hash and returns the hash; a hash already there is returned and
  nothing is written. A parent must be registered first.
- `write_result(catalog, version, run, deltas)` appends one run's deltas of a registered version and returns the hourly table's new
  snapshot id. A station is written once per run. The hourly rows are written `STATION_BATCH` stations at a time, as data files of one
  fast append in one transaction, so a run is one snapshot and its rows are never all in memory at once.
- `read_result(catalog, version, run, snapshot_id=None)` reads them back as `Delta`s, at the current snapshot or at an earlier one.

Iceberg commits one table at a time, so `write_result` appends the KPIs first and names the KPI snapshot in the hourly snapshot's
summary (`pddt.kpi-snapshot-id`); a read at an hourly snapshot reads the KPIs that went with it. The append-only check of `register` and
the one-station-per-run check of `write_result` read before they write: two writers at once can both pass them.

The tests run on PyIceberg's `SqlCatalog` over SQLite in a temporary folder and reach no network and no database server. On ESI the same
functions take the Polaris REST catalog (#459).

Retention (decision 0081 point 6): `ensure_tables` sets Iceberg's `history.expire.max-snapshot-age-ms` and
`history.expire.min-snapshots-to-keep` on each table, at PyIceberg's `TableProperties` defaults (5 days, 1), where a table lacks them.
`expire_snapshots(catalog, now)` is the snapshot expiry: per table, one commit of PyIceberg's `maintenance.expire_snapshots()` over the
snapshots older than the table's maximum age, keeping the newest `min-snapshots-to-keep`, every branch and tag head, and the KPI snapshot
the hourly table's current snapshot names; it returns the count per table. The tables are append-only, so every row stays in the current
snapshot, and no data file is removed. The DAG `scenario_run` runs it as its last task, `maintain_lake` (`pddt_scenarios.job:maintain_main`).

## Scenario runs in MLflow

`pddt_scenarios.tracking`, on MLflow (in the lock), makes each scenario run an MLflow run (decision 0081
point 4) in the experiment `scenario-engine`, which carries the tag `engine_class=W` (point 1):

- `resolve_base_case(ref, client)` resolves the spec's `models:/<name>@<alias>` to one model version with one registry call,
  `get_model_version_by_alias`, when the run starts, and returns a frozen `ResolvedBaseCase` (model name, alias, version, source run id,
  logged model id where there is one, weather year). An unknown model or alias raises ValueError naming the model URI.
- `scenario_run(spec, version=..., run_id=..., resolved=..., dag_run_id=None)`, a context manager, starts the run, named after the run's
  id in `scenario.scenario_run`. It logs the params `scenario_version` (the spec hash), `base_model_name`, `base_alias`, `base_version`,
  `weather_year`, `modifications` and `modification_types` (in order); the tags `dag_run_id`, `scenario_version`, `scenario_run_id`,
  `base_run_id` and `base_model_id`; the spec as `spec.json` (`mlflow.log_dict`); and the base case's logged model as a model input.
- `ResolvedBaseCase.from_run(run)` reads the resolution back from a logged run, so a rerun of the same scenario version reads the same
  model version after the alias has moved.
- `log_snapshots({table: snapshot_id})` logs each Iceberg table read or written as a dataset input: a `MetaDataset` named after the table,
  with the snapshot id as its digest and a source of type `iceberg` naming the table and snapshot (MLflow has no Iceberg source of its own).
- `log_summary(deltas)` logs `stations`, the sum over the stations of each scenario-level KPI of `engine.run`, and `<kpi>_change`, the
  sum of a KPI minus the sum of its `<kpi>_base` (as `reverse_flow_hours_change`). Each value is computed from the deltas.

MLflow is readable by every signed-in MLflow user (RUNBOOK, "MLflow on ESI"), so a run carries neither the member's organisation nor
subject: the organisation stays in `scenario_version` and `scenario.scenario_run`, and the run's `mlflow.user` tag is the engine's name.
The tests run MLflow's tracking store and registry on SQLite in a temporary folder.

## A scenario run: `pddt_scenarios.job`

The steps of the Airflow DAG `scenario_run` (`orchestration/dags/scenario_run.py`, decision 0081 point 3), each callable with its own store,
catalogue and base case source, and each with a `main()`-style function that `pgdt_pins.task` runs:

- `plan(run_id)` claims a `queued` row of `scenario.scenario_run` (it becomes `running`; any other status is refused, a second claim
  included), registers its spec with `lake.register`, resolves its base case once with `tracking.resolve_base_case`, starts the run's
  MLflow run with `tracking.scenario_run` (above), and returns the sorted areas of the spec's stations;
- `run_area(run_id, area)` finds that MLflow run (`tracking.find_run`) and reads the resolution back (`ResolvedBaseCase.from_run`), so
  every area reads the same model version however the alias moves. It runs `engine.run` at each station of the area, on that station's
  own modifications in the spec's order, with its sensitivity curve (`engine.sweep`), its one-at-a-time sensitivity (`engine.one_at_a_time`:
  the spec run again with one input of `ONE_AT_A_TIME` moved, the rest as entered: every store's round-trip efficiency at each point of
  `EFFICIENCY_PERCENT` as `efficiency.<percent>.<kpi>`, every store's duration at 50 and 150 percent of its own as `duration.<percent>.<kpi>`,
  every added load with the other profile as `profile.other.<kpi>`, and every flexible load's non-firm share at 50 and 100 percent as
  `non_firm.<percent>.<kpi>`; an input without a part gives no rows, and the point entered is not run again) and the storage sizing hint of the scenario's frame
  (`sizing.storage_hint`) among the delta's KPIs, writes the area's deltas with one `lake.write_result` under the row's `run_id`, and logs the
  hourly table's snapshot to the MLflow run (`tracking.resume`, `log_snapshots`); `run_area_main` exits 99 (skipped) for an area with no
  station;
- `succeed(run_id)` logs the summary metrics of every delta the run wrote (`log_summary` over `lake.read_result`), then finishes the row;
  `fail(run_id)` finishes a `running` row as `failed`. A step that raises after the claim marks the row `failed` with its error, and a
  step that raises inside the MLflow run ends that run `FAILED`.

The `RunStore` protocol is the run rows (`claim`, `load`, `finish`); the `BaseCaseSource` protocol is a station's area and its base case
of a resolved model version (a source never resolves an alias itself). The catalogue is PyIceberg's own configuration (`load_catalog()`:
`.pyiceberg.yaml` or `PYICEBERG_CATALOG__...`); MLflow is `MLFLOW_TRACKING_URI`, and a step refuses to start without it. The base case
source is the one object installed in the entry-point group `pddt.base_cases`, `pub_source.PubBaseCaseSource`: the
resolved version's published build in pgdt_pub (`metadata.build_info.estimate_version` = `<model_name>.<version>`), read as the runner's role.

`PgRunStore` is the PostgreSQL `RunStore`, on psycopg (in the lock): it logs in as `pub_scenario_runner`
(`db/pub/migrate_pub_202612152230_scenario_runner.sql`), refuses any other `current_user`, binds every value, and claims with one
conditional UPDATE. Its DSN is the first line of the file the host setting `PGDT_PUB_DSN_RUNNER_FILE` names (`conf/deploy/host.env.template`),
which the DAG passes into the task's environment. It does not go through `dt/db`: that is the warehouse's client, while `pgdt_pub` is
another database whose services each log in with their own role's DSN, as `dt/api/store.py` does. The DAG maps `run_area` one area at a
time and runs one scenario run at a time, because `lake`'s read-before-write checks let two writers at once both pass (above).

The tests (`tests/unit/test_scenario_job.py`) run the steps on a `SqlCatalog` and an MLflow store and registry, each over SQLite, an in-memory store
and a synthetic source.
