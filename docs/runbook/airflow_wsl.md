# Airflow on this host (WSL2 Ubuntu-24.04)

Airflow runs PGDT's pipelines as DAGs you can see: what runs, in what order, and
whether it passed. It runs on ESI, as the user service `pgdt-airflow` of the data platform
account `pgdt-svc` (RUNBOOK, "The data platform on ESI"), the one data scheduler (decision
0070). The WSL Airflow of this host is retired: nothing starts it at logon, and it is not
started by hand. The rest of this page still describes the WSL layout, which the ESI account
mirrors; its rewrite for ESI is a later slice of #485.

**Installed:** apache-airflow 3.3.1 on Python 3.12.3, pinned by the official constraints
file (`constraints-3.3.1/constraints-3.12.txt`). The exact package versions are in
`~/airflow-pgdt/installed-versions.txt` inside Ubuntu.

Every command below is typed in a Windows terminal (PowerShell or Windows Terminal).
`--cd ~` starts it in the Linux home rather than the Windows folder you are in.

## Never do these

The WSL2 virtual machine is shared with Docker Desktop, and so with the warehouse.

- **Never run `wsl --shutdown` or `wsl --update`.** Either one stops Docker Desktop's
  engine, and with it `pgdt-db`.
- **Never edit `.wslconfig`; it is the project lead's.** Since 2026-11-24, `%USERPROFILE%\.wslconfig`
  caps the WSL2 virtual machine at 48 GB and 16 CPUs (`autoMemoryReclaim=gradual`), at the
  project lead's request, so that CI does not take the working compute of the people on this
  host. The cap covers Docker Desktop as well as Ubuntu, so it also bounds the warehouse.
  A change to it takes effect only when WSL restarts,
  which the line above leaves to the project lead.
- **Never touch the `docker-desktop` distribution.** Airflow lives in `Ubuntu-24.04`.
- **Never let Airflow listen beyond 127.0.0.1.** `start_airflow.sh` checks every socket
  and stops Airflow if one is not on loopback (see "What listens, and where"). Opening
  it to the local network is the project lead's decision; PGDT does not use the tailnet.
- **Never paste the admin password anywhere**: not in a ticket, a PR, a chat or a
  document. It stays in its generated file. The same goes for the metadata database's
  password, which stays in its password file.
- **Never run `airflow config list`, or `airflow config get-value database
  sql_alchemy_conn`.** Either can print the metadata database's URL with its password
  in it (see "The metadata database").
- **No sudo by an agent, no systemd unit outside `conf/deploy/host_tasks.yaml`, no new Windows
  scheduled task.** Airflow's units are those of `pgdt-svc` on ESI (`svc_host_services` there),
  installed by the project lead. A service is a host change, and host changes go to the project lead.

## What is where

| what | where, inside Ubuntu |
|---|---|
| the repository, a clone of the Windows checkout's `main` | `~/pgdt/repo` |
| the project environment, from `requirements_lock.txt` | `~/pgdt/repo/.venv` |
| uv, pinned | `~/pgdt/tools` |
| Airflow: its venv, `airflow.cfg`, `logs/`, the admin password file | `~/airflow-pgdt` |
| Airflow's metadata database: PostgreSQL in the container `pgdt_airflow_db`, 127.0.0.1:55434 | Docker Desktop, outside Ubuntu (see "The metadata database") |
| the connection to it, from the host settings | `orchestration/airflow_conf/pgdt_airflow_db.py` |
| the DAGs | `~/pgdt/repo/orchestration/dags` |
| the environment every command uses | `orchestration/wsl/airflow_env.sh` |
| exact versions | `~/airflow-pgdt/installed-versions.txt`, `~/pgdt/installed-versions.txt` |

**The clone is the route.** Airflow reads its DAGs from `~/pgdt/repo`, and its tasks run
`~/pgdt/repo/.venv/bin/python` there. There is no fallback to the Windows `.venv`
through interop: without the Linux environment Airflow refuses to start, and a task
fails and says so. The scripts find the checkout from their own location, so they are
always run from the clone, as below.

**The Windows route is the comparison baseline.** The same scripts, run by hand in the
Windows checkout with its `.venv`, keep working as before. They are what the Linux
route is compared against (decision 0009 §2; see "The parity check").

## First install

1. **Airflow**, into `~/airflow-pgdt/venv`:

   ```powershell
   wsl -d Ubuntu-24.04 --cd ~ -- bash /mnt/c/Users/<user>/Workspace/DSDE/202607_PowerGridDT/orchestration/wsl/install_airflow.sh
   ```

2. **The clone and its environment**, into `~/pgdt`:

   ```powershell
   wsl -d Ubuntu-24.04 --cd ~ -- bash /mnt/c/Users/<user>/Workspace/DSDE/202607_PowerGridDT/orchestration/wsl/install_linux_env.sh
   ```

   It clones the Windows checkout's `main`, installs uv, and builds `.venv` from
   `requirements_lock.txt` with `uv pip sync`. Pull `main` in the Windows checkout
   first.

These two are the only commands run from `/mnt/c`. Both need Ubuntu's
`python3.12-venv` package; if it is missing they say so, and installing it needs sudo,
so it goes to the project lead. Neither needs sudo itself. Running either again is safe:
the venvs are reused and made to match their pins.

**One entry in `~/.gitconfig`.** Seen from Linux, the Windows checkout is owned by
root, so git refuses to read it ("dubious ownership"). For a local clone, git accepts
the exception only from the user's own config: a per-command `-c`, `GIT_CONFIG_*`
variables and `--upload-pack` were each tried, and each was refused. So
`install_linux_env.sh` adds one `safe.directory` entry, for exactly that checkout's
`.git`. "Uninstall" removes it.

**The clone never talks to GitHub,** so no credential is kept in Linux. Its `origin` is
the Windows checkout. Updates reach it by three hops:

