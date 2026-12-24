# Architecture: the nationwide distribution-substation digital twin

It describes `main` as it is. **Where this document and the code disagree, the code is right**; the layout below is checked by reading the tree, not by a contract.

It says **what lives where, how the parts depend on each other, where they run, and what is still open before production**. Everything runs on the ESI server; the Windows host is transitional and serves the members' site only until the #468 cut-over. For how to operate it see `RUNBOOK.md`; for moving it, `PORTABILITY.md`; for the data rules, `docs/DATA_CONTRACT.md`; for who owns what, `docs/charter/PROJECT_CHARTER.md`.

## 1. Overview

Two databases, two sides of a wall, and one direction of travel.

The diagrams follow the C4 model (system context, containers now and as targeted, and the components of the API, of the web application and of the model and scenario platform) with a deployment view and an environments view, plus a data-flow view and a Well-Architected scorecard. Their facts are written once, in [`docs/architecture/model.yaml`](architecture/model.yaml); `make_diagrams.py` in [`docs/architecture/diagrams/`](architecture/diagrams/README.md) draws every view from it in draw.io, and the `.svg` beside each `.drawio` is what these pages show. In C4 a *container* is a separately running unit (an application or a data store), not necessarily a Docker container. The table after the container view names the files each box is drawn from; the component pages name theirs in tables.

