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
| **The members' site moves to ESI.** Production on `pgdt-prd` runs in parallel with the Windows site, then takes the members, and the Windows site stays the way back for the rollback window | #468; `docs/runbook/members_site_cutover.md` | the sheet's last phase is done |
| **The Windows host retires.** The transition backups, `api_lan`, the session runner, the Windows staging stack and the host's own containers go with the cut-over's rollback window | #744; `conf/deploy/host_tasks.yaml` (`tasks`, `wsl_timers`) | neither section declares a unit and no workflow selects a Windows runner |
| **Every account deploys itself.** Staging and production on ESI take their releases from GHCR through a deploy runner of their own, behind the approval of the environment `production`, as `pgdt-svc` already does | decisions 0051 (slices 4, 6, 7 and 8) and 0073; #497, #799, #803 | `promote.yml` deploys every product with no step by hand, and nothing reads the host image records |
| **The backups of record run on their own.** The pgBackRest timers of the warehouse, the restic timers of the small stores and their drills, written disabled, are enabled after a first run by hand | decisions 0062 and 0071; RUNBOOK, "Production on ESI" and "The data platform on ESI" | every timer of `svc_host_timers` and `prd_host_timers` is enabled and each drill has a recorded run |
| **Diagnosis and alerts come from ESI.** The collectors on ESI replace the Windows collector, and production's availability ping gets checks of its own | decisions 0058, 0076 and 0077 | the Windows collector is gone and `pgdt-prd-availability-ping` is enabled |

## Next: the data platform

| Step | Record | Done when |
|---|---|---|
| **dbt defines every dataset; Airflow schedules by assets.** The open slices of decision 0049: every warehouse and publication table declared with a contract, check results loaded from dbt, lineage into Marquez, the catalogue generated from the dbt manifest | decision 0049 | the contract that refuses an undeclared table is green on `main` |
| **The lake holds versioned data and scenario results.** Iceberg tables behind Apache Polaris on S3-compatible storage; PyIceberg writes, DuckDB reads; run outputs side by side and scenario results as tables with snapshots | decisions 0045 and 0060; #459 | decision 0060 is accepted and a scenario run writes its results to the lake |
| **The registry decides what serves.** The engines' registered models carry the aliases champion and challenger in MLflow, and production reads the champion | the concern `mlops` of `docs/architecture/model.yaml`; RUNBOOK, "MLflow on ESI" | the published estimate names the registered model version it came from |
| **Settings as code.** Terraform manages the GitHub settings and the Healthchecks checks today; Keycloak's realm and the lake's buckets follow | decision 0059 (point 8) | no setting reached through an API is changed by hand |

## Later: what members get

| Step | Record | Done when |
|---|---|---|
| **Scenarios.** A forward projection on the champion model, kept apart from the estimate of the present, its results in the lake and served through the API | decision 0034 (scenarios run on the champion) | a member opens a scenario's result beside the estimate |
| **Intervals on the estimate.** An estimate carries an interval once the research lane hands over a calibrated method and it is promoted like any engine | decisions 0036 and 0050 | the API serves an interval with each estimate |
| **Siting and hosting views.** Hosting capacity, curtailment risk and siting views built on the published datasets | `docs/BACKLOG.md` | each view reads only declared datasets |
