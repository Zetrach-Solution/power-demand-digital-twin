# Product roadmap: the Power Demand Digital Twin

What the platform still has to become, in the order the work is pulled. It names the open steps and the record that governs each;
the steps themselves are GitHub issues, and an issue, not this page, says whether one is done. Debts inside the numbers are in
`docs/BACKLOG.md`. Research questions (methods, evaluation protocols, papers) belong to the research lane (decision 0050), not here.

The target stack is the concern registry of `docs/architecture/model.yaml` (decision 0059): PostgreSQL is the warehouse, dbt defines the
datasets, Airflow 3 is the only orchestrator, MLflow 3 is the model registry, Apache Iceberg with a REST catalog holds versioned analytical
data and scenario results, Terraform holds the settings reached through an API, and everything runs on the ESI server as rootless
containers and systemd units. A mainstream product the project knows and does not adopt is a deliberate deviation of decision 0059
(point 6), with the condition that reopens it.

## Now: one host, ESI

| Step | Record | Done when |
|---|---|---|
| **The members' site moves to ESI.** Production on `pgdt-prd` serves on the loopback for the team now, then on its public listener with the UPKI certificate, then takes the members; the Windows site, stopped since 2026-12-19, is no way back | #468; `docs/runbook/members_site_cutover.md` | the sheet's last phase is done |
| **The Windows host retires.** `api_lan`, the Windows staging stack and the host's own containers go with #744's retirement of the Windows site; its WSL timers and the session runner's task are gone | #744; `conf/deploy/host_tasks.yaml` (`tasks`) | the section declares no unit and no workflow selects a Windows runner |
| **Every account deploys itself.** Staging and production on ESI take their releases from GHCR through a deploy runner of their own, behind the approval of the environment `production`, as `pgdt-svc` already does | decisions 0051 (slices 4, 6, 7 and 8) and 0073; #497, #799, #803 | `promote.yml` deploys every product with no step by hand, and nothing reads the host image records |
| **The backups of record run on their own.** The pgBackRest timers of the warehouse and the drills, written disabled, are enabled after a first run by hand; the restic backups of the small stores already run from the deploy (#1992) | decisions 0062 and 0071; RUNBOOK, "Production on ESI" and "The data platform on ESI" | every timer of `conf/deploy/systemd/svc` and `conf/deploy/systemd/prd` is enabled and each drill has a recorded run |
| **Diagnosis comes from ESI.** The collectors on ESI replace the Windows host's collector, which goes with the host | decision 0058; #744 | the Windows collector is gone |
| **The warehouse leaves Debian 11.** The warehouse of record moves from PostgreSQL 16 on a Debian 11 base that receives no patches to PostgreSQL 18 (RUNBOOK, "Upgrading the warehouse of record to PostgreSQL 18") | #1124 | the record runs on the 18 image and the `16` entry of `db/base_images.json` is gone |

## Next: the data platform

| Step | Record | Done when |
|---|---|---|
| **dbt defines every dataset; Airflow schedules by assets.** The open slices of decision 0049: every warehouse and publication table declared with a contract, check results loaded from dbt, lineage from dbt and every production job into Marquez (the deploy starts Marquez's units on `pgdt-svc` and Airflow there sends its events, #1543; dbt and the other production DAGs are #1319's next slice), the catalogue generated from the dbt manifest | decisions 0049 and 0082 (point 3) | the contract that refuses an undeclared table is green on `main` |
| **The lake holds versioned data and scenario results.** Iceberg tables behind the Apache Polaris REST catalog, with Lakekeeper as the fallback if Polaris fails its smoke test; local disk first, S3-compatible storage later; PyIceberg writes, DuckDB reads by snapshot. The lake is the one store of scenario results: 0019's GeoParquet and Zarr lake is not built for them, the served KPIs and curves are dbt models built from the Iceberg tables, and dbt builds the served headroom rows from the scenario job's output (the headroom loader is deleted, #1671) | decisions 0045, 0060 and 0081 (point 2); epic #1123 | decision 0060 is accepted and a scenario run writes its results to the lake |
| **The registry decides what serves.** The engines' registered models carry the aliases `@champion` and `@challenger` in MLflow, and the alias is the only champion pointer: every consumer resolves `models:/<name>@champion`, and only the promotion service account moves it. The champion table of the estimates schema and the aliases of `conf/model/engines/*.yaml` retire | decisions 0080 (point 1) and 0081 (consequence "One champion pointer"); the concern `mlops` of `docs/architecture/model.yaml`; RUNBOOK, "MLflow on ESI" | the published estimate names the registered model version it came from, and nothing reads the champion but the alias |
| **Settings as code.** Terraform manages the GitHub settings and the Healthchecks checks today; Keycloak's realm (through the `keycloak/keycloak` provider) and the lake's buckets follow | decision 0059 (point 8) | no setting reached through an API is changed by hand |
| **Scenarios.** A scenario is a base case (the champion resolved through its alias, and a weather year) plus a scenario delta of typed modifications; one scenario engine runs them all, and a new kind of scenario adds a modification type, never a pipeline. On main: the engine package `packages/scenario-engine/` (added PV, load and storage), the DAG `scenario_run`, the status route `/v1/scenarios/runs/{run_id}` and the roles `pub_scenario_w` and `pub_scenario_runner`. Open: the generic `estimate_run` DAG, triggering through the Airflow REST API v2, the three serving tiers (precomputed sensitivity curves, single-station compute outside the API image, asynchronous national runs), and the API's write path (POST, a later slice of `dt/api/routes/scenarios.py`) with quotas, cost caps, retention and an audit line per write | decisions 0080 and 0081; epics #1101 and #1123 | a member submits a scenario and opens its result beside the estimate |

## Later: what members get

| Step | Record | Done when |
|---|---|---|
| **Intervals on the estimate.** An estimate carries an interval once the research lane hands over a calibrated method and it is promoted like any engine | decisions 0036 and 0050 | the API serves an interval with each estimate |
| **Siting and hosting views.** Hosting capacity, curtailment risk and siting views built on the published datasets | `docs/BACKLOG.md` | each view reads only declared datasets |
