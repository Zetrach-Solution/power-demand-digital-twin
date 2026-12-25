# Airflow (the data platform account `pgdt-svc` on ESI)

Airflow runs PGDT's pipelines as DAGs you can see: what runs, in what order, and
whether it passed. It runs on ESI, as the user service `pgdt-airflow` of the data platform
account `pgdt-svc`, the one data scheduler (decision 0070). Its install and its units are in
RUNBOOK, "The data platform on ESI". The WSL Airflow of the Windows host retired with the
Windows exit (#744).

**Installed:** apache-airflow 3.3.1 on Python 3.12, pinned by the official constraints
file (`constraints-3.3.1/constraints-3.12.txt`). The exact package versions are in
`~/airflow-pgdt/installed-versions.txt` of `pgdt-svc`.

Every command below runs in a shell as `pgdt-svc` on the ESI server.

## Never do these

- **Never let Airflow listen beyond 127.0.0.1.** `start_airflow.sh` checks every socket
  and stops Airflow if one is not on loopback (see "What listens, and where"). Opening
  it to the local network is the project lead's decision; PGDT does not use the tailnet.
- **Never paste the admin password anywhere**: not in a ticket, a PR, a chat or a
  document. It stays in its generated file. The same goes for the metadata database's
  password, which stays in its password file.
- **Never run `airflow config list`, or `airflow config get-value database
  sql_alchemy_conn`.** Either can print the metadata database's URL with its password
  in it (see "The metadata database").
- **No sudo by an agent, no systemd unit outside `conf/deploy/host_tasks.yaml`.** Airflow's
  units are those of `pgdt-svc` (`svc_host_services`), installed by the project lead. A service
  is a host change, and host changes go to the project lead.

## What is where

| what | where, in the home of `pgdt-svc` |
|---|---|
| the repository, a clone pinned at a release tag | `~/pgdt/repo` |
| the project environment, from `requirements_lock.txt` | `~/pgdt/repo/.venv` |
| Airflow: its venv, `airflow.cfg`, `logs/`, the admin password file | `~/airflow-pgdt` |
| Airflow's metadata database: PostgreSQL in the container `pgdt_airflow_db`, 127.0.0.1 at `PGDT_AIRFLOW_DB_PORT` | the unit `pgdt-airflow-db.service` (see "The metadata database") |
| the connection to it, from the host settings | `orchestration/airflow_conf/pgdt_airflow_db.py` |
| the DAGs | `~/pgdt/repo/orchestration/dags` |
| the environment every command uses | `orchestration/wsl/airflow_env.sh` |
| exact versions | `~/airflow-pgdt/installed-versions.txt`, `~/pgdt/installed-versions.txt` |

**The clone is the route.** Airflow reads its DAGs from `~/pgdt/repo`, and its tasks run
`~/pgdt/repo/.venv/bin/python` there. Without that environment Airflow refuses to start,
and a task fails and says so. The scripts find the checkout from their own location, so
they are always run from the clone, as below.

## The clone

The clone is pinned at a release tag: `governance/host_tasks.py checkout --target clone --role svc --to <tag>`
moves it and records the move (RUNBOOK, "The clone of an ESI account").

**Where Airflow reads its DAGs: a DAG bundle.** `airflow_env.sh` sets
`[dag_processor] dag_bundle_config_list` (`AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST`) to one
Airflow `LocalDagBundle` named `dags-folder`, Airflow's default name, over the clone's
`orchestration/dags`. No DAG has a task that moves the clone: the deploy alone moves
it, to the release tag `promote.yml` approved, rebuilds its environments from their locks
(`install_linux_env.sh --env`: `uv pip sync` of the pinned, hashed versions from PyPI, then the repository itself
with `--no-deps`, then `uv sync --frozen --project dbt`; nothing from GitHub, no sudo), restores the private data
root, then restarts Airflow (RUNBOOK, "The clone of an ESI account" and "Deploying to an ESI account"). A
`GitDagBundle` is not used: it would have Airflow pull a ref on the host by itself, past the release approval.
To rebuild the environments by hand, stop Airflow first:

```bash
systemctl --user stop pgdt-airflow.service
bash ~/pgdt/repo/orchestration/wsl/install_linux_env.sh --env
systemctl --user start pgdt-airflow.service
```

## Start, status and stop

The unit `pgdt-airflow.service` runs `orchestration/wsl/start_airflow.sh`: the API server and UI,
the scheduler, the DAG processor and the triggerer. It starts the four itself rather than
`airflow standalone`, so that the scheduler and triggerer run with `--skip-serve-logs`
(see "What listens, and where"). Each component writes to
`~/airflow-pgdt/logs/components/<name>.log`. Before anything starts it checks the metadata
database: the connection must be possible (the password file is there) and the database
must answer within a minute, or it refuses to start and says which (see "The metadata
database"). Then `airflow db migrate` brings the database to this Airflow's schema.

When the API is up it prints the listener check, then the UI's address, into the unit's journal:

```
  local      tcp 127.0.0.1:18080
check_listeners: 1 Airflow listener(s), all on loopback
UI: http://localhost:18080 ...
```

It repeats that check every 30 seconds. If any Airflow socket is on something other
than 127.0.0.1 or `[::1]`, it prints the socket, stops Airflow, and exits with status 1.
Report it; do not work around it.

```bash
systemctl --user status pgdt-airflow.service                   # running or not; journalctl --user -u pgdt-airflow.service -n 50 for its output
bash ~/pgdt/repo/orchestration/wsl/status_airflow.sh           # the components and the listener check
systemctl --user stop pgdt-airflow.service                     # every Airflow process stops; the databases are not affected
systemctl --user start pgdt-airflow.service
```

`status_airflow.sh` also reports Airflow processes left without `start_airflow.sh`, which should
never happen. The unit restarts Airflow after a failure (`Restart=on-failure`), not after a stop.

## Open the UI

The UI is on 127.0.0.1 of the ESI server at `PGDT_AIRFLOW_API_PORT` (18080 for `pgdt-svc`). From a
workstation: `ssh -L 18080:127.0.0.1:18080 <pgdt-svc on ESI>`, then **http://localhost:18080**.

- **User:** `admin`
- **Password:** generated on the first start, and kept in
  `~/airflow-pgdt/simple_auth_manager_passwords.json.generated`, readable by `pgdt-svc`
  only (`cat` it in its shell). Read it on your own screen. Do not copy it anywhere else.

**A log can repeat the password.** On the very first start the API server may print it,
into `~/airflow-pgdt/logs/components/api-server.log`. It is never pasted into a ticket or a chat.

## Run `pgdt_verify`

`pgdt_verify` is the verification half of decision 0022 section 4's daily heartbeat. It
runs every day at 05:00 Tokyo time, clear of the 02:00 backup, and by hand when
triggered. It is read-only, in four tasks, on the clone the deploy put at a release tag (see "The clone"):

1. `check_contracts`: `governance/check_contracts.py`, every contract the runner holds; beside it,
   `dbt_contracts`: `dbt test --target prod --select path:tests/contracts`, the contracts dbt's tests hold, on a read-only
   session, in the pool `pgdt_warehouse_write` (`dbt/README.md`, "On production, every night"). It needs what `pgdt_dbt`'s
   tasks need: `PGDT_DBT_PASSWORD_FILE` and the clone's dbt environment;
2. `golden_check`: `governance/golden.py --check`;
3. `verify`: `governance/verify.py`, the handover check.

A red night, or one that did not run (Airflow down, the DAG paused), opens an `incident/alert` issue, `[ticket] PgdtAirflowDagRunFailed
on pgdt_verify` or `[ticket] PgdtAirflowDagStale on pgdt_verify`, from Airflow's own metrics in the store (RUNBOOK, "Observability on ESI
(decision 0058)", "Airflow's DAGs"); the run's page in the Airflow UI shows which task was red.

The digest of the queue, the sessions and their contexts is the lead assistant's, not this DAG's.

**Timing, from the run of 2026-10-06:** about 11 minutes
(a clone sync, since retired, 2 s, `check_contracts` 4 min 10 s, `golden_check` 33 s, `verify` 6 min 5 s). It
writes nothing. Each task passes or fails on its script's exit code alone. `verify.py` runs the
contracts again; the separate first task keeps them visible on their own.

**The target is pinned.** Every task gets `DT_DB_CONTAINER=pgdt-db`, and `DT_DSN`,
`ALLOW_DB_WRITE` and `BASH_ENV` set empty, whatever the environment of whoever started
Airflow holds. A DSN there could point the checks at another database, the frozen one
included; `ALLOW_DB_WRITE=1` would unlock the scripts that write; and a file named in
`BASH_ENV` runs before every task command, where it could export either again.

**No route into a Windows drive.** Pointing `PGDT_REPO` or `PGDT_PYTHON` at `/mnt/…` or at a
`.exe` is refused: `start_airflow.sh` refuses to start, and every task fails with the reason
(decision 0009 §1).

**These scripts read the database as the postgres superuser** (`docker exec`,
IWA-107). The project lead approved that for this DAG on 2026-09-13. `docker` is the
account's rootless Docker, which the unit names (`DOCKER_HOST`).

Each task's log begins with the branch and commit it checked: the release tag's commit.

To run it, in the UI: **Dags → pgdt_verify → Trigger**. Or:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_verify'
```

A green run means all four passed. A red task's log (click the task, then **Logs**)
shows the script's own output. The fix is in the script or the data, never in the DAG.

## Run `pgdt_check_results`

`pgdt_check_results` runs the freshness check-result producer every day at 04:00 Tokyo time and leaves its rows in the
landing folder (the host setting `PGDT_CHECK_LANDING_DIR`). Nothing in this account writes the publication database: the production
account `pgdt-prd`, which owns it, loads the folder into `metadata.check_result` (decision 0049), which `GET /v1/checks` serves
(RUNBOOK, "Production on ESI", "Check results"). One task, `freshness`: `dt/publish/freshness_rows.py --results-jsonl`, one row per
utility, reading `pgdt-db` as the default read-only role. A red or missed run opens an `incident/alert` issue,
`[ticket] PgdtAirflowDagRunFailed on pgdt_check_results` or `[ticket] PgdtAirflowDagStale on pgdt_check_results` (RUNBOOK, "Airflow's
DAGs"); the Airflow UI's task log says why. A red run means the producer failed, or a row it wrote is `fail` (no whole FY2024 flow for
a utility): the producer writes every row first, so the rows still land, and the task log names the utility. A `warn` row leaves the run green.

The producer writes its rows to a temporary name in the landing folder and renames the file to `freshness_<UTC stamp>_<run id>.jsonl`,
so the intake never reads half a file; the task's exit code is the producer's, and an unset landing folder makes it refuse, naming
the setting. The restore check runs in `pgdt-prd`, against its own database (`pgdt-prd-check-results`, 04:30). `GET /v1/checks`
derives `expectedEvery` (P1D) from this DAG's `schedule` for freshness, and from that timer for the restore steps.

A new DAG starts paused. Once the clone holds it (the next deploy), unpause it in the UI, or:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags unpause pgdt_check_results'
```

The next `pgdt_verify` reads it back: its task `dag_states` compares Airflow's DAG list with git, and a DAG still paused, missing or not
git's opens a `PgdtAirflowDagDrift` issue (docs/runbook/alerts.md). Nothing unpauses a DAG but a person.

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
| `prod` | `dbt_prod` (migrate_061) | the DAG `pgdt_dbt`, scheduled and manual; `pgdt_verify`'s read-only `dbt test` of the contracts, nightly | `public_data.input_coverage` (migrate_062), `canonical.station_features` (migrate_063), `dbt_prod.substation_mesh` by its own name, `canonical.mesh_city_map` and `public_data.pv_mesh_1km` (migrate_066), `grid.pv_capacity_cell`, `grid.substation_pv_area_weighted`, `grid.pv_rollup_report` and `grid.pv_rollup_movement` (migrate_067), `grid.crosswalk_utility_area` and `grid.pv_cell_weight` (migrate_069), `canonical.substation_pv` (migrate_070), the engine's PV input, `dbt_prod.register_source_document`, the seed, by its own name, and their readers |

**Switching production to the prod target, once** (the pull request that adds it). In this order, in one sitting, with no
flow load in between: (1) merge; (2) the Lead applies `db/migrate_061_dbt_prod_schema.sql`, which creates `dbt_prod` (dbt's
role cannot create a schema, so the first prod run needs it); (3) the clone takes the merged DAG (a deploy); (4) trigger
`pgdt_dbt` by hand once, which builds the whole project into `dbt_prod`; (5) the Lead applies
`db/migrate_062_input_coverage_from_dbt_prod.sql`, which refuses until `dbt_prod.input_coverage` exists, is fresh and is the
same model as `dbt_dev`'s (migrate_062 reads only the build of `input_coverage`, which `dbt_build` made). Between (3) and (5) the readers still read `dbt_dev`, which the DAG no longer refreshes: a flow load
there leaves the generator's `--check` red until (5). Reversal: `db/rollback/062_*` first, then the code, then `db/rollback/061_*`.

**A run a load started builds what reads the loaded sources.** Its schedule is any update of `public_data.flow_measured`,
`public_data.census_mesh_1km`, `public_data.climate_mesh_1km` or `public_data.fit_area_pv` (`DBT_FEEDS` of `orchestration/pgdt_loaders.py`), and its
`dbt_build` selects `source:<name>+` for the dbt source that reads each (the flow input, `public_data.flow_estimation_input`,
among them, so the model `input_coverage`), with the tests of that selection. A manual run (run id `manual__...`) builds the
whole project and runs every test. The kind is read from the run id Airflow gives each task (`AIRFLOW_CTX_DAG_RUN_ID`); any
other value, an asset-triggered one or an empty one, builds the selection, so a run never builds the whole project by surprise.

**A load run by hand starts nothing.** Only a loader task in Airflow records an asset event. After a load run outside Airflow,
`public_data.input_coverage` is stale (the generator's `--check` says so) until you trigger `pgdt_dbt` by hand.

To run the whole project by hand, in the UI: **Dags → pgdt_dbt → Trigger**. Or:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_dbt'
```

Then open the run (**Dags → pgdt_dbt**, the run): each task shows its state, success, skipped, failed, or upstream failed
for a task after a red one. A red task's log (click the task, then **Logs**) shows the command's own output. Trigger it
when no load or migration holds the lock: a run does not wait for it, it goes red at `dbt_build`. A run waits in the pool
while a loader of Airflow writes, and the pool keeps two dbt builds apart, since two at once can exceed `dbt_runner`'s connection limit. The tasks that connect need the host settings
`PGDT_DAG_STATE_DIR` and `PGDT_DBT_PASSWORD_FILE` in `~/.config/pgdt/host.env`, and the dbt tasks the clone's dbt
environment (`cd dbt && uv sync --frozen`); without them the task refuses and says why.

**Known state.** No model has a strangler proof. For `station_features`, `mesh_city_map`, `pv_mesh_1km`, `pv_capacity_cell`,
`substation_pv_area_weighted`, `pv_rollup_report`, `pv_rollup_movement`, `crosswalk_utility_area`, `pv_cell_weight` and
`substation_pv`, the names their readers use are views over the models in `dbt_prod` (migrate_063, migrate_066, migrate_067,
migrate_069, migrate_070); `substation_mesh` and `fit_pv_city_solar` are read in `dbt_prod` by their own names. So each model is the
one writer and there is no second table to compare. A run a load started selects those that read the census or climate tables, and none of the others.

**The register's source documents.** The seed `register_source_document` (`dbt/seeds/register_source_document.csv`) is loaded into
`dbt_prod.register_source_document` by a manual run alone (a run a load started loads no seed), so a change to the CSV reaches readers with
the next manual run. The release that renamed it (#2138) runs `migrate` first, which drops the old seed relation, then a manual `pgdt_dbt` run,
which builds the new one.

**After a write to the register, trigger `pgdt_dbt` by hand.** `substation_mesh` reads `lab_data.substation_master` alone, so
only a manual run refreshes `dbt_prod.substation_mesh`. No reader outside dbt uses it today.

**After a load of an input of the residential PV, trigger `pgdt_dbt` by hand**, unless `pgdt_load_mesh` loaded the census table,
which starts a run of what reads it. `mesh_city_map`, `fit_pv_city_solar` and
`pv_mesh_1km` read the feed-in-tariff municipal sheet, the census mesh tables, the administrative boundaries and the national
grid, so a manual run refreshes them all, and with them `canonical.mesh_city_map` and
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

1. `due`: whether this run loads. `dt/ingest/cadence.py` reads `metadata.table_catalog.update_freq` of the tables the family loads from its files (not of a table a task derives from them) and
   the run's day in Tokyo time from its run id. A manual run always loads. A scheduled run loads on the days the cadence names
   (`daily`; `monthly`, the 1st; `quarterly`, 1 January, April, July and October; `yearly in <Month>`, the 1st of that month) and
   is skipped (exit 99) on the others; `irregular` and `once` load by the clock whenever a table of the family has no completed load
   (a dlt load record, or any row for a table dlt does not write), so a new environment needs no trigger for its first load. It is red
   when a table has no catalogue row, a word outside those, the family's tables disagree, or the completed loads cannot be read. The cadence is written in the catalogue alone (`db/migrate_076_loader_cadence.sql`):
   to change when a family loads, change the catalogue row, not a DAG;
2. the loaders, in order. Each first asks `dt.db.lock --status` for FREE and is red otherwise, then runs the loader module as it
   runs by hand (`ALLOW_DB_WRITE=1` on the command of those whose write needs it). Each declares the tables it writes as
   asset outlets and its family's published files as its inlet, so **Assets** in the UI shows source, loader DAG, table and
   `pgdt_dbt`.

The loaders and `pgdt_dbt`'s build share the pool `pgdt_warehouse_write`, one slot: two families due on one day queue
instead of meeting at the lock. `start_airflow.sh` sets the pool on every start; a task whose pool does not exist is never
scheduled. A new DAG starts paused: apply migrate_076, restart Airflow (or `airflow pools set pgdt_warehouse_write 1 "..."`),
then unpause the loader DAGs; the next `pgdt_verify`'s `dag_states` reads it back.

**The inventory** (2026-12-10): every module of `dt/ingest/` and `db/` that writes the warehouse, and how it runs. Before this, every
loader ran by hand; none was in a DAG, a workflow, a host task or the Makefile.

| Loader | Writes | Now | Cadence (catalogue) |
|---|---|---|---|
| `fetch_flow_sources.py --land` (lands every file `data/flow_sources.yaml` declares that the data root does not hold, verbatim under its `fetch_dir`, each with a `<filename>.json` retrieval record; a refused file is named and fails the task; no database, no stage), then `ingest_flow_measured_fy2024.py`, `_rest.py`, `_tepco.py`, each `--stage --fiscal-year N` and its utilities; then `flow_publish.py` | none by the landing; `public_data.flow_measured_audit`; `public_data.flow_measured` by the publish | `pgdt_load_flow`; its `publish` starts `pgdt_dbt` | irregular |
| `jepx_spot.py --fetch` (lands each ended fiscal year the JEPX spot page names after the newest held one, through the page's download form, as `spot_summary_<FY>.csv` with one appended line in `retrievals.jsonl`; no database; the file waits for a reviewed pin in `data/MANIFEST.yaml`), then `jepx_spot.py --load` | none by the landing; `public_data.jepx_spot` by the load | `pgdt_load_jepx` | yearly in April |
| `national_holidays.py --load` (through dlt: needs a DSN, `DT_DSN` or a role's DSN file, and migrate_202612152330) | `public_data.national_holiday`; dlt's `public_data._dlt_loads`, `_dlt_version`, `_dlt_pipeline_state` and its staging copy `staging.national_holiday` | `pgdt_load_holidays` | yearly in March |
| `ksj_railway.py`, its `main` with `--load` (through dlt, as the holidays: needs a DSN and migrate_202612161200; the zips pinned under `data/railway/ksj/` with a `retrieval.json`) | `public_data.ksj_railway_line`, `ksj_railway_station`, `ksj_station_ridership` and the four `ksj_*` code lists; dlt's own tables and the seven staging copies `staging.ksj_*` | `pgdt_load_railway` | irregular |
| `estat_econ_census_2021.py`, its `main` with `--load` (through dlt, as the holidays: needs a DSN and migrate_202612161600; the zips fetched by hand with `--fetch` under `data/estat/econ_census_2021/` and pinned, with a `retrieval.json` that names the first-level meshes with no file) | `public_data.estat_econ_census_2021_mesh500_industry`, `estat_econ_census_2021_mesh500_size`, `estat_econ_census_2021_indicator`; dlt's own tables and the three staging copies `staging.estat_econ_census_2021_*` | `pgdt_load_econ_census` | once |
| `ksj_zoning.py`, its `main` with `--load` (through dlt, as the holidays: needs a DSN and migrate_202612161800; the 47 prefecture zips fetched by hand with `--fetch` under `data/zoning/ksj/`, the data list `A55_R6_datalist.xlsx` saved beside them from the item page, all pinned with the `retrieval.json`) | `public_data.ksj_zoning`, `ksj_zoning_youto`, and the aggregate `ksj_zoning_mesh500` its own SQL rebuilds after the load; dlt's own tables and the two staging copies `staging.ksj_zoning*` | `pgdt_load_zoning` | irregular |
| `estat_municipal_stats.py`, its `main` with `--load` (through dlt, with the economic census loader's run: needs a DSN and migrate_202612162000; the eight workbooks and the 2020 notes PDF fetched by hand with `--fetch` under `data/estat/municipal_stats/` and pinned with the `retrieval.json`; refused until every workbook's layout in `DATASETS` carries the date it was checked against the published file) | `public_data.estat_housing_2023_municipality`, `estat_manufactures_2020_municipality`, `estat_manufacturing_2025_municipality` and their three `*_indicator` lookups; dlt's own tables and the six staging copies | `pgdt_load_municipal_stats` | once |
| `plateau_buildings.py`, its `main` with `--load` (through dlt, as the holidays: needs a DSN, migrate_202612162100 and PyIceberg's catalogue configuration; reads the lake's `bronze.plateau_building`, which the operator fills by hand with `--catalogue`, pinning `data/plateau/catalogue.json` and its `retrieval.json`, then `--lake`, which reads each city's zip by HTTP range requests) | `public_data.plateau_building_mesh500`, `plateau_building_usage`, `plateau_municipality`; dlt's own tables and the three staging copies `staging.plateau_*` | `pgdt_load_plateau` | irregular |
| `estat_pop_census_2020.py`, its `main` with `--load` (through dlt, on the economic census loader's helpers: needs a DSN and migrate_202612162200; the zips fetched by hand with `--fetch` under `data/estat/pop_census_2020/` and pinned, with a `retrieval.json` that names the first-level meshes with no file) | `public_data.estat_pop_census_2020_mesh500_households`, `estat_pop_census_2020_mesh500_labour_commuting`, `estat_pop_census_2020_mesh500_housing`, `estat_pop_census_2020_indicator`; dlt's own tables and the four staging copies `staging.estat_pop_census_2020_*` | `pgdt_load_pop_census` | once |
| `fit_area_tables.py --fetch --load` (`--fetch` reads the PublicInfoSummary page through the polite client and lands each Table A or B quarter `data/fit_area_tables/` lacks, with a retrieval record carrying its sha256; a refused fetch, or a workbook or record `data/MANIFEST.yaml` does not pin yet, fails the task before any database write, naming the files: a reviewed `governance/data_manifest.py --write` lets them load) | `public_data.fit_area_pv` | `pgdt_load_fit_area`; starts `pgdt_dbt` | quarterly |
| `ingest_fit_setsubi_national.py --fetch` (reads the portal's page every run; when FY F-1's year-end edition is not held and the portal's edition is saved in FY F, lands its 47 workbooks and `retrieval.json` as `data/fit_setsubi/<edition date>/`, a complete folder or nothing; no database), then `ingest_fit_setsubi_national.py --load --fiscal-year N`; then `isj_location_reference.py --fetch` (lands MLIT's location reference edition after the newest one held, `24.0a` with none, as `data/isj/<edition>/`, its 47 prefecture zips and `retrieval.json` or nothing; a refused first file means the edition is not published yet; no database) and `isj_location_reference.py`, its `main` with `--load` (a full refresh of both tables from the newest edition held through dlt's insert-from-staging, each row's column `edition` naming the edition; skipped when every row of both holds it already; needs migrate_202612242200) | none by the landings; `public_data.fit_setsubi_pv`, `isj_chomoku` and `isj_city` by the loads, through `staging.isj_chomoku` and `staging.isj_city` | `pgdt_load_fit_facilities` | monthly (`due` judges the list's; the location reference follows it) |
| `ingest_meti_fy2024.py --fiscal-year N` | `public_data.meti_demand_stats` | `pgdt_load_meti` | monthly |
| `ingest_egc_voltage.py --fetch` (lands each ended month the EGC report page links, as `egc_fyN_<YYYY-MM>.xlsx`, that `data/electricity_survey/egc/` lacks, with its retrieval record; an anchor with no month takes its workbook's stated month; no database), then `ingest_egc_voltage.py --load --fiscal-year N` | none by the landing; `public_data.area_demand_by_voltage` by the load | `pgdt_load_egc` | monthly |
| `ingest_census_mesh_national.py`, `ingest_econ_mesh_national.py`, `ingest_climate_mesh_national.py` | `public_data.census_mesh_1km`, `econ_census_mesh_1km`, `climate_mesh_1km` | `pgdt_load_mesh`; the census and climate tables start `pgdt_dbt` | once |
| `etl_msm_gpv.py --fiscal-year N`; then `dt/foundation/pv_potential.py`, its `main` with `--apply --fiscal-year N` (derived from the weather: adds a year with no rows, leaves an equal one, fails on a differing one) | `public_data.msm_weather`; the estimates schema's `pv_regional_gen` | `pgdt_load_msm` | irregular (`due` judges the weather's; the PV task follows it) |
| `ingest_area_jukyu.py --fetch` (lands each ended month the Hokkaido, Tohoku, Shikoku and Okinawa pages link, and each Hokuriku month from April 2024 through the URL template of the one month its page links, that `data/_area_jukyu/` lacks, with its retrieval record; no database), then `ingest_area_jukyu.py --fiscal-year N` and its utilities (each area's twelve held monthly files; a missing month refused by name) | none by the landing; `public_data.occto_supply_demand` and `pv_curtailment` by the load | `pgdt_load_area_supply` | monthly |
| `ingest_chugoku_syscapa.py`, `ingest_tepco_yosochoryu.py`, `ingest_kansai_official_roster.py` (without `apply`) | `public_data.chugoku_syscapa`, `haihen_capacity`, `tepco_yosochoryu_ss`, `tepco_yosochoryu_line`, `official_haihen_roster` | `pgdt_load_registers` | irregular |
| `ingest_official_syscapa.py --apply` | the seven `public_data.<area>_syscapa` | by hand: the project lead's, with an acknowledgement a person gives | |
| `ingest_chugoku_capacity.py` | Chugoku's rows of `public_data.haihen_capacity` | by hand: a second writer of the rows `ingest_chugoku_syscapa.py` writes | |
| `ingest_landuse_mesh_national.py`, `ingest_dwelling_mesh.py` | `public_data.landuse_mesh_1km`, `census_dwelling_mesh_1km` | not run: superseded by `dt/grid/rebuild_mesh_1km.py` | |
| `ingest_matsuo_capacity.py` | `haihen_capacity` | by hand: a person names the file, and the area | |
| `db/flyway/migrate.py`, `db/e13_freeze.py`, `db/tuning.py`, `db/dev_database.py` | the schema, the server's settings, a whole copy | the release step, or by hand: not public-data loads | |

The fetcher `fetch_flow_fy2024.py` writes files, not the warehouse, and `db/pub/` writes the publication
database. A loader whose module is in neither list fails `tests/unit/test_pgdt_loaders.py`.

To load a family now, whatever its cadence: **Dags → pgdt_load_<family> → Trigger**. Or:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_load_jepx'
```

The flow, METI, EGC, FIT facility, MSM and area supply-demand loaders load one fiscal year per run, and none defaults one (#1418): the year
is the release event's, or a manual run of `pgdt_load_flow`, `pgdt_load_meti`, `pgdt_load_egc`, `pgdt_load_fit_facilities`,
`pgdt_load_msm` or `pgdt_load_area_supply` names it in the Param `fiscal_year` (and, for flow and the area records, `utilities` if not
every loader's own), or its loaders skip. For the area records the release is per utility (#1764): a utility whose area holds its twelve
monthly files `eria_jukyu_<YYYYMM>_<NN>.csv` of April N to March N+1 under `data/_area_jukyu/` is an event with that utility, and the run
loads its year alone; a clock run lands the five fetched utilities' files and skips the load. For METI, EGC, the FIT facilities and
MSM, landing a complete year starts its load: both workbooks `6-1-N.xlsx` and `6-2-N.xlsx` under `data/meti_demand/`, the twelve monthly
workbooks `egc_fyN_<YYYY-MM>.xlsx` of April N to March N+1 under `data/electricity_survey/egc/`, the year-end edition of the FIT facility
list under `data/fit_setsubi/` (the 47 workbooks `00.xlsx` to `46.xlsx` in that folder or one subfolder: the first complete edition whose
newest saved date, `dcterms:modified`, falls in FY N+1), or every initial time of April N to March N+1 under `data/msm/grib/` (their `held`
rule, "The release watcher"). Without `--load`, the EGC and FIT facility loaders parse the year and compare it with the stored rows, and
write nothing.
A manual trigger with a year stays the fallback. FY2024 by hand:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_load_meti --conf "{\"fiscal_year\": 2024}"'
.venv/bin/python -m dt.ingest.ingest_flow_measured_fy2024 --fiscal-year 2024 CHUBU
.venv/bin/python -m dt.ingest.ingest_meti_fy2024 --fiscal-year 2024
.venv/bin/python -m dt.ingest.etl_msm_gpv --fiscal-year 2024
.venv/bin/python -c 'import sys; from dt.foundation.pv_potential import main; sys.exit(main())' --fiscal-year 2024   # check mode: writes nothing
```

Replacing a stored PV year that differs from its rebuild is a person's decision, outside the DAG: no task passes anything that would
let `pv_potential` overwrite one.

### Write-Audit-Publish, `pgdt_load_flow`

A flow year reaches `public_data.flow_measured` only after an audit (#1460). In the DAG the loaders run with `--stage`: each writes its
(utility, fiscal year) into `public_data.flow_measured_audit` (migrate_202612221200), unpublished, and records the digest of the rows on
its batch, which stays `partial`. No year of `data/flow_sources.yaml` carries a hold (#1511); one that did would be staged too, and a
utility's own hold refuses. Then:

1. `audit` runs `dbt test --select source:public_data_audit.flow_measured_audit tag:audit` on the prod target, read only: the key is unique,
   the key, `ts`, `source_sha256` and `load_batch_id` are not null, each row's fiscal year is its declared year or an adjacent one, every
   device covers 90 % of its year's hours, and half the devices of each staged year are in the utility's latest published year
   (`dbt/tests/audit/`). It runs whenever no loader failed, every loader skipped included (`none_failed`, #1473), so a clock run that
   loads nothing still audits, and publishes, what an earlier run staged; on an empty audit table the tests pass and `publish` skips;
2. `publish` runs `dt/ingest/flow_publish.py` while the lock is FREE. For each staged year on hold it prints the hold and writes
   nothing; any other it reads back, checks against the digest, and reloads into `flow_measured` through `flow_reload.run_reload` (the
   flags and the spill as before), deleting the staged rows and marking the batch `success` in the same transaction. It asks nothing of
   `validation.flow_truth_year` (#1511): a year the Validator has not declared is published all the same, and the estimation input leaves
   it out (contract C1). It exits 99, skipped, when it published nothing.

Only `publish` has `flow_measured` as its asset outlet, so `pgdt_dbt` starts after a publish that wrote a year, and never after a red
`audit` (which leaves `publish` not run). A red `audit`: look at the failing test's rows (`dbt test ... --store-failures` on the dev
target), fix the file or the parser, and run the DAG again for the year; the next stage replaces the staged rows. By hand, without `--stage`, a loader writes
`flow_measured` directly, as it always did.

## The release watcher, `pgdt_release_check`

Daily at 06:00 Tokyo time, no catch-up (#1408). `check` runs `dt/ingest/release_check.py`, which reads each publisher page whose
inventory row in the dbt sources has a `release` pattern and prints one JSON row per page. A row whose page a machine may not read can name
instead its loader's own test of its held files, `held: "dt.ingest.<module>:<function>"` (METI and MSM, #1581): no request is made, the
function lists the local folder the loader reads, and the row's year is the newest fiscal year whose files are all held (`no_match` when none
is). `check` writes nothing, so it takes no lock
and no pool, and it is green whenever it ran. `announce` adds an event of the family's source asset (`source.<family>`, through the
alias `source-release`) for each page whose fiscal year is above both the year held and the year last announced for that page, with
the row as the event's `extra`; each year is announced once. `refused` is red when a page answered other than 200, was unreachable or
matched nothing: look at its log, then at the page, and fix the row's `release` in the dbt sources (`dbt/catalogue_facts.py --check`).
A red run opens `[ticket] PgdtAirflowDagRunFailed on pgdt_release_check`, and no success within its 25-hour window (a day plus its task
limits, `conf/observability/rules.yaml`) opens `[ticket] PgdtAirflowDagStale on pgdt_release_check` (RUNBOOK, "Airflow's DAGs").

**Assets → source.<family>** lists the releases found. A family with `on_release` in `orchestration/pgdt_loaders.py` (today `flow`, `jepx`, `meti` and `msm`)
is scheduled on 15:00 or an event of its source asset, whichever comes first; a run an event started is due whatever the cadence, and
its loaders get the year as `PGDT_RELEASE_FISCAL_YEAR`. A flow event loads its `utility` and `fiscal_year` in the loader that owns the
utility, and the other two skip; the year is staged, audited and published ("Write-Audit-Publish, `pgdt_load_flow`"). The loaders still read the files pinned under `data/`: fetch and pin the new
file first, as the loader's docstring says. A page a machine must not read (its rule is `none`, with the reason) is read by hand, as
before. The first scheduled run on the host is the check of the patterns against the real pages.

## Run `pgdt_pipeline`

`pgdt_pipeline` is the production pipeline of RUNBOOK.md, "The pipeline", in one run. It runs every day at 07:00 Tokyo time with
the estimate skipped (the param's default), and the Operator triggers it by hand for a run that replaces the estimate, instead of
typing the commands. It runs one run at a time. Ten tasks, in order, and `watcher` after them all; a red task skips the ones after it:

1. `station_levels`: `python -m dt.training.p0_phantom_lf`, the estimate's level file, built on this host; skipped with the estimate;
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
10. `hand_back`: the run's teardown, with no setup. It runs whatever the tasks before it did, once they have all ended. It saves
   the clone's tracked changes as one patch, `pgdt_pipeline/<time>_<commit>.patch` in the state folder that `PGDT_DAG_STATE_DIR`
   names, then restores those files, so the next deploy can move the clone. Steps 1, 2, 6, 7 and 8 rewrite tracked files
   (`docs/key_numbers.json`, the claims accounts, the records in `artifacts/out/`); they reach main in a pull request that someone
   opens by hand: `git apply` the patch in a worktree of main (RUNBOOK, "The pipeline"). Nothing opens it. A run whose only change is the generation stamp (`_provenance.generated` in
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

**The run is red when any task 1 to 10 is red**, through an eleventh task, `watcher`: every task is upstream of it, with the
trigger rule `one_failed`, and it is the one leaf Airflow judges the run by (a teardown is left out). It fails when any task,
`hand_back` included, is red or upstream_failed, so the run is red and `PgdtAirflowDagRunFailed` opens the incident; when no task
is red it is skipped (a skipped estimate is not red), and the run is green. To retry a task, clear it: Airflow clears its
teardown with it.

Tasks 2, 3 and 4 write the development database, and each reads its lock first (`dt.db.lock --status`): one held by a gate, a
loader or a migration makes the task red, and the run does not wait. Every task's environment is the one `pgdt_verify` pins;
`ALLOW_DB_WRITE=1` is on the estimate's command line and nowhere else.

**The publication database's DSN.** `key_numbers` needs `pub_api_ro`'s DSN, and reads it at run time from the file that the host
setting `PGDT_PUB_DSN_RO_FILE` names in `~/.config/pgdt/host.env`: one line, the DSN, in a file outside every git repository with
mode 600 (`chmod 600`). The task exports it as `PGDT_PUB_DSN_RO` for `gen_key_numbers.py` alone; the value is never printed and
never in the task's logged command, which holds only the path. Without the setting, or with a missing, unreadable or empty file,
`key_numbers` refuses and says why; the other tasks run without it. `PGDT_PUB_DSN_RO` is pinned empty in every task's environment,
so a value in the scheduler's environment is not used, and no other task reads the file.

**When it runs.** 07:00 is after both nightly runs, `pgdt_check_results` at 04:00 and `pgdt_verify` at 05:00: `pgdt_verify`
reads the database this run writes, and would check the files this run changes in the clone before its hand-back.
`pgdt_verify`'s task limits add up to 97 minutes, so it ends by 06:37 at the latest and never meets a 07:00 start. The sum of
this DAG's task limits is 405 minutes, so a scheduled run ends by 13:45 at the latest, long before the next 04:00; a manual run
on 2026-12-01 took about 65 minutes. Trigger a manual run so that it ends before 04:00,
or after the scheduled run has ended; a scheduled run waits for a manual one in progress (one run at a time). No Healthchecks
check watches it: the account is at its check limit, so a red or missed run shows in the Airflow UI only. A new DAG starts
paused: once the clone holds it (the next deploy), unpause it once in the UI, or with `airflow dags unpause pgdt_pipeline`; the next `pgdt_verify`'s `dag_states` reads it back.

To re-project the stored estimate outside the schedule, in the UI: **Dags → pgdt_pipeline → Trigger**. Or:

```bash
bash -c '. ~/pgdt/repo/orchestration/wsl/airflow_env.sh && airflow dags trigger pgdt_pipeline'
```

To replace the estimate first, take and verify a restore point (RUNBOOK, "Taking a restore point"), then trigger it from the
UI with `estimate` set to true in the trigger form. The run is an MLflow run tagged with the DAG run id; compare its inputs with
the last run's in MLflow (RUNBOOK, "The pipeline").

## Upgrading Airflow

To move to another Airflow version, change `AIRFLOW_VERSION` in `install_airflow.sh`, by
PR, and record the new versions here. Undoing the install: RUNBOOK, "The data platform on ESI", "Undo".

## The metadata database

Airflow keeps its own state (its DAGs, DAG runs, task instances and run notes) in
PostgreSQL: the container `pgdt_airflow_db`, run by the unit `pgdt-airflow-db.service`, with
its data in the volume `pgdt_airflow_data`, published on 127.0.0.1 at `PGDT_AIRFLOW_DB_PORT`
(55434 unset) only, database and role `airflow`. It holds no PGDT data. Not SQLite: SQLite
lets one writer in at a time, all four components write, and on 2026-10-20 the dag-processor
lost that race and exited (issue 756).

**How Airflow connects.** `airflow_env.sh` sets `AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD`
to `orchestration/airflow_conf/pgdt_airflow_db.py`. Airflow runs it whenever it reads its
connection; it prints the URL with the password read from the file the host setting
`PGDT_AIRFLOW_DB_PASSWORD_FILE` names in `~/.config/pgdt/host.env`. So the password is in no
environment variable, no `airflow.cfg` and no command line. The same file serves the container:
`pgdt-airflow-db.service` reads it only to make a new cluster, when the volume is empty. The file
holds one line, the password.

`airflow.cfg` still carries Airflow's SQLite default; the command wins over it. Had
Airflow not taken the command, it would have made a new, empty SQLite file, so
`start_airflow.sh` refuses to start while `~/airflow-pgdt/airflow.db` exists.

**Start and stop.** `systemctl --user start|stop pgdt-airflow-db.service`. Stop Airflow before
stopping the container: the scheduler exits when its database goes away. Never remove the
volume `pgdt_airflow_data`: it is the run history, and `docker volume rm` of it is one-way.

**Backup.** Airflow's metadata database of record is `pgdt_airflow_db` of the ESI account `pgdt-svc`,
and its one backup is that account's timer `pgdt-airflow-db-backup` (`conf/deploy/systemd/svc`;
RUNBOOK, "The data platform on ESI"): `db/archive_warehouse.py` at 03:15, the dump and the
roles in one encrypted `airflow_<stamp>.7z` in that account's backup folder (`DT_BACKUP_DIR`), opened with
the key before it counts, its check `pgdt-airflow-db-backup-svc`. The retired WSL Airflow's database on the
Windows host has no backup; the `airflow_<stamp>.7z` archives its timer left there are kept.

**Restore,** with Airflow stopped: open the archive with 7-Zip and the key (`7z e`, which
asks for it), copy `airflow_<stamp>.dump` into the container with `docker cp`, restore it
there as the role `airflow` into the database `airflow` with `--clean --if-exists`, remove
the copy inside the container, and start Airflow. The role already exists in the
container, so the roles file of the archive is not needed.

## What listens, and where

**The rule: every local server listens on 127.0.0.1, with no exception.** The ESI server
is shared, and task logs can carry verify.py's figures.

| port | what | where |
|---|---|---|
| `PGDT_AIRFLOW_API_PORT` (18080 for `pgdt-svc`) | the UI and API | 127.0.0.1 only (`AIRFLOW__API__HOST`) |
| 8793, 8794 | the scheduler's and triggerer's log servers | **not started** |
| 8974 | the scheduler's health-check server | **off**; pinned to 127.0.0.1 if switched on |

**The check, not the settings, is the guard:** `start_airflow.sh`'s own check, `check_listeners.sh`,
lists every TCP and UDP socket that Airflow's processes and their children listen on
(`ss -ltunp`), and fails on any that is not 127.0.0.1 or `[::1]`. It also fails when it
finds nothing, or not the API's own port, so it cannot pass by looking at nothing. Its
self-test, `orchestration/wsl/test_check_listeners.sh`, plants `0.0.0.0` and `[::]` over
TCP and `0.0.0.0` over UDP, and each must fail. The same goes for a `0.0.0.0` listener
beside a loopback API. A loopback listener with no API must give "nothing proved", and a
loopback API alone must pass. No CI job runs the self-test, so it runs by hand, and must
end "6 of 6 cases as expected": `bash ~/pgdt/repo/orchestration/wsl/test_check_listeners.sh`.
On 2026-09-13 the check also stopped a copy of `start_airflow.sh` with
the scheduler's log server let back in, and exited 1.

**The log servers.** By default the scheduler and the triggerer each start a log server,
and Airflow 3.3.1 binds it to every address (`host=""` in
`airflow/utils/serve_logs/core.py`), with no setting to change that. On 2026-09-13 they
were found listening on `0.0.0.0` and `[::]`, while `airflow standalone` was still in
use. On a shared server nothing else keeps them off the network, so `start_airflow.sh` starts the scheduler and triggerer with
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
- **One lock file.** The clone's `.venv` is built from `requirements_lock.txt`, the only
  source of dependency truth, as every checkout's is.
- **Each DAG serves the foundation** (decision 0009 §5): it names the milestone
  criterion it serves (IWA-119).

**Next DAG:** the one-command rebuild of IWA-119, the foundation milestone. It will
rebuild v6.5 from the repository into a scratch target, and compare the result with
the live objects.
