# Deployment

The deployment view of [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md): where each container of section 1.2 runs. PDDT runs on the ESI
server, one Linux account per role, each with no sudo, linger on, its own rootless Docker and its own systemd user units (decisions 0070
and 0073; RUNBOOK, "A user-space host (no sudo)"). The Windows host is **transitional**: its members' site has been stopped since
2026-12-19 and is no way back; production on ESI serves on the loopback until the UPKI certificate (`docs/runbook/members_site_cutover.md`); the
rest of its runtime retired with the Windows exit (#744). The facts the view draws are written once in [`model.yaml`](model.yaml) and
held to the files that define them by `tests/unit/test_architecture_model.py`: `conf/deploy/host_tasks.yaml` and `conf/deploy/systemd/` (every unit and
timer of the ESI accounts, and the Windows host's scheduled tasks), `docker-compose.yml`, `conf/gateway/` (the compose files and `env/*.env`),
`conf/observability/`, `orchestration/lineage/`, `.github/workflows/` and `.github/runners.yaml`. A pull request that moves a unit, a
container, a port, a bind or a runner updates this page and the model in the same pull request.

![PDDT deployment on the ESI server and the transitional Windows host, C4 deployment view](diagrams/c4_deployment.svg)

## The ESI accounts

Every listener on ESI binds 127.0.0.1 except production's proxy, which publishes port 8443 on the members' site address (the host setting
`PGDT_MEMBERS_SITE_ADDRESS`, admitted by `conf/gateway/preflight.py`). A loopback port of a shared server is open to its other accounts, so
each loopback service has its own login. People reach a loopback port with `ssh -L` over the VPN. Each account runs this repository from
its clone `~/pgdt/repo`, pinned to a release tag and moved only by `governance/host_tasks.py checkout --target clone` (RUNBOOK, "The clone of
an ESI account"); `orchestration/host/install_user_env.sh --role <role>` writes its units from `conf/deploy/host_tasks.yaml`.
On `pgdt-svc`, the task `host_drift` of the DAG `pgdt_verify` runs `install_user_env.sh --role svc --check` daily, so drift between deploys
fails the run, and the Airflow rule `PgdtAirflowDagRunFailed` opens an issue; `pgdt-stg` and `pgdt-prd` have no Airflow and no such check yet.
Beside it, the task `dag_states` reads Airflow's DAG list from its REST API and compares it with `orchestration/dags/`: a DAG missing,
not git's, or paused is a gauge, and `PgdtAirflowDagDrift` opens one issue per DAG (`dt/publish/dag_states.py`); nothing unpauses a DAG.

| Account | Role | Services (user units, `conf/deploy/host_tasks.yaml`) | Listeners |
|---|---|---|---|
| `pgdt-prd` (`--role prd`) | production: the members' site after #468; on the loopback for the team until then (RUNBOOK, "Production on ESI") | `prd_host_services`: `pgdt-prd-pubdb`, `pgdt-prd-api`, `pgdt-prd-web` (one container each of the served release, pinned by digest, on the Docker network `pgdt-prd`), `pgdt-prd-kcdb` and `pgdt-prd-keycloak` (Keycloak on its own PostgreSQL), `pgdt-prd-otelcol` (the agent collector) | `pgdt-prd-web` (Caddy) on the members' site address:8443 with the site's certificate; nothing on loopback |
| `pgdt-stg` (`--role stg`) | staging on ESI: one release bundle, no warehouse and no Keycloak (RUNBOOK, "Staging on ESI") | `stg_host_services`: `pgdt-stg-pubdb`, `pgdt-stg-api`, `pgdt-stg-web` on the network `pgdt-stg`; `pgdt-stg-otelcol` | 127.0.0.1:18443, Caddy's internal CA |
| `pgdt-svc` (`--role svc`) | the data platform (RUNBOOK, "The data platform on ESI") | `svc_host_services`: `pgdt-db` (the warehouse of record), `pgdt-airflow-db` and `pgdt-airflow` (Airflow 3), `pgdt-mlflow-db`, `pgdt-mlflow` and `pgdt-mlflow-proxy` (MLflow 3, the model registry), `pgdt-lake-db`, `pgdt-lake-s3` and `pgdt-polaris` (the lake of decision 0060: the catalog's PostgreSQL, SeaweedFS and Apache Polaris, storage in `~/pgdt/lake`), `pgdt-prometheus`, `pgdt-otelcol`, `pgdt-grafana`, `pgdt-alertmanager`, `pgdt-alert-github`, `pgdt-blackbox` (the probe of the members' site every minute, #1117) and `pgdt-statsd-exporter` (Airflow's metrics, #1349) (observability, decisions 0058, 0076 and 0077, configured from `conf/observability/`), `pgdt-marquez-db`, `pgdt-marquez` and `pgdt-marquez-web` (Marquez, the lineage store, on the network `pgdt-lineage`), `pgdt-svc-runner` (the deploy runner) | the warehouse 127.0.0.1:15432; Marquez's API 127.0.0.1:15000 (health 15001) and UI 127.0.0.1:13000; Airflow's metadata database 127.0.0.1 at `PGDT_AIRFLOW_DB_PORT` (55434 when unset); Airflow 127.0.0.1 at `PGDT_AIRFLOW_API_PORT` (18080 there); MLflow 127.0.0.1:15501 for service accounts and 127.0.0.1:15500 (oauth2-proxy, Keycloak sign-in) for people; the lake's S3 127.0.0.1:18333 and Polaris 127.0.0.1:18181 (health 18182); Prometheus 127.0.0.1:19090, Grafana 127.0.0.1:19030, Alertmanager 127.0.0.1:19093, the gateway collector's own telemetry 127.0.0.1:18888, the statsd exporter 127.0.0.1:19102 and its StatsD 127.0.0.1:19125/udp |
| the `--role user` units and the development account (not drawn) | development and CI | `user_host_services`: `pgdt-runner-scaler` (the runner pool) and `pgdt-dev-db` (the development database on ESI); the lake services of decision 0060 on the development account (`conf/lake/compose.yaml`) | the lake on 127.0.0.1 (RUNBOOK, "Lake services on ESI development"); the development database on its Docker network only |

The MLflow, lake and observability units are written by the installer and enabled by hand (RUNBOOK, "MLflow on ESI", "The lake on ESI"
and "Observability on ESI"); the lineage units are declared `enabled: true`, so the deploy's installer enables and starts them (RUNBOOK,
"Lineage on ESI (Marquez)"). Each installer run but `--check` then reloads every active unit whose text declares `ExecReload=`
(the metrics store, the alert router, the blackbox and statsd exporters), so a merged rule, route or scrape job runs once the deploy has
moved the clone, with no hand step; it starts no inactive unit, and a changed unit file takes effect at the unit's next restart. A failed
reload of the store or the router opens a ticket (`rules.yaml`, group `pgdt-meta`). Marquez is the one loopback service with no login of its own (decision 0082 point 3: it stays internal on
loopback): it holds lineage metadata, no data rows.
The API of production and of staging sends its request metrics to its account's agent collector, which forwards them over a Unix socket to
the gateway collector of `pgdt-svc` (decision 0058 point 4). Airflow's unit sets `PGDT_LINEAGE=on`, so the lineage-enabled DAGs send their
events to Marquez on the same account's loopback.

### Timers

Each account also runs the two housekeeping timers of `conf/deploy/systemd/common`: `pgdt-docker-hygiene` (Docker's own prune) and
`pgdt-disk-budget`. The jobs of record run where their data is:

| Account | Enabled | Written disabled, enabled by the Lead after a first run by hand |
|---|---|---|
| `pgdt-svc` (`conf/deploy/systemd/svc`) | `pgdt-warehouse-backup` 02:00, `pgdt-airflow-db-backup` 03:15, `pgdt-offsite-backup` 04:00 | the pgBackRest timers of the warehouse (decision 0062: `pgdt-warehouse-pitr-full`, `-diff`, `-incr`, `-check`), `pgdt-restore-drill` Sunday 06:00 (with the development database's dump, which the development account's hourly `pgdt-dev-db-refresh` pulls), the restic timers of Airflow's metadata database (decision 0071: `pgdt-airflow-db-restic`, `pgdt-restic-check`, `pgdt-airflow-restic-drill`) and `pgdt-offsite-check` |
| `pgdt-prd` (`conf/deploy/systemd/prd`) | `pgdt-prd-keycloak-backup` 01:45, `pgdt-prd-pub-backup` 02:50, `pgdt-prd-offsite-backup` 04:00, `pgdt-prd-check-results` 04:30 | `pgdt-prd-restore-drill`, `pgdt-prd-offsite-drill`, `pgdt-prd-quarantine-expiry`, and the restic timers `pgdt-prd-keycloak-restic`, `pgdt-prd-pub-restic`, `pgdt-prd-restic-check` |

The data jobs are Airflow DAGs of `pgdt-svc` (decision 0049): `pgdt_verify` at 05:00 and `pgdt_check_results` at 04:00 among them. No
DAG pings a check: Airflow's StatsD metrics reach the metrics store through `pgdt-statsd-exporter`, whose `pgdt-airflow` rules open an issue
for a failed or stale DAG (decision 0086), a DAG file that does not import, or a DAG bag that differs from `orchestration/dags/` (#1668). Every backup, check and drill unit pings its own Healthchecks check from the unit, outbound only;
`tests/unit/test_architecture_model.py` fails when a check of `infra/terraform/healthchecks` belongs to no job class of the model
(`host_jobs`). The times are Tokyo time.

## The deploy path

A merge reaches the members in two moves, and only the second needs a person.

1. **Every merge is built once and deployed to staging.** `.github/workflows/build_images.yml` builds `pgdt-api` and `pgdt-web`, records
   their digests, deploys them to the Windows staging stack (`pgdt_staging`, 127.0.0.1:18443) and writes the staging deployment record
   (decision 0051, slices 2 and 3). Its `publish` job builds the same commit on a GitHub-hosted runner and pushes the images to GHCR with
   their attestations (slice 7). Staging on ESI serves a release bundle deployed by the Lead with `conf/deploy/staging_deploy.py bundle`.
2. **Promotion is a dispatch and an approval.** The Lead dispatches `.github/workflows/promote.yml` (`promote` with a tag and the commit
   staging served, or `rollback`). One approval per release (#981): its `plan` job only checks and writes nothing, and its `gate` job,
   the one job in the GitHub environment `production`, waits for the approval of its one reviewer (deployments from `main` only;
   `infra/terraform/github`, applied with Terraform; RUNBOOK, "GitHub settings as code (Terraform)"). Then `record`, on a GitHub-hosted
   runner and the only job whose token writes contents, cuts the tag and writes the record; no self-hosted job holds `contents: write`.
   For a `data-platform` release the job `deploy` then runs on the **deploy runner** `pgdt-svc` and waits for the window (outside 01:45-07:00 Tokyo time and no DAG run), moves the clone to the tag, runs `install_user_env.sh --role svc` and
   `host_tasks.py migrate` (Flyway), restarts Airflow, checks its health and records the outcome (decision 0073; RUNBOOK, "Deploying to an
   ESI account"). The runner polls GitHub outbound; its runner group admits `promote.yml` on `main` alone, and its job-started hook
   (`orchestration/host/deploy_runner_hook.sh`) refuses any other job. For a `grid` release the deploy is the Lead's step until slice 4 of
   decision 0051: on the Windows host `release_up.sh lan up` at the digests the record printed, and on ESI production
   `staging_deploy.py bundle --environment production`.

A rollback is `promote.yml rollback`, which records the previous successful target; `staging_deploy.py rollback` puts an ESI account's
previous release back.

## The Windows host (transitional until #468)

What still runs there serves the members until the cut-over, or is its way back. Every listener binds 127.0.0.1 except the members' site.

| Part | Where | What |
|---|---|---|
| `pgdt_gateway_lan` | Docker Desktop (in WSL2); `conf/gateway/compose.lan.yaml` with `env/lan.env` (decision 0051, slice 1) | the members' site on the members' site address:8443 with a supplied leaf certificate: Caddy, Keycloak (dev-file store) and the API from the grid-0.6.0 release images. The running containers were started from copies outside the repository and retire at the next `grid` promotion (RUNBOOK, "Retire the outside copies") |
| `pgdt_staging` | the same compose file with `env/staging.env` | staging at each merge's recorded digests on 127.0.0.1:18443, with its own Keycloak; that Keycloak is backed up only by hand before a change (RUNBOOK, "The gateway's administration") |
| `pgdt_pub` | `docker-compose.yml`, 127.0.0.1:55433 | the publication database both gateway stacks read |
| `pgdt-db` | `docker-compose.yml`, 127.0.0.1:5432 | the warehouse frozen at E13's T0, read-only (RUNBOOK, "Freezing the Windows warehouse"); the warehouse of record is on `pgdt-svc` |
| `pgdt_lineage` | no longer in the repository: Marquez moves to the units of `pgdt-svc` (#1319) | Marquez on loopback, receiving no event; stopped by the Lead once Marquez on ESI answers; its volume stays until ESI has held 30 days of events, and deleting it is the project lead's one-way door |
| admin tools, the OTel collector `pgdt-otel-otelcol-1` | outside this repository | pgAdmin, Metabase and Grafana, and a collector that decision 0058 retires once the collectors on ESI run (slice 3; concern `telemetry` in the model) |
| `api_lan` | the scheduled task `PGDT_Svc_ApiLan`, 127.0.0.1:8001 | an API process from the host `.venv`, the retired Windows members' site's rollback upstream; disabled since that site stopped on 2026-12-19 (`enabled: false`), unregistered by #744 |
| scheduled tasks | `conf/deploy/host_tasks.yaml` `tasks` | retention at 03:40 (`PGDT_Retention`), the database watchdog every 10 minutes (`PGDT_DatabaseWatchdog`), the disabled `PGDT_Svc_ApiLan` keep-alive and the starters at logon |
| the transition backups | `conf/deploy/host_tasks.yaml` `wsl_timers`, systemd units of the WSL service account `pgdt` | `pgdt_pub` at 02:50 into the backup folder on `D:`, copied off-site at 04:00 (the `lan` Keycloak's timer retired on 2026-12-21), each pinging its own Healthchecks check; they retire at #744's retirement of the Windows site |

Release bundles go to `D:\pgdt_release\TAG`. The folders of the frozen warehouse's archives on `D:` are kept and have no writer.

## The CI runners and their accounts

| Runner | Label | Account | Jobs |
|---|---|---|---|
| `pgdt-svc` (the deploy runner: the user unit `pgdt-svc-runner`, `runsvc.sh` of `~/actions-runner`) | pgdt-svc (with linux, x64) | `pgdt-svc`, outbound HTTPS only; a runner group of its own restricted to this repository and to `promote.yml` on main | `promote.yml`'s `gate` and `deploy` for a `data-platform` promotion or rollback. A job queued while the runner is down waits up to 24 hours in GitHub's queue |
| `pgdt-esi-db-<stamp>` (the runner pool on ESI, `pgdt-runner-scaler`: one container per job, at most six; RUNBOOK, "Runner pool on ESI") | esi-db (with linux, x64) | `dev` in a container of the account's rootless Docker, on the network `pgdt-dev`; no Docker socket; the development database as `pgdt_ci_ro` only; the egress allowlist | the jobs that need the database: the gates workflow's database job (on request) and the database agent job's `work` (`claude_db.yml`) |
| the session runner of the Windows host (`${PGDT_SESSION_RUNNER_2}` in `.github/runners.yaml`, task `GitHubActionsRunner_PGDT_unit2`), being retired | deploy-staging | the logged-on account | `build_images.yml`'s build and staging deploy, and `promote.yml`'s `gate` for a `grid` promotion or rollback or a `finish`, which probes the Windows members' site; they move off it with #803 and #799 |
| `pgdt-deploy` (Windows service) | deploy | NETWORK SERVICE | none yet |
| `pgdt-ai-1` (Windows service) | pgdt-ai | `.\pgdt-ai` | none: no workflow selects `pgdt-ai` |

GitHub-hosted `ubuntu-latest` runs every job that needs neither the database nor a host (the project lead, 2026-12-09; the repository
is public, so they cost nothing): the required check `unit tests (no database)`, `web` and `changes` of `gates.yml`, the whole suite on main
(`full_suite.yml`), the end-to-end shards (`e2e.yml`), the reviewer, the agent jobs and their dispatcher, the GHCR `publish` job, the
`status` job of `promote.yml` and the dependency review (`supply_chain.yml`).

The intended labels of each runner are recorded in `.github/runners.yaml`. `tests/unit/test_runner_labels.py` (`governance/runner_labels.py`)
holds it on every pull request: no runner with a deploy label (`deploy`, `deploy-staging`, `pgdt-svc`) can take a job a pull request
reaches, no such job selects a deploy label or runs Docker on a self-hosted runner, and every label set a workflow selects is declared.
CI cannot read the live labels or the live units, so the Lead compares them with these files (RUNBOOK, "Runner labels" and "Host tasks").