1. GitHub to the Windows checkout's `main`: the lead assistant pulls it.
2. The Windows checkout to the clone: the `sync_clone` task of every DAG, or by hand,
   under the same lock the DAGs take:

   ```powershell
   wsl -d Ubuntu-24.04 --cd ~ -- flock -w 300 /tmp/pgdt_sync_clone.lock bash /home/<user>/pgdt/repo/orchestration/wsl/sync_clone.sh
   ```

   On git it only fast-forwards and never discards anything. Exit codes: 0 current or
   fast-forwarded, with a current environment; 3 the clone is not on `main` or has tracked
   changes; 4 the fetch failed; 5 not a fast-forward (the clone has its own commits); 6 an
   environment is stale and rebuilding it failed.
3. **The lock files to the clone's environments: `sync_clone` again, by itself.** On every
   run it compares `.venv/.lock_sha256` with the sha256 of the clone's
   `requirements_lock.txt`, and `dbt/.venv/.lock_sha256` (dbt's own environment, which
   contract C43 parses with) with that of `dbt/uv.lock`: the records `install_linux_env.sh`
   writes after a full, successful build. When one differs, or a record or an environment
   is missing, it rebuilds them with `install_linux_env.sh --env` (`uv pip sync` of the
   pinned, hashed versions from PyPI, then the repository itself with `--no-deps`, then
   `uv sync --frozen --project dbt`; nothing from GitHub, no sudo) and says so
   in the task's log. It does this inside the clone's lock, so two DAGs never rebuild at
   once; a rebuild took 1 to 2 minutes on 2026-12-01, and the sync task's limit,
   `SYNC_MINUTES` of `orchestration/pgdt_pins.py`, is 12 minutes for it. A failed rebuild
   leaves no record, so the task fails with exit 6, nothing runs against a half-built
   environment, and the next sync of any DAG tries again. To rebuild at once instead:

   ```powershell
   wsl -d Ubuntu-24.04 --cd ~ -- flock -w 300 /tmp/pgdt_sync_clone.lock bash /home/<user>/pgdt/repo/orchestration/wsl/install_linux_env.sh --env
   ```

A hand edit in `~/pgdt/repo` makes `sync_clone` refuse, and the heartbeat goes red. That
is intended: nothing runs against code that is not `main`.

## Start

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash /home/<user>/pgdt/repo/orchestration/wsl/start_airflow.sh
```

It runs in the foreground: the API server and UI, the scheduler, the DAG processor
and the triggerer, all from that one window. It starts the four itself rather than
`airflow standalone`, so that the scheduler and triggerer run with `--skip-serve-logs`
(see "What listens, and where"). Each component writes to
`~/airflow-pgdt/logs/components/<name>.log`. Before anything starts it checks the metadata
database: the connection must be possible (the password file is there) and the database
must answer within a minute, or it refuses to start and says which (see "The metadata
database"). Then `airflow db migrate` brings the database to this Airflow's schema. Leave
the window open while you use Airflow.

When the API is up it prints the listener check, then the UI's address:

```
  local      tcp 127.0.0.1:8080
check_listeners: 1 Airflow listener(s), all on loopback
UI: http://localhost:8080 ...
```

It repeats that check every 30 seconds. If any Airflow socket is on something other
than 127.0.0.1 or `[::1]`, it prints the socket, stops Airflow, and exits with status 1.
Report it; do not work around it.

## Status and stop

Is it running, and is every listener local:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash /home/<user>/pgdt/repo/orchestration/wsl/status_airflow.sh
```

It lists the components and runs the listener check. It also reports Airflow processes
left without `start_airflow.sh`, which should never happen.

To stop: **Ctrl+C** in the window where it runs, closing that window, or from any
window:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash /home/<user>/pgdt/repo/orchestration/wsl/stop_airflow.sh
```

Every Airflow process stops. Nothing restarts it. The databases are not affected.

## Open the UI

From Windows, open **http://localhost:8080**.

- **User:** `admin`
- **Password:** generated on the first start, and kept in
  `~/airflow-pgdt/simple_auth_manager_passwords.json.generated` inside Ubuntu, readable
  by the Linux user only. To read it:

  ```powershell
  wsl -d Ubuntu-24.04 --cd ~ -- cat /home/<user>/airflow-pgdt/simple_auth_manager_passwords.json.generated
  ```

  Read it on your own screen. Do not copy it anywhere else.

**Two logs repeat the password.** On the very first start the API server may print it,
into `~/airflow-pgdt/logs/components/api-server.log`. And `~/airflow-pgdt/standalone.log`,
left from before `start_airflow.sh` replaced `airflow standalone`, holds it as well;
`start_airflow.sh` makes it readable by the Linux user only. Neither is pasted into a
ticket or a chat. `standalone.log` is no longer written, and can be deleted.

## Run `pgdt_verify`

`pgdt_verify` is the verification half of decision 0022 section 4's daily heartbeat. It
runs every day at 05:00 Tokyo time, clear of the 02:00 backup, and by hand when
triggered. It is read-only, in six tasks:

1. `sync_clone`: `orchestration/wsl/sync_clone.sh`, see "First install";
2. `check_contracts`: `governance/check_contracts.py`, every contract the runner holds; beside it, after the sync,
   `dbt_contracts`: `dbt test --target prod --select path:tests/contracts`, the contracts dbt's tests hold, on a read-only
   session, in the pool `pgdt_warehouse_write` (`dbt/README.md`, "On production, every night"). It needs what `pgdt_dbt`'s
   tasks need: `PGDT_DBT_PASSWORD_FILE` and the clone's dbt environment;
3. `golden_check`: `governance/golden.py --check`;
4. `verify`: `governance/verify.py`, the handover check;
5. `ping_alive`: `orchestration/liveness_ping.py verify`, the ping of the Healthchecks check
   `pgdt-verify` (RUNBOOK, "The outside dead-man switch"). It runs only when every task before it
   passed, so a red night or a night that did not run sends nothing, and the silence alerts. Its
   URL file is `secrets/healthchecks_verify.url` in the state folder that `PGDT_DAG_STATE_DIR` names in
   `~/.config/pgdt/host.env` (every task gets it as `PGDT_STATE_DIR`); the Lead writes that file
   from OpenTofu's output (RUNBOOK, "The outside dead-man switch"), and the task prints only `ping verify: ok`, `failed` or `no url file`.

A red `sync_clone` skips everything after it, on purpose: the checks would otherwise
describe code that is not `main`. The digest of the queue, the sessions and their
contexts is the lead assistant's, not this DAG's.

**Timing, from the parity run of 2026-10-06:** about 11 minutes on the Linux route
(`sync_clone` 2 s, `check_contracts` 4 min 10 s, `golden_check` 33 s, `verify` 6 min 5 s). It
writes nothing. Each task passes or fails on its script's exit code alone. `verify.py` runs the
contracts again; the separate first task keeps them visible on their own. The earlier run of
2026-09-13 (7 min 48 s) used the pre-pin DAG through the Windows route and inherited a `DT_DSN`
from the session that started Airflow, so it is not a baseline.

**The target is pinned.** Every task gets `DT_DB_CONTAINER=pgdt-db`, and `DT_DSN`,
`ALLOW_DB_WRITE` and `BASH_ENV` set empty, whatever the environment of whoever started
Airflow holds. A DSN there could point the checks at another database, the frozen one
included; `ALLOW_DB_WRITE=1` would unlock the scripts that write; and a file named in
`BASH_ENV` runs before every task command, where it could export either again.

**No route back into Windows.** Pointing `PGDT_REPO` or `PGDT_PYTHON` at `/mnt/…` or at a
`.exe` would run Windows code through interop. `start_airflow.sh` refuses to start, and
every task fails with the reason (decision 0009 §1).

**These scripts read the database as the postgres superuser** (`docker exec`,
IWA-107). The project lead approved that for this DAG on 2026-09-13. From Ubuntu,
`docker` needs Docker Desktop's WSL integration (see "The database from Linux").

Each task's log begins with the branch and commit it checked. That should be `main`.

To run it, in the UI: **Dags → pgdt_verify → Trigger**. Or:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash -c '. /home/<user>/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_verify'
```

