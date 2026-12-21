# 0063. One scheduler on ESI: Airflow for data jobs, systemd user units for host upkeep

- Date: 2026-12-06
- Decided by: the project lead, in the Lead session (the ruling of 2026-12-06: modernise ESI only, and leave the Windows legacy as it is); recorded by an agent job (issue #524)
- Status: accepted; points 3 and 4 amended by 0070 (code checks run on GitHub events; the Windows tasks and the WSL timers retire with the Windows exit), point 2 by 0079 (an ESI host unit is a unit file of its own under `conf/deploy/systemd/`, not an entry of `host_tasks.yaml`). [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Supersedes: 0009

## Context

Decision 0009 (2026-09-13) put Airflow in WSL2 on the Windows host, in parallel with the Windows tasks, started and stopped by hand. None of that describes the system now:

- Airflow runs on ESI as a systemd user service of the account `pgdt-svc` (`svc_host_services`, Airflow, in `conf/deploy/host_tasks.yaml`), after its own metadata database's unit. The WSL copy of its metadata database backup is disabled.
- ESI has three accounts' timers and services (`user_host_*`, `svc_host_*`, `prd_host_*`), beside the Windows tasks and the WSL timers.
- Concern `scheduling` in `docs/architecture/model.yaml` names Airflow 3 as the target; its `replaces` comment says only the timers that are data jobs move, and the file stays for the host's own timers.

No record says which timer is which. Decision 0049 already says data jobs are Airflow DAGs and code checks are GitHub Actions schedules; it does not say what the rest is.

## Decision

1. **A job that reads or writes warehouse data is an Airflow DAG under `orchestration/dags/`.** This includes the maintenance of a partitioned table (`partman.run_maintenance_proc()`, decision 0061). Airflow runs on ESI, as the `pgdt-svc` user service; its configuration is not changed by this record.
2. **Host upkeep stays a systemd user unit declared in `host_tasks.yaml`**: backups and their off-site copy, restore drills, image and disk upkeep, the runner pool, and the long-running services (databases, Airflow itself, the staging and production stacks). Backups follow decision 0062. The availability probe follows E28's exporter: it stays until the Prometheus blackbox and postgres exporters replace it (concerns `service_probes` and `telemetry`).
3. **Code checks are GitHub Actions schedules** (decision 0049).
4. **The Windows host's tasks and the WSL timers are legacy.** They stay unchanged and retire with the host. Nothing new is added to them.
5. **Decision 0009 is superseded.** Airflow is no longer a rehearsal on the Windows host, in parallel and started by hand; its placement is point 1. 0009's other rules are not restated here: Airflow's listeners stay on loopback because `start_airflow.sh` fails otherwise, and each DAG names the criterion it serves in its docstring and tags.
6. **No ESI timer is a data job today.** Every entry of the table below is host upkeep or a service, so no row names a DAG. When a data job is found on ESI, it gets a row whose destination is the DAG it becomes, and moving it is its own slice.

## The ESI units, one row for each entry of the six sections

Read from `conf/deploy/host_tasks.yaml` on main. A unit's name is its systemd file; an entry that declares several units lists them. The `ExecStart` is shortened to the program and its subject.

| Unit | Runs (`ExecStart`) | Class | Destination |
|---|---|---|---|
| **user_host_timers** | | | |
| pgdt-docker-hygiene (Docker hygiene) | `~/bin/docker image prune` (dangling only, never `--all`) and `docker buildx prune`: Docker's own prune of the build cache beyond 20 GB and of the dangling images (no tag, no digest reference) older than 24 hours without the revision label; tagged images, digest-referenced images and images a container uses stay, and unused named images are removed by hand when the disk budget check fails | host upkeep | stays |
| pgdt-disk-budget (disk budget) | `install_user_env.sh --disk-budget`: ~/pgdt and the Docker data root against the budget | host upkeep | stays |
| **user_host_services** | | | |
| pgdt-runner-scaler (runner pool scaler) | `python3 -m orchestration.runners --docker ~/bin/docker --warm-runners`: an ephemeral runner container for each queued job | service | stays |
| pgdt-stg-pubdb, pgdt-stg-api, pgdt-stg-web (staging) | `sops exec-env ... docker run` of the pinned publication database, API and web images | service | stays |
| pgdt-dev-db (development database) | `docker start -a pgdt-dev-db` | service | stays |
| **svc_host_timers** | | | |
| pgdt-warehouse-backup (warehouse backup) | `db/archive_warehouse.py` on pgdt-db | host upkeep | stays; concern `backups`, row "none yet" (the target tool is pgBackRest, decision 0062) |
| pgdt-airflow-db-backup (Airflow database backup) | `db/archive_warehouse.py --container pgdt_airflow_db` | host upkeep | stays |
| pgdt-offsite-backup (off-site copy) | `db/archive_warehouse.py offsite` (kinds warehouse and airflow) | host upkeep | stays |
| pgdt-warehouse-pitr-full (warehouse PITR full) | `docker exec -u postgres pgdt-db pgbackrest --type=full backup` | host upkeep | stays (decision 0062) |
| pgdt-warehouse-pitr-diff (warehouse PITR differential) | `docker exec -u postgres pgdt-db pgbackrest --type=diff backup` | host upkeep | stays (decision 0062) |
| pgdt-warehouse-pitr-incr (warehouse PITR incremental) | `docker exec -u postgres pgdt-db pgbackrest --type=incr backup` | host upkeep | stays (decision 0062) |
| pgdt-warehouse-pitr-check (warehouse PITR check) | `pgbackrest check`, then `governance/check_backup_fresh.py --pgbackrest pgdt-db` | host upkeep | stays (decision 0062) |
| pgdt-restore-drill (restore drill) | `db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db` | host upkeep | stays (decision 0062) |
| **svc_host_services** | | | |
| pgdt-db (warehouse of record) | `docker start -a pgdt-db` | service | stays |
| pgdt-airflow-db (Airflow metadata database) | `docker run` of pgdt_airflow_db on the volume pgdt_airflow_data | service | stays |
| pgdt-airflow (Airflow) | `orchestration/wsl/start_airflow.sh`: api-server, scheduler, dag-processor and triggerer on loopback | service | stays; it is the scheduler of point 1 |
| pgdt-mlflow (MLflow, written, never enabled) | `orchestration/wsl/start_mlflow.sh` | service | stays; waits for its own decision (concern `mlops`, row "none yet") |
| **prd_host_timers** | | | |
| pgdt-prd-keycloak-backup (Keycloak backup) | `db/archive_keycloak.py prd` | host upkeep | stays |
| pgdt-prd-pub-backup (publication backup) | `db/pub/archive_pub.py` on pgdt_pub_prd | host upkeep | stays |
| pgdt-prd-offsite-backup (off-site copy) | `db/archive_warehouse.py offsite` (kinds pub and keycloak) | host upkeep | stays |
| pgdt-prd-availability-ping (availability ping, written disabled) | `orchestration/availability_ping.py` against the members' origin and pgdt_pub_prd | host upkeep | retires with concern `service_probes`, row E28 (the exporter replaces it) |
| pgdt-prd-restore-drill (restore drill, written disabled) | `db/pub/restore_drill.py --keycloak prd`, then `db/pub/restore_drill.py` | host upkeep | stays |
| **prd_host_services** | | | |
| pgdt-prd-pubdb, pgdt-prd-api, pgdt-prd-web (production) | `sops exec-env ... docker run` of the pinned publication database, API and web images | service | stays |
| pgdt-prd-kcdb, pgdt-prd-keycloak (Keycloak) | `sops exec-env ... docker run` of Keycloak's PostgreSQL and of Keycloak, pinned by digest | service | stays |

## Mainstream equivalent

A workflow scheduler for jobs that read and write data, with lineage and retries (Airflow), and the init system's own timers for the host's upkeep (systemd). A second workflow scheduler, or cron, beside either is what this record rules out. Declaring every unit in one reviewed file is the project's own practice (`governance/host_tasks.py` renders and compares it).

## Consequences

- In `docs/architecture/model.yaml` the concern `scheduling` takes row `E17`, and its `replaces` comment cites this record. Its target is unchanged: only the timers that are data jobs move, and `host_tasks.yaml` stays for the host's own units.
- A new scheduled job is placed by point 1 to 3 before it is written. A new ESI timer that touches warehouse data is a DAG.
- Nothing moves with this record: no timer or service changes, and `host_tasks.yaml` is not edited.
- The Windows tasks and the WSL timers are unchanged.

## Evidence

- The project lead, Lead session, 2026-12-06: modernise ESI only; the Windows legacy stays as it is.
- Issue #524; decisions 0009, 0049, 0061 and 0062; `conf/deploy/host_tasks.yaml` on main.