**A pull request that changes a container, a store or a scheduler updates the model and the diagrams in the same pull request.** `tests/unit/test_architecture_model.py` enforces part of it: it fails when a compose file that defines a stack (`docker-compose.yml`, `conf/gateway/compose*.yaml`) has a container or a published port the model does not draw, or the reverse; when a Healthchecks check of a host job has no job class in the model; when a cited decision status differs from its record; and when a committed view is not a fresh render of the model. What the compose files do not define (the systemd units of the ESI accounts, the Windows host's processes and the containers defined outside this repository) is still kept true by hand, against `conf/deploy/host_tasks.yaml`.

**Adding a mechanism.** The model's last section, `concerns`, is the concern registry. For each concern the project already handles (host settings, secrets, scheduling, backups, alerting, service probes, status surfaces, stack definitions, Python environments, governance code, decision records, the API process, the dataset catalogue, database access and the map front end) it names the one canonical mechanism, what that mechanism owns, the other files that may carry the concern's signature, and the known second mechanisms with their issues. A change extends the canonical mechanism; it does not add a second one beside it. **A change that adds a mechanism for a registered concern updates that concern in `model.yaml` and carries a decision record** (`docs/decisions/`, in the README's format) in the same pull request. Each concern with `check: auto` names in `enforced_by` the standard rules that hold it: a pre-commit hook `concern-<id>` of `.pre-commit-config.yaml` (a pygrep pattern for a program or a text, a `fail` hook over file names) whose `exclude` list is the concern's canonical and allow entries, or ruff's banned-api rule (`TID251`, `pyproject.toml`) for a module. A file outside those entries that carries the signature fails the hook in the gate; `tests/unit/test_concern_hooks.py` plants a second mechanism for each and holds each `exclude` list to the registry. A concern with no reliable signature is registered with `check: manual` and kept true by review. The same test holds the ratchet against each concern's first committed version: an entry that joins a concern (and its hook's `exclude`, together) names a decision record that exists in `docs/decisions/` or the entry it `extends`, a new entry marked `second` fails, an allow entry that no longer carries the signature fails, and a registered concern is never removed, so the known second mechanisms can only leave. The test checks only that a record is cited; the reviewer reads the cited record and refuses one that is not about that concern and that file. The Lead writes each subagent brief from this registry by hand: the brief names the canonical mechanism of the concern it touches, to extend and never to add beside (no generator reads `concerns` yet).

### 1.1 System context

![PGDT system context, C4 level 1](architecture/diagrams/c4_l1_system_context.svg)

### 1.2 Containers, now

What runs today: the data and serving path, and the scheduling around it. The runners, host tasks and backups are in the deployment view. Each arrow says what flows, in the direction it flows.

![PGDT containers as they run today, C4 level 2](architecture/diagrams/c4_l2_containers_as_is.svg)

| Part | What it is | State |
|---|---|---|
| **Compute** | `dt/`, `pipelines/`, `governance/`, `db/` (migrations and tools), run from the `.venv` of each ESI account's clone, built from `requirements_lock.txt` | Stateless; a re-run rebuilds it |
| **Warehouse database** | PostgreSQL + PostGIS (the warehouse of record: the container `pgdt-db` of the data platform account `pgdt-svc` on ESI) | **The only irreplaceable state.** The single source of truth for every estimate |
| **Publication database** | `pgdt_pub`, a separate container and volume per environment; schemas `pub`, `pub_internal`, `metadata` and `tenancy` (the tenancy seam, `db/pub/migrate_pub_001_schemas_roles.sql`), and `scenario`, the scenario runs (`db/pub/migrate_pub_202612152201_scenario_run.sql`) | Holds what the API may serve and nothing else; rebuilt from `pgdt-db` by `dt/publish` and `db/pub/`, and restored into each environment from a sealed release |
| **Serving** | `dt/api` behind the gateway (Caddy for TLS, routing and per-client rate limits, Keycloak for identity; RUNBOOK, "The gateway's rate limits") | Reads `pgdt_pub` through read-only roles |
| **Front end** | `web/` (TypeScript, React, Vite, deck.gl) | Builds to static files the gateway serves |
| **Orchestration** | Airflow 3, the only orchestrator (decision 0049), on ESI in the data platform account `pgdt-svc` (`orchestration/`), its metadata database `pgdt_airflow_db` (PostgreSQL, loopback port 55434), dbt (`dbt/`), and the platform's MLflow 3 (tracking and model registry, `pgdt-svc`'s units, enabled by hand: RUNBOOK, "MLflow on ESI") | Verification and the dbt builds; not the estimate itself. Airflow's run history is in its metadata database, backed up nightly |
| **Lake** | Apache Iceberg behind a REST catalog (Apache Polaris) over S3-compatible storage (SeaweedFS), on the ESI development account (`conf/lake/compose.yaml`; decisions 0045 and 0060, the latter proposed until its smoke test reports) | Versioned analytical data: run outputs side by side and scenario results; PostgreSQL stays the warehouse |
| **Observability** | Prometheus, the OpenTelemetry collectors, Grafana OSS and Alertmanager on ESI (`conf/observability/`, decision 0058; alerts become GitHub issues, decisions 0076 and 0077) | Diagnosis only; the SLO verdict stays a check-result row |

Where each box of the container and deployment views is drawn from:

| Box | Files |
|---|---|
| Ingest, Estimation engine, Publish, Governance checks | `dt/ingest`, `dt/foundation`, `dt/training`, `dt/engine`, `dt/publish`, `db/pub/load_*.py`, `db/pub/seal_run.py`, `pipelines/`, `governance/`; write guard `dt/db` |
| Warehouse database (`pgdt-db`), pgdt_pub | `docker-compose.yml` (services `db` and `pgdt_pub`), `db/migrate_*.sql`, `db/pub/migrate_pub_*.sql`, `db/pub/grants.yml` |
| API | `dt/api/main.py`, `app.py`, `routes/`, `openapi.yaml`; `conf/deploy/api.Dockerfile` |
| Gateway, Keycloak | `conf/gateway/Caddyfile` (one origin: `/`, `/api`, `/auth`, `/basemap`), `compose.yaml` (the release stack, with the API as a container), `compose.lan.yaml` with `env/lan.env` (the Windows members' site, started from a checkout of the release tag by `release_up.sh lan up`, decision 0051 slice 1; the running containers still come from copies outside the repository until the next `grid` promotion, see the deployment view), `realm-pgdt.json`, `env/*.env` (staging, members, drill, lan, prd); on ESI, the units of `conf/deploy/host_tasks.yaml` `prd_host_services` and `user_host_services` (`staging`), served by `conf/deploy/staging_deploy.py` |
| Keycloak store | `compose.lan.yaml` (`KC_DB: dev-file` on the external volume each identity names, `KEYCLOAK_VOLUME`, for the members' site and staging); the release stack of `compose.yaml` keeps it in PostgreSQL (`keycloak-db`) |
| Web app | `web/src/`, `web/vite.config.ts`, `conf/gateway/Dockerfile.web` |
| Airflow | `orchestration/dags/`: `pgdt_verify.py`, `pgdt_check_results.py`, `pgdt_dbt.py`, `pgdt_pipeline.py`, `scenario_run.py` (decision 0081) and the loader DAGs `pgdt_load_*.py`, one per public source; `orchestration/wsl/airflow_env.sh` |
| dbt | `dbt/dbt_project.yml`, `dbt/profiles.yml`, `dbt/models/`; builds as the role `dbt_runner` (`db/migrate_030_dbt_dev_schema_and_role.sql`). Data quality: dbt tests and model contracts, `dbt source freshness` (`pgdt_verify`'s daily `source_freshness` task), and elementary's `schema_changes` and `volume_anomalies` tests (`dbt/packages.yml`; installed, off until its schemas exist: RUNBOOK, "Freshness and elementary in dbt") |
| Marquez | `conf/deploy/host_tasks.yaml` (`svc_host_services`, lineage: `pgdt-marquez-db`, `pgdt-marquez`, `pgdt-marquez-web`), `orchestration/lineage/marquez.yml` (its configuration, with no retention job), `orchestration/lineage/openlineage.yml` (the emitters' one client configuration and warehouse namespace); each script task's warehouse tables are Airflow assets (`orchestration/pgdt_loaders.py`), and each task run carries its code version (`orchestration/pgdt_pins.py`); units of `pgdt-svc`, loopback only, declared `enabled: true`: the deploy's installer starts them, and Airflow's unit sets `PGDT_LINEAGE=on`, so they receive the events of its lineage-enabled DAGs (RUNBOOK, "Lineage on ESI (Marquez)") |
| MLflow | `conf/deploy/host_tasks.yaml` (`svc_host_services`, MLflow: `pgdt-mlflow-db`, `pgdt-mlflow`, `pgdt-mlflow-proxy`), `conf/deploy/mlflow/` (its auth configuration and second database), `conf/gateway/realm-pgdt.mlflow.json` (its Keycloak client), `dt/registry/model_registry.py`, `dt/validate/challenger.py`; the scripts of the retired WSL2 server (`orchestration/wsl/*mlflow*`) until they are removed |
| Self-hosted runners, deploy path | `.github/workflows/*.yml` (`build_images.yml`, `promote.yml`), `.github/runners.yaml`, `conf/deploy/promote.py`, `conf/deploy/staging_deploy.py`, `orchestration/host/deploy_runner_hook.sh` (the deploy runner `pgdt-svc`, decision 0073), `orchestration/runners/` (the runner pool on ESI), `infra/terraform/github` (the environment `production` and its approval); on the Windows host `conf/gateway/compose.lan.yaml` with `env/staging.env` (stack `pgdt_staging`) and `orchestration/register_deploy_runner.ps1` |
| Host jobs | `conf/deploy/host_tasks.yaml` and `conf/deploy/systemd/` (every systemd unit and timer of the ESI accounts, installed by `orchestration/host/install_user_env.sh`, and the Windows host's scheduled tasks), `db/archive_warehouse.py`, `db/pub/archive_pub.py`, `db/archive_keycloak.py`, `db/pgbackrest/` (decision 0062), `conf/deploy/restic/` (decision 0071), `governance/check_backup_fresh.py`, `orchestration/liveness_ping.py`; RUNBOOK "The data platform on ESI", "Production on ESI" and "The outside dead-man switch" |
| Observability | `conf/observability/` (Prometheus and its rules, the gateway and agent collectors, Grafana's configuration and dashboards, Alertmanager), `dt/api/telemetry.py`; the units of `conf/deploy/host_tasks.yaml` `svc_host_services`, `prd_host_services` and `user_host_services`; RUNBOOK, "Observability on ESI" |
| Availability probe | the Prometheus blackbox exporter of `pgdt-svc` (`conf/observability/blackbox.yml`, the unit `pgdt-blackbox.service`), probing the members' site's `/healthz` and `/api/v1/copy` every minute for the metrics store, whose rules record objective 1 from `probe_success` and alert through Alertmanager; `orchestration/http_probe.py` is the deploy scripts' one-off probe (RUNBOOK, "Observability on ESI (decision 0058)") |
| Watchdog | `governance/watchdog.py`, which pings its two Healthchecks checks (the databases, the exposure) through `orchestration/liveness_ping.py`, run every 10 minutes by the Windows task `PGDT_DatabaseWatchdog` (RUNBOOK, "The database watchdog") |
| Public data sources | the download URLs in `dt/ingest/fetch_*.py` and `ingest_*.py` |
| Healthchecks.io, Linear | `infra/terraform/healthchecks` (the checks, as Terraform resources; where an alert goes is set on Healthchecks), `orchestration/liveness_ping.py` (the one ping function) |

Two rules shape everything:

1. **Each model declares its own data.** Its model card (`docs/MODEL_CARD.md`) names the inputs it learns from, its evaluation set is registered with it (`dt/validate/evaluation_set.py`), and every estimate run is an MLflow run (`dt/registry/tracking.py`, decision 0082 point 2). Data lineage (OpenLineage into Marquez) showing what a run read is decision 0082 point 3 (and 0069): the deploy starts Marquez's units on `pgdt-svc`, and Airflow there sends its events to them (#1543); dbt's own events and every production DAG follow in the next slices of #1319. `dt/validate` is never imported by `dt/engine`: the scorer reads the estimate, never the reverse (import-linter's `engine-no-validator` contract, `pyproject.toml`).
2. **Published figures come only from `docs/key_numbers.json`.** No number is typed into a document, a slide or the map.

### 1.3 Containers, target (decisions 0049, 0080, 0081 and 0082)

The target of decision 0049: **Airflow 3 is the only orchestrator**, with assets and asset-aware scheduling, and its tasks call the existing scripts and dbt. **dbt is the single dataset definition**: models with an enforced contract, tests, and `meta` carrying the dataset id; tables that scripts build are dbt sources. A contract fails CI on a warehouse or publish table that dbt does not declare. Check results have one source, the check-result table in `pgdt_pub`, written from dbt's `run_results`, the contracts and the probes. Lineage is OpenLineage in Marquez, from Airflow and from dbt. Downloads are exports of the sealed `pgdt_pub` run. Not built, or retired: a separate release store, `contracts/datasets/*.yaml`, `alert.json`, typed freshness YAML, and hand INSERTs of catalogue rows.

Decision 0080 (accepted) puts the models on an MLflow-centred MLOps platform: **MLflow Tracking and the MLflow Model Registry are the one record of runs and models**, the version that runs is the one carrying `@champion`, and each model is a model package under `packages/<model>/`, built into an image of its own and run by Airflow with `@task.docker`. Decision 0081 (accepted) adds the scenario platform: a scenario is a scenario delta on a versioned base case, registered as an immutable scenario version, run by one scenario engine through the generic `scenario_run` DAG, its results written to Apache Iceberg behind the Polaris REST catalog and served by dbt and the API in three serving tiers; the API starts a run through the Airflow REST API v2 (Async Request-Reply). The engine registry (`conf/model/engines/*.yaml`), the headroom loader and the Celery target for `async_jobs` retire; the loader is deleted (#1671), and dbt's target `pub` builds the served headroom from the base case's Iceberg table. Decision 0082 (accepted) makes every estimate run an MLflow run (point 2) and puts data lineage from dbt and every production job into Marquez (point 3).

Main already holds part of it, built and not yet run as the target runs it: the first model package `packages/substation-load/` (estimator, feature preparation, the MLflow pyfunc and its `Dockerfile`), the scenario engine `packages/scenario-engine/` with the `scenario_run` DAG (`orchestration/dags/scenario_run.py`), the model registry client (`dt/registry/model_registry.py`), run tracking (`dt/registry/tracking.py`: every estimate run is an MLflow run), and the promotion gate, challenger and evaluation set (`dt/validate/promotion_gate.py`, `challenger.py`, `evaluation_set.py`). The generic `estimate_run` DAG (`orchestration/dags/estimate_run.py`) is built and not yet running: it runs a registered version's image by digest, area by area, with the Docker provider's `DockerOperator` (the provider's operator for an image with a batch entry point; `@task.docker`, its TaskFlow form, replaces the entry point with a Python callable, which this image does not take), as a shadow run whose output only MLflow holds. Still target: writing the champion's estimate to the warehouse.

The view marks how the target differs from today: solid in the C4 colours for what runs and stays, an orange outline for what changes, a dashed orange outline for what is new, a red outline with the name struck through for what retires, and a dashed or red line for a relationship that is new or retires. A chip on each changed container names the record that decides it, navy when accepted and purple with its status when not.

![PGDT containers, target, C4 level 2](architecture/diagrams/c4_l2_containers_to_be.svg)

### 1.4 Components

The front end and the back end, one level down: [docs/architecture/frontend.md](architecture/frontend.md) (the shell, routes, regions, state, data hooks, the generated client and i18n) and [docs/architecture/backend.md](architecture/backend.md) (the API's routes, disclosure middleware and token check; ingest, the engine and the publication pipeline).

The API container is the members' boundary, so it also has a C4 level 3 view: the disclosure middleware in front of every route, the token verifier with its keys from Keycloak, the route groups, the publication store with the roles it reaches `pgdt_pub` through, and the export path with its audit record.

![PGDT API components, C4 level 3](architecture/diagrams/c4_l3_api_components.svg)

The web application has one too ([frontend.md](architecture/frontend.md)): sign-in before the first draw, the gate and router, the shell, navigation, pages and regions, the state stores, the data hooks over the one generated client, and the map stack.

![PGDT web app components, C4 level 3](architecture/diagrams/c4_l3_web_components.svg)

The model and scenario platform one level down, as decisions 0080 and 0081 target it: the model package contract (a scikit-learn estimator with `fit` and `predict`, feature preparation as a separate module, wrapped as an MLflow pyfunc with a signature), the training pipeline with the evaluation harness and the promotion gate, the batch inference DAG `estimate_run`, and the scenario engine resolving the champion's base case once and applying the scenario delta to it. Every relationship names what it does and its protocol, so the view also says where each result is written and where it is read. The retiring engine registry and headroom loader are drawn struck through.

![PGDT model and scenario platform components, C4 level 3](architecture/diagrams/c4_l3_model_and_scenario_platform.svg)

How a change travels from a developer's worktree to the members: one image per merge, deployed to staging (18443) with no GO and to prod (8443) only after an approval, with the rollback path and the shared databases. Dashed parts are not built yet; each carries the slice of decision 0051 that builds it, and a green chip marks a slice that is done (1: prod is defined in Git; 2: build once; 3: staging runs each merge's digests; 5: rollback by digest; 7: the images published to GHCR).

![PGDT environments and promotion](architecture/diagrams/c4_environments_and_promotion.svg)

### 1.5 Data lineage and classes

Where each dataset comes from, in medallion layers, coloured by data class. The published model's inputs (its model card) are drawn as a boundary: outside the calibration area (TEPCO), the published model reads nothing on the validation side. Measured flows reach members only through the sealed release (decision 0039); the answer key never leaves.

![PGDT data lineage and classes](architecture/diagrams/data_flow_and_classification.svg)

### 1.6 Well-Architected self-assessment

PGDT against the six pillars of the AWS Well-Architected Framework, with the order in which to close the gaps. It is a self-assessment, not an audit.

![PGDT Well-Architected scorecard](architecture/diagrams/well_architected_scorecard.svg)

## 2. The repository

| Location | Contents | Role |
|---|---|---|
| `dt/` | the computation kernel: `core`, `db`, `ingest`, `foundation`, `training`, `engine`, `validate`, `publish`, `disclosure`, `registry`, `grid`, `api` | The only package meant to be imported (`dt/README.md` has the import rules) |
| `pipelines/` | two entry-point scripts (`sync_canonical.py`, `persist_stage2_fy2024.py`) | Call into `dt/`; nothing in `dt/` calls back |
| `governance/` | the contracts (`check_contracts.py`), `verify.py`, `golden.py`, `engine_equivalence.py` and the policies | What stops the project from breaking its own rules |
| `db/` | migrations for the warehouse database (today: `lab_database`; `migrate_<version>_*.sql`, a UTC `YYYYMMDDHHMM` timestamp for a new one, applied by Flyway through `db/flyway/migrate.py`), `init/`, `tuning.py`, and `db/pub/` (the publication database's migrations, grants and loaders) | Schema as code |
| `conf/` | run parameters (`run/fy2024.yaml`), model settings (`model/`), deployment (`deploy/`: the host units, the deploy and backup tools), `gateway/` (Caddyfile, the Keycloak realm file, compose, invitation and preflight scripts), `observability/` and `lake/` (the lake services of decision 0060) | Configuration only; no derived number is ever configured |
| `infra/terraform/` | the GitHub settings (the ruleset of `main`, labels, environments) and the Healthchecks checks, as Terraform | Settings as code |
| `web/` | the product front end, with its own tests (vitest, Playwright) | Reads data through one interface; talks to the API |
| `dbt/` | PGDT's dbt project: the models that define the canonical layer's derived datasets, built in a schema of their own (`dbt_prod`), the names readers use being views over them | Each replaced a hand-built table only once proved identical; none is left (migrate_070) |
| `orchestration/` | Airflow DAGs (`pgdt_verify`, `pgdt_check_results`, `pgdt_dbt`, `pgdt_pipeline`, `scenario_run`, and the loader DAGs `pgdt_load_*`, one per public source), the scripts that install and run Airflow (`orchestration/wsl/`, which the ESI accounts run too), the ESI host installer and the deploy runner's hook (`orchestration/host/`), the runner pool's scaler (`orchestration/runners/`), the freshness tool and the lineage emitters (the heartbeat DAG and the retention tool moved to the agents' operating space, `$PGDT_OPS/orchestration/`) | Operates the system; owned by control_plane (`governance/policies/roles.yaml`) |
| `tests/` | unit tests (no database) and the database-backed ones | Run by CI |
| `docs/` | contracts, decisions (`docs/decisions/`), the charter, runbooks, the glossary, method records, the single source of figures | See the reading order in `README.md` |
| `artifacts/`, `output/`, `data/`, `contracts/` | tracked reference artefacts and the golden reference; generated outputs; public raw data (not under version control); published schema contracts and their changelog | Mostly generated or reference |

`docs/knowledge/` holds the longer history. It is a record of what was true then, not a guarantee about now: check any `file:line` claim in it against the current code before relying on it. The decisions made before 2026-07-28 are in the pre-migration workspace, which is an archive to read and never to run.

## 3. Reaching the database

Everything reaches a database through **`dt/db`**. It connects with a driver when `DT_DSN` (a libpq connection string) is set, and otherwise falls back to `docker exec -i <container> psql`. The container comes from `DT_DB_CONTAINER`; the resolver fails closed, so a frozen bundle cannot write to the development database. Both routes were checked against each other on the full national table. Importing a `dt/ingest` module that is not guarded can take the writer lock, so read `RUNBOOK.md` before running one.

No file under `dt/` or `pipelines/` (outside `dt/db`) names the container `pgdt-db` without reading `DT_DB_CONTAINER`; `tests/unit/test_no_hardcoded_db_target.py` fails on one. How many scripts still build a `docker exec` command by hand has not been counted; `dt/db` is the route new code uses. Writing needs `ALLOW_DB_WRITE=1` and the database lock (`dt/db/lock.py`).

The two databases are reached with different roles. The warehouse database (today: `lab_database`) is reached through one group role per layer (decision 0065): a login joins `pgdt_ingest`, `pgdt_read`, `pgdt_transform` or `pgdt_service_ro` and holds nothing of its own (dt/db's default login, `pgdt_platform`, joins `pgdt_ingest`; the read-only jobs run as `pgdt_ops_ro` and the nightly tests' dbt target `verify_read` as `pgdt_verify_ro`, both of which join `pgdt_read`). Five logins hold their own grants by decision: `pgdt_engine`, `pgdt_estimation`, `pgdt_projection`, `pgdt_migrator` and `postgres`. RUNBOOK's table "Layer roles" has the members and what each holds. The superuser is break-glass only, logged (decision 0064). `pgdt_pub`'s roles and their privileges are generated from `db/pub/grants.yml` (seven roles there):

| Role | Reads / writes |
|---|---|
| `pub_api_ro` | reads schema `pub` only (the member view) |
| `pub_api_internal` | reads `pub` and `pub_internal` (internal requests only) |
| `pub_log_w` | inserts into `metadata.access_log`; nothing else |
| `pub_log_r` | reads `metadata.access_log`; nothing else |
| `pub_scenario_w` | the API's scenario path: reads and inserts its organisation's rows of `scenario.scenario_run` (row-level security) |
| `pub_scenario_runner` | the DAG `scenario_run`: reads every organisation's runs and updates their progress columns; reads a published build's base case and its headroom inputs (tier 1: `dt.publish.base_case_headroom.main`) |
| `pub_owner` | owns the objects; used by migrations |

## 4. The data layers in the warehouse database (today: `lab_database`)

The schemas, each projecting the one below it upward. Every number an artefact draws has its basis in these layers. The list is read from the migrations (`db/init/02_schemas.sql`, `db/migrate_*.sql`), not from a database; `validation`, `canonical`, `raw_data`, `staging` and `release` predate them, so the migrations grant on them and do not create them.

| Schema | Role |
|---|---|
| `public_data` | public raw data as ingested (power flow, mesh statistics, FIT, weather, sales statistics) and derived reference tables |
| the estimates schema (today: `lab_data`) | the estimates: `estimated_demand` (partitioned by fiscal year and utility), `substation_master`, `estimation_run` (its `mlflow_run_id` names the estimate's MLflow run), the area champions (`champion`; the run registration it references retired with decision 0082) |
| `validation` | ground truth and comparison. **Must never enter the estimating formula** |
| `canonical` | the canonical layer: `node`, `demand`, `haihen_roster`, the mesh allocation |
| `grid` | the grid registry and its crosswalks (`migrate_026`) |
| `dbt_prod`, `dbt_dev` | dbt's builds, owned by `dbt_runner` (`migrate_061`, `migrate_030`); the names readers use are views over `dbt_prod` |
| `raw_data`, `staging`, `release`, `metadata`, `public` | ingest scratch space, frozen snapshots, dictionaries and the migration ledger |
| `digital_twin`, `archive`, `exp_estimation` | created by `db/init/02_schemas.sql`, `migrate_013` and `migrate_018`: the early serving tier for a front end (handed over to `pgdt_migrator` by `db/flyway/handover_warehouse.sql`, so Flyway can drop its two views; #1608), a schema `migrate_014` emptied of database assets, and the estimation agent's experiment tables |

Which run counts as current for an area is **`lab_data.champion`** (append-only; changed only through `dt/registry/runs.promote()`); the consumers that build what people look at read the champion, not a literal run id (`pipelines/sync_canonical.py` reads `dt/registry/runs.champions()`). Station counts are published on one basis (5,968), described in `docs/DATA_CONTRACT.md` §2; do not compute on the engine's own ids.

The performance settings live in `postgresql.auto.conf` inside the volume; `db/tuning.py` carries the **rules** that rebuild them (`shared_buffers` as a share of memory), never the values.

## 5. Containers and what runs where

The estimation engine does **not** run in Docker; it runs in the `.venv` of the account's clone. Docker (rootless, one daemon per ESI account) provides the databases, the gateway and the services, each started by a systemd user unit of `conf/deploy/host_tasks.yaml`; the timers are plain unit files under `conf/deploy/systemd/<role>/` (decision 0079).

| Container(s) | Defined in | Role |
|---|---|---|
| `pgdt-db` | on ESI, the container `db/dev_database.py`'s profile record makes, run by the unit `pgdt-db` of `pgdt-svc` (127.0.0.1:15432); on the Windows host, `docker-compose.yml` (service `db`), data in the external volume `pgdt-db-data`, so `docker compose down -v` cannot delete it | The warehouse of record on ESI; the Windows copy is frozen at E13's T0, read-only |
| `pgdt_pub` | on ESI, the units `pgdt-prd-pubdb` (container `pgdt_pub_prd`) and `pgdt-stg-pubdb`, each on its account's Docker network only; on the Windows host, `docker-compose.yml` (profile `pub`), volume `pgdt_pub_data`, port 55433 on loopback | The publication database of each environment |
| `pgdt_airflow_db` | on ESI, the unit `pgdt-airflow-db` of `pgdt-svc` (`svc_host_services`), which runs `docker-compose.yml`'s service `airflow_db` (profile `airflow`), volume `pgdt_airflow_data`, port 55434 on loopback | Airflow's metadata database: DAG runs and task instances, no PGDT data; on ESI backed up nightly by `db/archive_warehouse.py` (the timer `pgdt-airflow-db-backup` of `pgdt-svc`) |
| `pgdt-prd-web`, `pgdt-prd-api`, `pgdt-prd-keycloak`; `pgdt-stg-web`, `pgdt-stg-api` | the units of `conf/deploy/host_tasks.yaml` `prd_host_services` and `user_host_services` (`staging`), each container pinned by digest from a release bundle (`conf/deploy/staging_deploy.py`) | Production on ESI (`pgdt-prd`): Caddy on 127.0.0.1:8443 with its internal CA until the UPKI certificate, then on the members' site address:8443 (#468), the API, Keycloak on its own PostgreSQL. Staging on ESI (`pgdt-stg`): Caddy on 127.0.0.1:18443 and the API, no Keycloak |
| `pgdt_gateway_lan-*`, `pgdt_staging-*` (Windows host, transitional) | for the members' site, `conf/gateway/compose.lan.yaml` with `env/lan.env` at the release tag (decision 0051, slice 1; the running containers were started from copies outside the repository, which retire at the next `grid` promotion); for staging, the same compose file with `env/staging.env` at each merged commit's recorded digests (decision 0051, slice 3: stack `pgdt_staging`, which took 18443 on 2026-11-25 when the old stack `pgdt_gateway_dryrun` was retired) | Two instances: the members' site on the LAN address (8443), Caddy, Keycloak and the API as a container from the grid-0.6.0 release images; and staging on loopback (18443), the same three from the release images of each merge. The tailnet stack `pgdt_gateway` was stopped on 2026-11-25, when PGDT stopped using the tailnet; its identity and compose file are in `conf/gateway/archive/`, and no stack is started from them. The committed identities `conf/gateway/env/members.env` and `drill.env` name the release stacks `pgdt_members` and `pgdt_drill`, neither of which runs yet |
| `pgdt_marquez_db`, `pgdt-marquez`, `pgdt-marquez-web` | the units of `conf/deploy/host_tasks.yaml` (`pgdt-svc`: `pgdt-marquez-db`, `pgdt-marquez`, `pgdt-marquez-web`), with `orchestration/lineage/marquez.yml`, declared `enabled: true` and started by the deploy's installer | The lineage store (Marquez) on 127.0.0.1:15000, 15001 and 13000, with no sign-in; it deletes nothing (RUNBOOK, "Lineage on ESI (Marquez)") |
| Prometheus, the gateway collector, Grafana, Alertmanager and its GitHub receiver; the agent collectors `pgdt-prd-otelcol` and `pgdt-stg-otelcol` | `conf/observability/` and the units of `conf/deploy/host_tasks.yaml` (`pgdt-svc`: `pgdt-prometheus`, `pgdt-otelcol`, `pgdt-grafana`, `pgdt-alertmanager`, `pgdt-alert-github`), enabled by hand | The metrics store and its diagnosis surface on 127.0.0.1 behind a login (decision 0058); every alert becomes a GitHub issue (decisions 0076 and 0077) |
| the pgAdmin, Metabase and Grafana containers of the Windows host | **not defined in the repository** (started by hand) | Admin and dashboards of the transitional host; their state is not in code |
| `pgdt-otel-otelcol-1` (Windows host) | outside this repository | The Windows host's telemetry collector; decision 0058 retires it once the collectors on ESI run |

Airflow and the platform's MLflow run on ESI, in the data platform account `pgdt-svc` (RUNBOOK, "The data platform on ESI" and "MLflow on ESI"): MLflow's backend store is PostgreSQL, its artifacts are served by the server from the account's disk, and its own basic-auth app decides who may do what. Service accounts reach it on the loopback (127.0.0.1:15501); people sign in through Keycloak at oauth2-proxy in front of it (127.0.0.1:15500). The WSL2 copies of Airflow and MLflow on the Windows host are retired (#744). In the release stack (`conf/gateway/compose.yaml`) the API is a container, reached by the proxy on the stack's own network and published nowhere; the Windows members' site runs it that way, defined by `compose.lan.yaml` and `env/lan.env` (decision 0051, slice 1; RUNBOOK "Retire the outside copies" moves the running containers onto a checkout of the tag). One API process also runs from the Windows host's `.venv` (the scheduled task `PGDT_Svc_ApiLan` on 127.0.0.1:8001, RUNBOOK "The long-lived services"), reached through `host.docker.internal`; it was the members' site's rollback upstream, and the task is disabled since that site stopped on 2026-12-19 (#744 unregisters it).

### Deployment

PGDT runs on the ESI server, one account per role, each with its rootless Docker and its systemd user units: production `pgdt-prd`, staging `pgdt-stg` and the data platform `pgdt-svc`. The Windows members' site has been stopped since 2026-12-19 and is no way back; #744 retires the Windows host. A release is promoted by `promote.yml` behind the approval of the GitHub environment `production`; a data platform release is then deployed by the deploy runner of `pgdt-svc` (decision 0073). The deployment view, beside the files that define it, is [docs/architecture/deployment.md](architecture/deployment.md): the accounts with their units, timers and listeners, the deploy path, the transitional Windows host, and the CI runners with the accounts they run as.

## 6. Serving: API, identity, front end

- **`dt/api`** is a FastAPI application, GET and HEAD only. One disclosure middleware sits in front of every route: it takes the audience from the verified token only, removes what a member may not see at every depth of a JSON body, and writes the access log (added in [Zetrach-Solution/power-grid-dt-history#1138](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1138); it needs `PGDT_PUB_DSN_LOG`). The OpenAPI contract is `dt/api/openapi.yaml`; the front end generates its client from it.
- **Identity** is Keycloak behind Caddy on one origin: `/` is the web application, `/api` the API, `/auth` the `pgdt` realm's login pages only. The audience (`internal`, `authenticated`, `partner`) is a group in Keycloak that arrives as one token claim. Registration is off; accounts are made by `conf/gateway/invite.sh`.
- **The front end** (`web/`) reads data through one interface and is built into static files.

How these fit the security target, and what is open, is in the security proposal (kept in the team's state folder, outside this repository) and in decision 0041, which makes OWASP ASVS 5.0 level 2 the target.

## 7. What is still open before production

| Area | Today | What a production move needs |
|---|---|---|
| Compute | the `.venv` (Python 3.12) of each ESI account's clone, rebuilt from `requirements_lock.txt` (the only source of dependency truth); the serving stack runs as images pinned by digest; the first model package's image is defined (`packages/substation-load/Dockerfile`), and no DAG runs it yet | the batch compute run from images, since the lock file does not absorb differences in the operating system, the locale or the C libraries (eccodes, GDAL) |
| Warehouse database | one host, one container, one volume; point-in-time recovery with pgBackRest written (decision 0062), its timers enabled by the Lead | defined recovery targets; a replica is a deliberate deviation until its revisit condition holds (decision 0059, point 6) |
| Secrets | SOPS with age for staging and production on ESI; elsewhere host env files and files outside the repository | one secret store for every account |
| Backups | the warehouse of record, Airflow's metadata database, the production `pgdt_pub` and Keycloak are backed up nightly on ESI by the accounts' timers; until #744's retirement of the Windows site the stopped members' site's `pgdt_pub` on the Windows host is backed up there nightly, and copied off-site, by the WSL timers of the transition backups (`conf/deploy/host_tasks.yaml` `wsl_timers`), each watched by its own Healthchecks check (the `lan` Keycloak's timer retired on 2026-12-21, after that site stopped; the other WSL timers and the task that sealed their warehouse archives retired, #744; the frozen warehouse's archives stay on `D:\backup`); the ESI backups are judged by `governance/check_backup_fresh.py` (`--pgbackrest`, `--restic`); all are encrypted with the same key, the Keycloak one by `db/archive_keycloak.py` at 01:45 (decision 0053; RUNBOOK "The Keycloak backup"), and no Keycloak archive has been restored yet; **staging's Keycloak has no scheduled backup**, only the one taken by hand before a change (RUNBOOK, "The gateway's administration"); the LAN and staging instances use the embedded file store | scheduled backups of every store, and a tried restore |
| Hosting | the ESI server, one host on the university's network; the Windows host until #744's retirement of the Windows site | more than one host is a deliberate deviation until its revisit condition holds (decision 0059, point 6) |
| Quality gate | `governance/check_contracts.py`, `verify.py`, CI (`.github/workflows/gates.yml`; the Airflow DAG `pgdt_verify` runs the checks on main daily at 05:00) and the repository ruleset that requires its unit tests | unchanged; the required checks already stop a failing change |

Host-specific values live in the host settings of `conf/deploy/host.env.template`, read through `dt/paths.py`, and in the environment variables `DT_DB_CONTAINER`, `DT_DSN`, `DT_PUB_CONTAINER`, `DT_SCRATCH`, `DT_NODE` and `DT_MAPSHAPER`.

## 8. Moving to another host

| What to carry | How |
|---|---|
| The repository | `git clone` |
| Raw data `data/` | copy separately (not under version control) |
| The databases | `pg_dump -Fc` then `pg_restore`; `db/pub/archive_pub.py` makes an encrypted, verified archive of `pgdt_pub` |
| The container images | pull by digest where one is pinned |
| The Python environment | `uv venv` + `requirements_lock.txt` |
| Gateway and identity | `conf/gateway/`: one compose file for the whole serving stack, configured by one env file per environment (`env.template`) |

`PORTABILITY.md` is the step-by-step; `db/BOOTSTRAP.md` covers creating the volumes on a new host.