A green run means all five passed. A red task's log (click the task, then **Logs**)
shows the script's own output. The fix is in the script or the data, never in the DAG.

## Run `pgdt_check_results`

`pgdt_check_results` runs the freshness check-result producer every day at 04:00 Tokyo time and leaves its rows in the
landing folder (the host setting `PGDT_CHECK_LANDING_DIR`). Nothing in this account writes the publication database: the production
account `pgdt-prd`, which owns it, loads the folder into `metadata.check_result` (decision 0049), which `GET /v1/checks` serves
(RUNBOOK, "Production on ESI", "Check results"). Three tasks:

1. `sync_clone`, as in `pgdt_verify` and under the same lock;
2. `freshness`: `dt/publish/freshness_rows.py --results-jsonl`, one row per utility, reading `pgdt-db` as the default read-only role;
3. `ping_alive`: `orchestration/liveness_ping.py check-results`, the Healthchecks check `pgdt-check-results`, sent only when the two before it passed.

The producer writes its rows to a temporary name in the landing folder and renames the file to `freshness_<UTC stamp>_<run id>.jsonl`,
so the intake never reads half a file; the task's exit code is the producer's, and an unset landing folder makes it refuse, naming
the setting. The restore check runs in `pgdt-prd`, against its own database (`pgdt-prd-check-results`, 04:30). `GET /v1/checks`
derives `expectedEvery` (P1D) from this DAG's `schedule` for freshness, and from that timer for the restore steps.

A new DAG starts paused. Once the clone holds it (the next `sync_clone`), unpause it in the UI, or:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags unpause pgdt_check_results'
```

## Run `pgdt_dbt`

`pgdt_dbt` builds PGDT's dbt project into the `dbt_prod` schema, the dbt prod target, with its tests
(`dbt/README.md`). It has no clock: it runs when a loader DAG updates a table a dbt source reads (asset-aware scheduling; "The
loader DAGs" below), one run at a time, and by hand when triggered. Two tasks, in order; a red task skips the one after it:

1. `dbt_build`: `dbt deps` (the locked packages of `dbt/package-lock.yml`), then `dbt build --target prod`, the models and their tests, written to
   `dbt_prod` only. It runs only while the development database lock is FREE (`dt.db.lock --status`; held, stale or unusable makes it red), and in the
   Airflow pool `pgdt_warehouse_write`, so it never starts while a loader writes;
2. `confirm_fresh`: `dt/ingest/coverage_refresh.py --check`, red unless the coverage is fresh now.

There is no strangler proof task: every hand-built table a model was compared with is a view over that model now, the last,
`canonical.substation_pv`, since migrate_070.

**Two targets, one schema each** (`dbt/profiles.yml`). The DAG is the only caller that builds the prod target, `dbt_prod`, which
production objects read (`public_data.input_coverage` is a view over `dbt_prod.input_coverage`, migrate_062); the dbt guard
refuses `--target prod` anywhere else, reading the DAG id Airflow gives each task (`AIRFLOW_CTX_DAG_ID`), but for `pgdt_verify`'s
read-only `dbt test` of the contracts. A manual dbt run
outside Airflow, by an agent or by hand, takes the default target, dev, and builds `dbt_dev`, which nothing in production
reads. A change is proved in `dbt_dev` first; it reaches `dbt_prod` when it is merged and the DAG next builds it.

| target | schema | who runs it | who reads it |
|---|---|---|---|
| `dev` (default) | `dbt_dev` (migrate_030) | an agent's manual `dbt build` / `dbt test` | the agent |
| `prod` | `dbt_prod` (migrate_061) | the DAG `pgdt_dbt`, scheduled and manual; `pgdt_verify`'s read-only `dbt test` of the contracts, nightly | `public_data.input_coverage` (migrate_062), `canonical.station_features` (migrate_063), `canonical.substation_mesh` (migrate_064), `canonical.mesh_city_map`, `staging.fit_pv_city_solar` and `public_data.pv_mesh_1km` (migrate_066), `grid.pv_capacity_cell`, `grid.substation_pv_area_weighted`, `grid.pv_rollup_report` and `grid.pv_rollup_movement` (migrate_067), `grid.crosswalk_utility_area` and `grid.pv_cell_weight` (migrate_069), `canonical.substation_pv` (migrate_070), the engine's PV input, `canonical.source_catalog` (migrate_071, from the seed), and their readers |

**Switching production to the prod target, once** (the pull request that adds it). In this order, in one sitting, with no
flow load in between: (1) merge; (2) the Lead applies `db/migrate_061_dbt_prod_schema.sql`, which creates `dbt_prod` (dbt's
role cannot create a schema, so the first prod run needs it); (3) the clone takes the merged DAG (`sync_clone`); (4) trigger
`pgdt_dbt` by hand once, which builds the whole project into `dbt_prod`; (5) the Lead applies
`db/migrate_062_input_coverage_from_dbt_prod.sql`, which refuses until `dbt_prod.input_coverage` exists, is fresh and is the
same model as `dbt_dev`'s (migrate_062 reads only the build of `input_coverage`, which `dbt_build` made). Between (3) and (5) the readers still read `dbt_dev`, which the DAG no longer refreshes: a flow load
there leaves C15 red until (5). Reversal: `db/rollback/062_*` first, then the code, then `db/rollback/061_*`.

**A run a load started builds what reads the loaded sources.** Its schedule is any update of `public_data.flow_measured`,
`public_data.census_mesh_1km` or `public_data.climate_mesh_1km` (`DBT_FEEDS` of `orchestration/pgdt_loaders.py`), and its
`dbt_build` selects `source:<name>+` for the dbt source that reads each (the flow input, `public_data.flow_estimation_input`,
among them, so the model `input_coverage`), with the tests of that selection. A manual run (run id `manual__...`) builds the
whole project and runs every test. The kind is read from the run id Airflow gives each task (`AIRFLOW_CTX_DAG_RUN_ID`); any
other value, an asset-triggered one or an empty one, builds the selection, so a run never builds the whole project by surprise.

**A load run by hand starts nothing.** Only a loader task in Airflow records an asset event. After a load run outside Airflow,
`public_data.input_coverage` is stale (contract C15 says so) until you trigger `pgdt_dbt` by hand.

To run the whole project by hand, in the UI: **Dags → pgdt_dbt → Trigger**. Or:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_dbt'
```

