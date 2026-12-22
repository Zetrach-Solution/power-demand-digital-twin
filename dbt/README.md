# dbt for PGDT (IWA-123)

The move to dbt for the canonical layer (decision 0007 point 5; dbt defines a dataset, decision 0049). Each model was
built next to the hand-built table it replaced, in a schema of its own, and proved identical before the name its readers
use became a view over the model. That strangler phase is over: no hand-built table is left to compare with, the last,
`canonical.substation_pv`, since migrate_070.

## What is here

| | |
|---|---|
| `models/substation_pv.sql` | the first model, the engine's PV input: `canonical.substation_pv` is a view over it (migrate_070, built by dbt since #1245); the retired builder had the same SQL |
| `models/reader_views/` | the fourteen views readers read over models in `dbt_prod`, under the names they read them by (`canonical.substation_pv`, `public_data.input_coverage`, the six `grid` names, ...): one model each, a view with an enforced contract, its descriptions persisted to the database and its readers as dbt grants, in its reader schema (config `schema` and `alias`). dbt builds and owns them since migrate_202612181610 (below, "Changing a model readers read") |
| `models/engine_inputs/<engine>/` | an engine's inputs as views with an enforced contract, one per input file the engine reads, each naming its file in `meta.engine_input`; `substation_load/` holds the substation load engine's (docs/proposals/2026-12-15_engine_input_contracts.md). The folder's materialization and contract are set once in `dbt_project.yml` |
| `models/sources.yml` | every table dbt may read, declared once |
| `config: meta` of each declared table and model | its catalogue facts (`sensitivity`, `usage`, `owner`, `update_freq`, `source`), and its `notes` where the catalogue row has some: a row a migration writes as the newest migration that writes it leaves it, read from the migration files (#1345); any other as `metadata.table_catalog` held it on 2026-12-18; all null where the catalogue has no row. A table a loader family writes (`orchestration/pgdt_loaders.py`) carries an `update_freq` that `dt/ingest/cadence.py` reads, which `tests/unit/test_cadence.py` holds. The model `table_catalog` (below) generates the catalogue's rows from them; `metadata.table_catalog` stays the record until it becomes a view over that model (#1172). `owner` is one of the var `owners` |
| `models/catalogue/table_catalog.sql` | the table catalogue's rows generated from dbt's `graph` (sources and models) and those facts: one row per declared relation whose facts name a sensitivity, with the columns, order and types of `metadata.table_catalog` (an enforced contract; `notes` from `config: meta`, `updated_at` the run's start). A relation declared twice is one row, its source declaration first, and declarations that disagree on a fact stop the build. A table in the target's schema; nothing reads it until `metadata.table_catalog` becomes a view over it (#1172, slice 3) |
| `../artifacts/out/tepco_edges_raw.csv` | the seed `tepco_edges_raw`: TEPCO's line edge table, the tracked file the production engine reads, loaded by dbt from where it is (the second of `seed-paths`; `.dbtignore` keeps the folder's other files out), with its properties in `seeds/tepco_edges_raw.yml`; read by the engine input `substation_load_tokyo_line_endpoints` |
| `seeds/source_catalog.csv` | the documents behind each src_* id of `canonical.haihen_roster`, one row per id; `canonical.source_catalog` is a view over `dbt_prod.source_catalog` (migrate_071), built by dbt as `models/reader_views/reader_source_catalog.sql`. A load truncates and inserts; a change of the seed's columns ships with `dbt build --full-refresh -s source_catalog+`, which rebuilds the view too |
| `models/exposures.yml`, `api_exposures.py` | the API's read-only routes as dbt exposures: which declared tables of the publication database each route reads, written by `catalogue_facts.py --write` from each route's own `x-reads` |
| `models/page_exposures.yml` | the web pages as dbt exposures of type `dashboard`: which of those tables each page of `web/src/pages` ends up reading, from the routes its code calls (followed through its imports and the hooks of `web/src/data/hooks.ts` to the API client), written the same way |
| `tests/` | coverage of the allocation, total-PV conservation, the self-test of the strangler comparison's tolerance, and the checks of the decision layer: `canonical.demand` against the estimate row by row, its single generation, the two products of the station features, the headroom coverage, the published flag and the two views of the estimate (formerly contracts C3, C5 to C7, C9 and C11; their sources ride migrate_065) |
| `tests/contracts/` | the data tests that take over contracts (E29): contracts C35 and C36 as seven tests each, `c35_*.sql` and `c36_*.sql`, C10 as two, `c10_*.sql`, and C2, C4, C8, C28 and C30 as one each, `c02_*.sql`, `c04_*.sql`, `c08_*.sql`, `c28_*.sql` and `c30_*.sql`, and C32 as two, `c32_*.sql`, their only form; C14's ladder and tiers, beside the runner's empty-key part; `tests/contracts/README.md` says what each holds and when it fails. The gates workflow's database job runs them beside the contracts, on the same database, as `dbt test --target ci --select path:tests/contracts` (below, "The ci target") |
| `macros/strangler.sql` | the strangler comparison and its relative tolerance of 1e-12 for floating-point aggregates (the Lead's decision of 2026-11-19), which migrate_063, migrate_067 and migrate_069 wrote out in their own SQL; `tests/strangler_tolerance_selftest.sql` proves it still bites. No proof calls it any more, and the list of known differences went with the last proof (migrate_070) |
| `macros/guards.sql` | before every model: local host, the port of the warehouse of record (15432), that server's own identity, the target's own schema (`dbt_dev` for dev, `dbt_prod` for prod), and prod only inside the Airflow DAG `pgdt_dbt`, or `dbt test` alone on a read-only session inside `pgdt_verify`; anything else or unknown is refused. `generate_schema_name` there names every node's schema by its target |
| `macros/scaffold.sql` | `scaffold_model` and `scaffold_source`: the starting files of a new model or a new declared source, printed for pasting (below, "Adding a model or a source") |
| `grants.yml` | the database role's privileges, kept equal to `sources.yml` by a unit test |
| the `catalogue_only` relations: the sources at the end of `models/sources_inputs.yml` whose `meta` says it, and the tables whose `config.meta` says it, of `estimates`, `canonical_flow` and `public_data_audit` there and of `public_data`, `grid`, `canonical` and `metadata` in `models/sources.yml` (#1500, #1502, #1320, #1542) (a table's flag overrides its source's, as dbt's config inheritance does; `catalogue_facts.catalogue_only` resolves it) | every catalogued relation that dbt does not read, `validation`'s and dlt's `staging` copies included, declared with its catalogue facts so contract C43 and the model `table_catalog` know it (#1172, #1345, #1489). A `proprietary` row has none: that schema is gone. dbt holds no grant on them: the grants test leaves them out, and a unit test holds that none is granted, tested or read by a `source()` call of any SQL of the project |
| `pyproject.toml`, `uv.lock` | dbt's own environment: dbt-core and dbt-postgres, pinned exactly (the versions are in `pyproject.toml`) |
| `packages.yml`, `package-lock.yml` | dbt's packages: `dbt-labs/dbt_utils` and `elementary-data/elementary` (decision 0059), each at one exact version, locked. dbt_utils' `unique_combination_of_columns` is the key test of the models that carry it in `models/schema.yml`, on the key the table each replaced declared. elementary's models go to `<target schema>_elementary`, the one custom schema `guards.sql` admits; they and its tests are off until those schemas exist (`db/migrate_202612211200_elementary_schemas.sql`, run once by the superuser) (`dbt_project.yml`, `models.elementary`). `dbt deps` installs the lock into `dbt_packages/` (ignored) |

dbt has its own environment because `dbt-adapters` needs `protobuf<7` and the engine's
`requirements_lock.txt` has protobuf 7. The engine environment does not move for a tool.

```bash
cd dbt && uv sync --frozen          # builds dbt/.venv (Linux in WSL for the DAG; Windows also works by hand)
.venv/bin/dbt deps                  # installs package-lock.yml into dbt_packages/; every parse or run needs it first
```

Every command that parses or runs the project runs `dbt deps` first, since a parse fails on a package test whose package is not
installed: the `dbt ls` of the contracts' tests (`tests/unit/test_dbt_project.py`, _packages_installed), the bundle's dataset definitions (`conf/deploy/build_bundle.py`) and the
DAG's `dbt_build` task. `dbt deps` reads the lock; to take a new release, change the version in `packages.yml` and run it again,
which rewrites the lock.

## Running it

Connection comes from the environment: `DBT_PORT`, `DBT_ENV_SECRET_PASSWORD`, `DBT_DBNAME`
(`DBT_HOST` defaults to 127.0.0.1 and must be local). `DBT_PROFILES_DIR` is this folder. The login role is
not a setting: each target names its own in `profiles.yml` (below).

**The password has two routes.** By hand, export `DBT_ENV_SECRET_PASSWORD` yourself; the `DBT_ENV_SECRET_` prefix is dbt's own convention, so dbt keeps the value out of its logs. In the Airflow DAG `pgdt_dbt` the value is read at run time from the file named by `PGDT_DBT_PASSWORD_FILE` (the Secrets folder) and **an exported `DBT_ENV_SECRET_PASSWORD` is ignored**: the DAG pins it empty so nothing inherited from the scheduler can be used. If that file is missing, unreadable or empty, the task stops before dbt starts, saying so.

**Two targets** (`profiles.yml`, dbt's development and production pattern). `dev` is the default: a run with no `--target`
builds `dbt_dev`, and that is what an agent's manual run uses. `prod` builds `dbt_prod`, the schema production objects read
(`public_data.input_coverage`, migrate_062; `canonical.station_features`, migrate_063; `canonical.substation_mesh`, migrate_064; `canonical.mesh_city_map`, `staging.fit_pv_city_solar` and `public_data.pv_mesh_1km`, migrate_066; `grid.pv_capacity_cell`, `grid.substation_pv_area_weighted`, `grid.pv_rollup_report` and `grid.pv_rollup_movement`, migrate_067; `grid.crosswalk_utility_area` and `grid.pv_cell_weight`, migrate_069; `canonical.substation_pv`, the engine's PV input, migrate_070; `canonical.source_catalog`, from the seed, migrate_071), and only the Airflow DAG `pgdt_dbt` runs it: the guard refuses `--target prod`
unless `AIRFLOW_CTX_DAG_ID`, which Airflow sets for each task, is that DAG's id. The two targets share the server; the schema,
pinned in `dbt_project.yml` (var `target_schemas`), and the login differ. `dev` logs in as `dbt_dev_runner`, which holds nothing on
`dbt_prod`, so the database itself refuses a dev session's write there; `prod` logs in as `dbt_runner`, which owns `dbt_prod`
(`db/migrate_081_dbt_target_roles.sql`). Each login has its own password.

```bash
dbt deps                                                                   # the locked packages
dbt build                                                                  # models + their tests, into dbt_dev (the default target)
```

The Airflow DAG `pgdt_dbt` runs the same steps with `--target prod`. A manual run builds the whole project. A loader DAG that
updates a table a dbt source reads (`DBT_FEEDS` of `orchestration/pgdt_loaders.py`: the flow records, the census and climate
mesh tables, and the FIT area table `public_data.fit_area_pv`, whose load rebuilds `fit_pv_installed_capacity`) starts a run, which builds only what reads those sources (`--select source:<name>+` for each, the flow input's
`input_coverage` among them) while the database lock is free. A load run by hand, outside Airflow, starts nothing: trigger a manual
run after it. `station_features` does not read the loaded sources, so only a manual run refreshes it: trigger one after each persist of the estimate and its projection (RUNBOOK.md, steps 1 and 2). `substation_mesh` reads the register
alone: trigger one after each write to `lab_data.substation_master`.
The tests of the decision layer read neither the flow input nor anything it feeds, so only a manual run runs them too.

**The ci target** (E29) builds nothing. The gates workflow's database job runs `dbt test --target ci --select path:tests/contracts` on the development copy as the read-only role `pgdt_ci_ro`, with the host, port and database of that role's DSN file and an empty password, so libpq reads the job's `PGPASSFILE`. Its pins are var `ci_target` in `dbt_project.yml`, not `target_schemas`: `guards.sql` refuses every command but `test` there, and `--store-failures` or a test's `store_failures`, when dbt parses; before the first test it asks the session for the role, a read-only transaction and the copy's mark (`pgdt.copy = development`, which the warehouse of record does not carry). Its schema, `dbt_ci`, is never created, so a test there reads sources, not `ref()`. Before the tests the job runs `dbt deps` (the locked packages), and the tests run in the background beside the contracts.

**On production, every night** (#492). The Airflow DAG `pgdt_verify` runs the same selection on the warehouse of record, `dbt test --target prod --select path:tests/contracts`, as its task `dbt_contracts`, beside the runner's contracts, through `dbt_task` of `orchestration/pgdt_pins.py`, the one way a DAG runs dbt. The ci target reads the development copy alone, so the night logs in as the prod target's `dbt_runner`, whose grants are the declared sources (`grants.yml`), with `pgdt_dbt`'s password file. It writes nothing: `guards.sql` admits the prod target in `pgdt_verify` for `dbt test` alone, never storing failures, and before the first test asks that the session is read only, which the task sets at the login (`PGOPTIONS=-c default_transaction_read_only=on`). A failed test fails the night, and the dead-man ping is not sent.

**A test reads the target it runs in.** A model test (keys, coverage, conservation) reads `ref()` of its model, which resolves
to the running target's schema: an agent's dev run tests a change in `dbt_dev`; the DAG's run tests `dbt_prod`, the build
production reads.

## Adding a model or a source

New work goes here, not into a script: the entry-point hook (`no-new-entry-point` in `.pre-commit-config.yaml`) stops a new
`__main__`. Two macros in `macros/scaffold.sql` print the starting files. They write no file and read no table, but `run-operation`
connects, so set the dev connection as for a manual run; they prove the target first, as every run does.

**To add a model**, declare what it reads if it is not declared yet (below), then:

```bash
dbt run-operation scaffold_model --args "{name: station_peak, description: 'The highest net flow of each station.', source: [estimates, estimated_demand_fy2024], key: [utility, station_id], columns: [{name: utility, description: '...'}, {name: station_id, description: '...'}, {name: peak_mw, description: '...'}]}"
```

Paste each printed block into the file its `==> file <==` header names: `models/<name>.sql` (then write the query), its entry under
`models:` in `models/schema.yml` (not_null on each key column, unique on a key of one column, and for a key of more than one column
`dbt_utils.unique_combination_of_columns` on the model, and `dbt_utils.at_least_one` on the first key column, since an empty build
passes every not_null test); it prints no test file. Then `dbt deps && dbt parse` and
`dbt build --select <name>+`. A model, a source or a column without a description, a key column that is not a column, and a name with a
version or a state in it (decision 0026) are refused. A model production reads under another name gets a model in `models/reader_views/`
(below, "Changing a model readers read"), not a migration.

**To declare a source:**

```bash
dbt run-operation scaffold_source --args "{schema: lab_data, table: ..., description: '...', columns: [{name: ..., description: '...', data_type: timestamptz}]}"
```

It prints the table's entry for `models/sources_inputs.yml`, an internal input, or with `catalogue: true` for `models/sources.yml`, a
catalogue entry whose facts `python catalogue_facts.py --write` fills once `catalogue_facts.yml` has the table. A freshness block is added
on `loaded_at_field`, or else on the first column whose `data_type` is a timestamp; `warn_after_days` and `error_after_days` (7 and 30
by default) are set to the table's load cadence. Last comes the line `grants.yml` needs, under the migration that grants it: `dbt_runner`
reads only what is granted, and a unit test holds the grants equal to the declarations.

## Where it writes: one schema per target, and the views readers read

`dbt_dev` (migrate_030), `dbt_prod` (migrate_061) and the role below are created by Platform migrations,
not by this project: neither login holds CREATE on the database, so dbt cannot make a schema itself. Both
schemas are owned by `dbt_runner`; since migrate_081 the dev target's login, `dbt_dev_runner`, creates in `dbt_dev`
and owns every model there, and holds nothing on `dbt_prod`. Both are closed to every other role. Besides its target's
schema, the prod target writes only the views of `models/reader_views/`, each in its reader schema: since
migrate_202612181610 `dbt_runner` holds `USAGE` and `CREATE` on `canonical`, `grid`, `public_data` and `staging` (directly,
not through `pgdt_transform`, which the dev login shares; `grants.yml`, `reader_schemas_by_migration`) and owns those
fourteen views. `macros/guards.sql` admits those four schemas for that folder alone (var `reader_schemas`); the
folder is off on the dev target, whose login may create nothing outside `dbt_dev`.

**Production reads the prod target, through views dbt builds.** The rows stay where the DAG's prod run writes them,
`dbt_prod`, owned by `dbt_runner`. The relation readers know (`public_data.input_coverage`, migrate_058 and 062;
`canonical.station_features`, 063; `canonical.substation_mesh`, 064; `canonical.mesh_city_map`, `staging.fit_pv_city_solar`
and `public_data.pv_mesh_1km`, 066; the six `grid` names, 067 and 069; `canonical.substation_pv`, the engine's PV input,
070; `canonical.source_catalog`, from the seed, 071) is a plain view over the model in `dbt_prod`. The migrations named
created them; since migrate_202612181610 (#1245) each is a model in `models/reader_views/`, and dbt owns the whole chain:
the model in `dbt_prod`, then the view over it under the reader's name, with the reader's columns and types (an enforced
contract), its descriptions as the view's and its columns' comments (`persist_docs`), and exactly the readers' `SELECT`
(dbt `grants`). The view reads `dbt_prod` with its owner's rights, so `dbt_prod` stays closed to every other role.
No migration creates a view over a `dbt_prod` relation any more (`tests/unit/test_migrate_202612181610.py`).

The models that read the residential PV (`substation_pv`, `pv_capacity_cell`, `pv_rollup_movement`,
`pv_rollup_report`) name `pv_mesh_1km` by `ref()`, not through the source `public_data.pv_mesh_1km`, so dbt
builds them after it in the same run. The roll-up's models read the cells by `ref()` too, so as materialized views
`substation_pv`, `pv_capacity_cell`, `substation_pv_area_weighted`, `pv_rollup_report`, `pv_rollup_movement` and `pv_cell_weight` depend on
`pv_mesh_1km` or on each other. Nothing production reads depends on `dbt_dev`, so an agent's dev build may rebuild anything there.

### Changing a model readers read

The models under the reader views are `materialized: materialized_view` (`models/schema.yml`): a normal build refreshes
each in place, with the definition stored in the database. So a change of a model's SQL (or of a seed's columns) is not
applied by a build. Ship it with a full refresh of the model **and everything built on it**:

```bash
dbt run --full-refresh -s <model>+          # a seed: dbt build --full-refresh -s source_catalog+
```

The full refresh rebuilds the materialized view, which dbt-postgres does by building the new relation and dropping the
old one with `CASCADE`: the views and materialized views over it go with it. The `+` selects every one of them, so the same
run builds them again, in DAG order, the reader view last, with its contract, comments and grants. Never run it without
the `+`. In production a `--full-refresh` runs only in a run of the Airflow DAG `pgdt_dbt` that Airflow starts itself
(its schedule is its assets), never by hand or from an agent job: that is the project lead's condition on the approval of
migrate_202612181610 (#1247). `macros/guards.sql` holds it: on the prod target it refuses `--full-refresh` unless the run id
(`AIRFLOW_CTX_DAG_RUN_ID`) is of a kind in var `prod_full_refresh_run_kinds`, so a manual run of the DAG (`manual__`, which
`pgdt_pipeline`'s trigger is too) is refused. No run Airflow starts passes `--full-refresh` today
(`orchestration/dags/pgdt_dbt.py`), so a change of such a model's SQL waits until the project lead decides how a scheduled run
carries it. Try it on the dev target: `dbt run --full-refresh -s <model>+` there rebuilds the model in `dbt_dev` (the reader
views are off on dev). Readers see no view between the drop and the rebuild, and a run that fails between them leaves the
reader view missing until the next build.

`tests/unit/test_dbt_project.py` ties the SQL of `input_coverage` to migrate_054's text and pins a digest of the SQL of
`station_features`, of `substation_mesh`, and of `mesh_city_map`, `fit_pv_city_solar`, `pv_mesh_1km` and the labels they
use (`macros/fit_labels.sql`), of the four models of the grid roll-up, of `crosswalk_utility_area` and `pv_cell_weight`,
and of `substation_pv`, so such a change cannot go unseen: the pull request that moves a digest says the full refresh
that ships it.

A model production reads under another name gets a model in `models/reader_views/`: `select` its columns `from {{ ref('<model>') }}`,
with `schema` (one of var `reader_schemas`), `alias`, a `data_type` and description for each column and the readers in
`grants` in `_reader_views__models.yml`.

`refreshed_at` and `computed_at` are `now()` inside the definition: the time of the last build, as they
were the time of the last refresh or insert before. The thirteen strangler proofs of these models are retired, with the
report of the roll-up's proof and the report of known differences: the comparison target was the stored copy that migrate_058,
migrate_063, migrate_064, migrate_066, migrate_067, migrate_069 and migrate_070 removed, after running the comparison one last
time (migrate_064, migrate_066, migrate_067, migrate_069 and migrate_070 refuse unless each model and its stored table hold the
same rows; migrate_067 compares the roll-up's floating-point sums and migrate_069 the cell weights' to the strangler macro's
relative 1e-12, as migrate_063 did its averages; migrate_070 compares the engine's PV input exactly, as text). `pv_mesh_1km`
carries the stored table's `method` text as a constant, so its readers keep the same four columns.

## Never the frozen Windows warehouse: three layers

The frozen Windows warehouse has the same database name as the warehouse of record on ESI; only its port
(5432) and the server itself differ, so a name match would let it through.

1. **The role.** `dbt_runner` logs in on `pgdt-db`, the warehouse of record, only.

   **The password and the login.** The migration creates `dbt_runner` without a password. On the warehouse
   of record, `record restore` sets it from the file `dbt_runner` in `~/.config/pgdt/db` of `pgdt-svc`, and
   `pg_hba.conf` admits `dbt_runner` over TCP, by scram-sha-256, beside the dev target's `dbt_dev_runner`
   (made through Flyway by migrate_081; the Lead sets its password from the file `dbt_dev_runner` in the
   same folder) and the roles of `TCP_ROLE_LINES` in `db/dev_database.py` (RUNBOOK, "Warehouse of record on
   ESI"). That holds from outside the container only: the local socket inside it is as the image made it,
   so anyone who can `docker exec` into `pgdt-db` as `pgdt-svc` can act as any role with no password, the
   same reach as that account. The role limits what a dbt run reads and writes; it is not a barrier
   against someone with `docker exec`. Narrowing the local trust is a separate decision (D22 option f). On
   the frozen Windows warehouse the role is NOLOGIN (the warehouse freeze; RUNBOOK, "Freezing the Windows
   warehouse").
2. **The server's identity.** Before any model, `guards.sql` reads `pg_control_system().system_identifier`
   and refuses unless it equals the pinned value of `pgdt-db`, the warehouse of record on ESI
   (`pinned_system_identifier` in `dbt_project.yml`, 7715257019992313899; not a secret). The frozen Windows
   warehouse, 7652183840304943142, is refused by it. A server that cannot say who it is is refused. Any role may read it
   on PostgreSQL 16 (measured on a non-superuser role); if the grant is ever revoked the run fails closed.
3. **The port.** Port 15432 only (`pinned_port`); 5432 and anything unexpected are refused. `--vars` can
   override the pins, which is how the guard is tested; no DAG or runbook step passes them.

**When the pin changes.** `system_identifier` is made when a cluster is initialised, so it changes if the
warehouse of record is rebuilt from nothing and restored from a dump (a fresh-cluster restore, for example
the named undo of the write window in [Zetrach-Solution/power-grid-dt-history#160](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/160)). dbt then refuses to run until the pin is updated: that is
fail closed and intended. A container swap that keeps the same data volume (the D4 swap) keeps the
identifier, so it needs no change. Who updates it: the control-plane engineer, in a one-line pull request
to `dbt_project.yml`, reviewed like any other. How: read the value from the rebuilt server with a
read-only query, `select system_identifier from pg_control_system();`, confirm in the pull request
that the server is the warehouse of record (port 15432, `docker port pgdt-db` as `pgdt-svc`), and change
`pinned_system_identifier`. Never copy the value from the frozen Windows warehouse (port 5432), and never override the pin on a command
line for a real run.

Measured on a throwaway server: the wrong port, the wrong identifier and an unreadable identifier are each
refused before a model is built; the matching pins pass.

## What dbt may read: the role

The charter limits what dbt writes; the grants limit what it reads.

1. **The role.** dbt connects as `dbt_runner`: `USAGE` on `canonical` and `public_data`,
   `SELECT` on exactly the tables in `grants.yml`, all privileges on `dbt_dev` and `dbt_prod`, nothing on
   `validation`, `raw_data` or `lab_data`, not even `USAGE`. `connection_limit 2`.
   A model that names a table the role cannot read fails in the database, whatever the code says.
   The migration takes its table list from `grants.yml` and ends by asserting the `no_access`
   schemas yield no privilege (`has_schema_privilege(...)` false).
   Revoke the PUBLIC default on `dbt_dev` and `dbt_prod` too, so no other role reads a model built there by accident.

   **The layer role.** Since `db/migrate_079_transform_layer.sql` (decision 0065) the privileges
   `grants.yml` lists are held by `pgdt_transform`, the transform layer's NOLOGIN group role
   (`layer_role` in the file), and not by `dbt_runner` itself. `dbt_runner` joins it `WITH INHERIT TRUE`,
   so it reads through the layer role without `SET ROLE` although it is NOINHERIT. What stays on
   `dbt_runner`: ownership of `dbt_prod` (and of every model built there), the login, the connection
   limit and the statement timeout. Migration 079 changed no access: it compares everything `dbt_runner`
   can do before and after the move, and asserts that it can read exactly what `grants.yml` declares.
   A later grant for dbt goes to `pgdt_transform`, never to `dbt_runner`.

   **One login per target.** Since `db/migrate_081_dbt_target_roles.sql` the dev target logs in as
   `dbt_dev_runner` (`dev_role` in `grants.yml`) and the prod target as `dbt_runner`. Both join
   `pgdt_transform` `WITH INHERIT TRUE`, so both read exactly the same sources, and the register's row
   policy names the layer role (`p_sub_pgdt_transform_read`, in place of migration 048's). `dbt_dev_runner`
   has `USAGE` and `CREATE` on `dbt_dev` and owns every model built there; it holds nothing on `dbt_prod`.
   `dbt_runner` owns `dbt_prod` and owns nothing in `dbt_dev`; the schema `dbt_dev` itself stays its own,
   since PostgreSQL changes a schema's owner only for a role with `CREATE` on the database (the migration's
   header). `dbt_dev_runner` has `connection_limit 2` and the 15-minute statement timeout, as `dbt_runner` has.
   Its password is the file `dbt_dev_runner` in `~/.config/pgdt/db` of `pgdt-svc` (mode 600); a dev run
   exports that file's value as `DBT_ENV_SECRET_PASSWORD`. The DAG's password file, `PGDT_DBT_PASSWORD_FILE`,
   stays `dbt_runner`'s. The ci target's login, `pgdt_ci_ro`, never joins `pgdt_transform`: it is a member
   of the read layer's `pgdt_read` alone. Since `db/migrate_084_dbt_table_classification.sql` and
   `db/migrate_085_dbt_flow_secondary_voltage.sql` `pgdt_read` may read the views of migrate_083, 084 and 085
   too, so `dbt test --target ci` reads what the contract tests read; it already read the tables behind them
   (migrate_072).