Then open the run (**Dags → pgdt_dbt**, the run): each task shows its state, success, skipped, failed, or upstream failed
for a task after a red one. A red task's log (click the task, then **Logs**) shows the command's own output. Trigger it
when no load or migration holds the lock: a run does not wait for it, it goes red at `dbt_build`. A run waits in the pool
while a loader of Airflow writes, and the pool keeps two dbt builds apart, since two at once can exceed `dbt_runner`'s connection limit. The tasks that connect need the host settings
`PGDT_DAG_STATE_DIR` and `PGDT_DBT_PASSWORD_FILE` in `~/.config/pgdt/host.env`, and the dbt tasks the clone's dbt
environment (`cd dbt && uv sync --frozen`); without them the task refuses and says why.

**Known state, 2026-11-30.** No model has a strangler proof. For `station_features`, `substation_mesh`, `mesh_city_map`,
`fit_pv_city_solar`, `pv_mesh_1km`, `pv_capacity_cell`, `substation_pv_area_weighted`, `pv_rollup_report`, `pv_rollup_movement`,
`crosswalk_utility_area`, `pv_cell_weight` and `substation_pv`, the names their readers use are views over the models in `dbt_prod`
(migrate_063, migrate_064, migrate_066, migrate_067, migrate_069, migrate_070), so each model is the one writer and there is no second
table to compare. A run a load started selects those that read the census or climate tables, and none of the others.

**Applying migrate_071, once.** (1) Merge its pull request; (2) trigger `pgdt_dbt` by hand once, after the Airflow clone has the merged
dbt project, so the run loads the seed `source_catalog` into `dbt_prod.source_catalog` (a run a load started loads no seed); (3) the Lead applies
`db/migrate_071_source_catalog_from_dbt_prod.sql`, which refuses unless the seed and `canonical.source_catalog` hold the same 18 rows and differ
in its six named cells alone. After it, a change to `dbt/seeds/source_catalog.csv` reaches the view with the next manual run.

**After a write to the register, trigger `pgdt_dbt` by hand.** `substation_mesh` reads `lab_data.substation_master` alone, so
only a manual run refreshes `dbt_prod.substation_mesh` and with it `canonical.substation_mesh`. No reader outside dbt uses it
today.

**After a load of an input of the residential PV, trigger `pgdt_dbt` by hand**, unless `pgdt_load_mesh` loaded the census table,
which starts a run of what reads it. `mesh_city_map`, `fit_pv_city_solar` and
`pv_mesh_1km` read the feed-in-tariff municipal sheet, the census mesh tables, the administrative boundaries and the national
grid, so a manual run refreshes them all, and with them `canonical.mesh_city_map`, `staging.fit_pv_city_solar` and
`public_data.pv_mesh_1km`, and `substation_pv` with `canonical.substation_pv`, the engine's PV input (migrate_070). The same run refreshes
the PV roll-up on the 500 m grid (`pv_capacity_cell`, `substation_pv_area_weighted`, `pv_rollup_report`, `pv_rollup_movement`)
and with it the four `grid` views of migrate_067, and the utility area of each cell and the cell weights (`crosswalk_utility_area`,
`pv_cell_weight`) with the two `grid` views of migrate_069; trigger it as well after a load of the commercial PV mesh, the grid
registry, the substation crosswalk or the register allocation. A refresh of `substation_pv` holds its relation while it runs, so an
engine run that reads `canonical.substation_pv` waits for it: trigger it when no estimate is running.

**After a persist of the estimate, a manual run.** A run a load started builds only what reads the loaded sources, and
`station_features` reads the estimate, the register and the register-key bridge instead. A manual run builds the whole
project, so it refreshes `dbt_prod.station_features` and with it `canonical.station_features` (the headroom engine, the map
and contract C4 read it), and runs the dbt tests that check the decision layer (`dbt/tests/`: `canonical.demand` against the
estimate, its single generation, the two products, the headroom coverage, the published flag and the two views of the
estimate). Trigger it after the projection (RUNBOOK.md, "The pipeline", step 2), or the test of `canonical.demand` is red.
Those tests read three relations that `db/migrate_065_dbt_check_inputs.sql` grants: until it is applied, a manual run
ends red at `dbt_build`. The refresh holds the materialized view exclusively while it runs: a reader waits.
`pgdt_pipeline` makes that manual run as one of its tasks; trigger `pgdt_dbt` yourself only when you run the pipeline's
commands by hand.

## The loader DAGs

The public-data loaders run as Airflow DAGs, one per source family, `pgdt_load_<family>` (issue #743). The families, their
loaders and the tables each writes are declared once, in `orchestration/pgdt_loaders.py`; each DAG file only builds its family.
Every one looks daily at 15:00 Tokyo time, with catch-up, so a day Airflow missed is looked at later, and runs by hand when
triggered:

1. `sync_clone`: the clone fast-forwarded, as in the other DAGs;
2. `due`: whether this run loads. `dt/ingest/cadence.py` reads `metadata.table_catalog.update_freq` of the family's tables and
   the run's day in Tokyo time from its run id. A manual run always loads. A scheduled run loads on the days the cadence names
   (`daily`; `monthly`, the 1st; `quarterly`, 1 January, April, July and October; `yearly in <Month>`, the 1st of that month) and
   is skipped (exit 99) on the others; `irregular` and `once` never load by the clock. It is red when a table has no catalogue row,
   a word outside those, or the family's tables disagree. The cadence is written in the catalogue alone (`db/migrate_076_loader_cadence.sql`):
   to change when a family loads, change the catalogue row, not a DAG;
3. the loaders, in order. Each first asks `dt.db.lock --status` for FREE and is red otherwise, then runs the loader module as it
   runs by hand (`ALLOW_DB_WRITE=1` on the command of the three whose write needs it). Each declares the tables it writes as
   asset outlets and its family's published files as its inlet, so **Assets** in the UI shows source, loader DAG, table and
   `pgdt_dbt`.

The sync, the loaders and `pgdt_dbt`'s build share the pool `pgdt_warehouse_write`, one slot: two families due on one day queue
instead of meeting at the lock. `start_airflow.sh` sets the pool on every start; a task whose pool does not exist is never
scheduled. A new DAG starts paused: apply migrate_076, restart Airflow (or `airflow pools set pgdt_warehouse_write 1 "..."`),
then unpause the loader DAGs.

**The inventory** (2026-12-10): every module of `dt/ingest/` and `db/` that writes the warehouse, and how it runs. Before this, every
loader ran by hand; none was in a DAG, a workflow, a host task or the Makefile.

| Loader | Writes | Now | Cadence (catalogue) |
|---|---|---|---|
| `ingest_flow_measured_fy2024.py`, `_rest.py`, `_tepco.py` | `public_data.flow_measured` | `pgdt_load_flow`; starts `pgdt_dbt` | irregular |
| `jepx_spot.py --load` | `public_data.jepx_spot` | `pgdt_load_jepx` | yearly in April |
| `national_holidays.py --load` | `public_data.national_holiday` | `pgdt_load_holidays` | yearly in March |
| `fit_area_tables.py --load` | `public_data.fit_area_pv` | `pgdt_load_fit_area` | quarterly |
| `ingest_fit_setsubi_national.py` | `public_data.fit_setsubi_pv` | `pgdt_load_fit_facilities` | irregular |
| `ingest_meti_fy2024.py` | `public_data.meti_demand_stats` | `pgdt_load_meti` | monthly |
| `ingest_census_mesh_national.py`, `ingest_econ_mesh_national.py`, `ingest_climate_mesh_national.py` | `public_data.census_mesh_1km`, `econ_census_mesh_1km`, `climate_mesh_1km` | `pgdt_load_mesh`; the census and climate tables start `pgdt_dbt` | once |
| `etl_msm_gpv.py` | `public_data.msm_weather` | `pgdt_load_msm` | irregular |
| `ingest_chugoku_syscapa.py`, `ingest_tepco_yosochoryu.py`, `ingest_kansai_official_roster.py` (without `apply`) | `public_data.chugoku_syscapa`, `haihen_capacity`, `tepco_yosochoryu_ss`, `tepco_yosochoryu_line`, `official_haihen_roster` | `pgdt_load_registers` | irregular |
| `ingest_official_syscapa.py --apply` | the seven `public_data.<area>_syscapa` | by hand: the project lead's, with an acknowledgement a person gives | |
| `ingest_chugoku_capacity.py` | Chugoku's rows of `public_data.haihen_capacity` | by hand: a second writer of the rows `ingest_chugoku_syscapa.py` writes | |
| `ingest_landuse_mesh_national.py`, `ingest_dwelling_mesh.py` | `public_data.landuse_mesh_1km`, `census_dwelling_mesh_1km` | not run: superseded by `dt/grid/rebuild_mesh_1km.py` | |
| `ingest_area_jukyu.py`, `ingest_egc_voltage.py`, `ingest_matsuo_capacity.py` | `public_data.occto_supply_demand`, `area_demand_by_voltage`, `haihen_capacity` | by hand: a person names the file, and the area or month | |
| `db/flyway/migrate.py`, `db/e13_freeze.py`, `db/tuning.py`, `db/dev_database.py` | the schema, the server's settings, a whole copy | the release step, or by hand: not public-data loads | |

The fetchers (`fetch_flow_sources.py`, `fetch_flow_fy2024.py`) write files, not the warehouse, and `db/pub/` writes the publication
database. A loader whose module is in neither list fails `tests/unit/test_pgdt_loaders.py`.

To load a family now, whatever its cadence: **Dags → pgdt_load_<family> → Trigger**. Or:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_load_jepx'
```

## Run `pgdt_pipeline`

`pgdt_pipeline` is the production pipeline of RUNBOOK.md, "The pipeline", in one run. It runs every day at 07:00 Tokyo time with
the estimate skipped (the param's default), and the Operator triggers it by hand for a run that replaces the estimate, instead of
typing the commands. It runs one run at a time. Ten tasks, in order; a red task skips the ones after it:

1. `sync_clone`, as in `pgdt_verify` and under the same lock;
2. `estimate`: `ALLOW_DB_WRITE=1 pipelines/persist_stage2_fy2024.py`, which replaces the published estimate. It runs only when
   the run's param `estimate` is true. The default is false: the task shows as skipped and the run re-projects the stored estimate;
3. `sync_canonical`: `pipelines/sync_canonical.py`; it runs after a skipped `estimate` too, never after a red one;
4. `publish_capture`: `dt/validate/publish_capture.py`;
5. `pgdt_dbt`: a manual run of the DAG `pgdt_dbt`, triggered and waited for. Its tasks show in `pgdt_dbt`'s own runs (the run id
   starts with `manual__pgdt_pipeline__`), and this task is green only when that run is green;
6. `monthly_blend`: `dt/validate/stage2_monthly_blend.py`;
7. `key_numbers`: `dt/publish/gen_key_numbers.py`, which reads the publication database (`pgdt_pub`) with the role `pub_api_ro`;
8. `claims_accounts`: `dt/publish/claims_check.py --render`, which rewrites the claims accounts (`docs/product/claims/*.md`) from
   their templates and the `docs/key_numbers.json` of step 7, so that contract C19 compares them with the figures of this run;
9. `check_contracts`: `governance/check_contracts.py`;
10. `hand_back`: the run's teardown, with `sync_clone` as its setup. It runs whatever the tasks before it did, once they have all
   ended, unless `sync_clone` was red. It saves the clone's tracked changes as one patch,
   `pgdt_pipeline/<time>_<commit>.patch` in the state folder that `PGDT_DAG_STATE_DIR` names, then restores those files, so the
   next `sync_clone` of any DAG can fast-forward the clone. Steps 2, 6, 7 and 8 rewrite tracked files (`docs/key_numbers.json`, the
   claims accounts, the records in `artifacts/out/`); they reach main in a pull request that someone opens by hand: `git apply`
   the patch in a worktree of main (RUNBOOK, "The pipeline"). Nothing opens it; the newest patch holds every change main has not
   taken yet, so it supersedes the ones before it. A run whose only change is the generation stamp (`_provenance.generated` in
   `docs/key_numbers.json`, which the claims accounts repeat) writes no patch: the task lists those files in its log as the stamp
   alone and restores them, since main already holds the run's figures. The task is red only when the patch cannot be written,
   and then it leaves the clone as it is, when the clone cannot be restored, or when its check result cannot be recorded.

   **A kept patch shows on `GET /v1/checks`.** Each `hand_back` appends one row to the check-result table in `pgdt_pub`: the check
   `pipeline.hand_back` on the subject `pipeline` (source `probe`, internal). It is `warn` when a patch is kept, with the patch's
   name in `detail` (`pgdt_pipeline/<time>_<commit>.patch`, relative to the state folder) and the count of changed files in
   `measured`; a success when the clone had no tracked change or the stamp alone; `fail` when no patch could be written or the
   clone could not be restored. The row is written by `dt.publish.check_result:write_hand_back` into the landing folder
   (`hand_back_<UTC stamp>_<run id>.jsonl`), as `pgdt_check_results` leaves its rows, and `pgdt-prd` loads it; an unset landing
   folder makes `hand_back` red after it has restored the clone. Its `expectedEvery` is P1D, from this DAG's schedule, so a day with no hand-back shows the check as stale. To see the
   newest one: `GET /v1/checks?check_id=pipeline.hand_back` as an internal caller. A `warn` is cleared by the next run after main
   has taken the patch's changes.

**The run is red when any task 1 to 9 is red**, although `hand_back` ran after it and was green: Airflow leaves a teardown out
of the run's state, so `check_contracts` (red, or upstream_failed after an earlier red task) decides it. A red `hand_back` on
its own does not make the run red; it leaves tracked changes in the clone, and the next `sync_clone` of every DAG refuses, saying
so. To retry a task, clear it: Airflow clears its setup and teardown with it, so `sync_clone` runs first again.

Tasks 2, 3 and 4 write the development database, and each reads its lock first (`dt.db.lock --status`): one held by a gate, a
loader or a migration makes the task red, and the run does not wait. Every task's environment is the one `pgdt_verify` pins;
`ALLOW_DB_WRITE=1` is on the estimate's command line and nowhere else.

**The publication database's DSN.** `key_numbers` needs `pub_api_ro`'s DSN, and reads it at run time from the file that the host
setting `PGDT_PUB_DSN_RO_FILE` names in `~/.config/pgdt/host.env`: one line, the DSN, in a file outside every git repository with
mode 600 (`chmod 600`). The task exports it as `PGDT_PUB_DSN_RO` for `gen_key_numbers.py` alone; the value is never printed and
never in the task's logged command, which holds only the path. Without the setting, or with a missing, unreadable or empty file,
`key_numbers` refuses and says why; the other tasks run without it. `PGDT_PUB_DSN_RO` is pinned empty in every task's environment,
so a value in the scheduler's environment is not used, and no other task reads the file.

**When it runs.** 07:00 is after both nightly runs that sync the clone, `pgdt_check_results` at 04:00 and `pgdt_verify` at
05:00: their `sync_clone` would otherwise move the clone under the run, or refuse while the run has changed files in it.
`pgdt_verify`'s task limits add up to 109 minutes, so it ends by 06:49 at the latest and never meets a 07:00 start. The sum of
this DAG's task limits is 387 minutes, so a scheduled run ends by 13:27 at the latest, long before the next 04:00; a manual run
on 2026-12-01 took about 65 minutes. Trigger a manual run so that it ends before 04:00,
or after the scheduled run has ended; a scheduled run waits for a manual one in progress (one run at a time). No Healthchecks
check watches it: the account is at its check limit, so a red or missed run shows in the Airflow UI only. A new DAG starts
paused: once the clone holds it (the next `sync_clone`), unpause it once in the UI, or with `airflow dags unpause pgdt_pipeline`.

To re-project the stored estimate outside the schedule, in the UI: **Dags → pgdt_pipeline → Trigger**. Or:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_pipeline'
```

To replace the estimate first, take and verify a restore point (RUNBOOK, "Taking a restore point"), then trigger it from the
UI with `estimate` set to true in the trigger form. When the inputs moved since the last registration, set `accept_input_change`
in the same form to the reason (RUNBOOK, "The pipeline").

## The parity check

Decision 0009 §2: more DAGs move to Airflow only after `pgdt_verify` gives the same
verdicts on both routes. **Parity means every `pgdt_verify` task ends with the same
exit code on the Linux route as its script does by hand on the Windows route, or the
side where a check cannot run reports it explicitly as not applicable.** A check that
is skipped without saying so breaks parity.

**Status, from the parity run of 2026-10-06 (IWA-120), both routes at `main` 31e5f15:**

The Linux route is the DAG run `manual__2026-10-06T09:58:18` (clone synced to 31e5f15, lock stamp
current). The Windows route is the same three scripts by hand in a checkout of the same commit, with
the Windows `.venv`. Both read the development database (`pgdt-db`) and write nothing.

| check | Linux route (Airflow, WSL) | Windows route (by hand) |
|---|---|---|
| `sync_clone` | exit 0, 2 s | n/a (a Linux-clone step) |
| `check_contracts` | exit 0, 33 of 33, 4 min 10 s | exit 0, 33 of 33, 7 min 18 s |
| `golden.py --check` | exit 0, 33 s | exit 0, 35 s |
| `verify.py` | exit 0, 9 of 9, 6 min 5 s | exit 0, 9 of 9, 8 min 29 s |
| `verify.py`'s host checks (`check_backup_fresh.py`, `check_exposure.py`) | report themselves **N/A**, explicitly: they read the Windows backup task and firewall; `verify.py`'s summary counts N/A apart from a pass and a fail | run, and pass |
| the engine's live run (Okinawa) | 113 stations, 870 MW, z1 25, z1s 13, z2 75 | identical |
| the database | reachable through Docker Desktop's WSL integration | `docker.exe` |

**Parity is reached:** every `pgdt_verify` task ends with the same exit code on both routes, the only
check one side cannot run is reported N/A explicitly, and the engine's numbers agree. The Linux route
is faster. The first Linux run on 2026-10-06 (09:01Z) failed C19 on two `test_as_app` tests that needed
a real `gh` on `PATH`, which the clone's Ubuntu does not have (and should not: no GitHub tools or
credentials in the clone); [Zetrach-Solution/power-grid-dt-history#157](https://github.com/Zetrach-Solution/power-grid-dt-history/pull/157) made them fake the
lookup, and the rerun above is green. Earlier gaps found by this check: the `requirements_lock.txt`
gap ([Zetrach-Solution/power-grid-dt-history#110](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/110)), and the N/A-versus-FAIL accounting.

**After the WSL toggle is switched on, restart Airflow — do not leave it running.**
Airflow's already-running processes do not pick up a new `docker` group membership; the
first trigger after the toggle failed with `permission denied … docker.sock` until
`stop_airflow.sh` then `start_airflow.sh` picked the membership back up. This is ordinary
operation (not `wsl --shutdown`, not a Docker restart), but it is easy to miss since
nothing else in this runbook calls for it.

A change that touches what runs on one route only (a script, an environment, a path) is checked on both
routes again before it is called done.

The Linux run starts with the listener check's self-test, which must end "6 of 6 cases as
expected":

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- bash /home/<user>/pgdt/repo/orchestration/wsl/test_check_listeners.sh
```

## Uninstall

Stop Airflow first. Then:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- rm -rf /home/<user>/airflow-pgdt /home/<user>/pgdt
```

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- git config --global --unset safe.directory /mnt/c/Users/<user>/Workspace/DSDE/202607_PowerGridDT/.git
```

That removes Airflow's venv, its logs and the admin password file, the clone, its
environment and uv, and the one `~/.gitconfig` entry. The DAGs stay in the repository.
The metadata database is not removed: the container `pgdt_airflow_db` and its volume
`pgdt_airflow_data` stay in Docker Desktop. Deleting the volume deletes the run history
for good, so it is the project lead's decision, never part of an uninstall.

To move to another Airflow version, change `AIRFLOW_VERSION` in `install_airflow.sh`, by
PR, and record the new versions here.

## The metadata database

Airflow keeps its own state (its DAGs, DAG runs, task instances and run notes) in
PostgreSQL: the container `pgdt_airflow_db`, defined in `docker-compose.yml` (service
`airflow_db`, profile `airflow`), with its data in the external volume `pgdt_airflow_data`,
published on 127.0.0.1:55434 only, database and role `airflow`. It holds no PGDT data. It
replaced the SQLite file `~/airflow-pgdt/airflow.db` (backlog row 22): SQLite lets one
writer in at a time, all four components write, and on 2026-10-20 the dag-processor lost
that race and exited (issue 756). At the switch the SQLite file was moved, not deleted,
into `~/airflow-pgdt/archive/`, and its run history was not carried over: the run history
starts again at the switch, and the old runs stay readable in that file.

**How Airflow connects.** `airflow_env.sh` sets `AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD`
to `orchestration/airflow_conf/pgdt_airflow_db.py`. Airflow runs it whenever it reads its
connection; it prints the URL with the password read from the file the host setting
`PGDT_AIRFLOW_DB_PASSWORD_FILE` names. So the password is in no environment variable, no
`airflow.cfg` and no command line. The same file serves both sides:

| who reads it | where the path is set | as |
|---|---|---|
| Airflow, in Ubuntu | `~/.config/pgdt/host.env` of the Linux user | the path as WSL sees it, under `/mnt/` |
| the container, at its start | `.env` of the checkout `docker compose` runs in (`.env.example` names the line) | the path as Windows sees it |

The file holds one line, the password, and lives beside dbt_runner's password file
(RUNBOOK, "Host settings"). The container reads it when its volume is empty and mounts it
at every start, so it stays where it is.

`airflow.cfg` still carries Airflow's SQLite default; the command wins over it. Had
Airflow not taken the command, it would have made a new, empty SQLite file, so
`start_airflow.sh` refuses to start while `~/airflow-pgdt/airflow.db` exists.

**Start and stop.** The container restarts with Docker Desktop (`restart: unless-stopped`).
By hand, in the main checkout:

```powershell
docker compose --profile airflow up -d airflow_db
```

Stop Airflow before stopping the container: the scheduler exits when its database goes
away. Never `docker compose down -v`.

**Backup.** Airflow's metadata database of record is `pgdt_airflow_db` of the ESI account `pgdt-svc`,
and its one backup is that account's timer `pgdt-airflow-db-backup` (`conf/deploy/host_tasks.yaml`,
svc_host_timers; RUNBOOK, "The data platform on ESI"): `db/archive_warehouse.py` at 03:15, the dump and the
roles in one encrypted `airflow_<stamp>.7z` in that account's backup folder (`DT_BACKUP_DIR`), opened with
the key before it counts, its check `pgdt-airflow-db-backup-svc`. This account's copy has no backup; the
`airflow_<stamp>.7z` archives its retired timer left in this account's `DT_BACKUP_DIR` are kept.

**Restore,** with Airflow stopped: open the archive with 7-Zip and the key (`7z e`, which
asks for it), copy `airflow_<stamp>.dump` into the container with `docker cp`, restore it
there as the role `airflow` into the database `airflow` with `--clean --if-exists`, remove
the copy inside the container, and start Airflow. The role already exists in the
container, so the roles file of the archive is not needed.

## The database from Linux

The scripts reach the database with `docker exec`. Inside Ubuntu, that needs Docker
Desktop's WSL integration for `Ubuntu-24.04`:
**Docker Desktop → Settings → Resources → WSL integration**. This is a host setting for
the project lead, timed for when nothing is running against the databases, because it
may restart Docker Desktop (decision 0009). Until then, `docker` inside Ubuntu is only
a placeholder that prints this advice and fails, and so does every `pgdt_verify` task
that reads the database.

## What listens, and where

**The rule: every local server listens on 127.0.0.1, with no exception.** This host
sits on a public IP (IWA-73), and task logs can carry verify.py's figures.

| port | what | inside Ubuntu | on Windows |
|---|---|---|---|
| 8080 | the UI and API | 127.0.0.1 only (`AIRFLOW__API__HOST`) | 127.0.0.1 only |
| 8793, 8794 | the scheduler's and triggerer's log servers | **not started** | none |
| 8974 | the scheduler's health-check server | **off**; pinned to 127.0.0.1 if switched on | none |

**The check, not the settings, is the guard.** `governance/check_exposure.py` runs on
Windows and reads the Windows firewall; it cannot see what listens inside the VM. So
inside Ubuntu the only guard is `start_airflow.sh`'s own check: `check_listeners.sh`
lists every TCP and UDP socket that Airflow's processes and their children listen on
(`ss -ltunp`), and fails on any that is not 127.0.0.1 or `[::1]`. It also fails when it
finds nothing, or not the API's own port, so it cannot pass by looking at nothing. Its
self-test, `orchestration/wsl/test_check_listeners.sh`, plants `0.0.0.0` and `[::]` over
TCP and `0.0.0.0` over UDP, and each must fail. The same goes for a `0.0.0.0` listener
beside a loopback API. A loopback listener with no API must give "nothing proved", and a
loopback API alone must pass. No CI job runs the self-test, so it runs by hand (see "The
parity check"). On 2026-09-13 the check also stopped a copy of `start_airflow.sh` with
the scheduler's log server let back in, and exited 1.

**The log servers.** By default the scheduler and the triggerer each start a log server,
and Airflow 3.3.1 binds it to every address (`host=""` in
`airflow/utils/serve_logs/core.py`), with no setting to change that. On 2026-09-13 they
were found listening on `0.0.0.0` and `[::]`, while `airflow standalone` was still in
use. WSL's default NAT networking kept them off the local network, but mirrored networking
or an on-prem server would not. So `start_airflow.sh` starts the scheduler and triggerer with
`--skip-serve-logs`. The log servers exist so that machines can fetch each other's task
logs. Here all four components share `~/airflow-pgdt/logs`, and the API server reads a
task's log from that local file: on 2026-09-13, with no log server running, each
`pgdt_verify` task's log was read in full through the API, as the Logs tab reads it.

**`airflow.cfg`.** Airflow writes its defaults into `airflow.cfg`, and three of them are
`0.0.0.0`: `[api] host`, the scheduler's health-check server, and Celery's flower (not
used here). `start_airflow.sh` rewrites each to `127.0.0.1` before anything starts, and
refuses to start if one is left. The environment in `airflow_env.sh` overrides the first
two as well.

## How Airflow fits PGDT

Airflow orders the existing scripts. It does not replace them.

- **A task calls one command from the repository and is judged by its exit code.**
  The logic stays in the scripts, where the contracts and unit tests see it, and each
  script still works the same by hand.
- **Nothing a DAG does is invisible to the checks.** A DAG that wrote data would do it
  through the same scripts, under the same gates: `ALLOW_DB_WRITE=1`, the roles of
  migrate_018, and decision 0008.
- **One lock file, two environments.** The Linux `.venv` and the Windows `.venv` are
  both built from `requirements_lock.txt`, the only source of dependency truth. When
  Airflow moves to the on-prem Linux server, the same install scripts build the same
  environment there.
- **Each DAG serves the foundation** (decision 0009 §5): it names the milestone
  criterion it serves (IWA-119).

**Next DAG:** the one-command rebuild of IWA-119, the foundation milestone. It will
rebuild v6.5 from the repository into a scratch target, and compare the result with
the live objects. More DAGs move only after `pgdt_verify` passes the parity check.
