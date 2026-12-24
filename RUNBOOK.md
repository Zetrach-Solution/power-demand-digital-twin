# Runbook

What to run, in what order, and what to do when it goes wrong.

## The pipeline

The Airflow DAG `pgdt_pipeline` runs it every day at 07:00 Tokyo time; trigger it by hand for a run that replaces the estimate
(docs/runbook/airflow_wsl.md, "Run `pgdt_pipeline`"). It runs the steps below as tasks, in
this order and with these commands, from the Linux clone: the level file and the estimate (steps 0 and 1) only when the run's param
`estimate` is true, which is not the default, then the projection, the capture, a manual run of `pgdt_dbt`, the blind validation, the published figures, the
claims accounts and the contracts. Take and verify a restore point before a run with `estimate` true ("Taking a restore point"). Its
last task saves the files the run changed in the clone (`docs/key_numbers.json`, the claims accounts in `docs/product/claims/`, the
records in `artifacts/out/`) as one patch in the state folder and
restores the clone; those changes reach main in a pull request, from a worktree of main with `git apply` and the patch. A run
whose only change is the generation stamp of `docs/key_numbers.json` writes no patch. A kept patch shows as the check
`pipeline.hand_back` in `warn` on `GET /v1/checks`, naming the patch.

**The level file is built where the estimate runs (#846).** The estimate's level file, `artifacts/out/station_levels_v6.csv`,
is per-station data and is not tracked. Its task `station_levels` rebuilds it with `python -m dt.training.p0_phantom_lf` before
the estimate, in this host's private data root, only when `estimate` is true. The same run writes `national_verdict_v6.csv` and the
derived constants (`artifacts/calibration/v6_5.json`, rewritten only when a constant changes); both reach main with the hand-back patch.
Before the first run on a new host whose estimate depends on the rebuild, `python -m dt.training.p0_phantom_lf --check` there compares a
rebuild with the file's pin in `artifacts/golden/fy2024.json` and writes nothing. Explain a difference in the issue before you run the
estimate.

**Every estimate run is an MLflow run (decision 0082, #1241).** `dt/registry/tracking.py` opens it before the first write and
stops the run, writing nothing, when a field is missing: `MLFLOW_TRACKING_URI`, the git commit, the params, an input or its digest,
the derived constants, or a KPI. The run is tagged with the git commit (`mlflow.source.git.commit`), the image digest, the DAG run id
and the OpenLineage run id. The DAG passes the last two to the task as `PGDT_DAG_RUN_ID` and `PGDT_LINEAGE_RUN_ID`. A run outside
a built image, or with a dirty tree, records `none` for what it lacks and is tagged `promotable=false`. A run with
`PGDT_RUN_ENVIRONMENT` set to `production` or `staging` stops instead. Persist writes the run id to
`lab_data.estimation_run.mlflow_run_id`. Its KPIs are copied from the newest run tagged `characterization_baseline=true`. When
the inputs moved, compare the two runs' inputs in MLflow. There is no longer a param that accepts the change.

**The estimate's login (migrate_080 and migrate_202612181410, decision 0075).** The `estimate` task runs `persist_stage2_fy2024.py` as `pgdt_engine`, a login
role that reads what the estimate and its calibration step read, writes the estimate and its run records (the run itself is an MLflow run), creates nothing and joins
no layer role. Once migrate_202612181410 is applied, of `validation` it reads TEPCO's measured banks (`validation.tepco_bank_fy2024_full`) and TEPCO's
truth keys through the `security_barrier` view `validation.v_tepco_truth_key`, never the whole naming bridge `validation.station_key_map`; of the
examiner statistics, `public_data.area_demand_by_voltage` for all ten areas (the national level; decision 0075, the Lead's ruling of 2026-12-16 on #479).
The `station_levels` task still runs as `pgdt_platform` and reads the bridge itself; the change that moves it to `pgdt_engine` and the view (#479
slice 1) merges only after step 5 below. Its command line alone sets `DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="<path>"
ALLOW_DB_WRITE=1`; every task's environment pins the first two empty. The path is the host setting `PGDT_ENGINE_DSN_FILE` of
`pgdt-svc`'s host env file: a file outside the repository, mode 600, whose first line is the role's DSN with no password
(`host=127.0.0.1 port=15432 dbname=<warehouse> user=pgdt_engine`); the password is in the account's `~/.pgpass`. `dt/db` reads the
file and refuses docker exec for the role, a DSN with a password, or a DSN of another user. With the setting unset, a run with
`estimate` true fails at that task, naming it. The run logs `as pgdt_engine (dsn)`. The superuser route (break-glass access:
`DT_DB_SUPERUSER=1`, logged; decision 0064) is not the estimate's route, not even when the role's setup is unfinished: a run that
cannot connect as `pgdt_engine` stops, and the setup below is finished first. To set it up, once, in this order:

1. `[Lead]` In the Airflow worker's environment on `pgdt-svc`, `command -v psql` names a client: persist loads through psql's `\copy`,
   and `dt/db`'s DSN route runs the local client. Without one, stop here.
2. `[Lead]` Write the DSN file and the pgpass line, and set `PGDT_ENGINE_DSN_FILE=` to the file's path in `pgdt-svc`'s host env file.
3. `[Lead]` As `pgdt-svc`, `~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record admit-tcp-roles`: the one step
   that admits `pgdt_migrator` and `pgdt_engine` over TCP together ("Migrations through Flyway"). Run there already, it changes nothing;
   a record restored from now on has both lines from `db/dev_database_init/record_hba.sh`.
4. `[Lead]` Apply migration 080 by the release step ("Migrations through Flyway"), with no estimate or load running, then
   `ALTER ROLE pgdt_engine PASSWORD ...` from the secret.
5. `[Lead]` Apply migration 202612181410 the same way (the calibration step's reads). It needs `pgdt_migrator`'s right to create in
   `validation` and to grant SELECT on `validation.tepco_bank_fy2024_full`, which the superuser still holds (the schema was never handed
   over); it stops at its preconditions until then. So first, with the project lead's recorded approval (a one-way door: it widens what
   `pgdt_migrator` may do in `validation`), as the superuser through the logged route (`DT_DB_SUPERUSER=1`), in one transaction:
   `GRANT CREATE ON SCHEMA validation TO pgdt_migrator; GRANT USAGE ON SCHEMA validation TO pgdt_migrator WITH GRANT OPTION;
   GRANT SELECT ON validation.tepco_bank_fy2024_full TO pgdt_migrator WITH GRANT OPTION;`. Rehearse the migration, as `pgdt_migrator`:
   `BEGIN; \i db/migrate_202612181410_engine_calibration_reads.sql; ROLLBACK;`. Nothing reads the view until the reader change merges.
6. `[Lead]` `python governance/check_role_grants.py --container pgdt-db`: the `engine` probes pass (they are skipped until 080 is applied).
7. `[Lead]` The next run with `estimate` true, after a restore point, logs `as pgdt_engine (dsn)` and ends green.

**The projection's login (migrate_202612181600, decision 0083).** The `sync_canonical` and `publish_capture` tasks run their scripts as
`pgdt_projection`, a login that reads through `pgdt_read` and writes exactly what the two scripts write: `canonical.demand`, `canonical.node`,
the audit trail `canonical.correction_log`, the naming bridge `validation.station_key_map` and the run register's `t2_capture_pct`. Their
command lines alone set `DT_DB_ROLE=pgdt_projection`; the lock check before them runs as the pinned session. It connects through docker exec,
as `pgdt_platform` does, with no password and no DSN file. `pgdt_platform`, and so every loader, no longer writes the projection. To set it
up, once, in this order, with no load, estimate or `pgdt_pipeline` run in progress:

1. `[Lead]` With the project lead's recorded approval (a one-way door: it widens what `pgdt_migrator` may grant in `validation`), as the
   superuser through the logged route (`DT_DB_SUPERUSER=1`), in one transaction:
   `GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION;`. Migration 202612181600 stops at its preconditions until then.
2. `[Lead]` Rehearse it as `pgdt_migrator` (`BEGIN; \i db/migrate_202612181600_projection_role.sql; ROLLBACK;`), then apply it by the release
   step ("Migrations through Flyway"). Its closing notice lists the grant of `pgdt_ingest` it could not revoke.
3. `[Lead]` As the superuser through the logged route, in one transaction: `REVOKE INSERT ON validation.station_key_map FROM pgdt_ingest;`.
4. `[Lead]` `python governance/check_role_grants.py --container pgdt-db`: the `projection` probes pass (they are skipped until the role exists),
   and so do the `platform` probes that expect `canonical.demand` and `t2_capture_pct` refused.

Until step 2 is done, the two tasks fail at their first statement: the role does not exist. Merge the pull request that carries the migration
and apply it in the same release window.

**The read login (migrate_202612181620, #479 slice 3).** The `monthly_blend` and `check_contracts` tasks, `pgdt_check_results`' producer,
pgdt_verify's `check_contracts` and `golden_check` (#1363), and
the four publication extracts (`db/pub/build_values.sql` and the three `db/pub/*_input.sql`) write no database, and run as `pgdt_ops_ro`: a
login that joins `pgdt_read`, holds nothing of its own, and whose sessions are read-only by default (`default_transaction_read_only = on`,
`statement_timeout = 45min`). Their command lines alone set `DT_DB_ROLE=pgdt_ops_ro`; it connects through docker exec, with no password and no
DSN file, as `pgdt_platform` does. To set it up, once: rehearse the migration as `pgdt_migrator`
(`BEGIN; \i db/migrate_202612181620_ops_read_role.sql; ROLLBACK;`), then apply it by the release step ("Migrations through Flyway"); its
closing notice names any SELECT it granted `pgdt_read` for an extract. If it stops because `pgdt_read` lacks a relation `pgdt_migrator` cannot
grant, the superuser grants it first through the logged route, in one transaction: `GRANT SELECT ON <relation> TO pgdt_read;`. Then
`python governance/check_role_grants.py --container pgdt-db`: the `ops_ro` probes pass (they are skipped until the role exists). Until the
migration is applied, the four jobs fail at their first statement: the role does not exist.

**The extracts read the champion (migrate_202612250000, #2101).** `db/pub/build_values.sql` (the capacity readings) and
`db/pub/station_roster_input.sql` (the layer, negative demand and the series fallback) take each area's run from `canonical.v_champion_run`, never
from a run-name rule, so a `dt promote` reaches the next build. `pgdt_read` reads the view from migrate_202612250000 on: apply it by the release
step before the first build that carries the two extracts. Until then the two stop with a permission error on the view, never on a wrong run.

The commands are the fallback, run by hand in a checkout when Airflow is not available. Step 1 runs as `pgdt_engine` there too,
over the same DSN file:

```bash
DT_DB_CONTAINER=pgdt-db python -m dt.training.p0_phantom_lf   # 0. the level file station_levels_v6.csv, before the estimate
DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="<path>" ALLOW_DB_WRITE=1 \
  python pipelines/persist_stage2_fy2024.py     # 1. estimate -> single source of truth
DT_DB_CONTAINER=pgdt-db DT_DB_ROLE=pgdt_projection python pipelines/sync_canonical.py   # 2. project to canonical
DT_DB_CONTAINER=pgdt-db DT_DB_ROLE=pgdt_projection python dt/validate/publish_capture.py  # 2b. published capture % (validation side, after 2)
# 2c. trigger the Airflow DAG pgdt_dbt by hand (docs/runbook/airflow_wsl.md, "Run `pgdt_dbt`")
DT_DB_CONTAINER=pgdt-db DT_DB_ROLE=pgdt_ops_ro python dt/validate/stage2_monthly_blend.py  # 3. blind validation
DT_DB_CONTAINER=pgdt-db python dt/publish/gen_key_numbers.py --fiscal-year current   # 4. published figures of the current year (DATA_CONTRACT §3)
python dt/publish/claims_check.py --render                         # 4b. claims accounts, rendered from the new figures
DT_DB_CONTAINER=pgdt-db DT_DB_ROLE=pgdt_ops_ro python governance/check_contracts.py    # 5. gates
```

After step 2, trigger the Airflow DAG `pgdt_dbt` by hand before step 5 (docs/runbook/airflow_wsl.md, "Run `pgdt_dbt`"): its
manual run refreshes `dbt_prod.station_features`, which `canonical.station_features` is a view over (migrate_063), and no
scheduled run does. The headroom engine, the map and contract C4 read it; C4 and the ladder and tier parts of C14 are dbt tests
now (`dbt/tests/contracts/c04_*.sql`, `c14_*.sql`, #492), run by `pgdt_verify` beside the runner, which keeps C14's empty-key part. The same manual run's `dbt_build` task runs the dbt
tests that check the decision layer, and a failing one turns the run red; a scheduled run does not run them.

After any write to the register (`lab_data.substation_master`), trigger `pgdt_dbt` by hand as well: its manual run refreshes
`dbt_prod.substation_mesh`, the one name the station mesh codes are read by, and no scheduled run does. No reader outside dbt
uses it today.

After a load of an input of the residential PV allocation (the census mesh tables, the administrative boundaries or the national grid),
trigger `pgdt_dbt` by hand too; a load of ANRE's Table B into `public_data.fit_area_pv` (`pgdt_load_fit_area`) starts its own run,
which selects the city totals and what reads them (`source:public_data.fit_area_pv+`). The manual run refreshes
`dbt_prod.mesh_city_map`, `dbt_prod.fit_pv_city_solar` and `dbt_prod.pv_mesh_1km`, which `canonical.mesh_city_map` and
`public_data.pv_mesh_1km` are views over (the city totals are read under their one name, `dbt_prod.fit_pv_city_solar`), and no scheduled run does.
These inputs are reloaded in place, never dropped: the city totals read the one feed-in-tariff month pinned as `fit_data_month` in `dbt/dbt_project.yml`
(the dbt test `fit_area_pv_has_the_pinned_month` fails if a reload loses that month's Table B snapshot); moving to a newer month is a change of that line plus a release note. The same
manual run refreshes `dbt_prod.substation_pv`, which `canonical.substation_pv`, the engine's PV input, is a view over (migrate_070),
so after any change of the mesh PV or of the register allocation the engine reads the new PV per substation once that run has ended;
it also loads the seed `dbt/seeds/register_source_document.csv` into `dbt_prod.register_source_document`, the one name the register's source
documents are read by (#2138);
no builder is run by hand any more. The same manual run refreshes the PV roll-up on the 500 m grid, `dbt_prod.pv_capacity_cell`, `dbt_prod.substation_pv_area_weighted`,
`dbt_prod.pv_rollup_report` and `dbt_prod.pv_rollup_movement`, which the four `grid` relations of the same names are views over
(migrate_067), and `dbt_prod.crosswalk_utility_area` and `dbt_prod.pv_cell_weight`, which `grid.crosswalk_utility_area` and
`grid.pv_cell_weight` are views over (migrate_069); trigger it as well after a load of the commercial PV mesh, the grid registry, the
substation crosswalk or the register allocation. The internal grid page and contract C35's dbt tests read the roll-up; no estimate reads the grid
relations. Trigger it when no estimate is running: a refresh of `dbt_prod.substation_pv` holds it while it runs, and an engine read waits.

**The PV allocation's inputs are reloaded in place, never dropped.** The three models are materialized views, so the database
records that they depend on `public_data.fit_area_pv`, `public_data.admin_boundaries`, the two census mesh tables,
`staging.fit_city_xwalk` and `canonical.mesh_grid`. A load that drops and recreates one of them (`DROP TABLE`, pandas
`if_exists="replace"`, `ogr2ogr -overwrite`) fails, or with CASCADE silently drops the models and the views the readers use.
Load into the existing table: `TRUNCATE` or `DELETE` and `INSERT` in one transaction, an upsert, or ogr2ogr's `-append`. The census,
grid and feed-in-tariff area loaders in this repository do; the loader of `admin_boundaries` is not here, so read it before it runs.
A new feed-in-tariff quarter moves nothing: the city totals read only the pinned `fit_data_month`, and moving them to a newer
month, which moves `public_data.pv_mesh_1km` (the lens and the map) and `canonical.substation_pv`, is the change of that line.

Step 2 is the one that gets skipped. The decision layer and validation read `canonical`,
not `lab_data`, so skipping it leaves them showing one thing and the tables another.
The dbt test `dbt/tests/demand_equals_the_estimate.sql` compares the two row by row: it fails when `canonical.demand` is missing
a row of `lab_data.estimated_demand_fy2024`'s representative week for the ten champion runs, holds an extra row, or differs in a
value. So run step 2 every time step 1 has run, and trigger `pgdt_dbt` after it.

**Freshness and elementary in dbt** (#1115). Source freshness is `dbt source freshness`, the `source_freshness` task of `pgdt_verify`, daily at 05:00 JST and
read only, on every source with a `freshness` block (the rule is in `dbt/models/sources_inputs.yml`): on a clock, not after a load, so a
source that stops loading turns red (#1642). The last results are `dbt/sources.json` in the state folder (`PGDT_DAG_STATE_DIR`), overwritten
each day. The same task then runs `dt/publish/freshness_rows.py --report-sources` on that file (#1816): each partition past its error
threshold is one StatsD gauge `pgdt.source_stale.<source>.<table>.<utility>.<period>`, and the alert `PgdtSourceStale` opens one issue per source
naming every utility and period (docs/runbook/alerts.md); the fix is a load, never a threshold edit. The task stays green on such a verdict and
is red only for a fault of the pipeline: dbt itself failing, a `runtime error`, or a missing or stale results file. What is loaded beside what each utility
has published is `pgdt_check_results` (`dt/publish/freshness_rows.py`, daily, served on `GET /v1/checks`); a new year on a publisher's page is
`pgdt_release_check`'s asset event. Its leaf comes from `pgdt_partition_maintenance` (daily, once Flyway has applied
`db/migrate_202612241200_premake_fiscal_year_partitions.sql`), which makes the next two fiscal years' leaves above the newest year holding a row; the
flow loaders read their years from the catalogue, so a new year needs no code edit (#1904). elementary (`dbt/packages.yml`) is on for the `estimate` target alone (the output tests of
`estimate_run`, below "A shadow run"), whose DuckDB file holds its history. On the warehouse it is off: its models (in `dbt_dev_elementary` and
`dbt_prod_elementary`) and its five tests on warehouse models (`schema_changes` and `volume_anomalies`, severity warn, each `enabled: false`) wait for
those two schemas. Neither dbt login may create a schema, and neither may Flyway's `pgdt_migrator`: the superuser creates the two once by
running `db/migrate_202612211200_elementary_schemas.sql` (its header has the command line; Flyway's own run of it changes nothing and says so
in a notice). `models.elementary.+enabled` in `dbt/dbt_project.yml` and those five tests are turned on after that run.

Full national run: roughly 25–40 minutes, ~55 million rows.

Step 4b rewrites the claims accounts from their templates (`docs/product/claims/*.tpl.md`, the product manager's) and the
`docs/key_numbers.json` step 4 wrote; they reach main in the same pull request. Only the pipeline renders: `governance/verify.py` runs
`python dt/publish/claims_check.py --check`, which names the first line of an account that differs from its rendering, and the unit
tests make the same comparison.

## Changing the map

The map is the web application in `web/` (its MapView reads `/api/v1`); `web/README.md`
says how to build, test and run it. Then open the map and look at it; checking the
numbers is not the same as seeing the output. Before adding a run or a season to a
shared table, read `docs/DATA_CONTRACT.md` §1.

## Tracking or untracking a data file (2026-12-02)

Git tracks no new file under `data/`, `artifacts/` or `output/`: contract C16b fails on one that
`governance/data_files_baseline.txt` does not list, and that list only shrinks. A file of record
that the code needs goes to the private data root instead. When you untrack a file
(`git rm --cached`), delete its line from the list in the same change, or C16b fails. C16b also
fails on a new tracked table or JSON file anywhere that has a station key column beside numbers
(`docs/DATA_CONTRACT.md` §5.4). Check before you push:

```bash
python -m pytest tests/unit/test_data_files.py -q    # C16b
```

**The private data root.** The per-station estimates, truth and scores of record (`PRIVATE` in
`governance/data_files.py`: `station_levels_v6.csv`, the H0 scores, `val_daily_fy2024.json`, the
internal station list, the register and topology files under `output/tepco_goldstd/`, the two
system-diagram tables and the rest), and the third-party files with no redistribution right
(`docs/DATA_CONTRACT.md` §5.4; `PRIVATE` holds `data/matsuo_live/tepco.kml`, which the roster
build reads, and `THIRD_PARTY` the others), are not tracked. They sit at their usual paths, which
`.gitignore` lists, so the engine, the scorer and `gen_key_numbers.py` read them as before. A
pull or fast-forward across the change that untracks a file deletes it from that checkout's disk,
and a new worktree or clone never has them. One command puts them back in any checkout of this
private repository:

```bash
python governance/data_manifest.py --restore-private
```

It copies from the **private store**, the folder the host setting `PGDT_PRIVATE_STORE` names (a
copy of the private data root at its repository paths, outside every checkout), and, where that
is not set, from this repository's history: each file byte for byte as it was in the parent of
the commit that untracked it. It never overwrites: a present file equal to its pin (or, unpinned,
to its source) is kept, and one that differs is refused, with both hashes. It ends by requiring
every pinned file to be present and equal to its pin, and prints counts and hashes, never content.
A person runs it after each pull of the WSL clone (`docs/runbook/airflow_wsl.md`, "First install"), `host_tasks.py
checkout --target clone` after each move of an ESI account's clone (so every deploy restores, and a
restore that does not end in `PASS` fails the move before Flyway and Airflow's restart), and
`verify.py` names it when a pinned file is missing. Once the public repository starts from a
fresh root (to-do B6), the history source exists only in the archived private repository: fill
the private store from a restore in a checkout of that repository, and restore every other
checkout from the store. Where a checkout has any of these files, C16b requires each pinned one
to be present and equal to its pin. A clone without them still runs the unit tests (the engine's
own on a synthetic fixture, `tests/unit/test_engine_smoke.py`); `golden.py --check` and
`gen_key_numbers.py --check` there skip what they cannot read and say so, and the generator's PASS line
names the figures it did not compare. Regenerating a pinned file (`p0_phantom_lf.py`,
`h0_rescore.py`, `gen_val_daily_fy2024.py`) moves its hash: put the new pin in `PRIVATE` in the
same change, and copy the file to the private store, since git history then holds only the old
bytes and the restore refuses them.

**The private store on ESI.** The public tree's history holds none of these files, so an ESI
account whose clone is moved needs `PGDT_PRIVATE_STORE` in its host env file: on `pgdt-svc` it is
`~/pgdt/private_store`. The store is filled once from the Windows main checkout's private data root:
every path of `PRIVATE` and `THIRD_PARTY` (94 today), each copied to the same relative path under
the store (no checkout, no Git). Nothing checks the copy as it is made; `--restore-private` in the
clone does, since every pinned file (13 today) must equal its pin, and the move fails otherwise. After
a pinned file is regenerated, copy it to every store as well (above). The incident of 2026-12-14:
the deploy moved the clone without restoring, the setting was not set, and the nightly rebuild of
`canonical.demand` left every station `T3_proxy`.

## Host settings (2026-11-26, [Zetrach-Solution/power-grid-dt-history#1841](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1841))

No folder outside the repository is written in code or tracked configuration. Code asks
`dt/paths.py` for a **host setting** by name and gets the environment variable of that name,
else the line `NAME=value` of the **host env file**: the file `PGDT_HOST_ENV` names, or
`~/.config/pgdt/host.env` in the home folder of the account that runs the code. Shell scripts
read it through `conf/deploy/host_env.sh`. A setting that is needed and found in neither place
stops the code and names the setting. `conf/deploy/host.env.template` lists every setting and
its meaning: copy it to the host env file and fill in the values. The pre-commit hook
`no-host-path` (`.pre-commit-config.yaml`, run by the required gate) fails on a new host path
literal in code or configuration.

This host has two such files, one for the Windows account that runs the scheduled tasks and
the agents, one for its Ubuntu (WSL) account that runs Airflow. Their values today, as
examples only (`<profile>` is that account's user profile folder, `<user>` its name):

| setting | Windows account | Ubuntu (WSL) account |
|---|---|---|
| `DT_BACKUP_DIR` | `D:\backup\lab_database` (no nightly writer since 2026-12-01; its archives are kept) | `/mnt/d/backup/lab_database_wsl` (no nightly backup since #744; its archives are kept, and the off-site copy of the transition backups writes its log there) |
| `DT_PUB_BACKUP_DIR` | `D:\backup\pgdt_pub` (no nightly writer; its archives are kept) | `/mnt/d/backup/pgdt_pub_wsl` (nightly, the WSL timer of the transition backups, until #744's retirement of the Windows site) |
| `PGDT_BACKUP_ENV_FILE` | `<profile>\Workspace\lab_database\.env` | `/mnt/c/Users/<user>/Workspace/lab_database/.env` |
| `DT_KEYCLOAK_BACKUP_DIR` | `D:\backup\keycloak` (backups by hand before a gateway change) | `/mnt/d/backup/keycloak_wsl` (no nightly writer since its WSL timer retired on 2026-12-21; its archives are kept) |
| `DT_WATCHDOG_DIR` | `D:\backup\watchdog` | |
| `PGDT_RELEASE_DIR` | `D:/pgdt_release` | |
| `PGDT_PRIVATE_STORE` | not set: the main checkout's own private data root is the source every store is filled from | not set yet; on ESI `pgdt-svc`: `~/pgdt/private_store` ("The private store on ESI") |
| `PGDT_DAG_STATE_DIR` | | `/mnt/c/Users/<user>/Workspace/DSDE/PGDT_state` |
| `PGDT_DBT_PASSWORD_FILE` | | `/mnt/c/Users/<user>/Workspace/Secrets/dbt_runner_password.txt` |
| `PGDT_AIRFLOW_DB_PASSWORD_FILE` | none; `docker compose` reads the same file from the main checkout's `.env`, written with forward slashes: `<profile>/Workspace/Secrets/airflow_db_password.txt` | `/mnt/c/Users/<user>/Workspace/Secrets/airflow_db_password.txt` |
| `PGDT_ESTAT_APPID_FILE` | `<profile>\Workspace\Secrets\estat_appid.txt` (the e-Stat application id, for `dt/ingest/estat_client.py` only; the id that `data/config/` held until 2026-12-01 stays in git history, so this file holds a newly issued one) | |
| `PGDT_MAIN_CHECKOUT` | `<profile>\Workspace\DSDE\202607_PowerGridDT` | |
| `PGDT_JOBS_CHECKOUT` | `D:\pgdt_release\checkouts\jobs` | |
| `PGDT_OPS_CHECKOUT` | `D:\pgdt_release\checkouts\ops` | |
| `PGDT_LAB_DATABASE_DIR` | `<profile>\Workspace\lab_database` | |
| `PGDT_RUNNER_DIR` | only when `governance/elevated_tasks.ps1` part 4 is run | |
| `PGDT_DB_CONTAINER_NAME` | the warehouse container's name on this host | the same name |
| `PGDT_DB_VOLUME_NAME` | the warehouse volume's name on this host | |
| `PGDT_DB_NAME` | the warehouse database's name on this host, `lab_database` until #1320's rename (unset means `pgdt_db`) | the same name |
| `PGDT_LEGACY_TASK_PREFIX` | the prefix of the database stack's own start task | |
| `PGDT_MEMBERS_SITE_ADDRESS` | the members' site address: the host's one address on the IIS network | the same address, when this account runs `release_up.sh lan` |
| `PGDT_MEMBERS_SITE_RANGE` | the IIS network range, in CIDR notation, for the firewall rule | |

**Names the repository does not write.** The warehouse container, its volume and the database
stack's start task still carry, on this host, names that hold a person's
name. The tree names them by role (`pgdt-db`, `pgdt-db-data`) and never spells the names they carry; each
host gives them in the settings above, read at run time (`dt/db/retired_names.py` maps `pgdt-db` to `PGDT_DB_CONTAINER_NAME`, and the warehouse database `pgdt_db` to
`PGDT_DB_NAME` until its rename;
`tests/unit/test_forbidden_text.py` refuses the name in any tracked file). Set them in the host env file of every account that
runs PGDT code against the warehouse, the WSL account that runs Airflow included:

```
PGDT_DB_CONTAINER_NAME=<the warehouse container's name, as docker ps shows it>
PGDT_DB_VOLUME_NAME=<the warehouse volume's name, as docker volume ls shows it>
PGDT_DB_NAME=lab_database   # until #1320's rename; unset means pgdt_db
PGDT_LEGACY_TASK_PREFIX=<the prefix of the database stack's own start task>
```

An account where `PGDT_DB_CONTAINER_NAME` is unset reaches a container called `pgdt-db`, which no container on this host is
called before the cut-over: set it before that account runs anything. `governance/verify.py` fails, naming the setting, while
the container setting does not resolve or names a container docker does not list. The database lock is `pgdt-db.lock`
whatever the settings say; while `PGDT_DB_CONTAINER_NAME` is set, the lock is also refused while the older file
`<that name>.lock`, which checkouts from before the rename take, is held. `docker compose` reads `PGDT_DB_CONTAINER_NAME` and
`PGDT_DB_VOLUME_NAME` from the `.env` beside `docker-compose.yml` (`.env.example`) and refuses to start without them. A
command in this runbook that hands docker a name writes `"$PGDT_DB"`; set it in the shell first:

```bash
PGDT_DB=$(python -I dt/paths.py PGDT_DB_CONTAINER_NAME)           # the warehouse container's name on this host
```

**The members' site's address.** The members' site listens on the host's one address on the IIS network, and its firewall rule
admits the IIS network range. Neither is written in the repository (`tests/unit/test_forbidden_text.py` refuses them); each
is a host setting, and every reader refuses to open anything while it is unset:

```
PGDT_MEMBERS_SITE_ADDRESS=<the members' site address: the host's IPv4 address on the IIS network>
PGDT_MEMBERS_SITE_RANGE=<the IIS network range in CIDR notation, the address inside it>
```

`conf/gateway/preflight.py` (through `release_up.sh` and `env_check.py`) admits the address as `GATEWAY_BIND` only when the
first is set; `conf/gateway/lan_firewall.ps1` adds no rule unless both are set and the address lies in the range;
`conf/deploy/promote.py finish` records no grid success unless the first is set for the runner's account and the site
answers there. A command in this runbook that needs the address reads it the same way:

```bash
SITE=$(python -I dt/paths.py PGDT_MEMBERS_SITE_ADDRESS)           # the members' site address on this host
```

The LAN demo's firewall rule was added under an earlier name: `conf/gateway/lan_firewall.ps1 -Remove -Name '<that name>'` removes it,
and the script adds the rule as `PGDT demo (LAN only)`. A `-Remove` that finds no rule exits 3 and says nothing was removed.

## Before writing to the database

Read `docs/RERUN.md` first. Its opening question is the important one: *are you
checking, trying something, or updating the baseline?* Those need different
commands, and in July 2026 a checking question was answered with a writing command,
which rewrote the baseline.

- **checking** → `python governance/golden.py --check` — writes nothing. It checks
  the stored tables and the input files, not the engine. **After a change to any code
  the engine runs** (`dt/engine`, and the `dt/core`, `dt/db` and `dt/config` code it
  calls, `conf/`, or a tracked input file), check with `python
  governance/engine_equivalence.py --base <before> --head <after>`. It runs
  `compute_region` at both commits and compares what it hands to persist; it does not
  run persist, and it writes nothing (about a quarter of an hour). Exact mode is the
  proof. Add `--tolerance` (1e-9 MW, no other value) only for a change stated as a
  determinism fix (decision 0008 §1.3)
- **trying** → `DT_RUN_PREFIX=trial_<date>_` — leaves the baseline alone
- **updating** → take a dump first, then `ALLOW_DB_WRITE=1`

`persist_stage2_fy2024.py` refuses to write to the default run id without
`ALLOW_DB_WRITE=1`. That guard has already stopped one accidental rewrite.

### The database lock (decision 0021 section 6, IWA-150)

Before you run anything that **writes** the development database, look at the lock. It is a file, not a
message: `$PGDT_STATE_DIR/locks/pgdt-db.lock`. (Beside it, `pgdt-db.lock.phase` holds the holder's
current phase and is rewritten in place; the lock file itself is written once and removed at release. Read
both through the command below, not by hand.) One command reads it and says which case you are in:

```bash
python -m dt.db.lock --status     # exit 0 free, 1 held by a live process, 2 stale, 3 unusable; a second line for the older file
```

The last line, `DATABASE FREE|LIVE|UNUSABLE|FILE-ONLY`, is the database's own half: a session-level Postgres advisory lock taken
beside the file, so a second host reaching the same database is excluded too. When it is live, the line names the backend, its
`application_name` (`pgdt-lock <tool> <kind> <phase>`), the client address and the start of the session. The exit code is the
worst of the files and that line; a database that cannot be reached on the DSN route is 3. On the docker exec route there is no lasting session,
so the line says `FILE-ONLY` and the file alone excludes, as before. **Ending the holder's session frees the database half**:
`SELECT pg_terminate_backend(<pid>)` with the backend pid from that line (the server frees an advisory lock with its session).
That does not remove the file; a stale file is still cleared with `--break-stale`.

- **FREE**: go ahead; a tool that writes takes the lock itself and releases it when it exits.
- **held (live)**: the line names the holder, the tool, the pull request and the phase.
  Writers refuse to start; do not work around it.
- **stale**: the process that took it is gone. The line says so. If you have checked that it is really
  gone, `python -m dt.db.lock --break-stale <pid>`; nothing takes a stale lock over silently.
- **unusable** (exit 3): `PGDT_STATE_DIR` is unset, or the file is corrupt. Writers refuse; set the
  variable (its value on this host is in this file's host configuration) or look at the file.

Reading needs no lock. The tests and checkers that touch the database are isolated by construction: each
uses a name carrying a per-process token, inside a transaction it rolls back, so two copies running at once
both pass. Tools that take the lock: the flow loaders, `ingest_official_syscapa.py --apply` and `dt/foundation/pv_potential.py --apply`. Three writers belong to the estimation scientist and the validator
(`build_canonical_roster.py`, `persist_stage2_fy2024.py` and
`apply_h0_registry.py`) and do not take it yet, so a run of one of them is not excluded by the lock: check
the lock by hand first. A scan in `tests/unit/test_db_lock_writers.py` fails if any other script guards a
write with `ALLOW_DB_WRITE` and does not take the lock.

## Taking a restore point

```bash
docker exec -i "$PGDT_DB" pg_dump -U postgres -d lab_database -Fc \
  --table='lab_data.estimated_demand*' --table='lab_data.estimation_run' \
  > ../_dbdump/estimated_demand_$(date +%Y%m%d)_pre_rerun.dump

docker exec -i "$PGDT_DB" pg_restore --list < ../_dbdump/<file>.dump | head
```

The second command is not optional. **An unverified dump is not a backup** — it is
a file you hope is a backup.

## Where database drift is caught for a web or docs change

A pull request that changes only `web/`, `docs/` (not `docs/key_numbers.json`), `orchestration/`, `tests/`, `.github/`, `conf/gateway/` or a few governance files skips the 19 database contracts (`governance/contract_scope.py`; `check_contracts.py --changed-from BASE`). They run in full nightly (the `pgdt_verify` DAG gives no base) and before a release. The final line of a fast-tier run says how many of the green results were skipped, not run.
How many contract runs go at once is bounded by products: the gates workflow's concurrency group, the `esi-db` runner pool's limit, and `max_active_runs=1` on `pgdt_pipeline` and `pgdt_verify`.

## The nightly backup

The systemd user timer `pgdt-warehouse-backup` of the data platform account `pgdt-svc` on the ESI server runs
`db/archive_warehouse.py` from that account's clone `~/pgdt/repo` at 02:00 (`conf/deploy/systemd/svc/pgdt-warehouse-backup.timer`;
"The data platform on ESI"). It writes an encrypted archive of the warehouse of record, the container `pgdt-db`, with its
roles, into that account's `DT_BACKUP_DIR`, and logs to `~/pgdt/logs/archive_warehouse.log`. Its unit pings the Healthchecks check
`pgdt-warehouse-backup-svc`, start and end ("The outside dead-man switch"). Its archives go off the host as the kind `warehouse` ("Off-site copy (OneDrive)").

**This dump is the off-site feed and the logical copy, not the backup of record.** The backup of record of the warehouse is
pgBackRest's repository, with WAL archiving and point-in-time recovery ("Point-in-time recovery of the warehouse (pgBackRest)",
decision 0062), once the Lead has applied it; the dump keeps the off-site recovery point at one day until E24, and its 12 monthly
copies remain the long-term copy.

**The frozen Windows warehouse has no nightly backup.** Its WSL timer retired with the Windows exit (#744): ESI is the only writer of
record. The archives it wrote stay in `D:\backup\lab_database_wsl`, and those of the database stack's retired Windows backup task in
`D:\backup\lab_database`. No timer covers the pgAdmin, Grafana and Metabase volumes (IWA-88).

No backup folder on the Windows host is judged by `governance/check_backup_fresh.py` any more: there it reports N/A when `verify.py`
runs it. The transition backups of the members' site's stores are watched by their own Healthchecks checks ("The outside dead-man
switch (Healthchecks.io)", The free plan's limit). The backups of record are judged on ESI (pgBackRest by the hourly `pgdt-warehouse-pitr-check`, restic by `check_backup_fresh.py --restic`);
as `pgdt-svc`:

```bash
systemctl --user list-timers 'pgdt-*'; systemctl --user --failed                  # the three backups' next runs; no failed unit
tail -n 3 ~/pgdt/logs/archive_warehouse.log                                        # the last run's ok: or FAILED: line
```

The timer is `Persistent=true`: a run missed while the account's systemd was down starts when it next runs; linger keeps that
systemd running with no one logged on.

### The script (2026-11-26)

On 2026-11-26 Docker Desktop was down at 02:00: no dump was written, and the Windows task's last result was still 0, because
its action ran `backup.ps1` behind `conhost` and the scheduler recorded conhost's exit code, not the script's.
`db/archive_warehouse.py` replaced `backup.ps1`: the same steps, the same names (`<db>_<yyyyMMdd_HHmmss>.7z`), the same
timeouts and the same retention, with the key and the counts from the same `.env`. **Any failure is exit 1 with one `FAILED:` line saying why**
(Docker unreachable or hung, the container stopped, `pg_dump`, `docker cp`, 7-Zip or its test, a dump or an archive missing or
under `backup.min_bytes`). No 7-Zip or no key is a failure before anything is dumped; there is no unencrypted fallback.
**No plain file is ever left in the backup folder**: the dump and the roles are written only into a private working copy
(`archive_warehouse.private_staging`, the one place the three backups write plain files) and removed whatever happens, a
failed encryption included. Under Linux that copy is a folder of the system's temp folder (`TMPDIR`, else
`/tmp`, on the Linux filesystem), never the backup folder under `/mnt/<drive>`, where chmod has no effect; its mode is read
back and anything but 0700 refuses the run. On Windows it is `<folder>\.staging_<name>\`, restricted to the account by
`icacls`. Its header lists every rule. The folder and the `.env` are the host settings `DT_BACKUP_DIR` and `PGDT_BACKUP_ENV_FILE` (Host
settings, above; `--dir` and `--env-file` name others for one run), so the backup writes into the folder
`governance/check_backup_fresh.py` judges; `BACKUP_DIR` in the `.env` is no longer read. The size floor is
`backup.min_bytes` in `conf/deploy/default.yaml`.

**The roles go into the same archive ([#357](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/357)).** Right after `pg_dump`, the script runs `pg_dumpall --globals-only
--no-role-passwords` in the same container, as the same user, and copies the result out as `<db>_<stamp>.globals.sql`
beside `<db>_<stamp>.dump`; one `7z a` seals both, so every `.7z` holds the dump and the roles it needs (their
memberships and settings, and any tablespace). The file holds no password hash: `--no-role-passwords` leaves the
`PASSWORD` clauses out, and a roles file that carries one anyway, or has no `CREATE ROLE`, is a failure, and the file is
removed before anything is encrypted. A restored host therefore has every role and no role password: each login role
needs `ALTER ROLE ... PASSWORD` from its own secret before it can sign in.

```bash
python db/archive_warehouse.py --check                              # the .env, the key, 7-Zip, the folder, Docker, the container; writes nothing
python db/archive_warehouse.py --log <DT_BACKUP_DIR>/archive_warehouse.log
```

The script runs as it is on Linux, WSL or Windows: `PGDT_BACKUP_ENV_FILE` and `DT_BACKUP_DIR` in that account's host env file (or
`--env-file` and `--dir`) name the paths, 7-Zip comes from PATH (`7z`, `7zz` or `7za`) or `PGDT_SEVEN_ZIP` (on Windows, the 7-Zip
folder under Program Files), and systemd reads its exit code directly, with no wrapper between them.

### The timer

`pgdt-warehouse-backup` runs the script from `~/pgdt/repo` of `pgdt-svc` at 02:00 on `pgdt-db`, through the account's rootless
Docker (`DOCKER_HOST` in the unit), with `--log ~/pgdt/logs/archive_warehouse.log`, at `Nice=10` and the idle I/O class, so the dump
yields to the shared server's other work. The folder (`DT_BACKUP_DIR`) and the key's `.env` (`PGDT_BACKUP_ENV_FILE`) come from the
account's host env file; 7-Zip is `7zz` of `~/.local/bin` (`install_user_env.sh --role svc`). That folder is shared with the Airflow
database backup (`pgdt-airflow-db-backup`, 03:15): the retention and the clearing of a killed run's partial archive go by each
database's own name (the warehouse's, `lab_database_` today and `pgdt_db_` after #1320's rename, read under both while
`PGDT_DB_NAME` is set; `airflow_`), so neither run touches the other's archives, and each has its own log. The
retention is the newest 7 and the newest of each of 12 months, so the folder holds at most 18 warehouse archives after a year. The
plain dump is staged in the system's temp folder (`TMPDIR`, else `/tmp`), never in the backup folder. Its time limit of 30 minutes
ends it before the Airflow database backup's 03:15.

## The lab_database restore drill (2026-11-24)

A backup that has not been restored is a file you hope is a backup. The warehouse's drill of record is pgBackRest's weekly point-in-time restore, the unit `pgdt-restore-drill` ([Point-in-time recovery of the warehouse (pgBackRest)](#point-in-time-recovery-of-the-warehouse-pgbackrest-2026-12-06)): `db/pub/restore_drill.py` restores into a labelled throwaway, checks it and removes it. The small stores have restic's `conf/deploy/restic/drill.sh` on their timers ("restic for the small stores"). A restore of a nightly 7-Zip archive by hand takes the order below.

**The restore order, on any host.** (1) Open the archive: it holds `<db>_<stamp>.dump` and `<db>_<stamp>.globals.sql`.
(2) In a fresh server, run the `.globals.sql` file with `psql` as the superuser, connected to `postgres`; the only error it
may report is that the bootstrap superuser already exists. A `.globals.sql` made before migrate_202612210000 brings back the NDA
tier's NOLOGIN group role, which that migration retires (#728); after the restore, the superuser runs the migration again through
the logged route (`DT_DB_SUPERUSER=1`, `psql -1 -v ON_ERROR_STOP=1 -f` the file) and it removes the role. The file refuses any
server but the warehouse of record, so a drill's throwaway keeps the role and is disposed of with it. (3) `pg_restore` the dump into an empty `lab_database`, keeping
owners. (4) Check that `pg_policies` has the 14 policies of `lab_data.substation_master` (8) and `lab_data.estimation_run`
(6; migrate_072 added one read policy to each for `pgdt_ci_ro`), and that no `pg_restore` error line says `role ... does not exist`. (5) Set each login role's password from its own
secret (`ALTER ROLE ... PASSWORD`, over stdin, never in a file of the repository). An archive written by `backup.ps1` has no
`.globals.sql`; its restore cannot carry the policies or the grants, and the drill reports that rather than calls it a
restore of production. `db/BOOTSTRAP.md` (sections 2 and 4) and `PORTABILITY.md` take a dump and restore it in the same
order. A pgBackRest restore ("Point-in-time recovery of the warehouse (pgBackRest)") is physical: the roles and the policies
come back with the cluster, so it has no roles step, and its drill checks the policies by name. `PGDT_state/platform/drill_wsl.ps1` lives outside this repository and does not do this yet; to
take the same order it must copy the `.globals.sql` in, run it before `pg_restore`, drop `--no-owner`, and fail unless the
policy count is 14 and no error line names a missing role ([#357](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/357)).

```bash
# steps (2) and (3) in a fresh server, from the opened archive's two files
psql -U postgres -d postgres -X -f <db>_<stamp>.globals.sql     # the roles first; the one expected error: the bootstrap superuser exists
createdb -U postgres <db>
pg_restore -U postgres -d <db> -j 4 <db>_<stamp>.dump             # the owners come back with the roles
```

**Attempt 1, full restore (12:16 JST; run 10:35 to 12:17).** The archive (2.37 GB, written 02:06) opened in 33 s (a 2.84 GB dump), the container was ready in 60 s, the dump copied in 106 s. `pg_restore -j 4` ran 98 minutes (5,855 s) and ended with 15 error lines: `COPY` into `flow_measured_tepco_fy2024`, `flow_measured_chubu_fy2024`, `flow_measured_tepco_fy2023` and `flow_measured_kansai_fy2022` failed with `could not extend file ... FileFallocate(): Input/output error`, and the server closed the connection. The throwaway had about 37 GB on disk. Not a valid restore time.

**Attempt 2, partial restore (12:20 to 12:46 JST).** The eight largest partitions of `public_data.flow_measured_*` (tepco fy2024 and fy2023, kansai fy2022 to fy2025, chubu fy2024, tohoku fy2024; 68,487 MB of the 117 GB on the live side, by their total relation size) were left out of the restore with an edited `pg_restore -L` list (1,802 entries, 8 `TABLE DATA` entries commented out). Open 30 s, container 58 s, copy-in 217 s. `pg_restore -j 4 -L` ran 626 s and ended with `server closed the connection unexpectedly` and `a worker process died unexpectedly`; the throwaway had exit code 137 (killed; Docker reported it was not an out-of-memory kill; the shared WSL VM's kernel log, read afterwards, has no OOM-killer line, so **who sent the kill is unknown**, and it was not the kernel OOM killer) with 6.2 GB restored. The VM was under memory pressure at the time of the reading (63 GB, 43.6 GB available, 9.3 GB of 16 GB swap in use, memory "full" pressure about 8% over five minutes). No per-table counts could be taken. This is a failure, not a partial success; not a valid restore time.

**What the two attempts show.** The archive is a real, encrypted dump that `pg_restore` reads for tens of minutes without a format error. The failures are in the data directory: a Docker bind mount on `D:` fails on large writes (once an I/O error on file preallocation, once a killed server), at different sizes and in different tables, so cutting the biggest partitions out does not help. The Windows System log shows no disk error, and `D:` has 3.0 TB free. A named Docker volume would go into Docker's disk image on `C:` (`docker_data.vhdx`, 383 GB; `C:` has 88 GB free and is shared by the services and the runners), which is not allowed for a 117 GB copy.

**The next attempt.** A throwaway whose data directory is on a real ext4 filesystem in its own virtual disk on `D:`, made by `PGDT_state/platform/drill_wsl.ps1` (prepare, start, watch, restore over a socket inside the distribution, undo; nothing downloaded, no host setting changed). It needs no contracts job running on this host, and it is not run while the main checkout is being brought to origin/main. Its record (start and end times, the server settings that differ from the defaults, per-table counts, the memory of the WSL virtual machine at start and at peak) is added to this section when it has run.

**What is left on the host for the project lead to decide** (the Operator deletes none of it): Docker holds 339 local volumes, 319.6 GB, of which 108.9 GB is reclaimable (34%); four of them carry the label `pgdt.throwaway=true` and date from 2026-10-16 (`1eb0fa2c8fe7`, `7bdd46f817a1`, `28ede7b020db`, `f59250cd70bd`), left by earlier rehearsals and not by the drill above, whose container and `D:` folders were removed and re-listed empty. `docker_data.vhdx` is 383 GB on `C:`.

## The publication database backup

`pgdt_pub` is not in the warehouse database's backup (that script names `pgdt-db`). Its own is
`db/pub/archive_pub.py`, run nightly at 02:50 on ESI by the timer `pgdt-prd-pub-backup` of the production account `pgdt-prd`
(`conf/deploy/systemd/prd`), which pings `pgdt-pub-backup-prd` from its unit. Until #468 the members' site
serves the Windows host's `pgdt_pub`, so that store is backed up on the Windows host, at 02:50, by `pgdt-pub-backup-wsl`, a WSL timer of the
transition backups (`conf/deploy/host_tasks.yaml`, wsl_timers), into the WSL account's own folder, pinging `pgdt-pub-backup-wsl`. That
timer retires at #744's retirement of the Windows site ("The outside dead-man switch (Healthchecks.io)", The free plan's limit).

**What is backed up.** One 7-Zip archive per run, `<DT_PUB_BACKUP_DIR>/pgdt_pub_YYYYMMDD_HHMMSS.7z`,
the newest 14 kept. Inside, with file names encrypted (`-mhe=on`): `pgdt_pub_<stamp>.dump`
(`pg_dump -Fc` of the schemas `pub`, `pub_internal`, `metadata` and `tenancy`, the set
`db/pub/restore_check.py` uses), `roles.sql` (a `CREATE ROLE` for each role named in
`db/pub/grants.yml`, no passwords) and `manifest.json` (stamp, container, image, the dump's
size and sha256, the schemas, the roles, and Flyway's history as `version|type|checksum` lines).
It does not hold the warehouse database (today: `lab_database`).

**The key** is `BACKUP_ENCRYPT_PASSWORD` in the `.env` of the lab_database checkout, the same
as the warehouse archives (the file the host setting `PGDT_BACKUP_ENV_FILE` names). It is never printed
or written; there is no unencrypted fallback, so a missing key or a missing 7-Zip is a failed
run with no file left behind. The dump, `roles.sql` and `manifest.json` are written only into the private working copy of
`archive_warehouse.private_staging` (the warehouse backup's rule, above), never into the backup folder under Linux. The archive is written under a temporary name, opened with the
key (`7z t`), and only then renamed, so the freshness check never sees a partial file. The
encryption is the warehouse backup's (`archive_warehouse.encrypt`): the key reaches 7-Zip on its standard input, never on its
command line, which every account of a shared server can read in the process list. It must be printable ASCII, since 7-Zip
decodes a key it reads that way by the console's code page.

**Is it fresh.** Its Healthchecks check, `pgdt-pub-backup-prd` on ESI and `pgdt-pub-backup-wsl` on the Windows host, reports a failed
or missed run ("The outside dead-man switch").

**Check without writing:** `python db/pub/archive_pub.py --check` (Docker, the container,
7-Zip, the key and the folder).

**Restore** (into a fresh container, never over a running `pgdt_pub`):

1. Start a container from the image the manifest names, named `pgdt_pub_restore` (the name must
   begin `pgdt_pub`), with an empty `pgdt_pub` database.
2. Open the archive: `7z x pgdt_pub_<stamp>.7z -o<folder>` and enter the key when asked.
3. Run `roles.sql` in that database, then `pg_restore -U postgres -d pgdt_pub --exit-on-error
   pgdt_pub_<stamp>.dump`. Check the dump's sha256 against `manifest.json` first.
4. Set the role passwords (`ALTER ROLE ... PASSWORD ...`, over stdin, never in a file of the
   repository): `pub_api_ro`, `pub_api_internal`, `pub_log_w`, `pub_log_r`.
5. Check the migrations the restored database records with Flyway, whose history (`metadata.flyway_schema_history`) is their one
   record: `db/flyway/migrate.py --target pub info`, then `validate` ("Migrations through Flyway"), with `PGDT_PUB_MIGRATOR_DSN_FILE`
   naming a DSN for the restored copy and `pgdt_migrator` given a password as in step 4; by hand, `validate` also reports a file
   newer than the archive as pending, which `migrate` applies next. The files up to the baseline (pub_001 to pub_011) are not
   handed to Flyway; `metadata.schema_migrations_before_flyway` keeps the record of when they ran. Migration `migrate_pub_003` is
   not re-applied to a restored copy: later migrations moved tables it names, so it fails there.
`db/pub/restore_check.py` does steps 1 to 5 from a live container into a throwaway (it compares the
migrations and the table privileges with the source) and proves the key numbers; run it after a restore to
the real container's data.

**The drill, and what recovery takes (2026-11-22).** `python db/pub/restore_drill.py` does the restore above
from the newest archive into a throwaway container (`pgdt_pub_drill`: labelled `pgdt.throwaway=true`, no network, no
published port), counts every table against the running `pgdt_pub` and removes what it made, with its anonymous data volume
(`docker rm -v`); an unlabelled container of that name is left alone and the drill stops. It only reads the running database,
and it ends with the whole run's time and the archive's age. On ESI's production account: "Restore drills on ESI". Measured on this
host with the archive of 2026-11-22 (1.74 GB, a 1.76 GB dump, 630,652 rows in 27 tables): opening the archive
4 to 12 s, the container 17 to 23 s, the restore 126 to 234 s, the count 15 s; **162 s end to end on the run
that finished, about 4.5 minutes when the restore ran cold**. Recovery time for the publication database is
therefore minutes of machine time plus the person who starts it; recovery point is the last nightly archive,
up to 24 hours (02:50). The archives and the sealed warehouse copies sit on the host's second disk, D:; the newest publication
archive also leaves the host, encrypted, to the project lead's OneDrive: the WSL off-site copy, kind `pub` ("Off-site copy
(OneDrive)").

The drill compares the copy's Flyway history with the running database's: the copy's must be its start, and a version applied
since the archive is a note. It never reads the manifest's migrations, so an archive of any age stays drillable. It applies no
migration: Flyway does ("Migrations through Flyway"). Only
`--rehearse-handover`, by hand, has Flyway apply them, to the throwaway copy ("Rehearse pgdt_pub's handover").


## The Keycloak backup (2026-11-27)

The members' site keeps its accounts, their password hashes and the realm keys in Keycloak's embedded file store, the
volume of the `lan` identity (`conf/gateway/env/lan.env`). The nightly backup runs on ESI: `db/archive_keycloak.py prd` at 01:45,
by the timer `pgdt-prd-keycloak-backup` of the production account `pgdt-prd` (`conf/deploy/systemd/prd`), with a
time limit of 15 minutes; its newest archive leaves the host with that account's off-site copy, kind `keycloak` ("Off-site copy
(OneDrive)"). The Windows members' site and its `lan` Keycloak stopped on 2026-12-19, and the WSL timer that backed `lan` up nightly
retired on 2026-12-21 ("Host tasks"); its last archives stay in the WSL account's folder, under the retention below. The same program is the backup by hand before a
gateway change (G14, "The gateway's administration"), for any committed identity, and it encrypts and keeps a hand backup the
same way (decision 0053).

**What is backed up.** One encrypted archive per run, `<DT_KEYCLOAK_BACKUP_DIR>\lan-<UTC stamp>.7z`, holding the realm,
clients, groups, users and memberships as JSON through the admin API, `data.tar` of the volume read through a read-only mount
(it holds the password hashes and the realm keys), and `manifest.json` (each file's size and sha256, the counts, the volume
and the bind mounts). The files are first written to a private working copy `.staging_lan-<stamp>`, readable by the
account that runs it only, which is removed whatever happens (`archive_warehouse.private_staging`: on Windows beside the
archive, restricted by `icacls`; under Linux in the system's temp folder with mode 0700, never under the backup folder). The script's header lists every check it makes before it finishes.

**The key and the encryption** are the warehouse backup's (`archive_warehouse.encrypt`): 7-Zip AES with file names encrypted
(`-mhe=on`), the key `BACKUP_ENCRYPT_PASSWORD` from the `.env` the host setting `PGDT_BACKUP_ENV_FILE` names, the archive
written under a temporary name, opened with the key (`7z t`), and only then renamed; the working copy is removed after that.
No 7-Zip or no key is a failure before anything is read from Keycloak: there is no unencrypted fallback. The key reaches 7-Zip
on its standard input, never on its command line, as for the other two backups, and is never printed.

**Retention.** After the new archive is in place, the warehouse backup's rule over the stack's archives: the newest 7, and
the newest of each of the last 12 months; a failing night removes nothing. A backup taken by hand counts as one of them, so
**a pre-change copy that must outlive the week is copied elsewhere**, outside `DT_KEYCLOAK_BACKUP_DIR`, before it rolls off.
The plain `lan-<stamp>\` folders that hand backups left before decision 0053 are neither counted nor removed by the script.

**Alerting.** The ESI unit pings `pgdt-keycloak-backup-prd`: start, then success or `/fail` by its result; the reason is in
`archive_keycloak.log` in `~/pgdt/logs`.

**What it does not do yet.** It signs in to the admin API as the bootstrap admin, and `clients.json` keeps each client's
`secret` field; the service-account version (`keycloak_backup_sa.py` in the state folder) waits for the gateway
administration steps (G2). Staging and the release stacks are not scheduled. The restore drill of a PostgreSQL store's
archive (`db/pub/restore_drill.py --keycloak prd`, "Restore drills on ESI") restores its dump into a throwaway and counts it;
it starts no Keycloak server. A restore of the `lan` file store's archive, or a restore into service, has not been
tried; a restore is a separate, reviewed step.


## Off-site copy (OneDrive)

**The ruling (the project lead, 2026-12-01, gap S4; decision 0054).** The off-site copy of the backups goes to the project lead's
OneDrive (a personal Microsoft account), **encrypted archives only**; it has about 1 TB for backups. No plain file, no extract, no
other service. Since 2026-12-15 OneDrive holds only warehouse archives made after 2026-12-10, so none of its copies holds the
NDA schema `proprietary` (checked on #728). The sealed folder on the Windows host still holds warehouse archives made before
2026-12-10, which hold that schema until retention removes them (#728); a restore of one brings the schema back, so it runs
`pg_restore` with `--exclude-schema=proprietary`.

**What runs.** Three timers run `db/archive_warehouse.py offsite` (the code is `db/archive_offsite.py`; the backups' entry point
takes it, so it adds no runnable script) at 04:00, each for the kinds its host holds, named by `PGDT_OFFSITE_KINDS` in that host's
env file, with rclone, the standard tool for copying to cloud storage. **Each kind has exactly one writer in each remote folder**, so no
run prunes another's copies (a kind not named is neither copied nor pruned):

| timer | kinds (`PGDT_OFFSITE_KINDS`) | runs after |
|---|---|---|
| `pgdt-offsite-backup` of `pgdt-svc` on ESI (`conf/deploy/systemd/svc`; "The data platform on ESI"), from `~/pgdt/repo` with the rclone of `~/.local/bin` | `warehouse,airflow`: the warehouse of record and Airflow's metadata database | that account's Airflow database backup (03:15, a 30-minute limit) |
| `pgdt-prd-offsite-backup` of `pgdt-prd` on ESI (`conf/deploy/systemd/prd`; "Production on ESI"), from `~/pgdt/repo` with the rclone of `~/.local/bin`, into its own `PGDT_OFFSITE_FOLDER`; it pings `pgdt-offsite-backup-prd` | `pub,keycloak`: the production publication database and the production Keycloak | that account's publication backup (02:50, a 3-hour limit) |
| `pgdt-offsite-backup-wsl` of the WSL account (wsl_timers, the transition backups, until #744's retirement of the Windows site), from that account's clone, into its own `PGDT_OFFSITE_FOLDER`; it pings `pgdt-offsite-backup-wsl` | `pub,keycloak`: the Windows host's `pgdt_pub`, and the `lan` Keycloak's last archive, already on the remote (its timer retired on 2026-12-21) | the WSL publication backup (02:50) |

First each run asks rclone what the remote
is, and stops before any upload when rclone is older than 1.67, when the remote is not in the configuration, or when the remote offers no hash
(`rclone backend features`). OneDrive offers QuickXorHash alone, never MD5, so that is what verifies a copy there. A remote with no
hash is refused, not verified by size alone: older copies are deleted once the newest verifies, and a size-only check that passed a
damaged copy would trade good copies for it. Then, for each backup of the kinds `PGDT_OFFSITE_KINDS` names (all four when it is
empty: the warehouse and the Airflow database in `DT_BACKUP_DIR`, the publication database in `DT_PUB_BACKUP_DIR`, the members' site
Keycloak in `DT_KEYCLOAK_BACKUP_DIR`), it takes the newest `*.7z` of that backup's name and:

1. proves it is encrypted from its own header, without the key (`check_backup_fresh.header_encrypted`: the 7z header is encrypted
   with AES, as `-mhe=on` writes it, and its CRCs hold), and refuses it otherwise. A `.dump`, a `.sql`, a log or a partial archive
   is never chosen;
2. reads the remote's free space (`rclone about --json`) and refuses an upload that would leave less than 1 GiB free;
3. uploads it to `<PGDT_OFFSITE_REMOTE>:<PGDT_OFFSITE_FOLDER>/<kind>/` (kind `warehouse`, `airflow`, `pub` or `keycloak`) and
   verifies the copy's size and hash (QuickXorHash on OneDrive) from the remote's own listing against the same hash of the local file
   (`rclone hashsum`); a copy that does not verify is deleted, and nothing else;
4. only then deletes that kind's older copies beyond the newest `PGDT_OFFSITE_KEEP` (3 when empty). A file outside the kind's name
   pattern is never touched.

Every deletion on OneDrive is permanent (`--onedrive-hard-delete`, rclone 1.67 and later), because a file in OneDrive's recycle bin
counts towards the storage used (Microsoft, "What is Microsoft cloud storage?"); an upload over an existing name keeps no old
version (`--onedrive-no-versions`), since OneDrive's versions count against the quota too (rclone's OneDrive page, "Versions"). On a
backend without such a flag the run says that its deletions may land in its trash, and the free-space refusal still holds. An archive already on the remote with the same size and hash is not sent again. A refusal or a
failure of one kind does not stop the others; the run exits 1, naming each kind and step (`pub (encryption)`, `warehouse
(space)`; a refusal before any kind is `the preflight`), and the unit is failed. The ESI units ping `pgdt-offsite-backup-svc` and
`pgdt-offsite-backup-prd` from the unit, a `/fail` without that text. The reason is in
`archive_offsite.log` in `~/pgdt/logs`, and in the unit's journal. The rclone configuration (the remote and its OAuth token) is the
file `PGDT_RCLONE_CONFIG_FILE` names; the program never prints it, and rclone's error text is cut to its last line with the
configuration's values and anything token-like taken out. Under Linux the file must belong to the account that runs the timer and
have mode 0600, or the run stops before rclone is called; rclone rewrites it when it refreshes the token.

**Append-only mode** (#486). `PGDT_OFFSITE_RETENTION` in the host env file names who deletes on the remote. Empty or `client`, the
run deletes as above (steps 3 and 4); every host writing the personal OneDrive stays in this mode. `storage` makes the copy an
append-only copy (`docs/GLOSSARY.md`): steps 1 to 3 run unchanged (the encryption proof, the free-space refusal, the upload and its
verification), but the run builds no rclone command that deletes. Step 4 is skipped and each kind's line ends `retention: by the
storage's policy`; a copy that does not verify is not deleted either: the kind fails by name (`warehouse (verification)`) and the
remote's retention policy expires the bad copy; neither `--onedrive-hard-delete` nor `--onedrive-no-versions` is passed, and
`PGDT_OFFSITE_KEEP` is not read. The free-space refusal still pages, so a remote that fills is never hit. The remote may be a
SharePoint document library: rclone's `onedrive` backend serves it (`drive_type = documentLibrary`), its hash is still QuickXorHash,
and the run checks the backend's type, never the drive type. **Set `storage` only once the remote's retention policy is in place and
verified** (a deleted test file found in the Preservation Hold library; #486, slice 2): on a remote with no such policy, nothing
would ever delete the old archives, and the free-space refusal would be the first sign.

**Room on the OneDrive.** The remote must hold `PGDT_OFFSITE_KEEP` archives of each kind and, during an upload, one more of that kind.
With the sizes above (a warehouse archive about 2.4 GB, a publication one about 1.7 GB, the other two small), one night is about
4.1 GB: the default of 3 holds about 12.3 GB, about 15 GB at the peak of an upload, under 2 % of 1 TB. Each night more kept costs
about 4.1 GB, so a fortnight (`PGDT_OFFSITE_KEEP=14`) is about 60 GB. Were a deletion to land in the recycle bin after all (rclone's
own OneDrive page still says Microsoft offers no permanent delete, beside the option that does it), Microsoft keeps a personal
account's deleted files for 30 days: about 125 GB more at most, still inside 1 TB. The run reads the free space every night, the
project lead's own files included; a night that would not fit is refused and pages, and never fills the OneDrive. A file is at most
250 GiB and a path under 400 characters on OneDrive (rclone's page, "Limitations"); the archives are a few GB, with short names.

**The one-time setup on ESI, by the project lead** (the sign-in to Microsoft is theirs; the token never passes through an agent),
as `pgdt-svc` (`sudo -iu pgdt-svc`, then `export XDG_RUNTIME_DIR=/run/user/$(id -u)`), before the timer's first run at 04:00:

1. rclone 1.76.1, rclone's own release (Ubuntu 24.04's 1.60.1 lacks `--onedrive-hard-delete` and still asks OneDrive personal for
   SHA-1, which Microsoft has been phasing out since July 2023): `install_user_env.sh --role svc` puts it in `~/.local/bin`, checked
   against the SHA-256 pinned for the `.deb` ("The data platform on ESI"). On Windows, the same version for the sign-in in step 2:
   the zip `rclone-v1.76.1-windows-amd64.zip` from `https://downloads.rclone.org/v1.76.1/`, its `Get-FileHash` against that folder's
   `SHA256SUMS` (rclone's documentation recommends the same version on both machines). A OneDrive for Business or SharePoint remote
   needs 1.76 or later from 2027-04-01, when Microsoft retires the pre-authenticated URLs older versions download and upload by
   (rclone's OneDrive page, "Pre-authenticated URLs"); OneDrive personal is not affected.
2. The remote, written straight into the account's own configuration folder (0700), as `~/.config/pgdt/rclone.conf`: the file
   `PGDT_RCLONE_CONFIG_FILE` names (step 3), mode 0600, owned by `pgdt-svc`:

   ```bash
   rclone config --config ~/.config/pgdt/rclone.conf
   ```

   Answer `n` (a new remote), name `onedrive`, storage `onedrive`; leave `client_id` and `client_secret` empty; region `global`
   (Microsoft Cloud Global). Advanced configuration `y`, to narrow the scopes: at `access_scopes` type
   `Files.Read Files.ReadWrite offline_access` (the signed-in user's own files and a refresh token; rclone 1.59 and later), not the
   default, which adds `Files.Read.All`, `Files.ReadWrite.All` (every file the account can reach, shared ones included) and
   `Sites.Read.All` (SharePoint); press Enter at every other advanced question. OneDrive has no scope like Google's `drive.file`
   that rclone can use to see only the files it wrote, so the token reaches the whole of the project lead's own OneDrive. To "Use web
   browser to automatically authenticate" answer `n`: rclone prints a line `rclone authorize "onedrive" "..."` that carries the
   scopes. Run that line in Windows PowerShell with the rclone of step 1, sign in to that Microsoft account in the browser it opens,
   and paste the token it prints back into the prompt on ESI. Then the drive: `onedrive` (OneDrive Personal or Business), the one
   drive found, of type `personal`, `y` that it is right, `y` to keep the remote and `q` to quit. rclone writes the file with mode
   0600; check it with `stat -c '%U %a' ~/.config/pgdt/rclone.conf` (`pgdt-svc 600`), and never open, paste or copy the file
   anywhere else.
3. The settings, in the account's host env file (`~/.config/pgdt/host.env`; `conf/deploy/host.env.template` gives their meaning):
   `PGDT_RCLONE_CONFIG_FILE=` the full path of that file (`readlink -f ~/.config/pgdt/rclone.conf`), `PGDT_OFFSITE_REMOTE=onedrive`,
   `PGDT_OFFSITE_FOLDER=pgdt_offsite`, `PGDT_OFFSITE_KINDS=warehouse,airflow`, and `PGDT_OFFSITE_KEEP=` (empty for 3) after reading
   the room the OneDrive has (`rclone --config ~/.config/pgdt/rclone.conf about onedrive:`; "Room on the OneDrive", above). A kind
   not named is neither copied nor pruned, and its folder setting is not needed. Each kind is copied by one host only.
4. The dry run, which reads the settings, the archives and the OneDrive, and copies, deletes and pings nothing:

   ```bash
   cd ~/pgdt/repo && .venv/bin/python db/archive_warehouse.py offsite --dry-run
   ```

   It prints the remote's line (`the remote onedrive (onedrive): copies verified by size and quickxor; deletions skip its recycle
   bin`), a line per kind (`would copy lab_database_<stamp>.7z (... bytes; ... bytes free)`) and ends with `ok: ... (dry run:
   nothing was copied or deleted)`; a `FAILED:` line says what to fix first. A kind with no archive yet is refused on its own
   (`no archive`): before the account's first night, that line is expected and the other lines are what this step checks.
5. The timer is enabled by `install_user_env.sh --role svc` with the other two backups. To see a run at once,
   `systemctl --user start pgdt-offsite-backup.service`, then `journalctl --user -u pgdt-offsite-backup.service -n 50 --no-pager`.

**Restoring from the OneDrive.** The archives are useless without their key: `BACKUP_ENCRYPT_PASSWORD` (in the `.env` that
`PGDT_BACKUP_ENV_FILE` names) must also be kept where it survives the loss of this host, such as the project lead's password
manager; it never goes to the OneDrive. Then, into an empty folder on the host that restores:

```bash
cfg=~/.config/pgdt/rclone.conf                                                      # pgdt-svc's; or a new `rclone config` with the same Microsoft account
rclone --config "$cfg" lsjson --files-only onedrive:pgdt_offsite/warehouse          # the copies kept; the stamp in the name orders them
rclone --config "$cfg" copyto onedrive:pgdt_offsite/warehouse/lab_database_<stamp>.7z <empty folder>/lab_database_<stamp>.7z
rclone --config "$cfg" hashsum quickxor onedrive:pgdt_offsite/warehouse/lab_database_<stamp>.7z     # the remote's hash
rclone --config "$cfg" hashsum quickxor <empty folder>/lab_database_<stamp>.7z                      # the same
7z t <empty folder>/lab_database_<stamp>.7z                                         # asks for the key; never on the command line here
```

With the configuration lost with the host, the OneDrive web page (or the OneDrive app) still shows the files
(`pgdt_offsite/<kind>/`) to the project lead for download, and a new `rclone config` with the same Microsoft account sees them too.
The archive is then restored as its store's section says: the warehouse by "The lab_database restore drill", the publication
database by "The publication database backup" (Restore), Airflow's metadata database as the warehouse; no restore of a Keycloak
archive has been tried ("The Keycloak backup").

**The off-site restore drill** (#486). An off-site copy counts only once a copy that came back from the remote has been restored. The
unit `pgdt-prd-offsite-drill` of `pgdt-prd` (`conf/deploy/systemd/prd/pgdt-prd-offsite-drill.timer`; the second
Sunday of each month at 06:00, a week after the local drill of "Restore drills on ESI") does it for the two kinds that account copies:

1. `rclone sync` of `<PGDT_OFFSITE_REMOTE>:<PGDT_OFFSITE_FOLDER>/keycloak` and `.../pub`, the archives of the last 3 days
   (`--max-age 3d`), into the unit's cache folder `~/.cache/pgdt-prd-offsite-drill/<kind>` (`CacheDirectory=`; `--delete-excluded`
   keeps nothing older there). rclone checks each download against the remote's own hash (QuickXorHash on OneDrive) and only reads the
   remote, so the drill holds in the append-only mode too. An unset setting stops the unit before rclone runs;
2. `db/pub/restore_drill.py --keycloak prd`, then `db/pub/restore_drill.py`, with that folder as `DT_KEYCLOAK_BACKUP_DIR` and
   `DT_PUB_BACKUP_DIR`: the drills of "Restore drills on ESI", on the downloaded archives, opened with the backups' key.

A night whose copy did not reach the remote leaves the folder empty; the drill finds no archive and the unit fails, which
`systemctl --user --failed` shows. The cache folder keeps the last run's download (about the size of one publication archive) until
the next run replaces it.

**The Lead's first run, as `pgdt-prd`** (`sudo -iu pgdt-prd`, then `export XDG_RUNTIME_DIR=/run/user/$(id -u)`), after the off-site
copy's setup above and one clean night of `pgdt-prd-offsite-backup`:

```bash
cd ~/pgdt/repo && bash orchestration/host/install_user_env.sh --role prd   # writes the unit, disabled
systemctl --user start pgdt-prd-offsite-drill.service                        # the restore test: download, then both drills
journalctl --user -u pgdt-prd-offsite-drill.service -n 80 --no-pager         # each drill ends with a line `clean`, its recovery time and the archive's age
```

Record the run in the table of "Restore drills on ESI" as the drill `off-site`. After a clean run, one pull request adds `[Install]`
with `WantedBy=timers.target` to `pgdt-prd-offsite-drill.timer` of `conf/deploy/systemd/prd`; the next `install_user_env.sh --role prd`
enables it (decision 0079).

**The off-site copy check of pgdt-svc** (#486). The kinds `pgdt-svc` copies, `warehouse` and `airflow`, have no restore drill for
their 7-Zip archives yet (the warehouse's is "The lab_database restore drill", by hand). The unit `pgdt-offsite-check` of `pgdt-svc`
(`conf/deploy/systemd/svc/pgdt-offsite-check.timer`; the second Saturday of each month at 06:00, a week after the
restic drill of the first) proves what the tools prove without new code:

1. `rclone sync` of `<PGDT_OFFSITE_REMOTE>:<PGDT_OFFSITE_FOLDER>/warehouse` and `.../airflow`, the archives of the last 3 days
   (`--max-age 3d`), into `~/.cache/pgdt-offsite-check/<kind>`, exactly as the production drill above: each download checked against
   the remote's own hash, the remote only read (so it holds in the append-only mode), an unset setting stops the unit before rclone runs;
2. `7zz t` of the newest archive of each kind (by the stamp in its name), the key `BACKUP_ENCRYPT_PASSWORD` of the `.env` that
   `PGDT_BACKUP_ENV_FILE` names, read by the backups' own reader (`db/archive_warehouse.py --print-key`), on 7-Zip's standard input,
   never on a command line: every member is decrypted and its CRC checked, the
   test the backup itself runs before it keeps an archive. A kind with no copy of the last 3 days fails the unit with the line
   `<kind>: no copy of the last 3 days came back from the remote`; a key 7-Zip refuses fails it too.

It is not a restore: it proves the copy came back whole and opens with the key, not that `pg_restore` accepts the dump. The cache
folder keeps the last run's download (about one warehouse archive) until the next run replaces it.

**The Lead's first run, as `pgdt-svc`** (`sudo -iu pgdt-svc`, then `export XDG_RUNTIME_DIR=/run/user/$(id -u)`), after one clean night
of `pgdt-offsite-backup`:

```bash
cd ~/pgdt/repo && bash orchestration/host/install_user_env.sh --role svc   # writes the unit, disabled
systemctl --user start pgdt-offsite-check.service                          # download, then 7zz t of each kind's newest copy
journalctl --user -u pgdt-offsite-check.service -n 60 --no-pager           # each kind's 7-Zip test ends `Everything is Ok`
```

Then the restore test of one downloaded copy, by hand, as "The lab_database restore drill" does it, from the archive in
`~/.cache/pgdt-offsite-check/airflow` (the small one) into a labelled throwaway, never over the running database; record both runs in
the table of "Restore drills on ESI" as the drill `off-site svc`. After a clean run, one pull request adds `[Install]` with
`WantedBy=timers.target` to `pgdt-offsite-check.timer` of `conf/deploy/systemd/svc`; the next deploy enables it (decision 0079).

## Contracts that check database state are not run for a pull request (2026-11-04)

In CI, for a pull request (`GITHUB_EVENT_NAME=pull_request`), `check_contracts.py` cuts C1, C33 and C34 (`contract_scope.STATE_CONTRACTS`); `--skip-state` does the same by hand.
They check what the database holds and read nothing from the repository's code except the judgement modules `flow_year.py` and `hold_rows.py`, which have their own unit tests
(`test_flow_year.py`, `test_hold_rows.py`, run by the unit job on every pull request). A code pull request does not write the database, so it cannot change their answer.
They run in full wherever the database can have changed: `verify.py` (after a write, and in the slots) and the nightly check.
**The nightly check of the warehouse of record is the Airflow DAG `pgdt_verify`** on `pgdt-svc`, 05:00 JST (`orchestration/dags/pgdt_verify.py`), on the clone at the deployed release tag: every contract in full, `golden.py --check`, `verify.py --no-contracts`, and last a ping of the Healthchecks check `pgdt-verify`, sent only when every task before it passed, so a red or a missed night is a missing ping. The database job of `gates.yml` is not a nightly check: it runs on request only (`workflow_dispatch`; #656), and gives `--skip-state` on a push run by the same rule, applied to what the push brought (`contract_scope.change_base`, the push's previous head); a push with no previous head lists nothing and runs them. `verify.py` sets `PGDT_CONTRACTS_FULL=1`, which wins over a `GITHUB_EVENT_NAME` inherited from a shell.
A pull request that changes a state contract itself (the runner, the cut, `dt/db/`, or a module a state section imports, found in its source: `state_inputs()`) runs them, and so does one whose change cannot be listed. The unit job runs the unit tests. No pull request compares `docs/key_numbers.json` with the database, since the database job runs on request only: the generator's own `dt/publish/gen_key_numbers.py --check` does, in `pgdt_verify` (`verify.py` stage 2) every night and in a manual run of the database job, and a pull request that changes the file needs the reviewer's approval (its `claims` class in `governance/policies/guarded_paths.yaml`). A cut contract is still counted, so C27 holds, and its line says "database state, not run on a pull request".
Measured on 2026-11-04 on this host: the contracts step of a pull request took 293 s in one process (it was 1,132 s in CI, 1,579 s here under load).
Their own reads, measured on 2026-12-03 on this host against the development warehouse: C1 203 s, C33 87 s, C34 6 s, with results equal to the reads they made before. What is left is two scans of every row: the estimation input read once for C1, C33 and C34 (`docs/DATA_CONTRACT.md` §5.2), and C33's flagged rows. C2 and C30, which read the measured flows too, are dbt tests (`dbt/tests/contracts/c02_*.sql`, `c30_*.sql`), run beside the contracts by `pgdt_verify`'s `dbt_contracts` and by the database job of `gates.yml`; C30 reads the rows with a secondary voltage through the view `canonical.v_flow_secondary_voltage` (migrate_085).

## The tests that read labelled data (#1230, #1482)

C1, C33 and C34 read the answer-key membership, the years and rules it is declared under, the holds and the flag on the measured rows. Their dbt form,
run by a read-only test identity and never the transform role, is the tests of `dbt/tests/label_contracts/` (its README maps each to its predicates),
tagged `label_tests` and enabled for the targets `verify_read` and `ci_read` alone. **The nightly `pgdt_verify` runs them** in its task
`dbt_label_contracts` (30-minute limit), beside `check_contracts`; a failed test fails the task and the night:

```bash
dbt test --target verify_read --select tag:label_tests   # pgdt_verify's dbt_label_contracts, on the warehouse of record
dbt test --target ci_read --select tag:label_tests       # by hand, on the development copy
```

`verify_read` logs in to the warehouse of record as the nightly test identity `pgdt_verify_ro` ("The nightly test identity (pgdt_verify_ro)"), with
the password file the release step makes (`PGDT_VERIFY_RO_PASSWORD_FILE`), and sets the role `pgdt_read`; the guard (`dbt/macros/guards.sql`) holds it
to `dbt test` inside `pgdt_verify`, as `pgdt_read`, read only, on the server with the warehouse's pinned `system_identifier`. `ci_read` logs in as
`pgdt_ci_ro` with the connection of the `ci` target and the same role, held to the development copy. `pgdt_read` reads `validation` and `public_data`
(migrate_072, 078) and alone the view `canonical.v_flow_measured_device` (migrate_202612162300); `pgdt_transform` and its logins hold nothing on it,
and no other target has these tests, so neither the production `dbt build` nor `pgdt_verify`'s `dbt_contracts` runs them.
A red `dbt_label_contracts` with `password authentication failed` or a pg_hba.conf refusal is the login, not the data: the release step's line for
`pgdt_verify_ro` says whether its password was set and its probe passed.
**Only the nightly path is on.** The database job of `gates.yml` has no `ci_read` step, so nothing runs these tests on the development copy after a
write. Until it has one, C1, C33 and C34 stay in `governance/check_contracts.py` as well, run as the section above says, after a write by `verify.py`
too; they leave the runner only in the change that adds that step.

## The database watchdog

`governance/watchdog.py` runs every 10 minutes from the scheduled task
`PGDT_DatabaseWatchdog`, which runs whether or not anyone is logged on (IWA-96). It
checks that the warehouse accepts connections (a stopped Docker engine fails this too)
and that no service port is open to any address. The warehouse backup has its own
check, `pgdt-warehouse-backup-svc` (next section).

It reports through the outside dead-man switch (next section), as every other
job does: each of its two checks has its own Healthchecks check
(`pgdt-watchdog-databases`, `-exposure`), and every run
sends each one a success ping, or a `/fail` ping whose body is the reason in the
watchdog's own words (`pgdt-db (port 5432) is not accepting connections (pg_isready.exe exit 2)`).
A program's output and error messages stay in the local log. Healthchecks alerts
on a `/fail`, on the recovery, and on silence: no ping within 10 minutes plus 20
minutes of grace means the watchdog itself is down. Where the alert goes is
declared with the check in code ("The outside dead-man switch", Alert routing). Every run appends a line to
`D:\backup\watchdog\watchdog.log`, with each ping's result. It never restarts
anything.

```bash
python governance/watchdog.py --dry-run   # one run; prints what it would send, sends and writes nothing
```

The task is declared in `conf/deploy/host_tasks.yaml` as `PGDT_DatabaseWatchdog`
(every 10 minutes, the operator account, S4U, so it runs with no session and
stores no password; it must be the account Docker Desktop runs under, or it
cannot reach the engine's pipe). Setting it up, once: create the two checks and
their ping URL files ("Applying the checks", in the next section), set `DT_WATCHDOG_DIR` (without it every run stops before checking
anything), then register the task with what
`governance/host_tasks.py render PGDT_DatabaseWatchdog` prints ("Host tasks"),
in an elevated shell, and run `compare`. The task's account needs
`PGDT_STATE_DIR`, where the URL files are; a run that finds no URL file logs
`no url file` for that ping and exits non-zero. A new check stays quiet on
Healthchecks until its first ping, so the checks can be created before the task
is registered.

## The outside dead-man switch (Healthchecks.io)

Healthchecks.io (free tier) runs outside this host. Each check expects a ping
within its period and emails the project lead when none comes within the period
plus its grace time, or at once when a ping says `/fail`. Silence is the alarm, so
a host that is down cannot hide it. The checks are monitors as code, Terraform
resources of the Healthchecks.io provider in `infra/terraform/healthchecks`: the map
`local.checks` in its `main.tf` names each one by its file key. A check's period is the
interval of the task or timer that pings it, as `conf/deploy/host_tasks.yaml`
and the unit files declare it and `GET /v1/checks` reads it;
`tests/unit/test_healthchecks_terraform.py` fails when a check's `timeout` differs, so a moved
trigger and its timeout change in one pull request. The grace is two periods and at
most an hour, unless the job may run longer (the table's second column). A scheduled
Airflow DAG is judged by the store's `pgdt-airflow` rules, not by a ping
("Observability on ESI (decision 0058)", "Airflow's DAGs"; decision 0086).

**Alert routing is declared with the check.** Every check of `local.checks` sets
`channels` to the project's e-mail integration, which the data source
`healthchecksio_channel` (kind `email`) looks up, so an apply that adopts or
creates a check attaches its channel too, and a channel detached on the account is
put back by the next apply. `tests/unit/test_healthchecks_terraform.py` fails when a
check has no `channels` or a `lifecycle` block ignores them. A check held on the account
by hand, outside `local.checks`, gets its channel by hand when it is created. Why: on
2026-12-21, 13 of the 14 checks had no channel, and `pgdt-verify` and
`pgdt-check-results` had been silent for 17 days with nobody told (`docs/incidents.md`).

| Check | Pinged by | Period, grace | A ping means |
|---|---|---|---|
| `pgdt-alerting-svc` | `pgdt-svc`'s Alertmanager, delivering the always-firing alert `PgdtWatchdog` (`conf/observability/rules.yaml`) through its receiver `healthchecks-deadman` (`conf/observability/alertmanager.yml`): a webhook POST to the ping URL in `alerting-svc.url` of `PGDT_HEALTHCHECKS_DIR`, repeated every 5 minutes and never sent as resolved | 300 s, 600 s (the route's `repeat_interval`) | the store evaluated its rules and sent the alert, and Alertmanager routed it and delivered a webhook out of the host. This is the one view of the alerting path from outside it: every other alarm of a service, the members' site's among them, is an alert of the store ("Observability on ESI (decision 0058)"), which cannot report its own host down. It does not cover the issue receiver `pgdt-alert-github`, which the Watchdog never reaches |
| `pgdt-retention` | the ping wrapper of `PGDT_Retention` (03:40), until pgdt-ops `retention.py` runs `liveness_ping.py retention` itself | 1 day, 1 h | the job finished |
| `pgdt-warehouse-backup-svc`, `pgdt-airflow-db-backup-svc`, `pgdt-offsite-backup-svc` | the units of the systemd user timers `pgdt-warehouse-backup` (02:00), `pgdt-airflow-db-backup` (03:15) and `pgdt-offsite-backup` (04:00) of the ESI account `pgdt-svc`: `liveness_ping.py <key> start` (`ExecStartPre`), then success or `fail` by `$SERVICE_RESULT` (`ExecStopPost`) | 1 day, 1 h (the off-site copy 3.5 h) | the backup of record (the warehouse, Airflow's metadata database, the off-site copy of the kinds `warehouse` and `airflow`) began and ended clean; a `/fail` carries no reason, which is in its log in `~/pgdt/logs`. The URL files are a hand copy ("The record upgrade, as `pgdt-svc`") |
| `pgdt-warehouse-pitr-check-svc` | the same, from `pgdt-warehouse-pitr-check` (hourly at :20) of `pgdt-svc` | 1 hour, 2 h | `pgbackrest check` and the freshness judge (`check_backup_fresh.py --pgbackrest`) passed: the newest backup is at most 26 h old, the newest full at most 8 days, and WAL archiving works. It carries the outcome of the full, diff and incr backups, which have no check of their own, so a failed or missing backup of any type shows here. While the full backup runs, the unit skips `pgbackrest check` (one journal line) and stays green |
| `pgdt-restore-drill-svc` | the same, from `pgdt-restore-drill` (Sunday 06:00) | 7 days, 14 h (past the unit's 12-hour limit) | the weekly point-in-time restore began and ended clean, with the development database's dump; the journal has the RTO, the RPO and the dump's line |
| `pgdt-keycloak-backup-prd`, `pgdt-pub-backup-prd`, `pgdt-offsite-backup-prd` | the units of the systemd user timers `pgdt-prd-keycloak-backup` (01:45), `pgdt-prd-pub-backup` (02:50) and `pgdt-prd-offsite-backup` (04:00) of the production account `pgdt-prd`: start, then success or `fail` by `$SERVICE_RESULT`, as the `-svc` units | 1 day, 1 h (the publication backup and the off-site copy 3.5 h, past their units' 3-hour limit) | the production Keycloak's backup, the backup of `pgdt_pub_prd`, or the off-site copy of the kinds `pub` and `keycloak`, began and ended clean; a `/fail` carries no reason, which is in `archive_keycloak.log` or `archive_offsite.log` in `~/pgdt/logs`, or the publication backup's journal. Until `pgdt-prd` has its remote (#468), its off-site copy stops at its preflight. The URL files are in `pgdt-prd`'s `PGDT_HEALTHCHECKS_DIR`. `pgdt-offsite-backup-prd` is created when the `-wsl` checks of the transition backups are deleted (The free plan's limit, below) |
| `pgdt-pub-backup-wsl`, `pgdt-offsite-backup-wsl` (held by hand, outside `local.checks`) | the WSL timers of the transition backups (`conf/deploy/host_tasks.yaml` wsl_timers): the publication backup's unit (start, then success or `fail` by `$SERVICE_RESULT`) and `archive_warehouse.py offsite --healthcheck` | 1 day, as set on the account | the Windows host's `pgdt_pub`, the store the members' site serves until #468, was backed up, or the newest archives copied off-site, clean. They retire at #744's retirement of the Windows site (The free plan's limit, below) |
| `pgdt-check-results-prd` | the unit of the systemd user timer `pgdt-prd-check-results` (04:30) of the production account `pgdt-prd`: start, then success or `fail` by `$SERVICE_RESULT`, as the `-svc` units | 1 day, 1 h | the restore check of `pgdt_pub_prd` passed, and its rows and every file of the landing folder are in its `metadata.check_result` ("Production on ESI", "Check results"); the URL file is in `pgdt-prd`'s `PGDT_HEALTHCHECKS_DIR` |
| `pgdt-watchdog-databases`, `-exposure` | `governance/watchdog.py`, from `PGDT_DatabaseWatchdog` (declared in `host_tasks.yaml`, registered since 2026-11-27; "The database watchdog") | 600 s, 1,200 s | that check of the watchdog found nothing; a `/fail` ping carries what it found |

Adding a check to `local.checks` does not add the ping line to the job; until the job
has it, its check stays silent and alerts.

**Applying the checks** (the project lead, by hand: decision 0088 keeps this configuration out of CI). The state lives in the
HCP Terraform workspace `pgdt-healthchecks` ("GitHub settings as code (Terraform)", "The state in HCP Terraform") and holds the ping
URLs. Its execution mode is Local, so the plan and the apply run in the Lead's shell, from the main checkout on the host whose state
folder takes the URL files, with the HCP Terraform token and the Healthchecks project's read-write API key from the Lead's secret store
(neither is ever written to a file):

```bash
export TF_CLOUD_ORGANIZATION=...           # the HCP Terraform organization, as the repository variable of the same name
export TF_TOKEN_app_terraform_io=...       # the HCP Terraform token (TF_API_TOKEN of the environment terraform-apply)
export TF_VAR_healthchecks_api_key=...     # the Healthchecks project's read-write API key
terraform -chdir=infra/terraform/healthchecks init        # the first time, commit the .terraform.lock.hcl it writes
terraform -chdir=infra/terraform/healthchecks validate
terraform -chdir=infra/terraform/healthchecks plan        # read it: no check may be destroyed (prevent_destroy refuses it)
terraform -chdir=infra/terraform/healthchecks apply
# the URL files: one healthchecks_<key>.url per check, mode 0600, in the state folder; nothing is printed
( umask 077; terraform -chdir=infra/terraform/healthchecks output -json ping_urls \
  | jq -r 'to_entries[] | "\(.key) \(.value)"' \
  | while read -r key url; do printf '%s\n' "$url" > "$PGDT_STATE_DIR/secrets/healthchecks_$key.url"; done )
```

**The first apply adopts the checks the account holds.** Their UUIDs are not in the
repository (a ping URL holds its check's UUID), so `imports.tf` imports each check
named in `var.existing_check_ids`. Before the first `plan`, the Lead reads each
check's UUID from the Healthchecks dashboard (the check's details page, or the API's
`GET /api/v3/checks/`) and gives them for that shell only, by file key, for example
`export TF_VAR_existing_check_ids='{"warehouse-backup-svc":"<uuid>","retention":"<uuid>"}'` with every check
that exists. The plan must then say `will be imported` for each of them and
`will be created` only for a check the account does not hold yet (a `-prd` check,
below). After the first apply the state holds them:
unset the variable, and a second `plan` shows no change. A check's ping URL in the
output may have another form than a URL file written earlier (the UUID form rather
than the slug form); both ping the same check, so rewriting the files is safe.

The production account `pgdt-prd` has no state folder either. After each apply
that creates one of its checks, the Lead copies its URL file (`keycloak-backup-prd`,
`pub-backup-prd`, `offsite-backup-prd`, `check-results-prd`), as `<key>.url` with
mode 0600, into the folder its `PGDT_HEALTHCHECKS_DIR` names, as for `pgdt-svc`
("The record upgrade, as `pgdt-svc`"). Until a file is there, its unit logs
`no url file` and runs on.

**The free plan's limit.** The account is on Healthchecks' free plan, 20 checks,
and the project spends nothing extra. `local.checks` declares 13 (a unit test holds the
count, and it with the two `-wsl` checks within 20). The pgBackRest backups
are monitored by their outcome, not each run: `pgdt-warehouse-pitr-check-svc`
alone covers the full, diff and incr backups. **Retired checks**: the WSL timers'
`pgdt-warehouse-backup-wsl` and `pgdt-host-liveness` (`t0`), and the seal task's
`pgdt-seal-backups`, which retired with the Windows exit (#744): the frozen Windows
warehouse is not the record, and ESI's pgBackRest and restic repositories are the
backups of record. The four availability checks `pgdt-members-site`, `pgdt-members-api`,
`pgdt-docker-engine` and `pgdt-pub-database` retired with `orchestration/availability_ping.py`
(#1117): the blackbox exporter probes the members' site, and its alerts go through Alertmanager.
`pgdt-verify` and `pgdt-check-results` retired with the pings of the DAGs `pgdt_verify` and `pgdt_check_results` (#1349):
the store's `pgdt-airflow` rules judge every scheduled DAG. A ping with a name `liveness_ping.py` does not know is answered `failed` and sends nothing.
**The transition backups' checks, kept while they guard the serving site**: `pgdt-pub-backup-wsl`
and `pgdt-offsite-backup-wsl` are outside `local.checks` but
still pinged (`liveness_ping.WSL_UNTIL_EXIT`): their WSL timers (`wsl_timers`) are
enabled and back up the members' site's `pgdt_pub` on the Windows
host, and deleting a check a live backup of the serving site pings would hide that
backup's failure. **The serving site is watched at every point**: these checks stay
until #744's retirement of the Windows site (stopped since 2026-12-19), and the `-prd` checks watch ESI's site. `pgdt-keycloak-backup-wsl`
retired on 2026-12-21 with its timer, the Windows site and its Keycloak having stopped ("Host tasks").

**The count.** Once step 2 below is done, the account holds the 13 of `local.checks` less one, and the two
`-wsl` checks: 14 of 20. The one left out until the transition backups retire is
`pgdt-offsite-backup-prd`: it cannot go green before #468 gives `pgdt-prd` its remote,
and until then the Lead reads `pgdt-prd-offsite-backup`'s result on
the host instead (`systemctl --user --failed` as `pgdt-prd`). Nothing in
`infra/terraform/healthchecks` deletes a check (`prevent_destroy` guards them), so the
Lead deletes by hand in Healthchecks, **before** each apply:

1. **Now (#744).** Delete `pgdt-host-liveness` and `pgdt-seal-backups`, and
   `pgdt-warehouse-backup-wsl` and the paused `pgdt-frozen-exposure` if they remain
   (no state holds them: the workspace `pgdt-healthchecks` is empty until the first apply). Keep the `-wsl` checks. Then, in
   the same shell, `export TF_VAR_deferred_checks='["offsite-backup-prd"]'` before
   `plan` and `apply` ("Applying the checks"): the variable `deferred_checks` leaves that
   key out of the plan (its address stays `healthchecksio_check.this["offsite-backup-prd"]`,
   and it is in no state yet, so `prevent_destroy` has nothing to refuse); the plan creates
   the other `-prd` checks the account does not hold yet and destroys nothing. Copy each
   new URL file into `pgdt-prd`'s `PGDT_HEALTHCHECKS_DIR`.
2. **The blackbox exporter (#1117), in this order, so the serving site is watched at
   every point.** First accept the exporter and the dead-man ("Observability on ESI
   (decision 0058)", "The members' site's probe"). Then unregister the Windows task
   (`Unregister-ScheduledTask -TaskName PGDT_LivenessPing`, which `compare` lists as
   `live only` until then), delete `pgdt-members-site`, `pgdt-members-api`,
   `pgdt-docker-engine` and `pgdt-pub-database` in Healthchecks (no state holds them),
   remove their four `healthchecks_*.url` files, and run `plan` and `apply` with
   `TF_VAR_deferred_checks` as in step 1: the plan creates `pgdt-alerting-svc` and destroys nothing.
   Copy `alerting-svc.url` (mode 0600) into the folder `pgdt-svc`'s `PGDT_HEALTHCHECKS_DIR`
   names. Alertmanager reads it at each send, so the next `PgdtWatchdog` delivery (within
   5 minutes) is the check's first ping; no restart is needed.
3. **At #744's retirement of the Windows site** (the transition backups' retire
   condition; `docs/runbook/members_site_cutover.md`, The transition backups): disable the two WSL
   timers, delete `pgdt-pub-backup-wsl` and
   `pgdt-offsite-backup-wsl`, run `plan` and `apply` again with `TF_VAR_deferred_checks`
   unset (the account then holds 13 of 20), copy `offsite-backup-prd.url` into `pgdt-prd`'s
   `PGDT_HEALTHCHECKS_DIR`, and merge the pull request that deletes `wsl_timers` and
   `WSL_UNTIL_EXIT`.

**Why one check stays for the alerting path (#1117).** On 2026-11-26 Docker Desktop
stopped before 02:00, and the members' site, staging and both databases were down for
about 10 hours with no alert: the only ping proved that the host ran. The blackbox
exporter now sees a down site within 5 minutes and Alertmanager opens an issue; but the
store, the router and the exporter all run on ESI, so a down ESI host, or a store that has
stopped, can raise nothing. `pgdt-alerting-svc` is that one outside view, by the
kube-prometheus Watchdog pattern: an alert that always fires is delivered to it, so a ping
proves rule evaluation, the store's sending, Alertmanager's routing and a webhook out of the
host, not only that the two answer `/-/ready`. Silence for 15 minutes alarms from
Healthchecks, as every check here does. The issue receiver `pgdt-alert-github` and GitHub
are watched too: a webhook delivery that fails while any alert fires raises
`PgdtAlertDeliveryFailing`, whose `inhibit_rules` entry in `alertmanager.yml` withholds the
Watchdog, so this check's e-mail can also mean that no issue was opened. Look next at
`alertmanager_notifications_failed_total` in the store (by `integration`), then at
`journalctl --user -u pgdt-alert-github` (a refused token in `PGDT_ALERT_GITHUB_TOKEN_FILE`,
or GitHub unreachable). The limit: while no alert fires, nothing is sent, so a broken receiver
is found by the next alert, within about 25 minutes of that alert's first attempt.

## When Docker will not start

```powershell
powershell -ExecutionPolicy Bypass -File governance\safe_start_docker.ps1
```

It runs the four steps of `docs/runbook/docker_socket_recovery.md`, then shows
that the engine and the warehouse answer. It changes nothing when they already
do, and stops without touching a working engine when only the warehouse is down. It refuses (exit 3) before stopping
anything when `PGDT_DB_CONTAINER_NAME` does not resolve or names a container docker does not know.
**Never choose "Reset to factory defaults"** in Docker Desktop: it deletes every
Docker volume on the host, the warehouse's included.

## Published ports of the development containers (2026-11-06)

A published port is a door on every address of the host unless it names one. Docker's `5432:5432` means all addresses, IPv4 and IPv6. The host has a campus address, so each door is also behind a Windows firewall rule; the rule is the second layer, the bind is the first. `governance/check_exposure.py` checks the firewall layer.

| Container | Port today | Intended bind | Firewall rule (inbound, enabled) | Defined in |
|---|---|---|---|---|
| `pgdt-db` | 5432 | `127.0.0.1:5432` | allow from the IIS network range (`PGDT_MEMBERS_SITE_RANGE`) and from the tailnet (100.64.0.0/10) | `docker-compose.yml` |
| the pgAdmin container | 5050 | `127.0.0.1:5050` | allow from the IIS network range and the tailnet | not in the repository |
| the Grafana container | 4000 | `127.0.0.1:4000` | allow from the IIS network range and the tailnet | not in the repository |
| the Metabase container | 3000 | `127.0.0.1:3000` | allow from the IIS network range and the tailnet | not in the repository |

`pgdt-db` has published on `127.0.0.1:5432` only since 2026-11-23 11:04 JST: it was recreated from `docker-compose.yml` (the line from [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281)), the external volume `pgdt-db-data` kept, and its line left `governance/published_all_addresses_debt.txt`. The two firewall rules for 5432 stay for a week and then go the way of the other rules. The three tools below are recreated from `C:\srv\lab_database\docker-compose.tools.yml`, a file outside the repository that only the `lab-db` account and Administrators can write. They bind to `127.0.0.1`, so the ledger is empty.

What was checked before choosing loopback (all read-only, or on a throwaway container):

- A container on another Docker network reaches a loopback-bound host port through `host.docker.internal`; WSL (`Ubuntu-24.04`) reaches it at `127.0.0.1`; WSL does **not** reach it at the NAT gateway address (`172.24.144.1`). Airflow's tasks use `docker exec` with `DT_DB_CONTAINER=pgdt-db` and an empty `DT_DSN`, not the published port, so they are not affected; the agents' `DT_DSN` and dbt use `localhost:5432`, which stays valid.
- `pg_stat_activity` on `pgdt-db` showed no TCP client at the time of the check.
- **The firewall rules for 5432, 5050, 3000 and 4000 were written to let the LAN and the tailnet in.** Someone may use pgAdmin, Metabase, Grafana or a SQL client over those paths. The logs of the three applications show no other client address in the last 14 days, but Metabase and pgAdmin do not log client addresses reliably, and the containers restarted on 2026-11-05, so absence in the logs is not proof of no use. A loopback bind removes that access; if anyone needs it, bind that port to the campus address, where a ruling opens it, instead of `0.0.0.0` (PGDT does not use the tailnet), and keep the matching firewall rule.

**Recreating a container is a separate, announced step.** The bind changes only when the container is recreated, which stops it. For `pgdt-db` that is a stop of a database with a 15-minute stop grace period (`stop_grace_period` in the compose file): `docker compose up -d db` recreates it on the same external volume; never `docker compose down -v`. For the three applications, the recreate needs their original `docker run` flags, which are not in the repository; take them from `docker inspect` first and keep the same named volumes.

## Lineage on ESI (Marquez)

Marquez, the OpenLineage backend of decisions 0049 and 0082, runs on the data platform account `pgdt-svc` (#1319, #1543) as three user
units of `conf/deploy/host_tasks.yaml` (`svc_host_services`, lineage, declared `enabled: true`), each a container on the Docker network
`pgdt-lineage`, its image pinned by tag and digest in the unit and pulled by its first start when missing (`--pull missing`):

| unit | what | reached at |
|---|---|---|
| `pgdt-marquez-db.service` | `pgdt_marquez_db`, PostgreSQL 16 (MLflow's backend store image), the role and database `marquez`, the volume `pgdt_marquez_data` | the network only, as `marquez-db` |
| `pgdt-marquez.service` | `pgdt-marquez`, the Marquez API with `orchestration/lineage/marquez.yml` | `127.0.0.1:15000` (events and the API), `127.0.0.1:15001` (`/healthcheck`) |
| `pgdt-marquez-web.service` | `pgdt-marquez-web`, the Marquez UI | `127.0.0.1:13000` |

Marquez has no sign-in, so every port is on the loopback (`tests/unit/test_install_user_env.py` checks it); on a shared server a loopback
port is open to every account of the server. Airflow on the same account sends its events to `127.0.0.1:15000`: its unit sets
`PGDT_LINEAGE=on`, which wins over any `PGDT_LINEAGE` line of `host.env` (`conf/deploy/host.env.template`). The one secret is `db.password`
(one line, the role `marquez`) in the folder the host setting `PGDT_LINEAGE_SECRETS_DIR` names, else `~/.config/pgdt/lineage` (mode 0700,
the file 0600, outside every repository): the database's password file, and read into the API's environment, never onto a command line.
Owner: Control Plane.

**The deploy does this.** Each deploy's `install_user_env.sh --role svc` (`promote.yml`, job `deploy`) converges the account to git:
- it makes `db.password` once (`openssl rand -hex 24`, never printed or overwritten), only while neither the file nor the volume
  `pgdt_marquez_data` exists; a volume without the file is `not done` and the deploy fails, because a new password would lock the API out
  of its database: put the old file back;
- it writes the three units and enables and starts them (`systemctl --user enable --now`, from `host_tasks.py render --enabled svc`); the
  database's start makes its volume (`docker volume create`), and each first start pulls its pinned image;
- then the deploy restarts Airflow, which reads `PGDT_LINEAGE=on` from its unit.

A unit that does not start is `not done` with its `journalctl --user -u <unit>` line, and the deploy fails.

**Retention.** None: Marquez keeps every job, run, dataset version and lineage event. Its own retention job (`dbRetention` in
`marquez.yml`) is left out, because what it deletes cannot be restored; it is turned on only with the project lead's recorded approval of a
retention period.

**Backup and alert.** Marquez's database is the restic kind `lineage` (`conf/deploy/restic/profiles.yaml`; "restic for the small stores"):
the timer `pgdt-lineage-restic` streams `pg_dump -Fc` of `pgdt_marquez_db` into the account's restic repository daily at 04:15, under the
repository's forget policy, and is written disabled until the Lead's first run by hand. The metrics store scrapes Marquez's Prometheus
text at `127.0.0.1:15001/metrics` (the job `marquez` of `conf/observability/prometheus.yml`), so `PgdtTargetDown` pages when Marquez stops
answering for 10 minutes. Cost: one scrape a minute; harm it guards against: lineage lost in silence; owner: the platform role; it goes with Marquez.

**Read after the first such deploy, changing nothing**: the scrape job `marquez` is up (`PgdtTargetDown` clear) and a `pgdt_*` DAG run
appears in Marquez (`curl -fsS http://127.0.0.1:15000/api/v1/namespaces`). The backup's first run stays the Lead's, by hand, as
`pgdt-svc` (`XDG_RUNTIME_DIR` and `DOCKER_HOST` set as in "restic for the small stores"):

```bash
cd ~/pgdt/repo && ~/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml --name lineage backup   # the first run by hand
.venv/bin/python governance/check_backup_fresh.py --restic lineage                                         # exit 0: a fresh snapshot
```

After that first run ended clean, one pull request adds `[Install]` with `WantedBy=timers.target` to `pgdt-lineage-restic.timer` of
`conf/deploy/systemd/svc`; the next deploy enables it (decision 0079).

Then, on the Windows host, `docker compose -p pgdt_lineage stop`: its volume stays (never `down -v`; removing it is a one-way door for the
project lead, after ESI has held 30 days of events).

**Opening the UI.** From a machine with SSH to the server: `ssh -L 13000:127.0.0.1:13000 pgdt-svc@<server>`, then `http://127.0.0.1:13000`.

**Tracing a table or a model.**

What reaches Marquez: every task run of a DAG that calls `pgdt_pins.enable(dag)` (the loaders, `pgdt_dbt`, `pgdt_pipeline`,
`estimate_run`, `scenario_run`, `pgdt_check_results`, `pgdt_verify`), with the warehouse (or, for `scenario_run`, publication database) tables its script reads and writes as inputs and
outputs (Airflow assets, `orchestration/pgdt_loaders.py`: `asset_name`, `asset_uri`, `SCRIPTS`) and the run facet `pgdt_code_version`, the
clone's commit and the repository (`orchestration/pgdt_pins.py`). A warehouse table is the dataset `<database>.<schema>.<table>` in the
namespace `postgres://pgdt-db`, whoever names it: `orchestration/lineage/openlineage.yml` resolves the loaders' `pgdt-db:5432` and dbt's
`127.0.0.1:15432` to that one namespace, and `<database>` is dbt's `DBT_DBNAME`.

- A table or a model, back to the loader and its source: `curl -fsS "http://127.0.0.1:15000/api/v1/lineage?nodeId=dataset:postgres://pgdt-db:<database>.<schema>.<table>&depth=6"`
  returns the job that wrote it (a script task, or a dbt model's own job: `pgdt_dbt.dbt_build` runs dbt through dbt-ol, which reads the
  same client configuration as `OPENLINEAGE_CONFIG`, names its jobs in `OPENLINEAGE_NAMESPACE` and gives each the task run as its parent),
  that job's runs and the datasets it read, and their
  writers in turn, up to the loader task (`pgdt_load_<family>.<loader>`) and its source; raise `depth` to go further up. A run's code
  version is its `pgdt_code_version` facet: `curl -fsS http://127.0.0.1:15000/api/v1/jobs/runs/<run id>/facets?type=run`.
- A model version: its MLflow run's tags `mlflow.source.git.commit` (the code version) and `openlineage_run_id`, then
  `curl -fsS http://127.0.0.1:15000/api/v1/jobs/runs/<openlineage_run_id>` for the Airflow task run that made it (`estimate_run.plan`, or
  `pgdt_pipeline.estimate`) and its inputs, the model's contracted inputs (`dbt_prod.substation_load_*`); its `pgdt_code_version` facet's
  commit equals the MLflow tag. Each input's own lineage is the first query above.
- A scenario result, back to the published build it was screened on: a table of the publication database is the dataset
  `pgdt_pub.<schema>.<table>` in the namespace `postgres://pgdt_pub:5432` (the same `asset_name` and `asset_uri`, with the database `pgdt_pub`).
  `curl -fsS "http://127.0.0.1:15000/api/v1/lineage?nodeId=dataset:postgres://pgdt_pub:5432:pgdt_pub.scenario.scenario_result_kpi&depth=6"`
  returns `scenario_run.serve`, whose dbt build on the lake target appended it, and serve's inputs, the Iceberg tables `scenario.scenario_result_kpi`
  and `scenario.scenario_result_hourly`; their writer, `scenario_run.succeed`, closes the run, and upstream of it `scenario_run.run_area` read the
  published build's `pub.station_series`, `pub.station` and `metadata.build_info` (`pddt_scenarios.pub_source`). Only `succeed` and
  `base_case_headroom` record an event of an Iceberg asset, so an event still means a whole run. If the Iceberg tables do not appear as
  datasets, the OpenLineage provider has no converter for `iceberg://`, and the trace stops at serve.

## Patching the platform's components (2026-11-06)

What runs, and who watches it. The pins are the means: a container image is pinned by digest and a Python or npm dependency by the lock file, so a patch is always a reviewed change to a pin, never a silent update.

| Component | Where it is pinned | Who reads its security advisories |
|---|---|---|
| Keycloak, Caddy, the Keycloak Postgres image | `conf/gateway/compose.yaml` (digests) | Control Plane |
| PostgreSQL and PostGIS (`pgdt-db`, `pgdt_pub`) | the image tag in `docker-compose.yml`, built from `db/Dockerfile` | Platform |
| Python packages (engine, API, tools) | `requirements_lock.txt` | Platform |
| npm packages (front end) | `web/package-lock.json` | Product engineer |
| Airflow, Marquez | `orchestration/wsl/`, `orchestration/lineage/`, `conf/deploy/host_tasks.yaml` | Control Plane |

**Cadence.** A fix for a vulnerability that is being exploited, or that reaches the gateway or the API from outside, is read within two working days of its publication and applied within seven. Everything else is gathered into one review each month, on the first working day: read the advisories of the table's components, and raise the pins that carry a security fix. A pin that is raised is tested like any change and merges on the required checks. If a fix cannot be applied in time, the reason and the date to look again are written in the pull request or ticket for that component.

**How it is done today.** By reading each project's published advisories (Keycloak's security advisories, Caddy's and PostgreSQL's release and security pages, GitHub's advisories for the lock files). The lock files are watched by GitHub itself: Dependabot alerts raise an advisory against a locked package, Dependabot opens the update pull requests (`.github/dependabot.yml`), and dependency review fails a pull request that adds a package with a vulnerability of high severity or above or a licence outside its allow list (`.github/workflows/supply_chain.yml`). Secret scanning with push protection refuses a secret at push time. Each image's software bill of materials and vulnerability scan are made by the image build (`build_images.yml`, below). The cadence above is a proposal that the project lead can change.

## The gateway's administration (2026-11-06)

Keycloak's bootstrap admin is meant to be temporary, so nothing here depends on it once the steps below are done. **Merging the change that introduced this section stops `invite.sh` on every stack until `admin_setup.py` has run there** (it now signs in as the service account, which does not exist yet); the same holds for the backup script from the version that signs in the same way. Three pieces, each on every running stack (the LAN stack and the dry run; the tailnet stack is stopped, as PGDT does not use the tailnet):

- **A service account, the client `pgdt-ops` in the master realm.** `invite.sh` and the backup script sign in as it, with a secret read from a file. It holds only these roles of the `pgdt` realm: `manage-users`, `view-users`, `query-users`, `query-groups`, `view-realm`, `view-clients`, `query-clients`. It lives in master because master's token endpoint is not routed by Caddy (`/auth/realms/master/...` answers 404 through the origin, which `check_gateway.py` asks for). A client in the `pgdt` realm would put a `client_credentials` endpoint on the public origin, and a leaked secret with `manage-users` could add itself to `audience-internal`.
- **The secret file**, one per stack, outside the repository (for example `PGDT_state\secrets\keycloak\<stack>.ops-secret`). Owner-only. Nobody reads, prints or copies it: not an agent, not the Operator. The scripts read it by path (`KEYCLOAK_OPS_SECRET_FILE` for `invite.sh`) and hand it over on standard input, never as an argument. The backup script of 2026-11-06 (sha256 690054a0...) does not yet drop the `secret` field from `clients.json`, and signs in with the bootstrap admin. A new version does both, and it is a **precondition of step 4**: until the Lead has read it and given its sha256, no backup is taken after the client exists. With it, the secret is still inside `data.tar` and `keycloak.dump`, which are inside the encrypted archive (decision 0053).
- **One named administrator** in master, signing in with a password and OTP, on the console at `http://127.0.0.1:<KEYCLOAK_ADMIN_PORT>/auth/admin/master/console/`. That port is published on the loopback address only (compose has no default and no wildcard; `preflight.py --admin` refuses a missing or clashing port) and `KC_HOSTNAME_ADMIN` points the console's links at it. Caddy still has no route to the console or the master realm. Use a different port for each stack. `KEYCLOAK_ADMIN_PORT` is required by every `docker compose` call on the gateway project, `down`, `ps`, `logs` and `exec` included (compose reads the whole file; there is deliberately no default, since a default is a decision about where a listener goes). Set it in the environment you use for the gateway, or those commands fail with the message that names it. From another machine, reach it with an SSH tunnel to the host, not a firewall rule.

### Setting a stack up (the project lead runs this; no agent does)

Recreating Keycloak's container to publish the port, creating the client and creating the admin are separate steps, each under the Lead's GO by sha256 after reading them. A backup comes first (`python db/archive_keycloak.py <stack>`, G14; with `--check` it runs only the preflight and writes nothing), even though the members' site is also backed up every night ("The Keycloak backup").

1. With the stack's env files as for `release_up.sh <env> up` (the committed identity file names `KEYCLOAK_ADMIN_PORT`), recreate the Keycloak container (`docker compose -f compose.yaml up -d keycloak`; never `down -v`).
2. From `conf/gateway/`: `python admin_setup.py --secret-file <path outside the repository> --admin-user <name>`. It asks for the new administrator's password at a hidden prompt, twice. It prints no secret. It refuses to overwrite a secret file, and removes what it made if a step fails, so it can be run again.
3. Sign in to the console on the loopback port with that user and enrol OTP when asked (the account has the required action). Check that the Keycloak events or the session list show the sign-in.
4. Check the service account: set `KEYCLOAK_OPS_SECRET_FILE` and run `invite.sh` once for a throwaway address. Then take a backup with the **new** `keycloak_backup.py` (the one that signs in as `pgdt-ops` and drops `secret` from `clients.json`; its sha256 read by the Lead first). Do not use the old one after step 2: it would write the client secret into `clients.json`. Both sign in as `pgdt-ops`.
5. Only then, delete the bootstrap admin in the master realm's user list, in the console. `KEYCLOAK_ADMIN_PASSWORD` stays in the environment because compose requires it to rebuild an empty stack; after this step it is not a live credential.

### If something goes wrong

- **The console redirects to the public origin or shows a blank page:** `KC_HOSTNAME_ADMIN` or the port is wrong for that stack; compare with the compose file and the port in the address bar. Nothing is exposed by this, since Caddy answers 404 for the public path.
- **`invite.sh` says the service account login was not accepted:** the secret file is for another stack, or the client was deleted. Do not print the file. Run `admin_setup.py` again with a new `--secret-file` path after removing the client in the console.
- **The named admin's OTP device is lost:** the bootstrap admin may already be gone. Stop Keycloak's container only with the Lead's GO, and recover from the backup of that stack; do not start a second admin by guessing. Keep the bootstrap admin until OTP has worked once on that stack.
- **To rotate the secret:** delete the client in the console, remove the secret file, run `admin_setup.py` again for a new secret (and a new named admin name or delete the old one first).

### The UI inner loop's sign-in client (staging only)

The front end's dev server runs on `http://127.0.0.1:18950` against staging's API. The realm's `pgdt-web` allows the stack's own callback only, so staging has a second public client, `pgdt-web-dev` (code + PKCE S256, no implicit or password flow, the same `pgdt-api` audience mapper), defined in `conf/gateway/realm-pgdt.staging.json`. That file is a partial import that no compose file mounts: the `lan` identity imports `realm-pgdt.json` alone and holds no localhost address (`tests/unit/test_gateway_staging_client.py` fails otherwise).

Because the realm import runs only on an empty store, the Lead applies the client to the running staging Keycloak once after the merge, as the staging account on its host:

```bash
sops exec-env --same-process ~/.config/pgdt/staging.sops.env 'PYTHONPATH=conf/gateway python -c "import sys, staging_client; sys.exit(staging_client.main(sys.argv[1:]))" staging --check'   # reports only
sops exec-env --same-process ~/.config/pgdt/staging.sops.env 'PYTHONPATH=conf/gateway python -c "import sys, staging_client; sys.exit(staging_client.main(sys.argv[1:]))" staging'
```

It reads the admin pair from the decrypted environment, passes it to the container by name, prints no secret, refuses any identity but `staging`, and skips a client that exists, so a second run changes nothing. Then sign in from the dev server and check that the staging API accepts the token.

### The gateway's rate limits (#1131)

The proxy limits requests per client before they reach the API (OWASP API4; glossary, "rate limit"). The `rate_limit` directive of caddy-ratelimit is built into the web image (`conf/gateway/Dockerfile.web`) and configured in `conf/gateway/Caddyfile`. A request over a zone's limit gets 429 with `Retry-After` and never reaches the API. Each zone counts a sliding window:

| zone | requests | key | default |
|---|---|---|---|
| `api_public` | the two public documents (`GET /api/v1/copy`, `/api/v1/key-numbers`) | client address | 300 a minute |
| `api_read` | every authenticated `/api` request | verified token subject (`sub`, else `azp`) | 600 a minute |
| `api_write` | `POST`, `PUT`, `PATCH`, `DELETE` under `/api/v1/scenarios` (the write routes of #1123; none exist yet) | verified token subject | 30 a minute, counted in `api_read` as well |

The subject comes only from a token that caddy-jwt has verified against the `pgdt` realm's keys (signature, expiry, audience `pgdt-api`). A forged token therefore gets a 401 and cannot pick a subject of its own to escape a limit. The API still validates every token itself.

**Where the defaults live.** The Caddyfile carries each zone's default (`{$GATEWAY_RATE_<ZONE>_WINDOW:<default>}`, `_EVENTS` likewise), so the image starts with its limits whatever runs it. The two compose files repeat the defaults, and `tests/unit/test_gateway_config.py` holds them equal to the Caddyfile's. The ESI units (`pgdt-stg-web`, `pgdt-prd-web`) pass none of these settings, so they run the defaults. A setting that is set to an empty string makes the Caddyfile fail to adapt.

**Why these defaults** (env settings `GATEWAY_RATE_<ZONE>_WINDOW` and `_EVENTS` in `env.template`; on a compose stack, change them in the stack's secrets file and recreate `caddy`):
- `api_public` admits the latency sample of "Service levels" (100 requests in a row from one address) and the one-minute availability probe with room to spare.
- Docker's port forwarding can show the proxy one address for many clients (rootless Docker does so by default), and then this zone caps all anonymous traffic together. That is why the authenticated zones are keyed by subject, not by address.
- `api_read` allows ten requests a second, kept up for a whole minute, per member: far above a person using the map, but low enough to stop a runaway script.
- `api_write` is twenty times stricter, because a scenario write starts work on the server.

**When a member reports 429**, the response's `Retry-After` says when to try again. If real use hits a limit, raise that zone's `_EVENTS` in the secrets file and recreate the proxy. Write down the reason in the change that raises the default.

**Not yet measured.** The module can export Prometheus counters (`caddy_rate_limit_declined_requests_total` and others), but nothing collects them. They need Caddy's `metrics` option, a listener that `pgdt-prometheus` can reach (the proxy publishes only 8443), and a decision about their per-key label, which holds subjects and client addresses. That is a follow-up. So is an alert on refusals, because the alert set has no rule of that kind to copy.

## Service levels (2026-11-24)

Three objectives for the members' site and the APIs behind it. Each says what is measured, by what, and how much failure the month may hold (the error budget). They are
set from what this host does today, measured on 2026-11-24, not from what a larger platform would promise. The platform runs on one host in one user's session; the budget
below is sized for that and is revised when it changes.

| # | Objective | Measured by | Target over a rolling 30 days | Error budget |
|---|---|---|---|---|
| 1 | **Availability.** The members' site (8443) serves its login page and `GET /api/v1/copy` with status 200. | The probe below, every deploy and every promotion; between them the blackbox exporter every minute (the store's job `blackbox-members`): the members' site's `/healthz`, the API's `GET /api/v1/copy` and the login page through the site, as `probe_success`, recorded as `pgdt:members_site_availability:ratio_30d` (`conf/observability/rules.yaml`). | 99.0% of 10-minute intervals | 7.2 hours |
| 2 | **Latency.** `GET /api/v1/copy` through the gateway (the cheapest call that goes browser, gateway, API, database). | The metrics store: `pgdt:members_api_latency_good:ratio_30d` (`conf/observability/rules.yaml`), the good-request ratio of production's requests answered within 250 ms over 30 days, from the API's own request duration, so the gateway's time is not counted. The latency sample below still runs at every deploy and every promotion, through the gateway. | p95 at most 250 ms | 5% of requests slower than 250 ms by definition of a p95 |
| 3 | **Data freshness.** Every night a new archive of `lab_database` (the warehouse of record) and of `pgdt_pub_prd` (the served publication database) is written, whole and encrypted. This bounds how much published data a restore can lose. | Two Healthchecks checks, one per backup: `warehouse-backup-svc` (the ESI timer `pgdt-warehouse-backup`, `db/archive_warehouse.py`) and `pub-backup-prd` (the timer `pgdt-prd-pub-backup`, `db/pub/archive_pub.py`). Each unit pings success only when its writer's own judge passed on the new archive (`check_backup_fresh.assess_files`: encrypted, not shrunken) and `/fail` otherwise; a check is down on a `/fail` or when no success arrives within its period plus grace (`infra/terraform/healthchecks/main.tf`). `tests/unit/test_runbook_slo.py` holds this cell to those files. | Both checks up 99.0% of the time | 7.2 hours |

**Measured on 2026-11-24, 100 requests each, from the host.** `GET /api/v1/copy` through the gateway: members' site (8443, by its LAN address) p50 36 ms, p95 61 ms, max 224 ms,
100 of 100 answered 200; staging (18443) p50 31 ms, p95 134 ms, max 217 ms, 100 of 100. The APIs' own `/healthz`: api_lan (8001) p95 5 ms, api_demo (8010) p95 9 ms, 100 of 100. The target of
250 ms is about four times the measured p95 of the members' site, so a genuine slowdown shows and an ordinary spike does not.

**What each objective is based on, and what is not measured yet.**

- *Availability* has a one-minute probe, the Prometheus blackbox exporter of `pgdt-svc`, whose failure for 5 minutes pages through Alertmanager
  (`PgdtMembersSiteDown`; "Observability on ESI (decision 0058)"). It sees the gateway's proxy (`/healthz` on 8443, which the proxy answers itself; a 200 says the
  engine, the proxy and its web files are up) and the API through the gateway (`GET /api/v1/copy`, the API path of the probe below, which reads `pgdt_pub`), so a
  stopped engine or `pgdt_pub` shows as a failed API probe. An interval is good when every probe in it answered 200, as the old five-minute probe's checks were up
  only between successes, so the target and the budget are unchanged. The continuous probe asks the sign-in page too (Keycloak, the path the probe below asks at
  deploys and promotions; `members-login`), so a stopped Keycloak pages; the gateway keeps no access log. The budget is counted from the three
  probes and from the alerts for the causes that took the site down before: the engine or a database down (September 2026: 32 hours when a Windows Update restart signed in
  the wrong account, 13 hours when Docker Desktop's engine stopped; 2026-11-26: about 10 hours when Docker Desktop stopped before 02:00, with no alert). **One such event is
  more than four times the whole 30-day budget**, which is the honest size of the risk of a single host and is what the objective is there to show.
- *Latency* is measured continuously by the metrics store as a good-request ratio: of production's requests over 30 days, without `/healthz`
  and `/v1/export/*`, the share answered within 250 ms (`pgdt:members_api_latency_good:ratio_30d`). A p95 of at most 250 ms is the same
  statement as a share of at least 0.95. It is timed at the API, so the gateway's time is not in it; the sample below, through the gateway,
  covers that at every deploy and promotion. The figure fills once production's agent collector runs ("Observability on ESI", the
  production API's metrics).
- *Freshness* is measured by the two backup checks' state on Healthchecks, and the budget is counted from their down time (each check's flips in the Healthchecks API). No
  script measures it on a schedule: the watchdog does not run `governance/check_backup_fresh.py`, `verify.py` runs it only when a person runs `verify.py`, and on Linux it is
  not applicable there unless `PGDT_PITR_CONTAINER` is set. The hourly pgBackRest check (`warehouse-pitr-check-svc`), which would read the warehouse's age continuously, is
  written disabled. It is the age of the backups, which bounds the recovery point (up to 24 hours, 02:00 for `lab_database` and 02:50 for `pgdt_pub_prd`),
  not the age of the figures a member reads. The age of the last publication run as the member sees it is not an objective yet: it needs the API to report it.

**How each objective alerts** (`conf/observability/rules.yaml`, the SRE Workbook's multi-window, multi-burn-rate alerts; each alert's section of
`docs/runbook/alerts.md`). Objective 1 pages when a probe fails for 5 minutes (`PgdtMembersSiteDown`) and, on the production API's 5xx ratio against its budget of
0.01, pages on a fast burn (`PgdtMembersApiErrorBudgetFastBurn`) and opens a ticket on a slow one (`PgdtMembersApiErrorBudgetSlowBurn`). Objective 2 does the same
on the share of requests slower than 250 ms against its budget of 0.05 (`PgdtMembersApiLatencyBudgetFastBurn`, `PgdtMembersApiLatencyBudgetSlowBurn`).

**The probe and the sample** (read-only; the address is the members' site on the LAN; use `https://localhost:18443` with `--resolve localhost:18443:127.0.0.1` for staging):

```bash
SITE=$(python -I dt/paths.py PGDT_MEMBERS_SITE_ADDRESS)   # the members' site address (Host settings)
# availability: both answer 200
curl -sk -o /dev/null -w "%{http_code}\n" "https://$SITE:8443/api/v1/copy"
curl -sk -o /dev/null -w "%{http_code}\n" "https://$SITE:8443/auth/realms/pgdt/protocol/openid-connect/auth?client_id=pgdt-web"
# latency: 100 requests, then read p50 and p95 of the second column
for i in $(seq 1 100); do curl -sk -o /dev/null -w "%{http_code} %{time_total}\n" "https://$SITE:8443/api/v1/copy"; done
```

**When the budget is spent.** If an objective has used its budget in a rolling 30 days, the Lead promotes nothing to 8443 except a change that repairs it, until the 30 days
count again under the budget. The Operator says so in the Lead session when an incident takes more than a quarter of a budget, and writes the postmortem
(`docs/postmortem_template.md`). Targets are changed in this section by a pull request that says what was measured, never to hide a missed month.

## Staging (2026-12-23)

Staging runs on the ESI server under the account `pgdt-stg` ("Staging on ESI"): one release, each image pinned by digest, on
127.0.0.1:18443 of the server, reached through SSH port forwarding. A merge does not deploy it: every push to main publishes its images
to GHCR once (next section), and the Lead serves a commit's images there with `staging_deploy.py images --api <ref> --web <ref>`, each
digest's build provenance verified before it is pulled, or a release with `staging_deploy.py bundle`. The deploy log on that account
(`~/pgdt/staging/deploys.jsonl`) says what staging serves; `staging_deploy.py show` prints it. A promotion does not read it: the
deployment gate of a grid promotion is the commit's GHCR publish record ("Promoting to the members' site"). The Windows host runs no
staging stack and no PGDT runner ("Runner labels").

## Images are built once per merge (2026-11-25)

Every push to main builds `pgdt-api`, `pgdt-web` and the substation load engine's `pgdt-substation-load` from that commit, once, on a GitHub-hosted runner, and pushes them to GHCR tagged by the commit (the `publish` job of `.github/workflows/build_images.yml`, `conf/deploy/image_digests.py`; decision 0051, slices 2 and 7; #497). Each image carries the commit in its labels (`org.opencontainers.image.revision` and `.source`) and is named from then on by its content digest. The job writes the record `image-digests.json` (the commit, and for each image its repository, its digest and the reference `<repository>@<digest>`) and keeps it as the run artifact `image-digests` for 90 days. That record is the deployment gate: a grid promotion promotes only the digests it names ("Promoting to the members' site"), and staging and production on ESI pull those digests from GHCR. Nothing is built on the Windows host, which runs no runner.

- The build inputs beyond the checkout: `python conf/deploy/image_digests.py prepare --glyphs <folder> [--github-output <file>]` makes dbt's environment when missing, the dataset definitions `dbt/target/datasets.json` that `pgdt-api` copies and the glyph folder `pgdt-web` takes as the build context `glyphs`, and prints `datasets=` and `glyphs=` lines (appended to the file when given). It needs no Docker and no record folder; the `publish` job calls it.
- The supply chain (the `publish` job): `pgdt-api`, `pgdt-web` and `pgdt-substation-load` (built from `packages/substation-load/`, #1101; its digest is the job output `engine-digest` and the record's `pgdt-substation-load` entry, which `python -m dt model-registry register --image-digest` takes). Each pushed digest has a build provenance attestation and an SPDX JSON SBOM (anchore/sbom-action) with its own SBOM attestation (actions/attest), stored with the repository and pushed beside the image only when the repository variable `PGDT_SBOM_PUSH_TO_REGISTRY` is `true`. grype's findings for each SBOM (anchore/scan-action, with the promotion's configuration: `grype-config`'s file, `only-fixed`, cutoff `critical`) report only: a scan that cannot be made leaves the job green and the digest record already written, and a new advisory never reddens main. The job summary counts the critical findings with a fix per image. The SBOMs and the findings are the run artifact `image-supply-chain` (90 days). Check an SBOM: `gh attestation verify oci://ghcr.io/zetrach-solution/pgdt-api@<digest> --repo Zetrach-Solution/power-demand-digital-twin --predicate-type https://spdx.dev/Document/v2.3`.
- The release gate is the promotion (#1414): `promote.yml`'s plan job, for a grid promotion, verifies the build provenance of the `pgdt-api` and `pgdt-web` GHCR digests (`gh attestation verify`, signed by `build_images.yml` on main) before anything is pulled, then scans each with the current database (`anchore/scan-action`, `only-fixed`, cutoff `critical`) and refuses a critical finding with a fix before any approval is asked for. Its summary counts the critical findings with a fix per image (jq over grype's JSON), and the findings are the run artifact `promotion-findings`.
- Accepted risks (`.grype.yaml`, #1317): grype's own ignore rules, read by every scan (the publish job's and the promotion's `anchore/scan-action` read `grype-config`'s file through `config`). A finding a rule covers moves to `ignoredMatches` in the findings and no gate counts it; `only-fixed: true` leaves out a finding no upgrade can remove, so the counts are those with a fix. The promotion's scan (#1414) reads `python conf/deploy/image_digests.py grype-config --out <file> [--summary <file>]`: the file without the rules whose date has passed (each named in the summary), so an expired acceptance stops ignoring by itself at the next promotion; a rule without a date is refused. Each rule is an accepted risk of the project lead: it names the `vulnerability`, `package.name` and `package.version`, and a `reason` of the form `accepted until YYYY-MM-DD (#NNNN): <why>`, at most 92 days ahead. `tests/unit/test_grype_accepted_risks.py` turns the nightly full suite red once a date has passed, which opens the main-red incident. A rule is deleted, never extended, when its finding is gone; a new or longer acceptance is an ask of the project lead through the Lead session.
- A stack pins each image by digest: `PGDT_API_IMAGE`, `PGDT_WEB_IMAGE` and `PGDT_PUBDB_IMAGE` win over `PGDT_IMAGE_TAG` in every compose file of `conf/gateway/`, and `env_check.py` refuses a pin that is not `<its image>@sha256:<64 hex>`. On ESI, `staging_deploy.py` writes the pins into the account's served file ("Staging on ESI").
- The host records of the retired Windows build (`<commit>.json` in the folder `PGDT_IMAGE_RECORDS` names; `python conf/deploy/image_digests.py show`, `pin` and `keep`) are no longer written. `build_bundle.py --from-record` reads them for a commit that build made, and pgdt-ops retention keeps every digest `keep` lists; both stop reading them with #744 slice 6.

## Changelog fragments (2026-12-11)

**Writing a fragment.** A pull request that changes `data-platform` or `grid` records its change as a changelog fragment, never as a line under `## [Unreleased]` of `docs/changelog/<product>.md` (decision 0072). The file is `changelog.d/<product>/<issue>.<type>.md`, the type one of `added`, `changed`, `deprecated`, `removed`, `fixed` and `security`; towncrier adds `.1`, `.2` when the issue already has one. Make it with `.venv/bin/towncrier create --config changelog.d/<product>/towncrier.toml <issue>.<type>.md --content "..."`, or write the file by hand. Its text is one bullet's, without the leading `- `, in the house style of the released entries: a bold lead sentence, then the issue and the decision in parentheses, then plain sentences; lines after the first are not indented (towncrier indents them). `.venv/bin/towncrier build --draft --version next --config changelog.d/<product>/towncrier.toml` shows the pending entry and writes nothing; it needs `--version` because the products are not Python packages. The `estimate` changelog still takes its entries under `[Unreleased]` until slice 2 of #772.

**Building a release entry.** In the release's last pull request, `.venv/bin/towncrier build --config changelog.d/<product>/towncrier.toml --version X.Y.Z --yes` writes the entry under the marker `<!-- towncrier release notes start -->`, newest first, with the heading `## [<product>-X.Y.Z] - <date>` that `conf/deploy/promote.py` looks for, and `git rm`s the fragments it used. Then replace the line `<summary: ...>` under the heading with the entry's summary: what a user sees differently, the baseline, the scope and the numbers (decision 0026 point 5), and check the sections read as one entry.

**The fixed sentence.** While contract C42 is PENDING, each `data-platform` and `grid` entry carries the sentence that the mesh-to-substation allocation is unchanged. It comes from the template `changelog.d/release_entry.md.j2`, under the summary line; never type it. It leaves the template in the pull request that ends C42's PENDING state (`dt/foundation/area_allocation.py`, `PENDING_ENDS`).

## Incident issues (2026-12-11)

A run of `gates`, `full unit suite` or `build images` on main that a push started (or, for the full suite, its nightly schedule) and that ends red (failure, timed out, or failed to start) opens one GitHub issue labelled `incident/main-red`, titled `Red on main: <workflow name>`, with the run's URL, the head commit, the failed jobs and the last 30 lines of the failed log; while that issue is open, a further red run of the same workflow adds a comment to it instead. The next green push or nightly run of that workflow closes it, with a comment naming the green commit. A cancelled or skipped run, and a manual dispatch, change nothing. A new incident issue is the agent queue's work (decision 0078; issue #577): the agents App opens it with `agent:ready` and a Task section (make the workflow green; a broken test is fixed, never skipped), so the agent dispatcher starts an agent job on it under `AGENT_JOB_MAX_RUNNING`; a comment on an open incident does not queue it again. Should the App's token not be made, the issue is opened with the job's own token, unqueued, and says so. The workflow is `.github/workflows/incident_main_red.yml` (`workflow_run`, GitHub-hosted, its token limited to `issues: write`, `contents: read` and `actions: read`, and the agents App's token, from the environment `agent-job`, to issues on a red run; issues #747 and #577). Apache DevLake reads the label as its DORA incident source (`orchestration/devlake/dora.yml`, `dora.incidents`): change failure rate, and time to restore as the issue's closed time minus its created time. Decision 0066, item 8, records that an earlier RUNBOOK named this workflow before it was committed; it is committed from issue #747.

### A red production check (decision 0076)

Every production check that Healthchecks holds down (a `/fail` ping, or no ping within its grace) opens one GitHub issue labelled `incident/alert`, titled with the check's name: every check of `local.checks` in `infra/terraform/healthchecks/main.tf` and every check held on the account by hand, but `pgdt-alerting-svc`. That one is the dead-man of this same path (`PgdtWatchdog`); its silence is what the store cannot report, so Healthchecks' own e-mail stays its channel. The metrics store of pgdt-svc reads every check's state from Healthchecks' Prometheus endpoint (`hc_check_up`; Healthchecks stays the check's one pinger), and the group `pgdt-incidents` of `conf/observability/rules.yaml` fires, generic over the check's name:

- `PgdtCheckDown` (`ticket`) for a check that is down, and `PgdtPitrCheckDown` (`page`) for `pgdt-warehouse-pitr-check-svc` alone: WAL archiving and the backup of the only irreplaceable store, whose recovery point grows every hour it is red;
- `PgdtCheckGone` (`ticket`) for a check the store read and has not read for 30 minutes (deleted, renamed, or its scrape broken); it resolves when the check is read again, or a day after its last reading;
- `PgdtChecksUnseen` (`ticket`) when the store has read no check at all for 30 minutes (the scrape file missing or its key refused); `PgdtCheckGone` stays quiet then, so a broken scrape is one issue, not one per check.

The `team` is `grid` for a check of the production account (its name ends `-prd`), `data-platform` for the rest. Alertmanager (`conf/observability/alertmanager.yml`) routes each alert, as every other alert of the store, to the incident issue receiver, `alertmanager-github-receiver` ("Alert handling"). While the issue is open a repeat makes no second issue; when the check is up again the issue is closed. **The runbook step of an issue is the check's description** (`desc` in `main.tf`, shown on Healthchecks): it names the unit's journal, the log file or the Airflow task logs that hold the reason. Healthchecks' own e-mail stays.

| unit | listens on | runs | memory |
|---|---|---|---|
| `pgdt-alert-github.service` | nothing published: port 9393 on the Docker network `pgdt-alerts` only | the image `PGDT_ALERT_GITHUB_IMAGE`, the token file `PGDT_ALERT_GITHUB_TOKEN_FILE` mounted read-only | `MemoryMax=128M` |
| `pgdt-alertmanager.service` | `127.0.0.1:19093`, behind the metrics store's login; no cluster listener | the image `PGDT_ALERTMANAGER_IMAGE`, `conf/observability/alertmanager.yml`, state in the volume `pgdt-alertmanager-data` | `MemoryMax=128M` |

**Setup**, as `pgdt-svc`, once the metrics store runs ("Observability on ESI (decision 0058)"). The Lead places the credentials:

1. A fine-grained GitHub token, this repository alone, `Issues: read and write` and nothing else, into a file outside every git repository (`install -m 600 /dev/null ~/.config/pgdt/secrets/alert_github_token`, then the token, one line). Create the label `incident/alert` on the repository.
2. Healthchecks' read-only API key of the project: `install -m 600 ~/pgdt/repo/conf/observability/healthchecks.scrape.template.yml ~/.config/pgdt/prometheus/healthchecks.scrape.yml`, then the project's id and that key in place of the two placeholders.
3. Pull both images and pin them by digest in the host env file: `PGDT_ALERTMANAGER_IMAGE=quay.io/prometheus/alertmanager@sha256:...`, `PGDT_ALERT_GITHUB_IMAGE=<the receiver's image>@sha256:...`, and `PGDT_ALERT_GITHUB_TOKEN_FILE=<the token file>`. Alertmanager must be 0.26 or later (the dead-man receiver's `url_file`), and `PGDT_HEALTHCHECKS_DIR` must name the account's URL folder, which the router mounts read-only ("The outside dead-man switch").
4. `bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc` (the units written, and the active store reloaded, so it reads the scrape file of step 2), then `systemctl --user enable --now pgdt-alert-github.service pgdt-alertmanager.service`.

**Accept it** on the development host first, as a dry run: `ss -ltn` shows only `127.0.0.1:19093` new; `hc_check_up{job="healthchecks"}` has a series per check; a forced red of `pgdt-retention` (a `/fail` ping by hand) opens one `incident/alert` issue titled `[ticket] PgdtCheckDown on pgdt-retention` within the hour; a second `/fail` before it is up again opens no second issue; a success ping closes it. Record the result in the pull request's thread.

**Moving from the label `incident/data-check`** (decision 0077), where the two units already run: create the label `incident/alert`, then, with the clone at that change, `systemctl --user restart pgdt-alert-github.service`; the deploy's installer reloads the router and the store. The receiver no longer sees an open `incident/data-check` issue: close any by hand with a comment that points to its successor.

**Retire** with decisions 0076 and 0077: the two units, `alertmanager.yml`, `github-issue-title.tmpl`, the scrape template, the group `pgdt-incidents` and Prometheus's `alerting` and `scrape_config_files` blocks leave in one pull request; then `systemctl --user disable --now` both units and revoke the token.

### Alert handling (decision 0077)

Every alert of `conf/observability/rules.yaml` carries three labels: `severity` (`page` or `ticket`), `team` (the owning product, `data-platform` or `grid`) and `service` (what is affected). Alertmanager groups alerts by `alertname` and `service` and routes them by `severity`. Both routes, and the root for an alert that lacks a severity, go to the one receiver there is, the incident issue receiver: an issue labelled `incident/alert` and titled `[<severity>] <alertname> on <service>`, reused while it is open and closed when the alert resolves. No route drops an alert. A paging product (an on-call rota with phone push) is a later choice of the project lead; adopting one changes only the page route's receiver.

| severity | wait before the first notice | repeat while firing | the responder |
|---|---|---|---|
| `page` | 30 s | every hour | acts within the hour: takes the issue (assignee), restores the service first (free the disk, restart the unit, roll back the last promotion), then records the cause and the fix in the issue; the issue closes itself when the alert resolves |
| `ticket` | 5 min | every 24 hours | acts within the working day: takes the issue, finds the cause and fixes it through a pull request that names the issue; a cause that needs more than a day becomes an issue of its own |

Each alert, its severity and what to do about it: [`docs/runbook/alerts.md`](docs/runbook/alerts.md), one section per alert, which the alert's `runbook_url` annotation links from its issue.

**Inhibition** withholds a dependent alert while its cause fires (`inhibit_rules` in `alertmanager.yml`): a fast burn of the members' API withholds its slow burn, `PgdtMembersSiteDown` for `members-site` or `members-api` withholds all four burn alerts of the API, and `PgdtAlertDeliveryFailing` withholds `PgdtWatchdog`.

**Silencing** is for planned work only, from the router's API or UI through the store's login (`ssh -L 19093:127.0.0.1:19093`), with an end time and a comment that names the issue or the change; never to quiet an alert that is right.

**A new alert** names its `severity`, `team` and `service` in `rules.yaml`, and a `runbook_url` annotation pointing at its own section of `docs/runbook/alerts.md` (Meaning, Impact, Diagnosis, Mitigation), added in the same pull request; `tests/unit/test_observability_config.py` fails on an alert without them, and on a firing case of `rules.test.yaml` whose annotations differ.

## Promoting to the members' site (2026-11-24)

A promotion is a record first: the release tag, a production deployment record in the GitHub environment `production`, its status and, for `grid`, the `pgdt-api` and `pgdt-web` digests it deploys (`.github/workflows/promote.yml`, `conf/deploy/promote.py`, [#343](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/343); decision 0051, slice 5). Actions > promote > Run workflow, from `main` (a dispatch from any other branch runs no job). Every action but `status` runs `plan`, which checks on a GitHub-hosted runner, then `gate`, the approval. A `promote` or `rollback` then runs `record` on a GitHub-hosted runner, which cuts the tag and writes the record, and for `data-platform` `deploy` on the deploy runner `pgdt-svc`, which deploys there ("Deploying to an ESI account"). `gate` runs on `pgdt-svc` for a `data-platform` promotion or rollback and for every `finish`, which probes the members' site on its address on ESI (the host setting `PGDT_MEMBERS_SITE_ADDRESS` of `pgdt-svc`), and on a GitHub-hosted runner for a `grid` promotion or rollback, where it holds only the approval; it reads no host folder. `status` runs on a GitHub-hosted runner.

**One approval per release** (#981), GitHub's pattern: one protected environment, `production` (one required reviewer, deployments from `main` only), referenced by one job, `gate`. GitHub asks for one approval per job that references a protected environment, so a run asks once. The job before it, `plan`, only checks: it runs the dispatched command with `--check` (`promote.py`, read scopes) and writes nothing, no tag, no record, no status; a refusal ends the run there and asks for no approval. Every write comes after the approval, and each job's token is the least it needs (the reviewer's finding on #981): `gate` (`pgdt-svc` or GitHub-hosted; `contents: read`, `deployments: write` for `finish`), then `record` (GitHub-hosted, no environment; `contents: write` for the annotated tag, `deployments: write` for the record), then `deploy` (`pgdt-svc`; `contents: read`, `deployments: write` for its outcome). No job on a self-hosted runner holds `contents: write` (`tests/unit/test_promote.py`). `record` and `deploy` need `gate`, so they run only after the approved job succeeded, and GitHub asks no second approval. `record` comes before `deploy` because the deploy reads it: a deployment record's ref is the tag, which must exist first, and the deploy moves the clone to that tag and finishes that record. A re-run of `gate` asks for the approval again; a re-run of `record` or `deploy` alone (Re-run failed jobs) asks for none, and writes nothing twice: `promote.py` finds the record the earlier attempt of the run wrote (its payload names the run) and takes it over, and the later attempt's `finish` appends its status to that record. Roll back with `promote.yml rollback`, which records the rollback, never by re-running an older run.

- **promote**, with the tag (`grid-X.Y.Z` or `data-platform-X.Y.Z`, the next version of that product) and the full main commit. It refuses a tag that is not the next SemVer (X.Y.Z+1, X.Y+1.0 or X+1.0.0) of its product's newest release, the highest of its tags and of the entries of its changelog as the oldest commit that touches that file holds it (a repository made afresh has no tags, and its root's changelog is the floor, so no earlier number is cut again), a tag that exists on another commit or was already promoted, a commit off main, a commit whose changelog lacks `## [<tag>]`, and, for `grid`, a commit with no GHCR publish record (`--published`, downloaded from the `build_images.yml` run of that commit): build once, promote by digest, and the deployment gate is the registry record. No staging deployment record is asked for. Then it cuts the annotated tag (when the job's token may not, it prints the two commands for the operator: `git tag -a` in the main checkout and the push through `as_app.py`; run them and dispatch again with the same inputs), records the deployment as in progress with the digests and the GHCR references of that publish record, and prints them and the deploy steps in the run's summary.
- **The deploy step of `grid` is the Lead's, on ESI**: the job holds no secrets file. Nothing is built (the merge built the images once and pushed them to GHCR); as `pgdt-prd`, `python conf/deploy/staging_deploy.py images --environment production --release <tag>` serves the GHCR references the record names, each digest's build provenance verified before it is pulled ("Production on ESI"), then the availability probe of the Service levels section.
- **finish**, with the deployment id and the outcome. A `grid` success is recorded only when both availability URLs answer 200 from the runner; otherwise nothing is recorded and the run fails. A failure, and a `data-platform` success, are recorded as stated, with "not probed" in the status. The status `finish` writes names the run's attempt and links that attempt's log. A deployment that has ended takes a new status only from a later attempt of the run that ended it (re-run failed jobs, the standard retry): the status is appended, never rewritten, and the newest one is the outcome. A `finish` dispatched as another run is refused for an ended deployment; promote again or roll back instead.
- **rollback**, with no input: the target is read from the records, never typed. It is the newest earlier successful deployment of the current deployment's product whose tag differs and was never rolled back from, so a second rollback goes one release further back. For `grid` it copies the target record's digests and GHCR references (no build, no value typed), and refuses a target that carries no digests, or digests but no GHCR references (recorded before the release gate, #1414: production on ESI serves only a record's GHCR references). It records the redeploy as in progress with them and prints the `staging_deploy.py images --environment production --release <target tag>` command; `finish` ends it. A `data-platform` record carries no digests and is redeployed from its changelog entry.
- **rollback with `by_tag`**, the fallback for a target recorded before the records carried digests: today only `grid-0.6.0` (recorded on 2026-11-24 from a bundle built by hand; its commit has no image record). The record says `by_tag: true`, and the deploy step is: `sh load.sh` in `D:/pgdt_release/grid-0.6.0`, then `PGDT_IMAGE_TAG=grid-0.6.0` with `PGDT_API_IMAGE=` and `PGDT_WEB_IMAGE=` empty in `lan.secrets.env` (a pin wins over the tag), then `release_up.sh lan up` from a clean checkout of the tag rolled back from: `grid-0.6.0` carries no `compose.lan.yaml`, so the stack definition is the newer tag's and only the images are `grid-0.6.0`'s. `by_tag` is refused for a target that carries digests and for `data-platform`.
- **status** lists the records, newest first, with the digests each carries. The same list from a shell: `gh api "repos/Zetrach-Solution/power-demand-digital-twin/deployments?environment=production"` (the records are the rows with task `promote` or `rollback`, the digests in `payload.images`; Actions' own deployment of the job, task `deploy`, is not one).

The four DORA metrics are Apache DevLake's "DORA" dashboard in its Grafana (project `pgdt`; `orchestration/devlake/`, reached through the loopback port of `docker-compose.yml`). Its configuration is `orchestration/devlake/dora.yml`, and an incident is an issue labelled `incident/main-red`. DevLake counts exactly one production deployment per run of `promote` dispatched as `promote` or `rollback`: the GitHub connection's scope config `deploymentPattern` matches only the record job's name, `promote (production record)` or `rollback (production record)` (the plan job's, `... (production plan)`, and the gate's, `... (production approval)`, do not match), and the deployment's result is the run's, a success only when every job succeeded: for `grid` the gate and the record, for `data-platform` also the deploy on `pgdt-svc`. A run of `finish` or `status` is not a deployment. No GitHub Deployment counts, neither the records above (task `promote` or `rollback`) nor Actions' own `deploy` record of the gate in `production`: DevLake cannot read a Deployment's task, so `envNamePattern` is `^$`, which matches no environment, and DevLake's MySQL compares in `utf8mb4_bin`, so the raw `production` is not its `PRODUCTION`. The denominator of each metric is therefore one per promotion or rollback, and DevLake reports the project as one, not each product apart.

### Retire the outside copies (decision 0051, slice 1)

The Operator's hand step, once; no agent runs it. Until it is done, 8443 runs from copies outside the repository: the proxy and the API from `PGDT_state/operator/switch_8443_20261125/gateway/` (a frozen copy of `conf/gateway/` at `86c426ee`), and Keycloak from the scratch worktree `C:/pgdt_scratch/control_plane/lan_bind/conf/gateway/compose.yaml` (at `bddf1725`). They were compared with the committed files in the pull request that added this step: nothing in them is missing from the repository, and their host values (bind address, origin, certificates, basemap folder, publication DSNs) are keys of `lan.secrets.env`.

1. **Do it as the deploy step of the next `grid` promotion.** `grid-0.6.0` carries neither `compose.lan.yaml` nor `env/lan.env` (both came after it), so it cannot be started from its own checkout as `lan`; the first `grid` tag cut after this step merged can. Set the tag and the two pins in `lan.secrets.env` as above.
2. **A Keycloak backup of the LAN stack first** (G14). Starting from the checkout recreates the Keycloak container once, because the realm file it mounts now comes from the checkout. Its store, the external volume `pgdt_keycloak_data`, is kept, and the realm file is imported only into an empty store, so every account stays. Expect a short outage while the containers restart.
3. **Start it from a clean checkout of the tag** (a new worktree of the tag; `git status` shows nothing): `PGDT_ENV_DIR=<folder of secrets files> ./conf/gateway/release_up.sh lan up`.
4. **Check it.** The availability probe of the Service levels section: both URLs answer 200. Then `docker inspect pgdt_gateway_lan-caddy-1 pgdt_gateway_lan-api-1 pgdt_gateway_lan-keycloak-1 --format '{{index .Config.Labels "com.docker.compose.project.working_dir"}}'` names `<the checkout>/conf/gateway` three times. Then `finish` the promotion.
5. **Move the copies to `PGDT_state/operator/archive/`** (moved, never deleted): `switch_8443_20261125/`, the `lan_8443_*` folders except `lan_8443_54ca93c3`, and the `lan_caddy_before_*.json` snapshots. After step 3 no container has the scratch worktree as its working folder.
6. **Keep the old rollback until a second tag can replace it.** `rollback_8443_20261124/rollback_8443.sh` brings the pre-release proxy back from the scratch worktree's `compose.yaml`, `lan_8443_54ca93c3/Caddyfile` and the web folder `C:/pgdt_scratch/operator/lan_dist_promote_20261122_152612`, so those three stay where they are. Run its `--check` after step 4; it must report ok. Until a second `grid` tag that carries `compose.lan.yaml` has been promoted, the previous tag cannot be started as `lan` from its own checkout, so this script is the way back to the pre-release proxy; the way back to `grid-0.6.0` itself is the rollback with `by_tag` above. Once that second tag is promoted, a rollback is `promote.yml` rollback plus the deploy step at the previous tag, and the script, its inputs and `api_lan` (task `PGDT_Svc_ApiLan`, kept for it) retire: the folders move to `archive/`, and the scratch worktree moves with `git worktree move` from the main checkout once its `git status` shows nothing.

## The long-lived services (2026-11-14)

`api_lan` (127.0.0.1:8001) was the retired Windows members' site's rollback upstream, run by the scheduled task `PGDT_Svc_ApiLan` with a
5-minute keep-alive trigger. The task is disabled since that site stopped on 2026-12-19 (declared `enabled: false`), and #744 unregisters it. A stop is deliberate until the next `-Start`: `register_services.ps1 -Stop` disables the task and then stops it, and `-Start` enables it
and starts it. Never stop it with `Stop-ScheduledTask` alone: the keep-alive starts it again at the next 5-minute mark (2026-11-14 11:10, during the copy-only reopen
of the publication run). Whoever stops it for a window checks that 8001 stays free for longer than one mark before relying on it.

## The GitHub rulesets (2026-10-09)

`main` and the release tags are protected by rulesets: no direct push, no force push, one required check (`unit tests (no
database)`, issue #678), tags immutable. The ruleset of `main` requires one approving review, never the
author's own, and a code owner's approval when a changed path is in `.github/CODEOWNERS` (`require_code_owner_review = true`: the project lead for the files that file lists, kept by hand and validated by GitHub, decision 0048); a push dismisses earlier approvals. The only bypass actor is the repository admin role, in pull-request mode only: an admin merges through a pull request, never pushes. The ruleset's Rule insights and the organisation audit log record every merge to `main` and every bypass (decision 0068); the pull-request list filter `reviewed-by:pgdt-reviewer[bot]` lists the pull requests the reviewer App approved. The reviewer App advises and never blocks (the project lead's ruling of 2026-12-21): on blocking findings it posts a comment review, never a request for changes, as GitHub Copilot code review and CodeRabbit do by default; the merge is gated by the required checks and the code owners. The rulesets are a repository setting (Settings, Rules, Rulesets); the one-click way out is
Enforcement status: Disabled on the ruleset, the project lead only. A merge that is refused
for ruleset reasons is not a bug in a check: read the message the ruleset gives.

**main merges through the merge queue (epic #1392).** A pull request whose rules pass joins GitHub's merge queue, and the required check `unit tests (no database)` runs once more on the queued merge result (`gates.yml`, `merge_group`: the group's commit, which holds every pull request queued ahead of it, with the tests its change reaches from the group's parent commit, `merge_group.base_sha`); only a green group merges, with a merge commit. So a pull request that passes alone but breaks `main` together with the ones queued ahead of it never lands. Nothing is added to the pull request's own checks. `gh pr merge --auto` enqueues (claude_publish.yml, dependabot_auto_merge.yml, the author's merge below); `--delete-branch` is refused while a queue is on. A group that fails is removed from the queue and its pull request stays open. The queue is the ruleset's `merge_queue` rule in `infra/terraform/github/main.tf` (merge commit, all-green grouping, groups of one to five, a 15-minute check timeout); a change to it is a Terraform apply of `infra/terraform/github` ("GitHub settings as code (Terraform)"), never the web interface.

**The database job runs on request only (the project lead, 2026-12-09).** `contracts, golden, imports (needs the database)` runs only on `workflow_dispatch`, never on a pull request or a push: ESI's disk is rotational and the job held every database runner. It is no required check. Run it by hand with `workflow_dispatch` on `gates.yml`.

**Homegrown platform code only shrinks (the project lead, 2026-12-11).** The required check `unit tests (no database)` sums `git diff
--numstat` over the Python and shell files of `governance/`, `conf/deploy/`, `orchestration/host/`, `orchestration/runners/` and `db/pub/`,
and refuses a pull request whose added lines exceed its deleted lines there. Adopt a product or a platform feature instead, or delete
as many lines in the same pull request. The rule exists because a written buy-before-build rule was broken repeatedly (about 24,800
homegrown lines on 2026-12-11); the project lead's principle is that a rule broken repeatedly becomes a technical control. Moving code
out of these folders to escape the sum is a review finding. The agent brief, the issue form (`Mainstream practice`) and the reviewer
(blocking category 5) ask for the `Product:` line.

**Tiered gates (2026-12-08, decision 0067; the queue tier removed 2026-12-09 and restored for the required check by epic #1392).** A pull request's checks stay fast; the queue runs the required check again on the merge result; the heavier checks run after the merge.

| Tier | Runs on | Content |
|---|---|---|
| T1, the pull request gate | every push to a pull request | `changes` (the path filter); the front end's types, lint, formatting and unit tests when `web/` changed; `unit tests (no database)`: ruff, mypy (which also holds that every import resolves) and the suite in shards |
| T2, the merge queue | every merge group | `unit tests (no database)` on the group's commit, the tests its change reaches from the group's parent commit |
| T3, after the merge | a push to `main`, the schedule | `full_suite.yml`, `build_images.yml`'s GHCR publish, the scans |

The ruleset requires `unit tests (no database)` only. A pull request that breaks a database contract is green on its checks; the database job finds it when it is run on request. The same contract runner and the same contracts run everywhere (contract C27, a unit test, counts them against the runner; the count does not change): every contract left in the runner reads the database, so only the database job runs it; the contracts that read none are unit tests (#492). The unit tests the change reaches (#547) are not chosen by path yet, so T1 still runs the whole suite, about a minute in parallel shards.

**The end-to-end specs are in no tier.** The project lead ruled on 2026-12-08 that they leave CI: the product is not live yet, and a front-end change is checked by hand in the UI inner loop. `e2e.yml` answers `workflow_dispatch` alone, no `pull_request`, no `merge_group`, no `push`, and the ruleset requires none of its checks. They run on request (see "The end-to-end specs run in eight shards" below).

A red check on an agent pull request, or a review with blocking findings, starts the agent's revision on its own, at most three rounds ("Agent jobs", "Revise one").
The author merges its own pull request through `governance/as_app.py` once GitHub allows it (SO-11):
`python governance/as_app.py -- gh pr merge <N> --merge --match-head-commit <head>`. After the merge, the 05:00 `verify.py` on the main checkout covers main; a failure there is read by a person, and a revert is a pull request like any other.

## The ruleset of main (Terraform)

The ruleset `main` is declared in `infra/terraform/github/main.tf` (`github_repository_ruleset.main`), not set in the web interface: the pull request rule and the required check, compared with the live snapshot, `infra/terraform/github/live_snapshot.json`, by `tests/unit/test_terraform_files.py`. It holds the merge queue (`merge_queue`, epic #1392; the comment in `main.tf`). It is applied with the rest of the GitHub settings (next section); after an apply that changes it, record its new state in `live_snapshot.json`.

## GitHub settings as code (Terraform)

`infra/terraform/github` declares the repository's settings, the ruleset above, the labels, the environments and the production
guardrails that were first set by hand on 2026-12-12:

- the environment `production`: one required reviewer (`reviewers.users`, from the variable `production_reviewer_ids`), a reviewer may
  approve a run they started (`prevent_self_review = false`), and only `main` may deploy (a custom deployment branch policy, the one
  pattern `main`). The environment `agent-job` (the agents App's key) has the same branch policy;
- the organisation's runner group `pgdt-deploy`, the group of the deploy runner `pgdt-svc`: visibility `selected`, this repository
  alone, public repositories allowed (this one is public), and restricted to the one workflow
  `Zetrach-Solution/power-demand-digital-twin/.github/workflows/promote.yml@refs/heads/main`.

`imports.tf` adopts what exists, so the first apply imports rather than recreates: the environments by name, the two branch policies by
their ids and the runner group by its id, 4.

**The state in HCP Terraform** (decision 0088). Both configurations keep their state in HCP Terraform, HashiCorp's managed state
service, on its Free plan: one workspace per configuration, `pgdt-github-settings` and `pgdt-healthchecks`, each named in its
`versions.tf`'s `cloud` block. The workspaces run in execution mode Local: Terraform plans and applies on the machine that runs it (a
GitHub-hosted runner for `terraform.yml`, the Lead's shell for the checks), where the providers' credentials are, and HCP Terraform keeps
the state, its versions and its lock. The organization is not in the code: Terraform reads it from `TF_CLOUD_ORGANIZATION`, and the
token from `TF_TOKEN_app_terraform_io`. The checks' state holds their ping URLs, so the token is a secret of the same weight. The Free
plan's limit is 500 managed resources; the two configurations manage about 30.

**Applying (pipeline)** (decision 0088). `infra/terraform/github` is applied by `terraform.yml` after merge; nobody applies it by hand.

- **Trigger.** A push to main that changes `infra/terraform/github/**`, or `workflow_dispatch` with `run: apply` (the first apply, or a
  re-apply after a drift ruling): `python governance/as_app.py -- gh workflow run terraform.yml -f run=apply`.
- **Environment.** `terraform-apply`: main only, no required reviewer. The merged pull request, with the code owner's review that
  `.github/CODEOWNERS` asks for on every file the apply runs or reads (`infra/terraform/`, `terraform.yml`,
  `.github/scripts/terraform_github.sh` and `github_rest.sh`), is the approval. The job's GitHub token is minted from the agents App for the run,
  with Actions read, Administration write, Issues write and the organisation's Self-hosted runners write, and nothing else.
- **Where.** A GitHub-hosted runner (`ubuntu-latest`), with the Terraform CLI from `hashicorp/setup-terraform`. Until the repository
  variable `TERRAFORM_APPLY_ENABLED` is `true`, a push starts no apply (and the schedule no drift plan); a dispatch always runs.
- **Steps** (`.github/scripts/terraform_github.sh apply`). `init -lockfile=readonly` with the committed `.terraform.lock.hcl` (the provider
  comes from the Terraform Registry, checked against the lock's hashes), then `plan -out`, then the destroy guard, then `apply` of that
  saved plan. The log and the job summary carry
  resource addresses and action counts only: the logs are public.
- **The destroy guard.** A plan that deletes or replaces anything fails the run before the apply, unless the dispatch input `allow_destroy`
  names each such address exactly (space-separated). A wanted destroy is a merged change, then a dispatch that names it.
- **A red run.** Its log holds Terraform's `Error:` lines; the plan itself is never printed. A missing secret or variable, or an HCP Terraform
  token that has expired, fails by name. Fix the cause, then re-run
  the job or dispatch `run: apply`.

**One-time setup, by the project lead, before the first dispatch** (each value from the Lead's secret store, never into a file):

1. HCP Terraform (app.terraform.io): create an organization under a shared account, not a personal one, on the Free plan. In its Settings > General, set
   "Default Execution Mode" to **Local**, so every workspace that `terraform init` creates plans and applies where Terraform runs. One
   organization setting, not a `tfe` provider configuration, which would be a third configuration with a state and a token of its own.
2. In the organization's Settings > Teams, the team `owners` (the only team the Free plan has): create a team API token with an expiry
   date. It holds the organization owner's rights; it is the one HCP Terraform token, for CI and for the Lead's shell alike.
3. GitHub, Settings > Environments: create `terraform-apply` and `terraform-drift`, each with "Deployment branches and tags" set to
   "Protected branches only" (the first apply makes both `main` only), and in each the secrets `PGDT_AGENTS_KEY_PEM` (the agents App's
   private key), `TF_API_TOKEN` (the team token of step 2) and `PRODUCTION_REVIEWER_IDS` (`production`'s reviewer ids as a JSON list,
   `[<id>]`, the `id` field of the REST API's `users/<login>`).
4. GitHub, Settings > Secrets and variables > Actions > Variables: `TF_CLOUD_ORGANIZATION` (the organization's name) and
   `TERRAFORM_APPLY_ENABLED` = `true`.
5. The Lead then dispatches `run: apply`. Its `init` creates the workspace `pgdt-github-settings` (its execution mode in HCP Terraform
   must read Local). Its plan imports what exists and must show no delete; a second dispatch reports "No changes".

**Migrating an earlier state.** There is none to move today. Decision 0085 put both states in a PostgreSQL backend, and neither
configuration had been initialised there or anywhere else (0085's context, 2026-12-21; the checks' `.terraform.lock.hcl`, which their
first `init` writes and this RUNBOOK says to commit, is not in the repository; the environment `terraform-drift` that the GitHub
configuration declares was never live). So the first apply of each configuration adopts what exists through `imports.tf`. If a shell did
initialise a configuration against the earlier backend, move its state once, before the first run here, from that same working folder,
whose `.terraform/` remembers the earlier backend, with that backend's connection string still in the environment:

```bash
terraform -chdir=infra/terraform/<configuration> init -migrate-state   # on this change's commit; answer yes, and the state is copied into the workspace
terraform -chdir=infra/terraform/<configuration> plan                  # no change
```

**Rollback, to a local state.** `init -migrate-state` does not move a state out of a `cloud` block, so the state is pulled,
then pushed. First set `TERRAFORM_APPLY_ENABLED` to anything but `true`. Then, per configuration, in a
shell with the token above (the file holds the ping URLs for the checks, hence the mode):

```bash
( umask 077; terraform -chdir=infra/terraform/<configuration> state pull > "$PGDT_STATE_DIR/secrets/terraform_<configuration>.json" )
# a pull request removes the cloud block from versions.tf; then, on its commit:
terraform -chdir=infra/terraform/<configuration> init -reconfigure
terraform -chdir=infra/terraform/<configuration> state push "$PGDT_STATE_DIR/secrets/terraform_<configuration>.json"
terraform -chdir=infra/terraform/<configuration> plan                  # no change
```

A plan that shows a change where nothing changed means the live setting drifted from the code: make the code say what is wanted, in a
pull request ("Drift detection (Terraform)", next). **Not in the code:** the repository's approval of workflow runs from fork pull requests ("Require
approval for all external contributors", Settings, Actions, General). The GitHub provider has no resource for it (6.6.0, nor any
release up to 6.13.0; integrations/terraform-provider-github#2108), so it stays a repository setting, checked by hand after any change
to the repository's Actions settings.

### Drift detection (Terraform)

**The drift plan.** `infra/terraform/github` declares the main-only environment `terraform-drift` and the label `infra/drift`. The job
`drift` of `terraform.yml` runs daily (once `TERRAFORM_APPLY_ENABLED` is `true`) and on dispatch (`run: drift`), on a GitHub-hosted
runner, in the environment `terraform-drift`: a plan of `infra/terraform/github` that never applies and, with `-lock=false`, never holds
the workspace lock an apply waits for (`.github/scripts/terraform_github.sh drift`):

```bash
terraform -chdir=infra/terraform/github init -input=false -lockfile=readonly
terraform -chdir=infra/terraform/github plan -input=false -lock=false -detailed-exitcode -out=<the job's temporary folder>/tfplan
```

`-detailed-exitcode` exits 0 when there is no change, 2 when there is a change (drift) and 1 when the plan could not be made. On 2 the job
opens one issue labelled `infra/drift`, or comments on the open one, with the resource addresses and their actions; on 0 it closes the open
one; on 1 the run is red. Its GitHub identity reads only: `GITHUB_TOKEN` is an installation token of the agents App, minted for the run,
whose permissions are all read; the issue is written with the job's own token (`issues: write`). Its HCP Terraform token is the
`owners` team's, the only team on the Free plan, so what keeps the job from writing the state is the script, which never applies.

**A drift plan.** Decide which side is right. If the live setting is wanted, make the code say so in a pull request; if the code is,
dispatch `terraform.yml` with `run: apply` ("Applying (pipeline)", above). No agent picks drift up on its own: which side is right is a
decision.

**Not covered: `infra/terraform/healthchecks`.** Its provider reads each check by its UUID, which a Healthchecks read-only key cannot do,
so there is no read-only path; and its state holds the ping URLs.

## Runner labels (2026-11-26)

No pull request may reach a runner with Docker or a deploy label ([Zetrach-Solution/power-grid-dt-history#1809](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1809)). `.github/runners.yaml` records the intended custom labels of each self-hosted runner, and `tests/unit/test_runner_labels.py` holds the workflows and that file to it on every pull request (`governance/runner_labels.py` says what each check reads). Every self-hosted runner is on ESI: the runner pool `esi-db` ("Runner pool on ESI") and the deploy runner of `pgdt-svc` ("Deploying to an ESI account"). The Windows host runs no PGDT runner, and a job that selected a label of its retired runners (`unit`, `contracts-ro`, `deploy-staging`, `pgdt-ai`, `deploy`) would find no declared runner, which the check reports. CI cannot read the live labels, so the file is what is checked; the Lead compares it with GitHub after any change to a runner. Read-only, from the main checkout:

```bash
PGDT_APP_KEY="$(cat ../PGDT_state/secrets/agents_app_key_path.txt)" .venv/Scripts/python.exe -I governance/as_app.py -- gh api --paginate repos/Zetrach-Solution/power-demand-digital-twin/actions/runners | .venv/Scripts/python.exe -I governance/runner_labels.py compare
```

It prints one line per runner (`same`, `differs`, `declared only`, `live only`) and exits 1 on any difference. A runner removed from the file
shows as `live only` until it is unregistered on its host (`config.cmd remove`, or `config.sh remove` on ESI) or removed under Settings, Actions, Runners. The runners endpoint needs the repository's Administration (read) permission: if GitHub answers 403, the App's token lacks it, and the project lead reads the same list under Settings, Actions, Runners.

## Host tasks (2026-11-26)

The Windows host's scheduled tasks are declared in `conf/deploy/host_tasks.yaml`: trigger, account and logon type, run level, time limit,
each action, and the Healthchecks check a run pings. Of the WSL systemd timers it declared beside them, the two of the transition
backups remain (`wsl_timers`: the publication backup of the members' site and the off-site copy) until #744's retirement of the Windows site;
they are shape-checked, never rendered or compared ("The outside dead-man switch (Healthchecks.io)", The
free plan's limit). The rest retired with the Windows exit (#744). `tests/unit/test_host_tasks.py` holds the file's shape and placeholders (host settings, never a path), and that every check of
`infra/terraform/healthchecks` is pinged by a declared task or timer or listed as pending. CI cannot read the host, so the Lead
compares it after any change to a task. Read-only, no elevation, from the main checkout, with `PGDT_JOBS_CHECKOUT`, `PGDT_OPS_CHECKOUT`
and `PGDT_LAB_DATABASE_DIR` in the host env file (Host settings, above):

```bash
MSYS_NO_PATHCONV=1 schtasks /query /xml ONE | .venv/Scripts/python.exe -I governance/host_tasks.py compare
.venv/Scripts/python.exe -I governance/host_tasks.py render PGDT_Retention      # or --all; prints PowerShell, registers nothing
```

`compare` prints one line per task (`same`, `differs`, `declared only`, `live only`, and `not declared` for a task the file records as not
PGDT's). It exits 1 on any difference, 2 when there is no task list on its input or a placeholder has no value. No Windows task writes a
backup: the backups' Windows tasks were unregistered on 2026-12-01 (lane G), and the database stack's own backup task is retired (#744).
A change to a task goes into the file first; `render` prints the commands that save the live task's XML and register the task as
declared, the Lead runs them (in an elevated shell for a SYSTEM or HighestAvailable task), then runs `compare` again. The changes the
architecture review asks for (the ping wrappers retired) stay `# target:` comments in the file until they are made.

**The WSL Keycloak backup retired (2026-12-21), one time on the host.** The Windows members' site and its Keycloak
(`pgdt_gateway_lan-keycloak-1`) stopped on 2026-12-19, so `pgdt-keycloak-backup-wsl` failed every night; it left
`wsl_timers` and `liveness_ping.WSL_UNTIL_EXIT`. Its units are system units of the service account `pgdt` in the WSL
distribution `Ubuntu-24.04` (`/etc/systemd/system` since migration step A4); the personal account's user units of the same
name were disabled on 2026-12-01 and may still be on disk. In Ubuntu, as the personal account:

```bash
sudo systemctl disable --now pgdt-keycloak-backup-wsl.timer
sudo systemctl reset-failed pgdt-keycloak-backup-wsl.service
sudo rm -f /etc/systemd/system/pgdt-keycloak-backup-wsl.service /etc/systemd/system/pgdt-keycloak-backup-wsl.timer \
  /etc/systemd/system/pgdt-keycloak-backup-wsl.*.before_*
sudo systemctl daemon-reload
systemctl --user disable --now pgdt-keycloak-backup-wsl.timer 2>/dev/null
rm -f ~/.config/systemd/user/pgdt-keycloak-backup-wsl.service ~/.config/systemd/user/pgdt-keycloak-backup-wsl.timer
systemctl --user daemon-reload
systemctl list-timers 'pgdt-*' --all     # two left: pgdt-pub-backup-wsl and pgdt-offsite-backup-wsl
```

Then delete the check `pgdt-keycloak-backup-wsl` in Healthchecks by hand (it is outside `local.checks`, so no Terraform state
holds it), and its URL file `secrets/healthchecks_keycloak-backup-wsl.url` in the state folder `PGDT_DAG_STATE_DIR` names.
The archives in `keycloak_wsl` stay where they are, under the retention; the off-site copy keeps `PGDT_OFFSITE_KINDS=pub,keycloak`,
and the keycloak kind's newest archive is already on the remote.

### The jobs checkout (2026-11-26)

The scheduled tasks run this repository's code from the jobs checkout (`PGDT_JOBS_CHECKOUT`), not from the main checkout, so a merge
the Lead pulls into the main checkout (which `api_lan` also serves from) changes neither the backups nor the probes. It is a worktree of
the main checkout, detached at a commit on `origin/main` and locked, beside the release checkouts. Only this moves it, from the main
checkout after a fetch; no elevation, and no task is touched (each picks the new code up at its next run):

```bash
git fetch origin
.venv/Scripts/python.exe -I governance/host_tasks.py checkout --to <commit or release tag>   # the first run makes the worktree
.venv/Scripts/python.exe -I governance/host_tasks.py checkout --show                         # where it is, and the recorded moves
```

`--to` refuses, changing nothing, a commit that is unknown or not on `origin/main`, and a jobs checkout with any change or untracked file.
It checks the commit out, brings `.venv` to that commit's `requirements_lock.txt` (the commands of CLAUDE.md), and imports every script
the tasks run in that venv; if either fails, it puts the previous commit back with its venv and exits 1. Every run appends a line (UTC
time, from, to, outcome) to `$PGDT_STATE_DIR/operator/jobs_checkout.jsonl`. Move it between the 5-minute beats: a venv file in use by
a running ping can fail the install, which then restores. Python's bytecode caches (`__pycache__`) do not count as untracked files.

**Roll back** with `checkout --back`, which moves to the commit the newest successful move came from; to go further back, `--to` a
`from` commit that `--show` lists. A move is never needed to recover the main checkout, and moving the main checkout never moves this one.

### The ops checkout (2026-11-26)

`PGDT_Retention` runs `orchestration/retention.py` of the private repository `pgdt-ops`, so that code is pinned the same way: the ops
checkout (`PGDT_OPS_CHECKOUT`) is a git clone of `pgdt-ops` (another repository, so not a worktree), detached at a commit of its
`origin/main`, beside the jobs checkout. It has no venv of its own: `pgdt-ops` keeps no lock, so its scripts run in the jobs checkout's
venv, built from this repository's `requirements_lock.txt`, and there is one dependency truth. The task's action gives both checkouts to
the ping wrapper `pw_retention.cmd` as its two arguments, so the wrapper names no folder of its own. `render` refuses a task that names
the ops checkout while there is no clone there.

The clone is made once, and fetched, through `governance/as_app.py` as the agents App with a token for `pgdt-ops` only; `host_tasks.py`
never clones or fetches, so it holds no credential. Then `checkout --target ops` moves it, from the main checkout:

```bash
export PGDT_APP_KEY="$(cat ../PGDT_state/secrets/agents_app_key_path.txt)"
OPS="$(.venv/Scripts/python.exe -I dt/paths.py PGDT_OPS_CHECKOUT)"
PGDT_APP_REPO=pgdt-ops .venv/Scripts/python.exe -I governance/as_app.py -- git clone https://github.com/Zetrach-Solution/pgdt-ops.git "$OPS"   # once
PGDT_APP_REPO=pgdt-ops .venv/Scripts/python.exe -I governance/as_app.py -- git -C "$OPS" fetch origin
.venv/Scripts/python.exe -I governance/host_tasks.py checkout --target ops --to <commit on pgdt-ops main>
.venv/Scripts/python.exe -I governance/host_tasks.py checkout --target ops --show
```

`--to` refuses, changing nothing, a missing folder, a folder whose `origin` is not `pgdt-ops`, a commit the clone does not know or that is
not on its `origin/main` (fetch first), a clone with any change or untracked file (bytecode caches aside), and a jobs checkout with no
venv. It checks the commit out and imports the scripts the wrapper runs (`OPS_WRAPPED_SCRIPTS`) in the jobs checkout's venv; if that
fails, it puts the previous commit back and exits 1. Every run appends a line, in the jobs checkout's form, to
`$PGDT_STATE_DIR/operator/ops_checkout.jsonl`. **Roll back** with `checkout --target ops --back`. A move of the jobs checkout changes the
venv the ops checkout runs in, so after one, run `checkout --target ops --to` the commit `--show` names: a move that stays repeats the
smoke import in the new venv.

### The clone of an ESI account

The accounts of the ESI server (`pgdt-svc`, `pgdt-stg`, `pgdt-prd` and the personal account) run their code from `~/pgdt/repo`. Each
clone is pinned to one release tag from one source, GitHub, moved by one command with a record and a rollback, as the jobs checkout is
(`host_tasks.py checkout --target clone`, Linux only). The WSL clone is not covered: a person pulls `main` into it (`docs/runbook/airflow_wsl.md`, "First install").

1. **Re-point the origin** (once per account; a clone made from another clone on the server has that clone as its origin):
   `git -C ~/pgdt/repo remote set-url origin git@github.com:Zetrach-Solution/power-demand-digital-twin.git`.
   `install_user_env.sh` prints the origin and the pinned tag in step 4, and ends with a `not done` line holding this command when the
   origin is not GitHub's.
2. **Read key.** One read-only deploy key per account: `ssh-keygen -t ed25519` on the account, the private key never leaves it, the
   public key added to the repository as read-only by the project lead (by Terraform once #501 lands). No script here makes or places a key.
3. **The move** is `python -I ~/pgdt/repo/governance/host_tasks.py checkout --target clone --role user|stg|svc|prd --to <tag>`. On
   `pgdt-svc` nobody runs it by hand: the deploy job does (next section). It refuses, changing nothing, an origin that is not GitHub's, a
   name that is not a `conf/deploy/promote.py` tag, a tag the clone does not know or whose commit is not on `origin/main`, and a clone
   with any change or untracked file (bytecode caches aside). Then it detaches the clone at the tag, rebuilds the environments
   (`install_linux_env.sh --env`), restores the private data root from `PGDT_PRIVATE_STORE` (`data_manifest.py --restore-private`,
   which must end in `PASS`: "The private store on ESI") and imports, in the clone's `.venv`, every repository script the role's units
   run. Any failure puts the previous commit back and exits 1. There is no `--back`: a rollback is `promote.yml rollback`, whose deploy job moves the clone.
4. **Show**: `checkout --target clone --show` says where the clone is and lists the recorded moves. Every run appends one JSON line (UTC
   time, role, from, to, tag, outcome) to `~/pgdt/logs/clone_checkout.jsonl`.
5. **Airflow reads its DAGs from the pinned clone.** `airflow_env.sh` configures one Airflow DAG bundle, a `LocalDagBundle` named
   `dags-folder` over the clone's `orchestration/dags` (`[dag_processor] dag_bundle_config_list`). No DAG task moves the clone or
   its environments: the move above does, and the deploy then restarts Airflow, so the DAGs Airflow runs are the approved tag's.

### Deploying to an ESI account

Decision 0073. A `data-platform` release reaches `pgdt-svc` through `promote.yml`'s job `deploy` on the **deploy runner** `pgdt-svc`,
after `gate`, the one job in the environment `production` (#981; on `pgdt-svc` too, for a `data-platform` `promote` or `rollback`),
and `record`. The runner is registered under that account: the unit `pgdt-svc-runner.service` (`runsvc.sh` of `~/actions-runner`). The
only person's act is the `promote` dispatch and the environment's one approval. After the approval `record`, on a GitHub-hosted runner
(the only job whose token writes contents), checks again, cuts the tag and records the deployment; its outputs `deployment_id`,
`product` and `tag` are the target. `deploy` holds `contents: read` and `deployments: write` only. Its steps, in `~/pgdt/repo`:

1. wait while it is 01:45-07:00 Tokyo time or Airflow's REST API on the loopback reports a DAG run running or queued;
2. `git fetch --prune --tags origin`;
3. the move of step 3 above, `checkout --target clone --role svc --to <tag>`;
4. from the moved clone's own code, `install_user_env.sh --role svc`, then `host_tasks.py migrate` (Flyway goes forward only, which is
   why migrations are expand-only);
5. `systemctl --user restart pgdt-airflow.service`, then `curl` on `/api/v2/monitor/health` until the metadatabase and the scheduler
   are healthy;
6. `promote.py finish` with the job's outcome.

A failure in the move, a private data root that the restore cannot make whole included, puts the previous commit back (the move's
own rule) and fails the job before Flyway and the restart. A failure after it fails the job and records `failure`.
Then either fix the cause and **re-run the failed jobs** of that run (Actions > the run > Re-run failed jobs): `deploy` alone runs again,
with no new approval, at the run's approved and recorded tag (nothing is tagged or recorded twice), deploys again, and its `finish`
appends the later attempt's status to the same deployment, so a success follows the failure and the run turns green; or put the account back with `promote.yml rollback`. The `finish` step runs `promote.py` from the
moved clone, so a re-run follows a failure only for a tag whose `promote.py` carries this rule; `data-platform-0.6.10` does not.

- **The fallback.** The runner polls GitHub outbound, and GitHub keeps a job no runner has taken queued for 24 hours: a deploy
  dispatched while the runner is down runs when it returns. A job cancelled after 24 hours leaves its record `in_progress`
  (`promote.yml status`); dispatch `promote` again or `rollback` once the runner is back. No timer deploys or fetches.
- **The hook.** `~/actions-runner/.env` holds
  `ACTIONS_RUNNER_HOOK_JOB_STARTED=/home/pgdt-svc/pgdt/repo/orchestration/host/deploy_runner_hook.sh`. The runner runs it before every
  job and fails any job that is not `promote.yml` on `main` of this repository, started by `workflow_dispatch` or `workflow_run`.
  For a job it accepts, it first moves a `.git/config.lock` or `.git/index.lock` that a cancelled job left (#355), in the job's workspace
  or in this clone, to that checkout's `.git/archive/` with a UTC stamp, one log line each: only a lock older than 10 minutes that no
  running git process names. It never deletes one.
  Try it: `GITHUB_EVENT_NAME=pull_request bash ~/pgdt/repo/orchestration/host/deploy_runner_hook.sh` exits 1.
- **Rollback**: dispatch `promote.yml` with `rollback`. `record` records the previous successful target, and the same `deploy` job moves
  the account there.

Setting it up, once, by the Lead (the project lead's ruling of 2026-12-11 approves it in principle):

1. **Register the runner** as `pgdt-svc`: a registration token for this repository (Settings > Actions > Runners, repository admin),
   then `cd ~/actions-runner && ./config.sh --url https://github.com/Zetrach-Solution/power-demand-digital-twin --token <token>
   --labels pgdt-svc --runnergroup pgdt-deploy --unattended`. The runner group `pgdt-deploy` is its own, restricted to this repository
   and to the selected workflow `.github/workflows/promote.yml@refs/heads/main`; it and the environment `production` are declared in
   `infra/terraform/github` and applied by `terraform.yml` after merge ("Applying (pipeline)"). Write the hook line above into
   `~/actions-runner/.env`.
2. `install_user_env.sh --role svc` writes the runner's unit; it does not enable it. Start the runner:
   `systemctl --user enable --now pgdt-svc-runner.service`. The read-only deploy key of step 2 above lets the job's fetch through.
3. The hook is the clone's own file, so before the first job move the clone once by hand, with the move of step 3 above, to a tag
   that holds `orchestration/host/deploy_runner_hook.sh`.

## Development environment (WSL) (2026-12-01)

Development moves into WSL2 `Ubuntu-24.04` on this host (the project lead's ruling of 2026-12-01, option B): agent sessions run in
the Claude desktop app's WSL environment, as the personal Linux account, in the **development checkout** `~/pgdt/dev`, on ext4, with
git inside the distribution and Claude Code's sandbox. **The boundary:** the development checkout is for development only. Nothing
scheduled runs from it, and a change reaches the runtime (the Linux clone `~/pgdt/repo`) only as a merged
commit. `--dev` never touches `~/pgdt/repo`, the user timers or Airflow. The runtime runs on ESI ("The data platform on ESI").

**1. The root part, once, by the project lead** (`orchestration/wsl/install_dev_prereqs_root.sh`; read it first, it is short):
`python3.12-venv`, `postgresql-client`, `openssl`; `gh` from GitHub's apt repository; Node.js 24 from NodeSource's apt repository
(`web/package.json` asks for `>=24.16.0 <25`; apt keeps it current within 24 and puts it in `/usr/bin`); and `/etc/wsl.conf`
`[interop] appendWindowsPath=false`, so `claude`, `node` and `npm` from the Windows PATH stop shadowing Linux ones:

```powershell
wsl -d Ubuntu-24.04 --cd ~ -- sudo bash /mnt/c/Users/<user>/Workspace/DSDE/202607_PowerGridDT/orchestration/wsl/install_dev_prereqs_root.sh
```

The wsl.conf change takes effect when the distribution restarts, which the script prints and does not do: `wsl --terminate
Ubuntu-24.04`, never `wsl --shutdown`, which also stops Docker Desktop's engine, and with it the frozen warehouse.
That stops every Ubuntu shell and session; `wsl -d Ubuntu-24.04 --cd ~ -- true` starts the distribution again. After the restart, a Windows program is reached by its full `/mnt/c/...` path only.

**2. The development checkout, by the Lead, in an Ubuntu shell as the personal account:**

```bash
export PGDT_APP_KEY="$(cat /mnt/c/Users/<user>/Workspace/DSDE/PGDT_state/secrets/agents_app_key_path.txt)"   # a path; never open the key
bash /mnt/c/Users/<user>/Workspace/DSDE/202607_PowerGridDT/orchestration/wsl/install_linux_env.sh --dev
```

It clones GitHub's `main` into `~/pgdt/dev` through `governance/as_app.py` as the agents App (a Windows path in `PGDT_APP_KEY` is
translated with `wslpath`; openssl opens the key by path), or, with no key, clones the Windows checkout and sets `origin` to GitHub.
Then `core.autocrlf=false` and `core.eol=lf`, `.venv` from the lock as CLAUDE.md builds it, `dbt/.venv` (`uv sync --frozen --project
dbt`), `npm ci` in `web/` when a Linux Node.js 24.16 or later is on PATH (skipped, and said, otherwise), `~/.local/bin/python` when
Linux has no `python` (the hook of `.claude/settings.json` starts `python`; a hook that cannot start lets the call through), and the
scratch root `~/pgdt_scratch`. No sudo, and running it again only brings each part up to date.

**3. A session.** In the Claude desktop app, start a session in the WSL environment on `Ubuntu-24.04` with the folder
`/home/<user>/pgdt/dev`. Check once in it that `command -v python` answers. Memory and skills live in the Linux home's `~/.claude`,
separate from the Windows `%USERPROFILE%\.claude`, and project memory is keyed by the Linux path of the checkout, so nothing from
the Windows sessions is there until the Lead copies it over. Host settings come from the Linux account's `~/.config/pgdt/host.env`
("Host settings").

**GitHub writes** go through `as_app.py` from the checkout, as on Windows, with `PGDT_APP_KEY` set as above: `python3
governance/as_app.py -- git fetch origin`, `-- git push origin <branch>`, `-- gh pr create ...`. Linux stores no credential, and
`gh` is not signed in.

**What still runs from Windows** until each Windows task retires: every task in `conf/deploy/host_tasks.yaml` `tasks`, from the
jobs checkout; `api_lan`, from the main checkout; and the Linux clone `~/pgdt/repo`, whose `origin` is the Windows checkout, so the
Lead still pulls `main` into the Windows checkout after each merge.

## Agent sandbox (2026-12-02)

The **agent sandbox** (`.devcontainer/`) is the container every writing agent works in on the shared Linux server, and the one the
project lead opens in VS Code. It holds the locked Python environment at `/opt/venv`, Node.js 24, uv and Claude Code at pinned
versions, and runs as the user `dev`. The image has no `gh` and no GitHub credential: an agent hands back a commit, and the Lead
pushes.

**Open it.** In VS Code, connect to the server with Remote-SSH, open the checkout, and run "Dev Containers: Reopen in Container".
Or, in a shell on the server, from the checkout:

```bash
devcontainer up --workspace-folder .
devcontainer exec --workspace-folder . bash
```

The first build installs the lock into the image and takes about two minutes; later starts reuse the image. The checkout is mounted
at `/workspace`. Claude Code's settings stay in a named volume of that container alone, `pgdt-agent-sandbox-claude-<devcontainerId>`,
across rebuilds; two containers never share login state or history. When the container is created, `.devcontainer/post-create.sh`
installs the project editable without its dependencies and, when the checkout has no `.venv`, links `.venv` to `/opt/venv`, so
`governance/verify.py` finds it.

**If the start fails, destroy the container.** `postStartCommand` runs the egress allowlist script, and `postCreateCommand` runs
before any rule exists. If `devcontainer up` (or "Reopen in Container") reports a failure, egress may be open: never use that
container. Remove it (`docker rm -f <container>`) and start again.

**Rootless Docker.** With rootless Docker, a mounted checkout's files belong to root inside the container, and `dev` cannot write
them. Clone inside the container instead of mounting (in VS Code, "Dev Containers: Clone Repository in Container Volume"), as the
trial on the ESI server did. Agent workers clone inside the container for this reason too (see the limits below).

**What the egress allowlist allows.** At every start, `postStartCommand` runs `sudo /usr/local/bin/egress-allowlist.sh`, and the
start waits for it. The container may then reach GitHub's published ranges (the `web`, `api` and `git` keys of
`https://api.github.com/meta`), `api.anthropic.com`, `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org`, dbt's package
registry `hub.getdbt.com` and `codeload.github.com`, where the registry's index points the package tarballs (for `dbt deps`; its
address is in none of GitHub's published ranges), and DNS through its own resolvers. Everything else is refused at once, the server's LAN included. IPv6 is disabled at start
(`--sysctl=net.ipv6.conf.all.disable_ipv6=1`); if it is still on and `ip6tables` cannot set DROP policies, the script stops. The
script ends with a self-check (`example.com` must fail and `api.anthropic.com` must answer); if it fails, the start fails. `dev`
may run that one command with sudo and nothing else. A name's addresses are resolved when the script runs; run the same command
again if a CDN moves one. The script needs the host kernel's `ip_set` and `xt_set` modules; without them it stops and says so.

**Limits of the egress allowlist.**

- DNS to the container's resolvers is open, so a DNS query can carry data out.
- GitHub's ranges allow any repository on GitHub, not only this one.
- The PyPI, npm and dbt Hub addresses are shared CDNs, which serve other sites too; `codeload.github.com` serves any
  repository's archive.
- "No credential" holds for the image, not for a mounted checkout: its git-ignored files or `.git/config` may hold one. Agent
  workers therefore clone inside the container instead of mounting a checkout.

**Change the list.** The egress allowlist is the two arrays at the top of `.devcontainer/egress-allowlist.sh`, `ALLOWED_NAMES` and
`GITHUB_META_KEYS`. Edit them, change `AGREED_NAMES` or `AGREED_GITHUB_KEYS` in `tests/unit/test_devcontainer.py` in the same pull
request, and rebuild the container ("Dev Containers: Rebuild Container", or `devcontainer up --remove-existing-container`). The
image holds a root-owned copy of the script, so an edit in the checkout changes nothing until the rebuild. The runner pool's image
is rebuilt by the scaler once the change is on main ("Runner pool on ESI").
The runner pool's image adds GitHub's published runner names to the same list, and only there ("Runner pool on ESI").

## A user-space host (no sudo) (2026-12-02)

A **user-space host** is a Linux account with no sudo, such as the account on the shared university server where the agent sandbox
runs. `orchestration/host/install_user_env.sh` sets it up: it changes nothing outside the account's home, needs no sudo, and a second
run changes nothing. Run it from the clone `~/pgdt/repo`:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --check   # reports only; exit 1 while anything differs or is missing
bash ~/pgdt/repo/orchestration/host/install_user_env.sh           # installs and fixes, then prints a summary
```

**What an administrator does, once.** The script verifies these and never installs them. A missing one is printed in the summary
with its command, for `<user>` the account, and the run exits 1; forward the printed lines. All of them:

```bash
sudo usermod --add-subuids <first>-<first+65535> --add-subgids <first>-<first+65535> <user>   # a free range of 65536 ids, for rootless Docker
sudo loginctl enable-linger <user>                                                           # the account's systemd runs with no one logged in
sudo modprobe -a ip_set xt_set                                                               # the agent sandbox's egress allowlist makes an ipset
printf '%s\n' ip_set xt_set | sudo tee /etc/modules-load.d/pgdt-egress-allowlist.conf        # ... and loads them after a restart
```

Rootless Docker itself is the account's own: its binaries in `~/bin` (`dockerd-rootless-setuptool.sh install`), its user unit
`docker.service`. The script checks that `docker info` answers as rootless and says what to do when it does not.

**What it installs and fixes.** Each download is checked against the checksum pinned in the table at the top of the script before
it is put in place, and a file it replaces is kept beside it as `<file>.before_<stamp>`.

- The buildx plugin, `~/.docker/cli-plugins/docker-buildx`, v0.39.1 (sha256 from the release's `checksums.txt`).
- uv into `~/.local/bin`, at the WSL installer's version, only when there is none (one of another version is left as it is).
- The devcontainer CLI (`@devcontainers/cli`, sha512 from npm's `dist.integrity`), unpacked into `~/.local/lib/pgdt/devcontainers-cli`;
  `~/.local/bin/devcontainer` starts it with nvm's newest Node, 20 or later (`nvm install 24` in a login shell first, if there is none).
- sops 3.13.3 (sha256 from the release's checksums file) and age 1.4.0 (`age`, `age-keygen`; sha256 of the release asset as GitHub
  shows it) into `~/.local/bin`; once the account has an age key, the sops rule `~/.config/pgdt/.sops.yaml` ("Staging on ESI").
- PATH for non-interactive shells: `~/bin` and `~/.local/bin`, in `~/.config/environment.d/50-pgdt-path.conf` (the account's systemd
  and its units) and in a marked block at the top of `~/.bashrc`, above Ubuntu's return for a shell that is not interactive, so
  `ssh <host> 'command -v docker uv devcontainer'` finds all three.
- `~/pgdt/repo`, `~/pgdt/setup` (a scratch area) and `~/pgdt/logs`, with their retention below. The script never makes the clone; it
  says how when `~/pgdt/repo` is not one.

**The timers.** Two are the unit files of `conf/deploy/systemd/common`, which every role installs (decision 0079); the script writes
each as it is into `~/.config/systemd/user` and enables it by its `[Install]` section. The third is systemd's own.

| timer | when | what |
|---|---|---|
| `pgdt-docker-hygiene.timer` | daily 04:30 Tokyo time, up to 30 minutes later | Docker's own prune: `docker image prune --force --filter until=24h --filter label!=org.opencontainers.image.revision` (the dangling images, with no tag and no digest reference, older than 24 hours and without the label `org.opencontainers.image.revision`; never `--all`, so tagged images, each recorded `<name>:<commit>` among them ("Images are built once per merge"), digest-referenced images and any image a container uses stay), then `docker buildx prune --force --max-used-space 20gb`; never a volume, never a container ("Runner pool on ESI") |
| `pgdt-disk-budget.timer` | daily 05:30 Tokyo time | `install_user_env.sh --disk-budget`: `du` of `~/pgdt` and of Docker's data root (inside rootless Docker's user namespace, where every file can be read) against `PGDT_DISK_BUDGET_GB`, 500 GB by default; over it, the unit fails |
| `systemd-tmpfiles-clean.timer` | daily | the retention in `~/.config/user-tmpfiles.d/pgdt.conf`: `~/pgdt/setup` 14 days, `~/pgdt/logs` 30 days, by age; `~/pgdt/repo` has none |
| `systemd-tmpfiles-clean.timer` (role `svc` only) | daily | Airflow's task logs, `~/airflow-pgdt/logs` of `pgdt-svc`: files older than 30 days are removed, the folder is kept; Airflow writes one file per task try and removes none |

```bash
systemctl --user list-timers 'pgdt-*'                     # when each runs next
systemctl --user --failed                                 # a budget over its limit shows here
journalctl --user -u pgdt-disk-budget.service -n 20       # the sizes of the last run
systemctl --user edit pgdt-disk-budget.service            # another budget: [Service] then Environment=PGDT_DISK_BUDGET_GB=800
```

No Healthchecks check pings these timers yet: the host has no state folder for the ping URLs, so a failed unit is the signal.

The script also writes the services of `user_host_services` of the same file, the runner pool's `pgdt-runner-scaler.service` and the
development database's `pgdt-dev-db.service`, and never enables or starts one: "Runner pool on ESI" and "Development database on ESI"
have that step.

That is the script's default role, `--role user`. With `--role stg` it sets up the staging account `pgdt-stg` instead: the same two
timers, no kernel modules, no devcontainer CLI and no backup tools, and the four staging units of `stg_host_services` ("Staging on ESI").
With `--role svc` it sets up the data platform account `pgdt-svc`: the same two
timers, no kernel modules and no devcontainer CLI, 7-Zip and rclone, and the unit files of `conf/deploy/systemd/svc` and the units of `svc_host_services` ("The data
platform on ESI").

## Runner pool on ESI (2026-12-02)

The **runner pool** runs the GitHub Actions jobs that need the development database, labelled `esi-db`, on the ESI server, one ephemeral
runner per job, each in its own container. It is GitHub's mainstream form for autoscaled self-hosted runners: for each runner the scaler
asks GitHub for a **JIT configuration** (`POST /orgs/Zetrach-Solution/actions/runners/generate-jitconfig`), which registers one runner
for one job, and starts one container with it; the runner takes one job, removes itself and exits, and `docker run --rm` removes the
container. GitHub's own autoscaler, Actions Runner Controller, does the same but needs Kubernetes, which the ESI server does not have; the
scaler is that controller's loop on the account's rootless Docker, without the cluster.

**Which runner takes which job** (the project lead, 2026-12-09). Every job that needs neither the database nor the Windows host runs on
GitHub-hosted runners (`ubuntu-latest`; the repository is public, so they cost nothing): in `gates.yml` the jobs `changes`, `web` and
`unit`, the whole suite on main (`full_suite.yml`, which also measures coverage), the end-to-end specs (`e2e.yml`, on request: eight
shards of `e2e`, `e2e_all`), the dependency review (`supply_chain.yml`), the reviewer, the `status` job of
`promote.yml`, the `apply` and `drift` jobs of `terraform.yml` (decision 0088), the agent jobs of `claude.yml`, the `admit` job of `claude_db.yml` and `claude_publish.yml` ("Agent jobs"). Only the jobs that
need the database run here, on runners labelled `esi-db`: the database job of `gates.yml` (on request) and the database agent job's
`work` (`claude_db.yml`; "The database job's runners", below; `DATABASE_JOBS` in
`tests/unit/test_runner_labels.py`). The jobs that stay on the Windows host's runners, and why, are listed in the same test
(`WINDOWS_HOST_JOBS`): the image build and the staging deploy. `promote.yml`'s `gate` takes the Windows host or `pgdt-svc`, as its
`plan` job chooses (`tests/unit/test_promote.py` holds both); its `deploy` is an ESI deploy job on `pgdt-svc`. The required check `unit tests (no database)` no
longer waits for the scaler. The few tests that run only on Windows skip themselves on Linux, so no CI job runs them (`full_suite.yml`
names them). The label `esi` is retired: no workflow selects it, `.github/runners.yaml` declares no runner with it, and the scaler does not serve it.

**One unit job** (2026-12-09): the required check `unit tests (no database)` is the single job `unit` of `gates.yml`, on a GitHub-hosted
runner. It sets the Python environment up once (`setup-pgdt`: uv from `astral-sh/setup-uv`, its cache keyed on `requirements_lock.txt`,
then the venv from the lock and the editable install of the repository), then runs pre-commit's manual stage (ruff; mypy, which also holds
that every import of `dt/` and `pipelines/` resolves, `pyproject.toml` `[tool.mypy]`; the database layer's pattern rules; the workflow linters) in the background
beside pytest with pytest-xdist over the runner's CPUs (`nproc`). Each is reported, so one failure never hides the other. A pull request runs only the tests its change reaches: on `pull_request` the step adds `--changed-from "$BASE_SHA"` (the
pull request's base), and `tests/conftest.py` lists `git diff --name-only BASE...HEAD`, asks `contract_scope.tests_needed` (the import
graph of `import_closure`, plus the tests that name a changed file in their text) and skips the other test files before importing them.
The first line of the pytest output says how many test files were selected, or why the whole suite runs: a change to a non-Python file, to
`tests/conftest.py` or another shared test file, to the lock or `pyproject.toml`, or a module that cannot be read. `workflow_dispatch`
gives no `--changed-from` and runs everything; `full_suite.yml` runs the whole suite on main after each merge. The ruleset's required check
`unit tests (no database)` holds the merge for this job; the reviewer does not read its log. `tests/unit/test_lock_change_gates.py` and `tests/unit/test_ci_shard.py` hold the
job's shape.

**The end-to-end specs run in eight shards** (2026-12-03), on request only (tiered gates, 2026-12-08; "Tiered gates" under
"The GitHub rulesets"): `e2e.yml` answers `workflow_dispatch` and nothing else, so no pull request or push starts it, and the ruleset
requires none of its checks. A manual run (an agent dispatches it through `governance/as_app.py`) runs every shard whatever changed. Each
shard runs on a GitHub-hosted runner: `actions/setup-node` installs the Node.js `web/.nvmrc` names, and `npx playwright install
--with-deps --only-shell chromium` the headless shell of the Playwright version `web/package-lock.json` locks, with its system libraries.
Its aggregate, `end-to-end (web/e2e)`, passes only when every shard passed. Each shard runs `npx playwright test` with
`PGDT_E2E_SHARD=I/8`, which `web/e2e/shard.ts` turns into the spec files whose path hashes to shard I, by the unit tests' rule
(`tests/ci_shard.py`). A spec file is the unit, not Playwright's `--shard`, which splits a file's three projects across shards: the skip
guard needs a test's three projects in one run.

The image carries what the database jobs call and cannot download through the egress allowlist: Python 3.12 and uv, Node.js of the major
`web/.nvmrc` names and Claude Code (for the agent job), curl and jq, and Debian's psql client (dt/db's DSN route runs it for the database
job). It also carries the locked Python environment (`/opt/venv`, built from `requirements_lock.txt` with every hash checked) and that
lock's sha256 beside it (`/opt/venv/.pgdt-lock-sha256`). `.github/actions/setup-pgdt` links the job's `.venv` to it when the checkout's
lock has that sha256 and then installs only the repository (editable, without dependencies). Any other lock builds `.venv` from the lock
and prints a warning that names both hashes, so the lock stays the only dependency truth and a stale image costs time, never correctness.
The scaler rebuilds the image when a change to any of its build inputs merges (`--rebuild-image`): every 5 minutes it hashes main's
entries for `IMAGE_INPUTS` in `orchestration/runners/scaler.py` (the Dockerfile, its `.dockerignore` and the three files the build
context lets in: the lock, the egress allowlist script and the runner entrypoint; `git ls-tree`, so the hash keys on content) and
compares the hash with the image's label `pgdt.runner-image.inputs`, which its build records. An image without the label, one built by
hand, is rebuilt once. Docker's build cache keys each layer on what it copies, so only the layers from the first changed input on are
built again. The scaler runs from the account's clone `~/pgdt/repo`, pinned to a release tag ("The clone of an ESI account"), and builds
from `origin/main`: a merge reaches the image without a move of the clone, but a change to the scaler itself runs only once the clone is
moved and the unit restarted.

| part | where | what |
|---|---|---|
| runner image `pgdt-runner` | `.devcontainer/Dockerfile`, stage `runner` | the agent sandbox plus `actions/runner` 2.338.2 (its sha256 checked before it is unpacked), run as `dev`; the egress allowlist runs at each start |
| scaler | `orchestration/runners/scaler.py`, run as `python3 -m orchestration.runners` | polls every 15 s; starts, reaps and deletes; standard library only, the host's Python 3.10 or later |
| user unit `pgdt-runner-scaler.service` | `conf/deploy/host_tasks.yaml`, `user_host_services` | the scaler, restarted on failure; written by `install_user_env.sh`, enabled by hand (below) |
| GitHub App `pgdt-runners` | key `~/.config/pgdt/runner-app.pem`, mode 0600 | organisation self-hosted runners (write) and actions (read); the scaler names the key by path and openssl signs with it |

**What a poll does.** The scaler serves the label `esi-db` alone (`--label esi-db` on `ExecStart` in `conf/deploy/host_tasks.yaml`,
the only value `--label` takes and its default). Each poll stops a pool container older than 6 hours; it deletes a registered pool runner
(one that carries `esi-db` and whose name begins `pgdt-esi-db-`) that is offline and has no running container; it reads the queued jobs
of `Zetrach-Solution/power-demand-digital-twin` that a pool runner can take (labels within `self-hosted`, `linux`, `x64` and `esi-db`, and
`esi-db` among them), and starts min(queued - idle, cap - running) runners, where idle is the running containers whose runner has no job
yet and the cap is `--max-database-runners` (6 on the host). Each container gets 6 CPUs, 16 GB of memory and 4096 processes, the
agent sandbox's capabilities (NET_ADMIN and NET_RAW, for the egress allowlist; IPv6 off), the labels `pgdt.runner-pool=esi-db` and
`pgdt.runner-pool.started=<Unix seconds>`, no Docker socket, no checkout, and no secret but its own JIT configuration, which reaches it in
an environment variable, never on a command line. Every runner mounts the scaler's copy of GitHub's `/meta` read-only (below), and the
database's network and files ("The database job's runners", below). Each action is one line in the unit's journal; no line carries the
key, the JWT, a token, a JIT configuration or anything of the database's files. The flags (`--max-database-runners`, `--max-age`,
`--cpus`, `--memory`, `--database-credentials`, `--state`, `--repositories`, `--runner-group-id`) change these for one run.

**GitHub's addresses come from the scaler.** Each container's egress allowlist needs GitHub's `/meta` (its address ranges and the
names a runner reaches). Read without a token, `/meta` counts against GitHub's limit of 60 requests an hour for one address, which every
container on the server shares: on 2026-12-04 the pool started about 260 containers in 25 minutes, `/meta` answered 403, and every
container exited at its start ("cannot read https://api.github.com/meta"); even without that churn the limit would cap the pool at 60
jobs an hour. The scaler now reads `/meta` with its installation token (5,000 requests an hour) when a runner is about to start and its
copy is more than an hour old, keeps it as `~/.config/pgdt/runner-pool/github-meta.json` (mode 0600, in a 0700 folder;
`PGDT_RUNNER_STATE` or `--state` names another folder), and mounts it read-only at `/etc/pgdt/github-meta.json` into every runner.
The script reads that file only when the runner profile holds and the file is root's (the mount); otherwise, as in the
agent sandbox, it asks api.github.com. Its first summary line names the source. A failed read keeps the last good copy (a `meta-failed`
line, tried again after five minutes); with no copy at all the runners start without the mount, as before. The script is part of the
image, so the image is rebuilt (below) for a change to it to reach the runners.

**Build the image.** On the server, from the clone `~/pgdt/repo` at the merged commit:

```bash
cd ~/pgdt/repo
docker tag pgdt-runner:latest pgdt-runner:prev                                     # the image before this build, for a rollback
docker buildx build --load --target runner -t pgdt-runner -f .devcontainer/Dockerfile .
docker run --rm --entrypoint /opt/actions-runner/bin/Runner.Listener pgdt-runner --version   # prints the pinned version
docker run --rm --entrypoint cat pgdt-runner /opt/venv/.pgdt-lock-sha256; sha256sum requirements_lock.txt   # the same hash twice
```

The build stops if the downloaded archive's sha256 is not `RUNNER_SHA256`. To raise the runner, change `RUNNER_VERSION` and
`RUNNER_SHA256` together, the hash from the release notes' `BEGIN SHA linux-x64` line, checked against the digest GitHub shows for the
asset on the release page.

**Try it before the unit.** A dry run reads GitHub and Docker, and starts, stops and deletes nothing:

```bash
cd ~/pgdt/repo
export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
python3 -s -E -m orchestration.runners --once --dry-run --docker ~/bin/docker   # begin, poll counts, a would-start line per runner
python3 -s -E -m orchestration.runners --once --docker ~/bin/docker             # one real poll: starts the runners a queued job needs
```

**Install the unit.** `install_user_env.sh` writes `~/.config/systemd/user/pgdt-runner-scaler.service` from
`governance/host_tasks.py render pgdt-runner-scaler.service` and reloads systemd; it never enables it. Once the image is built and the
key is in place:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh       # writes the unit with the others
systemctl --user enable --now pgdt-runner-scaler.service
```

**Check it.**

```bash
systemctl --user status pgdt-runner-scaler.service
journalctl --user -u pgdt-runner-scaler.service -n 50          # repository, begin, token, poll, start, stop, delete, refuse, transient, error lines
docker ps --filter label=pgdt.runner-pool=esi-db               # the pool's containers
```

**When the scaler exits** (fail fast, #1197). A fault that will not fix itself ends the scaler, so systemd sees it instead of a unit
that stays `active` while every poll fails. There are two exits:

- **Exit 2, a refused configuration.** Before its first poll (also under `--once` and `--dry-run`), the scaler reads each configured
  repository with a metadata-only token and logs one `repository full_name=...` line. If GitHub answers with another name (the
  repository was renamed and this checkout still carries the old one), or answers 404, or refuses that token, the scaler prints a
  `refused:` line and exits 2. A missing key or a repository outside the organisation also exits 2. `RestartPreventExitStatus=2` keeps
  systemd from restarting it, so the unit is `failed` at once. A transient failure at the check (a 5xx, 429 or the network) is retried
  with the poll's backoff and never fails the unit.
- **Exit 1, token requests refused in a row.** When GitHub refuses the installation token request (a 4xx other than 429) on
  `--max-token-failures` polls in a row (20, five minutes at 15 s), the scaler logs one `fatal` line and exits 1. A good token resets
  the count and a transient failure does not count. `Restart=on-failure` starts it again after 30 s. Five starts within an hour
  (`StartLimitIntervalSec=3600`, `StartLimitBurst=5` in `[Unit]`) leave the unit `failed`.

How it shows: `systemctl --user status pgdt-runner-scaler.service` says `failed` with the exit status, the journal's last lines are
the `refused:` or `fatal` line, and `systemctl --user show -p NRestarts pgdt-runner-scaler.service` counts the restarts. After the fix
(for a stale name: bring `~/pgdt/repo` to main through `install_user_env.sh`, or set `PGDT_RUNNER_REPOSITORIES`):

```bash
systemctl --user daemon-reload                                  # when the unit's text changed
systemctl --user reset-failed pgdt-runner-scaler.service        # clears `failed` and the start count
systemctl --user restart pgdt-runner-scaler.service
journalctl --user -u pgdt-runner-scaler.service -n 5            # one `repository full_name=...` line, then begin and poll
```

**Check an agent job on the pool.** Dispatch `claude_db.yml` on a small database issue ("Agent jobs"; trial T0 of decision 0066).

**Retention of the account's Docker stores.** The pool's builds and runs fill this account's rootless Docker; `pgdt-docker-hygiene.timer`
("A user-space host (no sudo)") trims it daily at 04:30 with Docker Engine's own prune commands, no program of ours:
`docker image prune --force --filter until=24h --filter label!=org.opencontainers.image.revision`, then `docker buildx prune --force
--max-used-space 20gb`, which trims the build cache to 20 GB, least recently used first, so a rebuild of `pgdt-runner` reuses its layers.
**What goes**: dangling images (no tag and no digest reference) older than 24 hours that do not carry the label
`org.opencontainers.image.revision`, and build cache beyond 20 GB. **What stays**: every tagged image, each recorded `<name>:<commit>` among
them, since the prune is never `--all` ("Images are built once per merge": no prune may remove a recorded image); every digest-referenced
image; and any image a container uses, running or stopped. Unused named images (old base images, third-party images pinned by digest) are not
pruned by this unit: a person removes them by name when the disk budget check, `pgdt-disk-budget.timer` (500 GB by default), fails. **Volumes and containers are excluded**: no command names `--volumes`, `docker volume` or
`docker system prune`, so the development database's data and its stopped container are never in reach. A dangling anonymous volume is a
throwaway's, left by a `docker rm` without `-v` or a `docker run` without `--rm`: fix that job, then delete it by name after reading the list,
`docker volume ls --filter dangling=true` and `docker volume rm <name>`. What Docker removed is in the unit's journal:

```bash
journalctl --user -u pgdt-docker-hygiene.service -n 60          # the last run: each deleted image and the space reclaimed
```

To install it after a pull request that changes the unit: `python -I ~/pgdt/repo/governance/host_tasks.py checkout --target clone --role <role> --to <tag>` ("The clone of an ESI account"), then
`bash ~/pgdt/repo/orchestration/host/install_user_env.sh` (it writes `pgdt-docker-hygiene.service` again and keeps the timer enabled), and
`systemctl --user start pgdt-docker-hygiene.service` for a first run now.

**Stop it.** `systemctl --user disable --now pgdt-runner-scaler.service`: no runner starts after that, and each running container
finishes its job and exits. To end them at once as well: `docker ps -q --filter label=pgdt.runner-pool | xargs -r docker stop`.
The runners they leave registered and offline are deleted by the scaler's next run, or under Settings, Actions, Runners.

### The database job's runners (label esi-db, 2026-12-03)

The gates workflow's database job (`contracts, golden, imports (needs the database)`) runs on `[self-hosted, linux, x64, esi-db]` and
reads the development database on ESI ("Development database on ESI") as `pgdt_ci_ro`. Only a runner labelled `esi-db` can take it, and
it takes nothing else (`tests/unit/test_runner_labels.py`, `DATABASE_JOBS`). Beside what every pool container gets, the scaler gives such
a runner, and no other:

| what | how |
|---|---|
| the network `pgdt-dev` | `--network pgdt-dev`, where the copy answers as `pgdt-dev-db:5432` (no port of it is published) |
| the read-only role's two files | `--mount type=bind,source=~/.config/pgdt/dev-db/runner,target=/etc/pgdt/ci-ro,readonly` (`PGDT_RUNNER_DB_CREDENTIALS` names another folder): `dsn` and `pgpass`, which `db/dev_database.py` writes. The scaler checks the folder before each start and never reads a file in it: exactly those two plain files, none writable by others, inside a folder only this account may enter; otherwise it logs one `refuse-start` line and starts no database runner, and the job waits |
| `PGDT_CI_RO_DSN_FILE=/etc/pgdt/ci-ro/dsn` | an environment variable naming the file; the DSN holds no password. The job sets `DT_DB_ROLE=pgdt_ci_ro`, so dt/db connects over that DSN and nothing else |
| the password file | the entrypoint copies `pgpass` to `~/.pgpass` with mode 0600 (libpq ignores a password file others may read) and sets `PGPASSFILE`; nothing prints it |
| `pgdt-dev-db:5432` through the egress allowlist | `egress-allowlist.sh` admits TCP to that port of the address `pgdt-dev-db` resolves to, by its own rule, only when the runner profile holds and `/etc/pgdt/ci-ro` is a root-owned folder (the mount: rootless Docker shows the account as root, and `dev` cannot make a folder under root's `/etc/pgdt`). When the name resolves to nothing (the copy is stopped) no rule is added and the start says so; the job's first step then fails by name |

**The role's connection limit follows the runner cap.** Every database runner connects as `pgdt_ci_ro`: three connections each (dbt's one
thread, the `ci` target's `threads` in `dbt/profiles.yml`, and two sessions of the job's own), so the limit is the cap times three plus a quarter
of headroom: 24 for the cap of 6 (`db/migrate_075_ci_ro_connection_limit.sql`). Raising `--max-database-runners` or `threads` raises the limit in
a new migration, in the same pull request. A refusal that still happens (`too many connections for role "pgdt_ci_ro"`) is capacity, not code:
dbt retries its connection (`retries` of the `ci` target). Open for the Lead: the gates' database job has no retry step of its own
(a workflow change), and PgBouncer in front of `pgdt-dev-db` is not set up.

At most six run at once (`--max-database-runners 6` in `conf/deploy/host_tasks.yaml`). The role's connection
limit above (24) leaves a quarter of headroom over six runners. The merge queue runs no database job (epic #1392) and the database job runs on request
only, so the six serve that job and the database agent jobs, whose `work` takes one each. One is started only for the database job itself: a
queued job of `.github/workflows/gates.yml` named `contracts, golden, imports (needs the database)`, or for the job `work` of
`.github/workflows/claude_db.yml`, of a run whose head repository is this repository. Any other job that asks for `esi-db` is refused and logged once (`refuse ... label=esi-db`). Since 2026-12-04 the job is queued
for every ready pull request, not only one that needs the database: it no longer waits for `changes`, and its own first step (`scope`)
asks the base's `contract_scope.py --needs-db-job` about the merge commit's files (`git diff HEAD^1 HEAD`). When the answer is
`false` every later step is skipped and the job succeeds within seconds of its start, so a front-end pull request holds a database
runner for that long; one that needs the database no longer waits a runner wave for `changes` (27 s queued and 12 s run at the
median) before its own runner can start. The job's first step
refuses a set `DT_DB_CONTAINER` or `DT_DSN`, a missing DSN file and a missing psql client, and requires dt/db to report the route `dsn`,
the role `pgdt_ci_ro` and the database's `current_user` `pgdt_ci_ro`; the next registers the password with the runner as a secret
(`::add-mask::`, read from `PGPASSFILE`, never printed), so no later step's output can show it.

**Golden beside the contracts** (2026-12-04). One step, `contracts and the golden reference`, starts `golden.py --check` in the
background on every run, builds dbt's environment and runs the contracts in the foreground, then prints golden's output whole, ending
with its own time (`golden: <n> s`); it fails when any check in it failed and names which. Both only read the database, so the step takes the
longer of the two, not the sum. Golden after the contracts when the state contracts run was tried (#419) and saved nothing: C1's time
is its read of the estimation input on a loaded host, 868 s with golden after the contracts against 829 s beside them (#414), and golden
then added its own 128 s.

**dbt's tests beside the contracts** (E29, 2026-12-04). The same step runs `dbt test --target ci --select path:tests/contracts`, the
data tests that take over contracts, in the background as soon as dbt's environment is built, so it adds nothing to the step's time;
its output is printed whole after the contracts, under `==== dbt's tests of the contracts (exit <n>)`, and its failure fails the step
and is named (`::error::dbt's tests of the contracts`). The ci target (`dbt/profiles.yml`) connects as `pgdt_ci_ro`, with the host,
port and database of the DSN file (read by dt/db's own reader) and an empty password, so libpq reads `PGPASSFILE`: no new secret.
`dbt/macros/guards.sql` lets that target run `dbt test` alone, refuses `--store-failures` and any test's `store_failures`, and before
the first test asks the session for the role, a read-only transaction and the copy's mark (`pgdt.copy = development`), so it never
runs on the warehouse of record. dbt's `run_results.json` is kept as the run's artifact `dbt-run-results-<run>-<attempt>` for seven days. dbt runs
every test the path selector `path:tests/contracts` finds, so the folder's README (`dbt/tests/contracts/README.md`) is the list of what it holds; a
test whose migration is not applied returns no row and logs PENDING. On production the Airflow DAG `pgdt_verify` runs the same selection every night,
read only, beside the runner (`dbt/README.md`, "On production, every night").

**The golden reference's record** (2026-12-03). The job's golden check is skipped, with the reason in its log (`SKIP: the stored state
was not read again: reused the pass of ...`), while the database fingerprint (`pg_current_wal_lsn()`, the server's start time, no
unlogged table) and the hash of every file the check reads are those of a pass recorded within the last day
(`governance/state_cache.py`, the state contracts' mechanism, a record of kind `golden`). The container is new for each job, so the
record (`golden_pass.json`, a few kilobytes) is kept in GitHub's Actions cache under `pgdt-golden-pass-<run>-<attempt>`: restored from
the branch's own saves or main's, saved only after a check that wrote a new one. GitHub's cache service is reached through the names
the runner image's egress allowlist already admits for a runner; if it is not, both cache steps warn (two minutes at most each) and the
check runs in full, as before. To force a full read, delete the `pgdt-golden-pass-` caches under Actions, Caches, or wait a day.

A `refuse-start` line (the database runners' folder refused, so no database runner starts and the job waits in GitHub's queue) goes to
the unit's journal only. No alert path reaches the scaler today: the dead-man switch (`orchestration/liveness_ping.py`, Healthchecks)
needs a check of its own, its URL file under a state folder the ESI account does not have, and a period, none of which exists for the
scaler. Until one is added, the waiting required check on the pull request is the signal, and `journalctl` says why.

**A job queued with no runner (2026-12-06).** Symptom: a job labelled `esi-db` stays `queued` for many minutes while the scaler's
`poll` lines say `queued=0` (on 2026-12-06 a database job of a gates run waited 30 minutes after the scaler had started one
runner for it, and that runner took another job). A queued job that never gets a runner looks like a healthy queue. Remedy by hand:
cancel the run, then rerun the failed jobs; a new runner starts within a minute. The scaler now guards against it: it also reads the
newest page of runs that are not completed, whatever the status filters list, and a job queued longer than `--stale-minutes` (default
10) while no pool runner is online and idle is logged `stale job=<id>` and gets one more runner. The change reaches the host only
when the scaler's checkout there moves (#476); until then, use the manual remedy and look for `stale` in the journal afterwards.

**Enable it, once, on the ESI account.** The copy must be live first ("Development database on ESI"). The pull request that moves the
job runs its own database job before it merges, and its `gates.yml` already asks for `esi-db`, which the unit's scaler (main's code)
does not serve. The branch's scaler serves it instead while the unit is stopped: two scalers side by side would each delete what they
take for their own offline runners. While the unit is stopped and the trial runs in the foreground, the trial scaler is the only one.

```bash
git -C ~/pgdt/repo fetch origin <branch> && git -C ~/pgdt/repo worktree add --detach ~/pgdt/trial-db-job FETCH_HEAD
cd ~/pgdt/trial-db-job
python3 db/archive_warehouse.py devdb runner-files                  # ~/.config/pgdt/dev-db/runner/{dsn,pgpass}; prints neither
stat -c '%a %n' ~/.config/pgdt/dev-db ~/.config/pgdt/dev-db/runner ~/.config/pgdt/dev-db/runner/*   # 700, 755, 644, 644
db="$(sed -n 's/.*dbname=\([^ ]*\).*/\1/p' ~/.config/pgdt/dev-db/ci_dsn)"
docker exec pgdt-dev-db psql -U postgres -d "$db" -v ON_ERROR_STOP=1 -c "ALTER DATABASE \"$db\" SET pgdt.copy TO 'development'"   # the copy's mark, once for the copy restored before it (a restore sets it since)
docker buildx build --load --target runner -t pgdt-runner -f .devcontainer/Dockerfile .     # psql and the new entrypoint
docker run --rm --entrypoint psql pgdt-runner --version             # the client is there
export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
python3 -s -E -m orchestration.runners --once --dry-run --docker ~/bin/docker   # no refuse-start line
systemctl --user stop pgdt-runner-scaler.service                    # main's scaler stops: the running containers finish their jobs
python3 -s -E -m orchestration.runners --docker ~/bin/docker        # the branch's code; Ctrl-C once the pull request's database job has started
docker ps --filter label=pgdt.runner-pool=esi-db                    # wait until none is left whose runner has not connected: main's code would delete it
systemctl --user start pgdt-runner-scaler.service                   # main's scaler again
```

Until the merge the database job of another pull request waits. Once the pull request has merged and `~/pgdt/repo` is at the merged
commit:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh             # the unit, now with PGDT_RUNNER_DB_CREDENTIALS
systemctl --user restart pgdt-runner-scaler.service                 # main's code from now on
cd ~ && git -C ~/pgdt/repo worktree remove ~/pgdt/trial-db-job
```

**Check it.**

```bash
journalctl --user -u pgdt-runner-scaler.service -n 50 | grep -E 'label=esi-db|refuse-start'
docker ps --filter label=pgdt.runner-pool=esi-db                   # at most six, while database jobs run
```

In the job's log the first step ends with `database answering as pgdt_ci_ro`, and the container's start (`docker logs` of a running
one) has the line `egress-allowlist: database runner: pgdt-dev-db (...) on TCP 5432 allowed`.

**Undo.** Stop the unit (`systemctl --user disable --now pgdt-runner-scaler.service`), then
`docker ps -q --filter label=pgdt.runner-pool=esi-db | xargs -r docker stop` and
`rm -r ~/.config/pgdt/dev-db/runner`. The database job then waits in GitHub's queue until a pull request moves it elsewhere.

**Fork safety.** The scaler starts a runner only for a job of a configured repository, and only when the run's head repository is the
run's own: a run from a fork's pull request, or one a fork's run chained to, is refused and logged once. That alone limits what the
scaler counts, not what a started runner takes: GitHub gives a waiting job to any idle runner whose labels match, from any repository
the runner group allows. So the scaler also reads a refused run's jobs, as data, and holds the label `esi-db` while a refused run has a
queued job a pool runner could take (any job that label matches, not only the database job): it asks for no JIT configuration, stops
the idle containers, and logs `hold` once for each such job; a pool container found running a refused run's job is stopped. A hold
lasts until the run is cancelled (the remedy: cancel it in the Actions tab) or GitHub drops the job after 24 hours in the queue; the
database jobs wait meanwhile. What remains is the moment between a poll and the next (15 s), in which a runner already idle could take a fork's
job that was just queued; the approval of a fork's runs (the repository's and the organisation's setting, "Require approval for all
external contributors"; a hand setting, as "GitHub settings as code (Terraform)" says) stands before it.
The runners join the organisation's group `esi` (id 3, made 2026-12-02 through the runner App): its visibility is `selected`, with this
repository alone, and `allows_public_repositories` is false. It becomes true only for the public repository, once these guards are on
its main, by the project lead's word. The group `Default` (id 1) holds no runner of the pool. A runner labelled `esi-db` holds the
read-only role's files, so a job that reaches one (any pull request of this repository can change `gates.yml`) can read the copy as
`pgdt_ci_ro`, as it could on the Windows contracts runners.

Every job of every workflow that can run on a self-hosted label also carries, at the end of its `if`, the condition that the event's
head is this repository (`github.event_name != 'pull_request' || github.event.pull_request.head.repo.full_name == github.repository`,
the same for `pull_request_target` and the review events where the workflow has them, and
`github.event.workflow_run.head_repository.full_name == github.repository` for `workflow_run`), and no workflow that a comment, an issue
or a star can start has a self-hosted job, and no job of a `pull_request_target` or `workflow_run` workflow, on any runner, checks out
anything but the default branch (`governance/runner_labels.py`, `fork_findings`; `tests/unit/test_runner_labels.py`). For
`pull_request_target` and `workflow_run`, GitHub runs main's copy, so the condition holds against any fork; for `pull_request` it runs
the fork's own copy, which the fork can change, so there the condition is defence in depth and the boundary is the approval of a fork's
runs, the scaler's hold above, and, on the Windows host (whose runners stay registered between jobs), runner groups restricted to main's
workflows (the publication settings). A skipped job counts as passed for a required check, so a fork's pull request shows the
unit tests green without running them. A fork's pull request is never merged on its checks: its change is read and taken into a branch of
this repository, whose pull request runs every check.

**Limits of the runner's egress.** The runner image allows what the agent sandbox allows, and the names GitHub publishes for a
self-hosted runner (`domains.actions_inbound.full_domains` of `https://api.github.com/meta`, about 220 names, the wildcards left out),
each by the addresses it resolves to when the container starts. A job that reaches a host off that list (a wildcard-only host, or an
action that downloads from elsewhere) fails, and the list is widened in `egress-allowlist.sh` and its test. The addresses are shared
CDN and cloud addresses that serve other sites too, and DNS is open, as in the sandbox.

**Retire condition.** The pool retires when this repository's CI leaves self-hosted runners on the ESI server, for GitHub-hosted
runners or for Actions Runner Controller on a Kubernetes cluster. Then: disable the unit and stop the pool's containers (above), and one
pull request removes the unit from `user_host_services` and `install_user_env.sh`, `orchestration/runners/`, the `runner` stage of
`.devcontainer/Dockerfile` with its line in `Dockerfile.dockerignore`, the runner profile and the database lines of
`egress-allowlist.sh`, `runner_files` of `db/dev_database.py`, this section and the glossary rows.

## Agent jobs (decision 0066)

An **agent job** is a writing agent run as a CI job: Anthropic's own GitHub action, `anthropics/claude-code-action` (pinned by commit,
the same commit as the runner image's `CLAUDE_CODE_ACTION_SHA`), for one issue, ending in a pull request that goes through the normal
gates. The Lead session does small issues itself; agent jobs are for long, Linux-only or database work. The parts:

| part | what |
|---|---|
| `.github/workflows/claude_admit.yml` | the job `admit`, first in both workflows (GitHub-hosted, no secret); every later job needs it. The account that asked (the event's sender; for `claude_db.yml`, the last account that added `agent:work`) must be `project_lead_login` or `bot_login` of `governance/policies/merge_gate.yaml`, read with `yq`, or, on an agent pull request only, the reviewer App (`reviewer_login`), whose comment is the automatic revision request ("Revise one"). The author of the issue or pull request must be one of them, or an owner, member or collaborator: its title and body become the model's task. An issue must carry `agent:work`; a pull request must be an agent pull request of this repository (branch `claude/...`). Once it admits, it uploads the artifact `admit-<run id>`, `{"number": N, "revision": true|false}` from the caller's event (for `claude_db.yml`, its dispatch input, never a revision), before the model runs; an artifact's name is unique within a run |
| `.github/workflows/claude.yml`, job `agent` | the label `agent:work` on an issue without `agent:db`, or a comment that begins `@claude` on an issue carrying `agent:work` or on an agent pull request (by hand, or the reviewer App's automatic revision request, "Revise one"), once `admit` let it in. GitHub-hosted. The model runs with the job's read-only token and no secret but its own (`CLAUDE_CODE_OAUTH_TOKEN`); it commits on `claude/issue-<n>-<run id>`, or on the pull request's branch for a revision, and never pushes. The job uploads its commits as a git bundle and `result.json` (the issue's number, the pull request's text and `no_commit`, true when the run made no commit), as the artifact `agent-<run id>` |
| `.github/workflows/claude_publish.yml` | a `workflow_run` workflow, started when a run of `claude.yml` or `claude_db.yml` completes (GitHub's security research pattern for an unprivileged job followed by a privileged one, from its guide to preventing pwn requests: GitHub runs main's copy, GitHub-hosted, a fresh runner). Its job `publish` publishes only when that run succeeded on main, and ends green when the run made no artifact; a run whose model job failed, was cancelled or timed out is reported on its issue instead ("When the model's job stopped" below). It downloads `agent-<run id>` and `admit-<run id>` from the triggering run (`actions: read`), takes `number` (an integer) and `revision` (true or false) from `admit-<run id>` alone, validated as data, once the REST API shows it is the one artifact of that name and was created before the model's job started (the model's job may hold the run's artifact token, with which a replacement would get a new id and a later time), and downloads it by that id, never from the model's `result.json` (whose title and body are the pull request's text, and a different number in which is refused), reads the bundle as data, pushes the commits as the model made them (no rebase: "When main moved" below), and refuses it, pushing nothing, when a commit changes `.github/actions/`, `.github/workflows/`, a `.gitattributes`, or a compiled file (`*.pyc`, `*.so`, `*.dll`, `*.exe` and the like), is authored or committed by anyone but `pgdt-agents[bot]`, is a merge, shares no history with main, or when the diff exceeds 5 MB, holds a private key block or the value of `CLAUDE_CODE_OAUTH_TOKEN` (read by that check step alone, as the workflow's own secret). Any other secret is left to GitHub's push protection. Only then it mints the agents App's token (environment `agent-job`), pushes (a fast-forward), opens the pull request (`Closes #<n>`) and turns on GitHub's auto-merge (method `MERGE`) |
| `.github/workflows/claude.yml`, job `database` | the label `agent:work` on an issue that already carries `agent:db`: once `admit` let it in, dispatches `claude_db.yml` on main with the agents App's token, limited to actions write (environment `agent-job`). An issue event may start no self-hosted job (`governance/runner_labels.py`, `fork_findings`: anyone can open an issue). Not the job's own token: GitHub starts no workflow for an event that `GITHUB_TOKEN` caused (`workflow_dispatch` excepted), so the completion of a run it dispatched never starts `claude_publish.yml`, and that run's pull request never opens (run 49606614688, #1172) |
| `.github/workflows/claude_db.yml` | `admit`, then the model's job for the database: `work` on a runner labelled `esi-db`, the only runners that reach the development database (the scaler starts one for it by its name, `AGENT_WORKFLOW` and `AGENT_WORK_JOB_PREFIX` in `orchestration/runners/scaler.py`), where nothing runs after the model but the bundle and its upload; `claude_publish.yml` then publishes, hosted |
| `.github/workflows/agent_dispatch.yml` | the work queue's dispatcher (GitHub-hosted, the agents App's token limited to issues write and actions read, environment `agent-job`): on `agent:ready` added, on any issue closed, on a completed run of `claude.yml` or `claude_db.yml`, and on `workflow_dispatch`, it swaps `agent:ready` for `agent:work` on the oldest queued issues whose blockers are all closed, while the agent jobs in flight stay under the cap. No `schedule:` (decision 0070) |
| `.github/onloop/agent_job.prompt.md` | the domain brief the model reads first, after `CLAUDE.md` (a reserved path) |

**Queue one.** Add the label `agent:ready` to an issue, as the project lead or through `governance/as_app.py` (the agents App). The
dispatcher, `agent_dispatch.yml`, starts it by adding `agent:work` when a slot is free (see "The cap") and every issue it is blocked by is
closed: GitHub's own "blocked by" links (REST `issues/{n}/dependencies/blocked_by`), and the `Blocked by #N` lines of the form's
Dependencies field. Oldest issue first. Closing a blocker starts the dispatcher, so its dependents start without anyone relabelling them;
a held issue need not even carry `agent:ready` (#1334): when an issue closes, the dispatcher adds `agent:ready` to each issue it was
blocking (GitHub's own "blocked by") that waits for nothing else, carries none of `agent:ready`, `agent:work` and `needs-human`, and is a
spec (a heading `Done when` or `Acceptance`) written by `project_lead_login` or `bot_login`. So record a held issue's blockers natively.
Removing a dependency starts no workflow, so dispatch the dispatcher by hand then
(`python governance/as_app.py -- gh workflow run agent_dispatch.yml`). It applies admit's rule to the queue: the last account that added
`agent:ready` must be `project_lead_login` or `bot_login` of `merge_gate.yaml`, or the issue is skipped with a warning in the run's log
(admit then sees only the agents App, which added `agent:work`). The Lead session no longer decides when a job starts and no longer
releases held issues (decision 0078, pull request #895). When the task reads the development database, add `agent:db` before `agent:ready`.

**Start one at once.** Add the label `agent:work` instead, as the project lead or through the agents App; a label added by anyone else
starts nothing. This skips the queue and the cap (the dispatcher only removes a leftover `agent:ready`). When the task reads the
development database, add `agent:db` first: only the `agent:work` event starts a run. By hand, for the database route:
`python governance/as_app.py -- gh workflow run claude_db.yml -f issue=<n>`. The form `.github/ISSUE_TEMPLATE/agent_work.yml` is the
recommended shape of the body, never a rule; it adds no label.

**Revise one: the automatic loop.** An agent pull request (author `pgdt-agents[bot]`, branch `claude/...` of this repository) is
revised without anyone in between. The job `revise` of `.github/workflows/reviewer.yml` runs when the reviewer's advisory comment review lists blocking findings at a head,
and when a run of `gates.yml` on the pull request fails (`workflow_run`, main's copy). It posts, as the reviewer App, a comment that begins
`@claude`: the review's body, or each failed job's name and the last 80 lines of its log, after its pytest `FAILED` and `E ` lines (read
through the job-log endpoint; a job whose log cannot be read asks for nothing, and the pull request gets `needs-human` and a note with the
run's link instead). `claude.yml` takes that comment as a revision
run (`claude_admit.yml` admits the reviewer App on an agent pull request only); the model commits on the pull request's branch,
`publish` adds the commits as a fast-forward, and the new head is reviewed and checked again. `governance/review_decision.py`
(`revision`) decides, and `tests/unit/test_review_decision.py` pins it:

- one request per head: a review and a red check of the same head ask once (the comment carries the head in a marker);
- at most three rounds per pull request, counted as the reviewer App's comments that begin `@claude`. The fourth time, the job adds the
  label `needs-human` and a note, and asks no more. While a pull request carries `needs-human`, nothing is asked automatically, so a
  person who takes one over adds the label;
- never a person's pull request, nor a Lead pull request on a branch that is not `claude/...` (the Lead's pull requests are the agents
  App's too: the branch tells them apart).

**Revise one by hand** (an override). As the project lead or the agents App, write a comment that begins `@claude`, then what to change,
on the agent pull request; it does not count as a round. A review or an inline review comment of a person does not start a run, and no
label does: `agent:revise`, the retired pipeline's label, started nothing on 2026-12-12 because no workflow answers it (`claude.yml`
answers `issues: labeled` for `agent:work` only, and a label on a pull request is a `pull_request` event). A comment that begins
`@claude` is the one trigger of a revision.

**When main moved.** `publish` pushes the commits as the model made them: the required check is not strict, so a pull request based on
an older `main` merges as it is and its checks run on the merge commit. A conflict with `main` shows on the pull request. The loop does not
resolve it: no check runs on a conflicting pull request, and a revision cannot merge `main` in (`publish` takes linear commits only), so
a person resolves it, or closes the pull request and labels the issue again. A revision goes onto its branch as a fast-forward
only; one whose branch moved during the run is refused, and a comment that begins `@claude` asks again. A new pull request's commits
that no longer apply to `main` as it is now are refused too, and the issue is queued again once (#1333): `publish` posts a fixed comment
with the run's link and a marker, removes `agent:work` and adds `agent:ready`, so the dispatcher runs the job on the current `main`. When
the agents App's comments on the issue already hold that marker, it adds `needs-human` instead.

**When the run made no commit** (issue #756). The model's job writes `no_commit: true` into `result.json`. `publish` then pushes nothing:
with an agents App token limited to issues, it posts a fixed comment with the run's link (no text the model wrote reaches the issue),
removes `agent:work` and fails. Read the run's log, fix the issue's body (the job reads the title and body, and the comment that started
it, never other comments) and label it again. The model's job itself stays without any token that writes. Approval: the project
lead, 2026-12-11, recorded on #756 (issuecomment-7605345714): `issues: write` is used only for a fixed-text comment and the `agent:work`
label removal on a no-commit run; no model output is posted.

**When the model's job stopped** (#1924). A job that reaches its `timeout-minutes` is cancelled, and none of its later steps runs, so
the run itself can say nothing: run 51412254124 of `claude_db.yml` left #1924 with no comment, no branch and `agent:work`. `publish` follows
every completed run, so it reports one whose model job had a runner and then failed, was cancelled or timed out (GitHub's record of
that job; a job cancelled while it waited in the issue's concurrency group is left alone, since its replacement is on its way). It
dates admit's record as above, then the step that serves the stale base posts a fixed comment with the run's link, how the job ended
and after how many minutes, and queues the issue again once (`agent:work` off, `agent:ready` on); when the agents App's comments
already hold this reason's own marker, it adds `needs-human` instead. A pull request's revision run, or an issue that no longer
carries `agent:work`, gets the comment alone. The publish run then fails, as for no commit.

**What the model may do.** `claude_args` in each workflow: the model `claude-opus-5-5`, at most 300 turns, a 60-minute job. Allowed
without review: the file tools, `git` status, diff, log, show, add, commit, rm, mv and restore, `.venv/bin/python`, `npm --prefix web` and
`uv pip compile`. Denied: the web tools, git's push, remote and config commands, every `gh` command, `curl`, `wget`, `sudo`, `docker` and
`ssh`. Any other command is left to the action's permission mode; the model holds no credential that writes to GitHub in any case. What
reaches `main` is then guarded by `publish` and by the merge: the required check, code-owner review (`.github/CODEOWNERS`) and the
contracts. An approval goes stale on any new push, so a revised pull request needs a fresh approval.

**The database, read only.** `claude_db.yml` reads the development database as `pgdt_ci_ro`, the role CI's database job uses
(`db/migrate_072_ci_ro_role.sql`): it selects and writes nothing (`default_transaction_read_only`). Its
first step stops the job unless the session is that role and read only. The role reads `validation`, and the brief forbids row values in
any commit, pull request text or comment.

**The cap.** One run per issue at a time (the concurrency group `claude-<n>`). Across issues, the dispatcher starts queued work only while
the agent jobs in flight, the runs of `claude.yml` and `claude_db.yml` that are requested, queued, pending, waiting or in progress, number
fewer than the repository variable `AGENT_JOB_MAX_RUNNING` (3 when unset; the project lead tunes it for spend). One dispatcher runs at a
time (its concurrency group `agent-dispatch`), and it waits, at most a minute, until GitHub lists the runs it just started, so the next one
counts them. A comment run that ends skipped counts for the seconds it is queued. A label `agent:work` added by hand is not held back.
Database runs are also capped by the `esi-db` runners the scaler may start (`--max-database-runners` in `conf/deploy/host_tasks.yaml`).
Every run spends the one subscription the desktop sessions share (`CLAUDE_CODE_OAUTH_TOKEN`).

**Set it up, once (the project lead, on GitHub).** The labels `agent:ready`, `agent:work` and `agent:db` (`infra/terraform/github/main.tf`,
applied by the Operator; a label it has never adopted is created first, as the import expects it to exist). The repository variable
`AGENT_JOB_MAX_RUNNING`. The environment `agent-job`, deployment branches main only (`infra/terraform/github`, "GitHub settings as code
(Terraform)"), and its secret `PGDT_AGENTS_KEY_PEM`, the agents App's key. The secret `CLAUDE_CODE_OAUTH_TOKEN`. The agents App's
permissions on this repository: contents, pull requests, issues and actions write (the dispatcher counts runs with it; `claude.yml`'s
`database` dispatches `claude_db.yml`, and the Lead dispatches `promote.yml`). Actions write was approved by the project lead on
2026-12-16, in their own review https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1211#pullrequestreview-6365756712; every step that mints an agents App token asks only for the permissions that step uses.
For the revision loop, the reviewer App's key `PGDT_REVIEWER_KEY_PEM` (the review's own) and its pull requests write; the label
`needs-human` is made by the first cap that adds it (the REST call that adds a label creates one the repository does not have yet).

**Stop one.** Cancel the run (`python governance/as_app.py -- gh run cancel <run id>`); after the pull request opened, close it and
delete its branch.

**Measure it.** Lead time, from the label to the merge, and rework rate, the share of agent pull requests that took a commit by anyone
but the bot or were closed unmerged, both from GitHub's own records of the issue and the pull request. The trial of decision 0066 (T0 to
T3) runs on this pipeline; T0 is one run of `claude_db.yml` on a small database issue.

## Staging on ESI (2026-12-03)

Staging on the ESI server runs one release under its own account, `pgdt-stg` (a user-space host: no sudo, rootless Docker, linger):
the three images of a release bundle, each pinned by digest, and the publication database restored from the bundle's snapshot. That
is all it holds: the schemas `pub`, `pub_internal`, `metadata` and `tenancy` of one sealed run, nothing of the warehouse
and no Keycloak, so the public pages and the public copy are what can be walked there. Only the proxy is published, on
127.0.0.1:18443 of the server, and it is reached through SSH port forwarding over the VPN. The loopback of a shared server is shared
by its other accounts too; with no Keycloak, no token can be issued, so what answers there is only what needs no sign-in.

| part | where | what |
|---|---|---|
| user units `pgdt-stg-pubdb`, `pgdt-stg-api`, `pgdt-stg-web` | `conf/deploy/host_tasks.yaml`, `stg_host_services`, `staging` | one container each, on the Docker network `pgdt-stg`, each `docker run --pull never` of a pin; the database on its release's volume `pgdt-stg-pub-<tag>`, the proxy on 127.0.0.1:18443 (Caddy's internal CA) with its release's basemap volume `pgdt-stg-basemap-<tag>`; written by `install_user_env.sh --role stg`, enabled by hand (below) |
| served file | `~/pgdt/staging/current.env` | the tag, the three pins and the two volumes (database, basemap) the units run; written only by `staging_deploy.py bundle` and `rollback`, holds no secret |
| staging deploy log | `~/pgdt/staging/deploys.jsonl` | one line per `bundle` and `rollback`: time, action, outcome, tag, commit, run, pins, volumes, and the line a rollback goes to; one `refused` line per refused `images` (below) |
| release bundles | `~/pgdt/staging/releases/<tag>/` | copies of `conf/deploy/build_bundle.py`'s folders ("Building a release bundle"); private: they hold the members' content, so `bundle` refuses one that group or other may read |
| secrets | `~/.config/pgdt/staging.sops.env`, mode 0600 | the four database passwords, encrypted with SOPS to the account's age key; the rule `~/.config/pgdt/.sops.yaml` is written by `install_user_env.sh` from the key's public recipient |
| age key | `~/.config/sops/age/keys.txt`, mode 0600 | made by the Lead on the server, once; never copied, never in the repository |

**How the secrets reach a container.** A unit that needs one runs `sops exec-env --same-process` on the encrypted file: the decrypted
values exist only in the environment of the one shell that starts the container, and `docker run --env NAME` passes each by its name.
No value is on a command line or in a unit's text; the API's connection strings are composed in that shell from the role passwords.
Docker itself keeps a running container's environment in clear, in its own state (`docker inspect`, the container's `config.v2.json`
under the account's Docker data root), which only `pgdt-stg` and root may read: that is the one place a value rests unencrypted. `staging_deploy.py` reads neither the key nor a value: it checks that both files exist with mode 0600 and that
each of `PUB_DB_PASSWORD`, `PUB_API_RO_PASSWORD`, `PUB_API_INTERNAL_PASSWORD` and `PUB_LOG_W_PASSWORD` is encrypted (sops leaves the
names in clear), and runs the restore under `sops exec-env` too. The API holds no key of its own: its secrets are the three role
passwords; it fetches the token keys from the issuer, which staging here does not have.

**The API's request metrics** (decision 0058, slice 2). Setting `OTEL_EXPORTER_OTLP_ENDPOINT` in the API's environment makes it send
`http.server.request.duration` over OTLP (HTTP/protobuf) to that endpoint every minute, with the route template, the method and the
status only, and the service name, environment and audience from `OTEL_SERVICE_NAME` and `OTEL_RESOURCE_ATTRIBUTES`; `/healthz` is
not counted (`dt/api/telemetry.py`). It is off by default: unset, the API sets up no telemetry at all. `pgdt-stg-api.service` sets it
to the account's agent collector, `pgdt-stg-otelcol.service`, with `deployment.environment.name=staging` ("Observability on ESI
(decision 0058)", the API's metrics); the members' objectives and their alerts select production only, so staging's series page no one.

**Set it up, once, as `pgdt-stg`.** From the clone `~/pgdt/repo` at a merged commit:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role stg --check   # linger, subordinate ids, rootless Docker: forward any administrator line
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role stg           # sops and age into ~/.local/bin, the units into ~/.config/systemd/user
docker info --format '{{.Driver}}'                                  # a containerd snapshotter (overlayfs, fuse-overlayfs), not overlay2: pins resolve only in that store
```

If the driver is `overlay2`, put `{"features": {"containerd-snapshotter": true}}` in `~/.config/docker/daemon.json`, then
`systemctl --user restart docker.service`. Then the key and the secrets file; the values are made inside the pipe and never typed:

```bash
mkdir -p ~/.config/sops/age && age-keygen -o ~/.config/sops/age/keys.txt && chmod 600 ~/.config/sops/age/keys.txt   # once; never over a key
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role stg  # now also writes ~/.config/pgdt/.sops.yaml, to this key's recipient
cd ~/.config/pgdt && umask 077
for n in PUB_DB_PASSWORD PUB_API_RO_PASSWORD PUB_API_INTERNAL_PASSWORD PUB_LOG_W_PASSWORD; do printf '%s=%s\n' "$n" "$(openssl rand -hex 24)"; done \
  | SOPS_CONFIG=~/.config/pgdt/.sops.yaml sops encrypt --input-type dotenv --output-type dotenv --filename-override staging.sops.env > staging.sops.env
grep -c '=ENC\[AES256_GCM,' staging.sops.env                        # 5: the four names plus sops_mac, the file's own MAC
```

`printf` is the shell's own, so no value reaches a process list. A password is set when a release's volume is restored, so a new
secrets file takes effect at the next `bundle` of a tag not yet served; a rollback to a volume restored before it then does not connect.

**Moving an existing `pgdt-stg` to the role `stg` (once).** An account set up before the role `stg` existed was installed with the role
`user`, and so also holds the runner pool's and the development database's units. As `pgdt-stg`, with the clone at a release that holds
the role `stg`:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role stg
systemctl --user disable --now pgdt-dev-db-refresh.timer
rm ~/.config/systemd/user/{pgdt-runner-scaler.service,pgdt-dev-db.service,pgdt-dev-db-refresh.service,pgdt-dev-db-refresh.timer}
systemctl --user daemon-reload
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role stg --check   # nothing to do
```

Then, in the personal account, remove the four `pgdt-stg-*.service` files from `~/.config/systemd/user` (none is enabled there) and run
`systemctl --user daemon-reload`. The staging units, the served file, the volumes and the secrets are untouched, so staging keeps serving.

**Deploy a release.** The bundle is built on the Windows host ("Building a release bundle", `--from-record`) and copied to the server
over the VPN. It holds the members' content, so it leaves the Windows host only on the project lead's go
(`docs/runbook/release_bundle.md`). From the Windows host:

```bash
ssh pgdt-stg@<ESI server> 'umask 077 && mkdir -p ~/pgdt/staging/releases'
scp -r D:/pgdt_release/<tag> pgdt-stg@<ESI server>:pgdt/staging/releases/
ssh pgdt-stg@<ESI server> 'chmod -R go-rwx ~/pgdt/staging'      # the bundle is this account's alone; `bundle` refuses it otherwise
```

Then on the server, as `pgdt-stg` (the deploy needs PyYAML, as the installer's render does):

```bash
cd ~/pgdt/repo
pyyaml="$(sed -n 's/^pyyaml==\([0-9.]*\).*/\1/p' requirements_lock.txt)"
uv run --no-project --quiet --python 3.12 --with "pyyaml==$pyyaml" -- python -I conf/deploy/staging_deploy.py bundle --dir ~/pgdt/staging/releases/<tag>
systemctl --user enable pgdt-stg-pubdb.service pgdt-stg-api.service pgdt-stg-web.service    # once: they start again after a restart of the server
```

`bundle` refuses a bundle that group or other may read, checks every file against `MANIFEST.sha256`, loads the three images, refuses a
pin that does not resolve to its digest, restores the snapshot into `pgdt-stg-pub-<tag>` and its basemap files into
`pgdt-stg-basemap-<tag>` with the bundle's own `pub-restore.sh` on a throwaway database on an internal network (it must end in
"restored and verified"), writes the served file, restarts the three units and probes `/api/v1/copy` and `/` on https://localhost:18443.
A failed probe puts the previous release back; when there is none (the first deploy), it stops the three units, and `show` says so.
Either way the deploy log has the line. A tag that is already served is refused.

**What `bundle` refuses on a volume.** Two postgres servers on one volume corrupt it, and postgres's own lock check does not see
across containers: the symptom was "xlog flush request ... is not satisfied" in the log, a failing background writer and backup, with
the API answering normally. So when the release's volume already exists, `bundle` stops the three units first, and refuses if any
container (`docker ps --all --filter volume=<volume>`) still mounts the volume; this holds in every environment. When it refuses there,
or the restore fails, it starts the units again on the release served before, so a failed deploy never leaves the site down. A first deploy that
fails removes `current.env` as well as stopping the units, so nothing can start the unserved release. The deploy log's
`volume_state` says `created` or `reused`. Staging keeps reusing an existing volume (a retry after a failed deploy).

**Roll back.** `uv run ... staging_deploy.py rollback` (the same command with `rollback` for `bundle --dir ...`) serves the release
the deploy log names as the one before: its pins and its two volumes (database and basemap), which no deploy removes. A second rollback goes one further back. It
loads, restores and builds nothing; a target whose image or volume is gone is refused (deploy its bundle again). `show` prints what is
served (or that nothing is, after a failed first deploy), what a rollback would serve, and the staging volumes neither uses.

**Deploy the API and web images by digest.** `uv run ... staging_deploy.py images --api
ghcr.io/<owner>/pgdt-api@sha256:<digest> --web ghcr.io/<owner>/pgdt-web@sha256:<digest>` refuses a reference without `@sha256:`,
verifies each digest's build provenance with `gh attestation verify oci://<ref> --repo Zetrach-Solution/power-demand-digital-twin
--signer-workflow Zetrach-Solution/power-demand-digital-twin/.github/workflows/build_images.yml --source-ref refs/heads/main` (an
image another workflow or branch attested is refused; #1414) and refuses on a failure before anything is pulled, pulls both by digest, and serves them in place of the served release's API and
web pins: the database, its pin and its two volumes stay as served. The probe asks `/healthz` on https://localhost:18443 for 200 with a body
that is not empty, and `/api/v1/copy` for 200; a failed probe serves the previous pins again. The deploy log line is action `images`,
with the tag `img-<hash of the two digests>`, so `rollback` goes back to the pins served before it. Staging takes `--api` and `--web`
and refuses `--release`; production takes `--release` alone ("Production on ESI"). The verifier is the `gh` that
`install_user_env.sh --role stg` (or `--role prd`) installs, pinned by checksum, at `~/.local/bin/gh`, else the `gh` on PATH; with
neither, `images` stops before it reads a record.

**A refused `images` is a `refused` log line.** Every refusal after the argument check (no `gh`, a refused release record, a reference
that is not pinned by digest, a failed verification, a failed pull, a pull with no matching RepoDigests entry, nothing served, the same
digests already served) appends one line to the deploy log: action `images`, outcome `refused`, `detail` (the reason), `at`, and
`release` and `refs` when known. The served file and the units are not touched, so the running digest keeps serving. The command prints
`[<env>] STOP: <reason>` on stderr and exits 1: that is the alert, to whoever ran it. `rollback` and the served entry never see a
`refused` line; `show` prints the newest one since the served entry as `last refusal: <at>: <detail>`.

**Reach it.** From the Lead's PC, on the VPN, with the PC's own free port on the left (18443 is the Windows staging there):

```bash
ssh -N -L 28443:127.0.0.1:18443 pgdt-stg@<ESI server>        # then https://localhost:28443 (Caddy's internal CA: the browser warns once)
```

**Check it.**

```bash
systemctl --user status pgdt-stg-pubdb.service pgdt-stg-api.service pgdt-stg-web.service
journalctl --user -u pgdt-stg-api.service -n 50
docker ps --filter name=pgdt-stg-                                    # three containers; only pgdt-stg-web publishes, on 127.0.0.1:18443
curl -sk -o /dev/null -w '%{http_code}\n' https://localhost:18443/api/v1/copy   # 200
```

**Disk.** Each release keeps its two volumes and its bundle folder; the disk budget timer counts both. `show` names the volumes that are
neither served nor the rollback target; until a retention rule covers them, the Lead removes one with `docker volume rm <name>` and its
bundle folder with it. Never `docker volume prune` on this account.

**Retire condition.** Staging on ESI retires when the members' site and staging move together to another host or when staging on the
Windows host becomes the only staging again. Then: `systemctl --user disable --now` the three units, and one pull request removes the
`stg_host_services` section and the role `stg` (`HOST_ROLES`, `ROLE_UNITS` in `install_user_env.sh`), the `staging` profile of `staging_deploy.py` (its
`bundle`, `rollback` and `show` commands with their tests too, unless production on ESI still uses them), this section and the
glossary rows of the served file and the staging deploy log.

## Production on ESI (2026-12-04)

The members' site moves to the ESI server as a second copy of "Staging on ESI": the same `staging_deploy.py` commands under the
production deploy profile (`--environment production`), under its own account `pgdt-prd`, with Keycloak on its own PostgreSQL. This
section says only what differs. Every step it does not name is staging's, with `pgdt-prd` for `pgdt-stg`, `~/pgdt/production` for
`~/pgdt/staging`, `production.sops.env` for `staging.sops.env`, `--role prd` on `install_user_env.sh` and `--environment production`
on every `staging_deploy.py` command.

**The verified path from GHCR (#1414, #1391).** `staging_deploy.py images --environment production --release grid-X.Y.Z` serves the
API and web images of a grid promotion by GHCR digest. Nobody types a reference: the promotion's plan resolves the two references from
the `publish` run's record `image-digests.json` (`promote.py promote [--check] --published <file>`, in both the plan and the record job,
each of which downloads the record with `gh run download`), verifies and scans both digests before the approval ("Images are built once
per merge"), and the record job writes them into the production deployment record's payload as `ghcr`; a rollback copies its target's.
`images --release` reads the production records through `promote.py`'s reader (GitHub's public REST API; `GITHUB_TOKEN` is used when
the environment holds one, and none is needed) and admits only when the newest grid record (task `promote` or `rollback`) is that
tag's, has not ended in failure and names both references. Otherwise it stops and says why, before `gh attestation verify` or `docker
pull` runs. Then each digest is verified as staging's `images` is (signed by `build_images.yml` on main) and pulled, and the log entry
records `release`, the record's `commit`, `deployment` and `run_id`, which `show` prints. `--api` and `--web` are refused in
production. The record job prints this command as the deploy step. A grid promotion without `--published`, or whose record is missing, does not hold or names another commit, is refused.
`install_user_env.sh --role prd` installs the pinned `gh` (`~/.local/bin/gh`) that runs `gh attestation verify`; a refusal is a
`refused` line of `~/pgdt/production/deploys.jsonl` ("Staging on ESI"), and the running digest keeps serving. If `gh attestation
verify` asks for a login, the Lead signs the account in once with a read-only token: `gh auth login --with-token < <a read-only token file>`.

| | staging (`pgdt-stg`) | production (`pgdt-prd`) |
|---|---|---|
| units | `pgdt-stg-pubdb`, `pgdt-stg-api`, `pgdt-stg-web` (`stg_host_services`, `--role stg`) | `pgdt-prd-pubdb` (its container is `pgdt_pub_prd`, the name the backup admits), `pgdt-prd-api`, `pgdt-prd-web`, and the Keycloak units `pgdt-prd-kcdb` and `pgdt-prd-keycloak` (`prd_host_services`) |
| listener | 127.0.0.1:18443, Caddy's internal CA | two modes, switched by the host settings `PGDT_MEMBERS_SITE_CERT` and `PGDT_MEMBERS_SITE_KEY`. Loopback (both unset, until the UPKI certificate): 127.0.0.1:8443, Caddy's internal CA, for the team only. Public (both set): port 8443 on the address of the host setting `PGDT_MEMBERS_SITE_ADDRESS`, which `conf/gateway/preflight.py` must admit; the site's own certificate |
| origin and probe | https://localhost:18443: `/api/v1/copy` and `/` | the host setting `PGDT_MEMBERS_SITE_ORIGIN`: loopback, https://localhost:8443 (an internal certificate is made for a name); public, https://<members-site-host>:8443, never written in the repository. The probe asks the same two and the Keycloak sign-in page (`promote.PROBE_PATHS`), connected to the bind address (127.0.0.1, or `PGDT_MEMBERS_SITE_ADDRESS`) with the origin's host name for TLS and `Host` (as `curl --resolve`) |
| secrets | the four database passwords | those four and `KEYCLOAK_DB_PASSWORD`, `KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD`; none shared with staging or the Windows host |
| timers | the housekeeping two | and the unit files of `conf/deploy/systemd/prd` (decision 0079): the Keycloak backup (01:45), the publication backup (02:50), the off-site copy (04:00) and the check results (04:30), enabled by their `[Install]`; the restic backups of Keycloak (02:05) and the publication database (02:30) and the restic check (Sunday 05:00), written disabled until the Lead's first run by hand ("restic for the small stores") |

**Set it up, once, as `pgdt-prd`.** After an administrator has made the account (subordinate ids, linger) and opened TCP 8443 in
firewalld to the campus and VPN sources (rootless Docker listens in user space, so firewalld filters it): staging's setup with
`--role prd`, which also installs 7zz and rclone for the backups, and the clone's `.venv` for the backup units
(`orchestration/wsl/install_linux_env.sh --env`). The secrets file is made by staging's pipe with the seven names:

```bash
for n in PUB_DB_PASSWORD PUB_API_RO_PASSWORD PUB_API_INTERNAL_PASSWORD PUB_LOG_W_PASSWORD KEYCLOAK_DB_PASSWORD KEYCLOAK_ADMIN KEYCLOAK_ADMIN_PASSWORD; do
  printf '%s=%s\n' "$n" "$(openssl rand -hex 24)"; done \
  | SOPS_CONFIG=~/.config/pgdt/.sops.yaml sops encrypt --input-type dotenv --output-type dotenv --filename-override production.sops.env > production.sops.env
grep -c '=ENC\[AES256_GCM,' production.sops.env                     # 8: the seven names and sops_mac
```

The account's host env file `~/.config/pgdt/host.env` (from `conf/deploy/host.env.template`) sets the origin `PGDT_MEMBERS_SITE_ORIGIN`
(the deploy writes it and its host name into the served file; Keycloak reads it from this file), `PGDT_MEMBERS_SITE_ADDRESS`,
`PGDT_MEMBERS_SITE_CERT`, `PGDT_MEMBERS_SITE_KEY`, the backup folders `DT_PUB_BACKUP_DIR` and `DT_KEYCLOAK_BACKUP_DIR`, the key's
`PGDT_BACKUP_ENV_FILE`, and the off-site copy's settings with `PGDT_OFFSITE_KINDS=pub,keycloak` and a `PGDT_OFFSITE_FOLDER` of this
account's own: the WSL host copies the same two kinds until it retires, and two writers in one folder would prune each other.

**The certificate.** Its presence is the switch between the two modes; there is no other setting or flag. Until the ESI
administrator opens TCP 8443 and the UPKI certificate is issued (#468), production runs in the loopback mode: `PGDT_MEMBERS_SITE_CERT`,
`PGDT_MEMBERS_SITE_KEY` and `PGDT_MEMBERS_SITE_ADDRESS` empty (or the address 127.0.0.1) and `PGDT_MEMBERS_SITE_ORIGIN=https://localhost:8443`.
The deploy writes the bind 127.0.0.1 and two empty certificate paths into the served file, and `pgdt-prd-web` then takes
`GATEWAY_TLS=internal`, Caddy's local CA, with no mount; the team reaches it through `ssh -N -L 8443:127.0.0.1:8443`. For the public
mode the Lead places the site's certificate (the leaf, then its chain) and its key in files of this account, the key with mode 0600,
and names their absolute paths in `PGDT_MEMBERS_SITE_CERT` and `PGDT_MEMBERS_SITE_KEY`. No agent opens either file. Then
`staging_deploy.py --environment production` refuses to deploy or roll back until the address is admitted and both paths are files,
the key this account's alone; it hands the proxy unit the paths, which mounts the two files read-only. It refuses, before anything
changes, an address with no certificate, one of the two files without the other, and a loopback origin whose host is not `localhost`.

**Keycloak.** The two images are pulled once, by the digests of the `keycloak-db` and `keycloak` services of
`conf/gateway/compose.yaml`, which the units take (`--pull never` makes a missing one an error), and the database volume is made once:

```bash
cd ~/pgdt/repo && sed -n 's/^ *image: \(postgres:[^@ ]*@sha256:[0-9a-f]*\|quay.io\/keycloak\/keycloak:[^@ ]*@sha256:[0-9a-f]*\).*/\1/p' conf/gateway/compose.yaml | xargs -n 1 docker pull
docker volume create pgdt-prd-keycloak-pg
systemctl --user enable --now pgdt-prd-kcdb.service
```

The members' accounts come from the Windows Keycloak at the cut-over: its export imported into the empty store before
`pgdt-prd-keycloak` first starts (started first, it would load the repository's realm file into that store), with the old origin in
the client `pgdt-web`'s redirect URIs, web origins and post-logout URI rewritten to the new one; its exact command is written here
after its rehearsal. Then `systemctl --user enable --now pgdt-prd-keycloak.service`, and every account is checked with
`conf/gateway/keycloak_users.py`. The master realm does not carry over: `admin_setup.py` runs again. Keycloak is administered by
`docker exec` only, so both gateway scripts take the container by name, from `~/pgdt/repo/conf/gateway`:

```bash
KEYCLOAK_CONTAINER=pgdt-prd-keycloak python3 admin_setup.py --secret-file <file outside the repository> --admin-user <name>
KEYCLOAK_CONTAINER=pgdt-prd-keycloak KEYCLOAK_OPS_SECRET_FILE=<that file> ./invite.sh <email> internal <given name> <family name>
```

**Deploy and roll back a release.** The bundle goes to `~/pgdt/production/releases/<tag>` as staging's does, then
`staging_deploy.py bundle --environment production --dir ~/pgdt/production/releases/<tag>`, and once
`systemctl --user enable pgdt-prd-pubdb.service pgdt-prd-api.service pgdt-prd-web.service`. A deploy restarts those three units and
never the two Keycloak units, so a release never signs anyone out of Keycloak. `rollback --environment production` serves the release
before, as on staging; the bind address and the certificate's paths are read from the host env file again at each switch, never
from the deploy log.

**Production reuses no volume unasked.** The volume checks of "What `bundle` refuses on a volume" apply, and production also refuses
an existing database volume that is not the served one (a failed deploy leaves one): a restore into it would run beside whatever
last served from it, the "xlog flush request ... is not satisfied" failure. Remove the volume (`docker volume rm`) and deploy again,
or, once it is certain nothing mounts it and its content is wanted, pass `--reuse-volume` to `bundle`.

**The cut-over** from the loopback to the members, and the project lead's open decisions for it, are the sheet
[`docs/runbook/members_site_cutover.md`](docs/runbook/members_site_cutover.md). The Windows members' site has been stopped since
2026-12-19 and is no way back; #744 retires it, and removing its volumes is a one-way door there.

**The cut-over is not done** (#468) until the three `-prd` checks `pgdt-pub-backup-prd`, `pgdt-keycloak-backup-prd` and
`pgdt-check-results-prd` exist in Healthchecks and each has pinged once. The fourth, `pgdt-offsite-backup-prd`, takes a slot of the `-wsl` checks of
the transition backups at #744's retirement of the Windows site ("The outside dead-man switch (Healthchecks.io)", The free plan's limit, step 2).

**Check it.**

```bash
systemctl --user status pgdt-prd-pubdb.service pgdt-prd-api.service pgdt-prd-web.service pgdt-prd-kcdb.service pgdt-prd-keycloak.service
docker ps --format '{{.Names}} {{.Ports}}'                         # five containers; only pgdt-prd-web publishes, port 8443 on the served bind
curl -sk -o /dev/null -w '%{http_code}\n' https://localhost:8443/api/v1/copy   # loopback mode: 200 (-k: Caddy's internal CA)
curl -s -o /dev/null -w '%{http_code}\n' "$(. ~/pgdt/repo/conf/deploy/host_env.sh; pgdt_setting PGDT_MEMBERS_SITE_ORIGIN)/api/v1/copy"   # public mode: 200, with the certificate verified
~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_keycloak.py prd --check   # the backup finds both Keycloak containers by their labels
```

**Restore drills on ESI (to-do E24).** A backup nobody has restored is not a backup. `db/pub/restore_drill.py` restores the newest
archive of each of this account's two nightly backups into a throwaway container of its own and counts it against the running database,
read-only; it removes only its own container (`pgdt_kc_drill`, `pgdt_pub_drill`, and only with the label `pgdt.throwaway=true`), with its
anonymous volume, and never moves or deletes an archive. The archive folders and the key file are the backups' host settings, 7-Zip is
`7zz` on PATH; the running databases are the ones the backups read. Run both by hand first, as `pgdt-prd`:

```bash
sudo -iu pgdt-prd
export XDG_RUNTIME_DIR=/run/user/$(id -u) && export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
cd ~/pgdt/repo
.venv/bin/python db/pub/restore_drill.py --keycloak prd                      # last line: Keycloak restore drill of prd clean: ...
DT_PUB_CONTAINER=pgdt_pub_prd .venv/bin/python db/pub/restore_drill.py       # last line: restore drill clean: ...
docker ps -a --filter label=pgdt.throwaway=true --format '{{.Names}}'        # nothing: no drill container left
```

The Keycloak drill opens only `keycloak.dump` and `manifest.json` (the export's JSON files, with names and addresses, stay in the archive),
restores the dump into `pgdt_kc_drill` from the image of `compose.yaml`'s `keycloak-db`, and fails unless the realm `pgdt` is there, the
tables `realm`, `client`, `user_entity` and `credential` hold rows, and the realm's users and clients are the counts the archive's export
recorded; a difference from `pgdt-prd-kcdb` is a note (accounts changed since the archive). It reads and prints table names and counts
only, and starts no Keycloak server. The publication database's drill is "The publication database backup"'s, against `pgdt_pub_prd`.
Each prints every step's seconds, the whole run's time (the recovery time) and the archive's age (the recovery point); exit 0 is clean,
any `FAIL:` line is not. **Record each run** in the table below: the date, the drill, the archive's age, the whole run's time, the result.

| date (JST) | drill | archive age | whole run | result |
|---|---|---|---|---|
| not run yet | | | | |

The unit runs these two, then the restic drills of the same two stores (`conf/deploy/restic/drill.sh keycloak` and `pub`: "restic for
the small stores"). After the four have run clean by hand, one pull request adds `[Install]` with `WantedBy=timers.target` to
`pgdt-prd-restore-drill.timer` of `conf/deploy/systemd/prd`, and the next `install_user_env.sh --role prd` enables it (decision 0079):
the four drills on the first Sunday of each month at 06:00, the result in `journalctl --user -u pgdt-prd-restore-drill.service`; a failed run shows in
`systemctl --user --failed`.

**Check results.** The account that owns a database operates on it (the project lead, 2026-12-11): `pgdt-prd` is the only writer of
`pgdt_pub_prd`, check results included. The timer `pgdt-prd-check-results` (daily 04:30 Tokyo time, `Persistent=true`, after the 02:50
backup, the 04:00 off-site copy and `pgdt-svc`'s `pgdt_check_results`, which ends by 04:24) runs one unit: `db/pub/restore_check.py
--key-numbers source` dumps `pgdt_pub_prd`, restores the dump into its throwaway `pgdt_pub_restore_check` (no network, no port) and
compares the copy with the source, key numbers included (the clone follows main while the database serves a release, so
`docs/key_numbers.json` is no reference here); its rows are loaded by `db/pub/load_check_results.py --apply` even when it failed; then
every `*.jsonl` of the landing folder (the host setting `PGDT_CHECK_LANDING_DIR`), where `pgdt-svc`'s DAGs leave the freshness and
hand-back rows, is loaded the same way. A file loaded twice adds nothing, and `pgdt-svc` keeps the folder's files 35 days, so a fresh
release, whose `metadata.check_result` starts empty, is refilled by the next run. A failed restore check fails the unit after its rows
are loaded, and so does an unreadable landing folder; the unit pings `pgdt-check-results-prd` ("The outside dead-man switch"), and the
reason is in `journalctl --user -u pgdt-prd-check-results.service`. The operator's steps, once:

```bash
# 1. as pgdt-svc: the folder, and one read-only ACL for pgdt-prd. If `getfacl ~` fails, the home has no ACLs: stop and report; never widen the home's mode
mkdir -p ~/pgdt/landing/check_results
setfacl -m u:pgdt-prd:--x ~ ~/pgdt ~/pgdt/landing
setfacl -m u:pgdt-prd:r-x ~/pgdt/landing/check_results
setfacl -d -m u:pgdt-prd:r-- ~/pgdt/landing/check_results
# then PGDT_CHECK_LANDING_DIR=<that absolute path> in ~/.config/pgdt/host.env
# 2. as pgdt-prd: the same PGDT_CHECK_LANDING_DIR and a PGDT_HEALTHCHECKS_DIR (mode 0700) in its host env file
ls "$(. ~/pgdt/repo/conf/deploy/host_env.sh; pgdt_setting PGDT_CHECK_LANDING_DIR)"
# 3. the Lead: terraform apply and the URL files ("The outside dead-man switch", "Applying the checks"), then copy check-results-prd.url into pgdt-prd's PGDT_HEALTHCHECKS_DIR
# 4. as pgdt-prd: one run by hand, then the installer, which enables the timer
systemctl --user start pgdt-prd-check-results.service; journalctl --user -u pgdt-prd-check-results.service -n 30
~/pgdt/repo/orchestration/host/install_user_env.sh --role prd
```

**Rebuilding the database volume.** When the served release's database volume is suspected of damage (the symptom of
[#438](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/438) is the example: two postgres servers wrote to
`pgdt-prd-pub-grid-0.7.0` at once, and its files may be inconsistent where nothing looks), run
`staging_deploy.py rebuild --environment production`. The publication database is derived entirely from its release bundle, so it is
made again from the bundle folder the served deploy log entry names, checked against its manifest. The units are stopped (and refused
while any container mounts the volume), the volume is copied to `<volume>-quarantine-<UTC stamp>` and the copy proved (the same files,
bytes and sha256 list), the volume is removed and restored from the snapshot, and the units are started and probed. A failed restore or
probe puts the quarantine copy back into a fresh volume of the original name. The quarantine volume is kept; `show` lists it with the
rule and its expiry date. A `rebuild` entry in the deploy log serves the same tag, and a rollback still goes to the release before it.

**Expiring the quarantine volumes.** The rule is *quarantine, 14 days* (decision 0055): `staging_deploy.py expire --environment production`
is a dry run that lists the quarantine volumes under the database prefix that are at least 14 days old by the stamp in their name (never
Docker's creation time). It never selects the served release's volumes, the rollback target's, a volume any container mounts, or a name
whose stamp does not parse. With `--apply` it runs `docker volume rm <name>` on each (never `prune`, never `--force`) and appends one
`expire` line to the deploy log (`outcome` `removed` or `failed`, the volume, its stamp and age, the rule); a dry run writes nothing, and
`show`, `rollback` and the served entry ignore these lines. **The breaker:** when more than 2 volumes are selected, none is removed, they
are named and the command exits 1; look at them, then remove by hand and add a line to the deploy log. The timer
`pgdt-prd-quarantine-expiry` (daily 05:30 Tokyo time, `Persistent=true`) runs the `--apply` form from `~/pgdt/repo` as the deploy is run
in "Staging on ESI" (uv with the locked PyYAML); a breaker stop fails the unit and shows in `systemctl --user --failed`. It is written
disabled (its file has no `[Install]`): after one dry run by hand shows what the timer would remove, one pull request adds `[Install]` with `WantedBy=timers.target`
to `pgdt-prd-quarantine-expiry.timer` of `conf/deploy/systemd/prd`, and `install_user_env.sh --role prd` as `pgdt-prd` enables it (decision 0079). Until the timer is enabled, an
expired copy is removed by running `expire --apply` by hand.

**Retire condition.** Production on ESI retires when the members' site moves to another host. Then: `systemctl --user disable --now`
its units and timers, and one pull request removes `conf/deploy/systemd/prd` and `prd_host_services`, the role `prd` of
`install_user_env.sh` and `governance/host_tasks.py`, the `production` profile of `staging_deploy.py`, `conf/gateway/env/prd.env`,
`prd` from `check_backup_fresh.KEYCLOAK_STACKS`, this section and the glossary row of the production account.

## Development database on ESI (2026-12-03)

The **development database on ESI** is a copy of the warehouse database for CI and development on the ESI server: the warehouse's
allowed schemas, every schema but the withheld `archive`, `exp_estimation` and elementary's two (`dbt_dev_elementary`, `dbt_prod_elementary`), in the container `pgdt-dev-db` of the account's rootless Docker, reached as `pgdt-dev-db:5432` on the docker
network `pgdt-dev` and nowhere else (no published port: on a shared server a port on 127.0.0.1 is open to every account). Nothing is
written back from it to the warehouse; it is refreshed weekly from the warehouse of record's restore drill (#1355): the drill dumps the
copy it has just restored and judged whole, and this account's hourly timer swaps the newest dump in. Nothing dumps the live record.

**The rule: the allowed schemas.** `archive` (the quarantine for database assets) and `exp_estimation` (experiment tables, on which the CI role has no grant) never leave the warehouse; nor do elementary's
`dbt_dev_elementary` and `dbt_prod_elementary` (dbt's run results and test history, migrate_202612211200) until the project lead approves
them leaving (DATA_CONTRACT §5). The rest goes,
because the rest is what CI reads: a log of the read-only role `pgdt_ci_ro` over a full gates run showed the CI database job reading
184 relations in 9 schemas, 108.6 GiB once views and partitions are followed. A narrower copy would have to
follow every new read; the whole database less the withheld schemas does not. It is held as an allowlist of schemas (`ALLOWED_SCHEMAS`
in `db/dev_database.py`, beside `WITHHELD_SCHEMAS`), so a schema not named there never leaves; adding one is a code change and its
review. `staging` stays allowed: `canonical.v_fit_city_xwalk` depends on `staging.fit_city_xwalk`. With `--schema`, pg_dump leaves
out database-wide objects (a global `ALTER DEFAULT PRIVILEGES` without `IN SCHEMA`, casts, event triggers, publications); every
tracked default privilege is per schema, and the copy is read only. It also leaves out the database itself: the dump has no
`DATABASE` entry, and no database-level setting or comment. So `restore.sh` makes the database (`pg_restore --create` would make
nothing and restore into the database `postgres`, where the dump's `CREATE SCHEMA public` fails: `schema "public" already exists`,
a record restore, 2026-12-04), and the restore leaves out that one entry: the new database has `public` from `template0`, and the
dump's comment and grants on `public` apply to it, as pg_dump wrote them, as changes from its initial privileges.

| part | where | what |
|---|---|---|
| guard | `db/dev_database_init/guard.sql`, run by the restore drill's psql in its copy `pgdt_wh_drill` (pgdt-svc, `--devdb-dump`), read-only, after the drill judged the copy whole | refuses the dump, naming the object, while a view, materialized view, rule or foreign key outside the withheld schemas depends on a relation in one of them, or a schema or extension is in neither allowlist |
| dump | `db/dev_database.py` (`dump`, called by `db/pub/restore_drill.py --devdb-dump`), in the drill's copy, over its local socket | `pg_dump -Fc` with `--schema` for each allowed schema, `--extension` for each extension the copy needs, and `--no-large-objects`, and the roles (`pg_dumpall --globals-only --no-role-passwords`); refused when `pg_restore -l` of the dump names a table outside the allowlist, or the roles carry a password; a copy that did not come back whole is not dumped (`devdb dump: not run`) |
| handoff | `/srv/pgdt-devdb-handoff`, owned by pgdt-svc, or `PGDT_DEVDB_HANDOFF_DIR` | the dump, the roles and last the manifest `<db>_dev_<stamp>.json` (each file's bytes and sha256, the tables, the restored backup's label, `as_of`: the copy's last replayed transaction, UTC, and the newest migration), each written as `.partial`, made 0640 and renamed; older sets of the drill's names removed after; the folder's ACL lets the development account read |
| pull | `pgdt-dev-db-refresh.timer` (hourly, user unit), `archive_warehouse.py devdb pull` | nothing to do while `keys/source` names the newest manifest; else each file copied into `~/pgdt/setup/devdb`, its sha256 checked against the manifest (a mismatch removes the copy and leaves the live copy as it was), then `devdb restore`, then `keys/source` written |
| restore | `db/dev_database.py` (`archive_warehouse.py devdb restore`), on the ESI account's `python3` | the dump folder refused unless only the account may enter it; a dump without its manifest refused; the manifest's `as_of` passed by the environment name `PGDT_COPY_AS_OF`; the server image of `--pg-major` (18 by default, `pgdt-postgis-h3:18-3.7-h3.4.2.3`; 16 selectable until the warehouse of record has moved, "Upgrading the warehouse of record to PostgreSQL 18") built from `db/Dockerfile` when absent; the table of contents read again; a new container on the volume that is not live (`pgdt-dev-db-a` and `pgdt-dev-db-b` in turn), which must be gone first; then the swap, only on the check's line |
| init files | `db/dev_database_init/` | run by the postgres image's own entrypoint at the new container's first start, after the roles: `restore.sh` (`createdb` of the database from `template0`, as the warehouse's: owner `postgres`, `UTF8`, locale `C`; then `pg_restore --jobs 16` into it, without `--create`, with the dump's table of contents less its `CREATE SCHEMA public` entry; owners kept; then `vacuumdb --analyze-only --jobs 8`: a restore writes no planner statistics, and the first CI run found 112 of 270 tables never analysed) and `check.sql` (the CI role's password and its `work_mem`, then the checks, and on a pass the copy's marks `pgdt.copy = development` and `pgdt.copy_as_of`) |
| server settings | the container's command line, for as long as it lives | the Windows warehouse's tuning, as the comment on `docker-compose.yml`'s command lists it: `shared_buffers=16GB`, `effective_cache_size=40GB`, `work_mem=64MB`, `maintenance_work_mem=2GB`, `max_parallel_workers_per_gather=4` (`TUNING`; a test holds them equal; with the defaults the first CI run took minutes per query), and for the restore `max_wal_size=16GB`, `max_connections=200`. `shared_buffers` takes effect only at a start, so it is a command-line setting, not `ALTER SYSTEM`. One role setting rides on every restore: `pgdt_ci_ro` takes `work_mem=512MB` (`ALTER ROLE` in `check.sql`), since at 64MB contract C2's `count(DISTINCT)` spilled 118 GB of temporary files to a rotational disk on ESI; other roles keep 64MB. During a rebuild two servers run, so the account needs memory for two |
| user unit `pgdt-dev-db.service` | `conf/deploy/host_tasks.yaml`, `user_host_services` | `docker start -a pgdt-dev-db`, `docker stop` on stop; written by `install_user_env.sh`, enabled by hand (below) |

**Refresh it.** Once the Lead has enabled `pgdt-restore-drill.timer` ("Point-in-time recovery of the warehouse (pgBackRest)": written
disabled until a clean drill by hand), it refreshes itself: the drill runs Sunday 06:00 and the next hour's pull swaps its dump in. Until
then, each drill by hand (`systemctl --user start pgdt-restore-drill.service` as pgdt-svc) makes a dump. The handoff folder is
applied by the next data-platform promotion (`promote.yml` deploy runs `install_user_env.sh --role svc`); the first refresh follows the
next Sunday drill. The folder is `/srv/pgdt-devdb-handoff`, outside pgdt-svc's home, so the development account is never given search
on that home (`PGDT_DEVDB_HANDOFF_DIR` names another; one inside the home gets no ACL and a warning). `/srv` is root's, so an
administrator makes the folder once, with the command the installer prints in a warning until it exists (`sudo install -d -o pgdt-svc
-m 0750 /srv/pgdt-devdb-handoff`); the deploy does not fail on it. Then the installer keeps it 0750 and, for the development account
that `PGDT_DEVDB_READER` names in pgdt-svc's host env file, sets the ACLs `u:<reader>:rx` with the default `d:u:<reader>:r` on the
folder, so each new file of the drill's is readable to it. Without `PGDT_DEVDB_READER`, or on a file system with no ACLs, it sets none
and prints one warning line; it never widens a mode. `--check` names a missing ACL. Both accounts find the folder by the same default
(`db/dev_database.py` `handoff_dir`; the drill and the pull stop while it is missing), and the development account's own
`install_user_env.sh` enables `pgdt-dev-db-refresh.timer`.

The first copy, before `live` exists (the timer's unit needs it), is one pull by hand: `python3 ~/pgdt/repo/db/archive_warehouse.py
devdb pull`. A pull with nothing new prints `nothing new: the copy is <manifest>, as of <as_of>`; otherwise it prints the restore's
own lines (`journalctl --user -u pgdt-dev-db-refresh` for the timer's), among them the check's: `pgdt-dev-db check passed: <n>
tables, as the table of contents lists; the extensions; <n> rows in <the register>`. The checks run inside the new
container before its server answers: as many tables as the dump's table of contents lists (and more than none),
the extensions postgis, postgis_raster, h3, h3_postgis, pgcrypto and pg_trgm, and rows in the register (`substation_master`). The
swap needs that line in the new container's log, with the table of contents' count: a server that answers is not enough, since the
image skips its init files on a volume it finds made. Without the line nothing is swapped, and `pgdt-dev-db-next` is left for
inspection until the next run removes it. A volume left from an earlier run that cannot be removed stops the run before a container
is made. A failed check, or any failed step before the swap, saves the new container's log to `~/pgdt/logs/dev-db-<stamp>.log` (0600, passwords cut out), removes the new
container and its volume, and leaves the live copy as it was; the dump files then stay in `~/pgdt/setup/devdb` for a second try (a success removes only its own pair)
(`python3 ~/pgdt/repo/db/archive_warehouse.py devdb restore` there), and that folder's retention removes them after 14 days. During a
rebuild both volumes exist, so the account needs room for two copies; the timer `pgdt-disk-budget` counts Docker's data root.

**Secrets**, in `~/.config/pgdt/dev-db` on the ESI account (mode 0700, each file 0600, never printed, never in this repository):
`superuser` (postgres's password), `pgdt_ci_ro` (the CI role's password), `ci_dsn` (`host=pgdt-dev-db port=5432 dbname=<the warehouse
database> user=pgdt_ci_ro`, no password: `dt/db/client.py` refuses one in a DSN) and `live` (the live volume). The passwords are made on
the first rebuild and kept across later ones. Each reaches Docker in the environment of one command, by name; the container keeps them in
its own environment, which only this account can read. `PGDT_DEV_DB_DIR` names another folder.

One subfolder is the exception to 0600: `runner/` (0755) holds `dsn` (the line of `ci_dsn`) and `pgpass`
(`pgdt-dev-db:5432:*:pgdt_ci_ro:<the CI role's password>`), both 0644, for the runner pool's database runners ("Runner pool on ESI",
"The database job's runners"). The container's user is not this account (rootless Docker maps it to a subordinate id), so it can read
only what others may read; the folder around it, 0700, is what keeps the server's other accounts out, and the scaler refuses to mount
`runner/` while that folder lets anyone else in, or while `runner/` holds anything but those two plain files. Each swap writes both;
`python3 ~/pgdt/repo/db/archive_warehouse.py devdb runner-files` writes them again from `ci_dsn` and `pgdt_ci_ro`, prints neither, and
never makes a password.

**Install the unit.** `install_user_env.sh` writes `~/.config/systemd/user/pgdt-dev-db.service` and never enables it. After the first
rebuild:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh
systemctl --user enable --now pgdt-dev-db.service      # attaches to the running container; starts it after a restart of the server
```

A rebuild stops the unit before the swap and starts it after, when it is enabled.

**Check it.**

```bash
docker ps --filter name=pgdt-dev-db                     # one container, pgdt-dev-db
cat ~/.config/pgdt/dev-db/live                          # pgdt-dev-db-a or pgdt-dev-db-b
docker logs pgdt-dev-db 2>&1 | grep 'pgdt-dev-db check' # the check line of its first start
docker exec -it pgdt-dev-db psql -U postgres -l         # the databases; psql -U postgres -d <name> to look inside
```

**Who reads it.** The gates workflow's database job, as `pgdt_ci_ro`, on the runner pool's database runners ("Runner pool on ESI", "The
database job's runners"). Its contracts and golden reference judge the copy as of `pgdt.copy_as_of` (the database setting, UTC), at
most about eight days old once the drill's timer is enabled: a figure or a migration the warehouse gained since then is not in it, so a
pull request that needs one waits for the next drill (`systemctl --user start pgdt-restore-drill.service` as pgdt-svc runs one now). C43's dbt test does not judge its baseline lines of the withheld schemas gone
here, only because the copy carries its own mark (the database setting `pgdt.copy = development`, which `check.sql` sets on a copy that
passed and the warehouse never has); the nightly `pgdt_verify` judges them on the warehouse.

**Undo.** The database job has no database without the copy: first take the label `esi-db` off the scaler ("The database job's
runners", undo), then:

```bash
systemctl --user disable --now pgdt-dev-db-refresh.timer pgdt-dev-db.service
docker rm -f pgdt-dev-db pgdt-dev-db-next
docker volume rm pgdt-dev-db-a pgdt-dev-db-b          # one-way: the copy is gone; `devdb pull` makes it again from the newest dump
docker network rm pgdt-dev
rm -r ~/.config/pgdt/dev-db
```

**Retire condition.** It retires when CI's database jobs read a database elsewhere (a managed or a shared server). Then: the undo above,
and one pull request removes the profile `DEVDB` of `db/dev_database.py` with what only it uses (the swap, the runner files and `devdb
runner-files`, `pull`, `handoff` and the drill's `--devdb-dump`, `pgdt_ci_ro`'s password, its `work_mem` and the copy's marks in `check.sql`), the `devdb` verb of `archive_warehouse.py`, the unit from
`user_host_services` and `install_user_env.sh`, the units `pgdt-dev-db-refresh.{service,timer}`, `PGDT_DEVDB_HANDOFF_DIR` and its folder, the label `esi-db` with its parts (the scaler's database half, the database lines of
`egress-allowlist.sh` and `entrypoint.sh`, the C43 set-aside in `dbt/tests/contracts/c43_*.sql` and the var `c43_withheld_on_copy`), this section and the glossary row; the
module and `db/dev_database_init/` stay while the warehouse of record uses them.

## Lake services on ESI development (2026-12-06)

The lake of decision 0060 on the development account: SeaweedFS (S3 API with STS, one volume) and Apache Polaris (the Iceberg REST catalog)
in the Compose project `pgdt-lake` (`conf/lake/compose.yaml`), rootless. Both publish on 127.0.0.1 only (S3 on 8333, Polaris on 8181 and
its management port 8182); on a shared server a loopback port is open to every account, so the S3 keys and Polaris credentials are the
only guard. Polaris keeps its metadata in the database `polaris` of the development Postgres (`pgdt-dev-db`, reached on the docker
network `pgdt-dev`). Nothing secret is in the repository.

**Outside the repository**, in `~/.config/pgdt/lake/` (mode 0700, each file 0600): `env` (the env file: `PGDT_LAKE_SEAWEED_IMAGE`,
`PGDT_LAKE_POLARIS_IMAGE`, `PGDT_LAKE_POLARIS_ADMIN_IMAGE`, each `<name>@sha256:<hex>`, resolved by the Lead when the pin is chosen and
never a tag; `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` for SeaweedFS's admin identity; `POLARIS_ROOT_CLIENT_ID` and
`POLARIS_ROOT_CLIENT_SECRET`; `QUARKUS_DATASOURCE_USERNAME` and `QUARKUS_DATASOURCE_PASSWORD` for the database `polaris`), and `s3.json`
(SeaweedFS's identity and STS configuration). The scripts read `LAKE_S3_ENDPOINT`, `LAKE_S3_ACCESS_KEY`, `LAKE_S3_SECRET_KEY`,
`LAKE_POLARIS_URI`, `POLARIS_ROOT_CLIENT_ID`, `POLARIS_ROOT_CLIENT_SECRET`, `LAKE_PIPELINE_CREDENTIALS_FILE` (`~/.config/pgdt/lake/pipelines.json`,
written once by bootstrap) and, to make the database `polaris`, `LAKE_PG_ADMIN_DSN`, from the shell.

```bash
export PGDT_LAKE_ENV=~/.config/pgdt/lake/env PGDT_LAKE_SECRET_DIR=~/.config/pgdt/lake
docker volume create pgdt-lake-seaweed                                       # once
docker compose -f conf/lake/compose.yaml up -d seaweedfs                     # start
docker compose -f conf/lake/compose.yaml --profile bootstrap run --rm polaris-realm   # once: the realm and root credentials in the database polaris
docker compose -f conf/lake/compose.yaml up -d polaris
set -a; . ~/.config/pgdt/lake/env; set +a                                    # then LAKE_* as above
.venv/bin/python -c "from orchestration.lake.bootstrap import main; raise SystemExit(main())"   # bucket pgdt-lake (versioned, noncurrent versions expire after 7 days), catalog pgdt, five namespaces, principal pipelines; safe to repeat
.venv/bin/python -c "from orchestration.lake.smoke import main; raise SystemExit(main())"       # one line per check, then `failures: <n>`; exit 1 on any failure
docker compose -f conf/lake/compose.yaml down                                # stop; never `down -v`, and the volume is external
```

The database `polaris` must exist before the realm step: bootstrap makes it when `LAKE_PG_ADMIN_DSN` is set, so run the bootstrap once
before `polaris` starts if it is not there yet (its Polaris step then waits for the service: run it again). DuckDB fetches its `iceberg`
extension at the first `INSTALL iceberg`, so the account needs to reach DuckDB's extension host once. The smoke test decides decision 0060:
its output goes into the decision's record; a `FAIL` line names the check, and the decision is not accepted while any shows.

## The lake on ESI (2026-12-21)

The lake of decision 0060 runs as a service on the data platform account `pgdt-svc` (#1306): `conf/lake/compose.yaml`'s services as three
user units of `conf/deploy/host_tasks.yaml` (`svc_host_services`, lake), each a container on the Docker network `pgdt-lake`, the way that
account runs its other containers (it has no Compose). Their storage is in the account's data folder, `~/pgdt/lake`, never a Docker volume,
so the disk budget counts it and `docker volume prune` cannot touch it.

| unit | what | reached at |
|---|---|---|
| `pgdt-lake-db.service` | `pgdt_lake_db`, PostgreSQL 16 (MLflow's backend store image), the role and database `polaris`, files in `~/pgdt/lake/postgres` | the network only, as `lake-db` |
| `pgdt-lake-s3.service` | `pgdt-lake-s3`, SeaweedFS (`PGDT_LAKE_SEAWEED_IMAGE`), S3 with STS from `s3.json`, files in `~/pgdt/lake/seaweed` | `127.0.0.1:18333`; `seaweedfs:8333` on the network |
| `pgdt-polaris.service` | `pgdt-polaris`, Apache Polaris (`PGDT_LAKE_POLARIS_IMAGE`), its metadata in `polaris` on `lake-db` | `127.0.0.1:18181` (the catalog), `127.0.0.1:18182` (`/q/health`) |

The ports are not the development account's (8333, 8181, 8182), which listen on the same loopback. On a shared server a loopback port is
open to every account, so the S3 keys and the Polaris credentials are the only guard. The three images are pinned by digest: the database's
in the unit, the two lake images as host settings the units refuse unless they are `<name>@sha256:<hex>`.

**The secrets**, in the folder the host setting `PGDT_LAKE_SECRETS_DIR` names (mode 0700, each file 0600, outside every repository):
`db.password` (one line: the role `polaris`; the database's password file, read into Polaris's environment), `s3.json` (SeaweedFS's
identities and STS, as on the development account) and `polaris.env` (`KEY=value` lines handed to docker as an env file:
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` of an `s3.json` identity, `POLARIS_ROOT_CLIENT_ID` and `POLARIS_ROOT_CLIENT_SECRET`, and
any other Polaris setting the development account's env file carries). Polaris's database URL, user and password are flags of its unit,
which win over the env file.

**The Lead's host steps, once, in order**, as `pgdt-svc` (`sudo -iu pgdt-svc`, `XDG_RUNTIME_DIR` and `DOCKER_HOST` set as in "restic for
the small stores"), after a deploy of a release with this change (its `install_user_env.sh --role svc` writes the units):

1. **Host settings**, in `~/.config/pgdt/host.env`: `PGDT_LAKE_SECRETS_DIR=$HOME/.config/pgdt/lake` (an absolute path),
   `PGDT_LAKE_SEAWEED_IMAGE`, `PGDT_LAKE_POLARIS_IMAGE` and `PGDT_LAKE_POLARIS_ADMIN_IMAGE` (the pins the development account runs, or
   newer ones chosen by the Lead), then `docker pull` each of the three images and `postgres:16@sha256:...` as the unit names it.
2. **The secrets**:
   ```bash
   install -d -m 700 ~/.config/pgdt/lake && cd ~/.config/pgdt/lake && umask 077
   openssl rand -hex 24 > db.password
   # s3.json and polaris.env: as the development account's, with new keys and new root credentials (never the development values)
   ```
3. **The store and the catalog's database**: `systemctl --user enable --now pgdt-lake-db.service pgdt-lake-s3.service`.
4. **The realm**, once, before the server first starts (the admin tool makes Polaris's tables and the root credentials; it leaves a realm
   it finds):
   ```bash
   cd ~/pgdt/repo && . conf/deploy/host_env.sh && set -a && . ~/.config/pgdt/lake/polaris.env && set +a
   QUARKUS_DATASOURCE_PASSWORD="$(head -n 1 ~/.config/pgdt/lake/db.password)" docker run --pull never --rm --network pgdt-lake \
     --env POLARIS_PERSISTENCE_TYPE=relational-jdbc --env QUARKUS_DATASOURCE_JDBC_URL=jdbc:postgresql://lake-db:5432/polaris \
     --env QUARKUS_DATASOURCE_USERNAME=polaris --env QUARKUS_DATASOURCE_PASSWORD \
     "$(pgdt_setting PGDT_LAKE_POLARIS_ADMIN_IMAGE)" bootstrap --realm=POLARIS --credential="POLARIS,$POLARIS_ROOT_CLIENT_ID,$POLARIS_ROOT_CLIENT_SECRET"
   ```
   The credentials are on that one command line for the run, as on the development account; run it from a shell no one else shares.
5. **The catalog**: `systemctl --user enable --now pgdt-polaris.service` (the start ends when `/q/health` answers), then bootstrap the
   bucket, the catalog `pgdt`, its namespaces and the principal `pipelines`, and run the smoke test against this lake:
   ```bash
   cd ~/pgdt/repo && set -a && . ~/.config/pgdt/lake/polaris.env && set +a
   export LAKE_S3_ENDPOINT=http://127.0.0.1:18333 LAKE_POLARIS_URI=http://127.0.0.1:18181 \
     LAKE_S3_ACCESS_KEY="$AWS_ACCESS_KEY_ID" LAKE_S3_SECRET_KEY="$AWS_SECRET_ACCESS_KEY" LAKE_PIPELINE_CREDENTIALS_FILE=~/.config/pgdt/lake/pipelines.json
   .venv/bin/python -c "from orchestration.lake.bootstrap import main; raise SystemExit(main())"   # leave LAKE_PG_ADMIN_DSN unset: the unit made the database
   .venv/bin/python -c "from orchestration.lake.smoke import main; raise SystemExit(main())"       # seven `ok` lines, then `failures: 0`
   ```
   The smoke test's output goes into #1306. DuckDB fetches its `iceberg` extension at the first `INSTALL iceberg`, so the account needs
   to reach DuckDB's extension host once.

**Check it.** `systemctl --user status pgdt-lake-db pgdt-lake-s3 pgdt-polaris`, `curl -fsS http://127.0.0.1:18182/q/health`,
`du -sh ~/pgdt/lake/*`.

**Undo.** `systemctl --user disable --now pgdt-polaris.service pgdt-lake-s3.service pgdt-lake-db.service`. The files in `~/pgdt/lake`
stay; removing them deletes the lake and is a one-way door.

**Not here**: the lake's backups and monitoring (decision 0060 asks for both), and moving the development account's lake.

## Building pub.key_number, pub.product_copy, the station roster, pub.area, the series, the legend scale, the typical days, the service areas, the frames, the ranks, the findings, the lenses, the headroom, the build definitions and the build record with dbt (#1439, #1483, #1504, #1524, #1549, #1557, #1569, #1580, #1591, #1598, #1605, #1609, #1613, #1671, #1791, #1395)

dbt's target `pub` (`dbt/profiles.yml`) builds the publication database's read models of `dbt/models/pub_build/`, `pub.key_number`,
`pub.product_copy`, `pub.station`, `pub_internal.station_internal`, `pub.area`, the run's `legend_scale_mw`, `service_area_*`, `frames_*`, `lens_*` and `headroom_*` rows of
`metadata.build_definition`, `pub.station_series`, `pub.station_mean`, `pub.station_typical`, `pub.service_area`, `pub.frames`, `pub.station_rank`, `pub_internal.station_rank_strict`,
`pub.finding`, `pub_internal.finding`, `pub.lens_unit`, `pub.lens_frame`, `pub.station_headroom`, `pub.headroom_load` and `pub.headroom_flags`, for one publication run, logged in as `pub_build_w`
(`db/pub/migrate_pub_202612212000_build_role.sql`, extended to `pub.product_copy` by `migrate_pub_202612221200_product_text_build.sql`,
to `pub.station.primary_kv` by `migrate_pub_202612221500_station_primary_kv_build.sql`, to the roster by
`migrate_pub_202612222000_station_roster_build.sql`, to the areas by `migrate_pub_202612222201_area_build.sql`, to the legend scale by
`migrate_pub_202612222300_legend_scale_build.sql`, to the typical days by `migrate_pub_202612230100_station_typical_build.sql`, to the service
areas by `migrate_pub_202612230300_service_area_build.sql`, to the frames by `migrate_pub_202612230400_frames_build.sql`, to the ranks by
`migrate_pub_202612230500_station_rank_build.sql`, to the findings by `migrate_pub_202612230600_finding_build.sql`, to the lenses by
`migrate_pub_202612230800_lens_build.sql`, to the series by `migrate_pub_202612230900_station_series_build.sql` and to the headroom by
`migrate_pub_202612231301_headroom_build.sql`, and to the build record by `migrate_pub_202612232330_build_info_build.sql`). `dbt/macros/guards.sql` refuses any command but
`dbt build`, `--full-refresh`, a node not tagged `pub_build`, another login, a run missing from `metadata.build_info` and a sealed run.
The database holds the last two on its own: each table's trigger `<table>_build_refuses_sealed_run` refuses `pub_build_w`'s insert, delete
or update in a sealed run, and its insert into an unrecorded one, whatever client holds the DSN.
It is the only fill of the twenty tables: their Python loaders are retired. The run's record, `metadata.build_info`, is dbt's first step (tag
`pub_record`, step 4): `stg_pub__build_info` is a Python model over `dt/publish/build_record.py` (`info`, `file_sha256`) applied to the champion's
commit and version, the one JSON line `python -m dt model-registry resolve --provenance` prints (`PGDT_PUB_CHAMPION`; MLflow is read there alone), the
tier file (`PGDT_PUB_TIER_NOTES`, its bytes) and `docs/key_numbers.json` (CRLF read as LF), and `pub_build_info` merges its row on `run_id`, inserting a
run not recorded and leaving a recorded one as it is; `pub_build_info_is_the_stage` stops the step when the recorded row is not the stage's (a run id
names one build). The stage stops on a missing or malformed champion file, a commit that is not a full hash, a digest that is not 64 hex characters and
a version that is not a plain name. The guard runs the record without a record of the run, and refuses it beside any other model that writes pgdt_pub:
it is its own step, before the run's build. The build values' stage, `stg_pub__build_values` (#1791), is a Python model over
`dt/publish/build_record.py` (`parse_values`, `NAMED`, `definitions`) applied to the Operator's output of `db/pub/build_values.sql`
(`PGDT_PUB_BUILD_VALUES`) and `docs/changelog/estimate.md`: the run's counts, its named choices and its estimate run ids. It stops the build on a run
without its record, a line that is not a build value, a repeated name, a non-zero exit code in the capture footer, a clash with a named
definition and a claim naming an estimate tag. Step 5's findings read their three definitions from it, and step 6's `pub_build_definition` records
its rows; `stg_pub__build_values_stops` stops step 6 on a definition of the run that no stage gives (not the seal's `run_sealed` nor the retired
`station_primary_kv_*`), which the run's discard alone removes (below). The headroom's stage, `stg_pub__headroom`, is a Python model that reads the run's rows of the Iceberg table
`scenario.base_case_headroom` (the lake, which the pub target attaches read-only with the lake target's PyIceberg settings), written by `scenario_run`
with `base_run` ("The headroom of a build"), and lays them out as the three tables' rows; the map's scale and gridlines come from
`dt/publish/headroom.py`'s `map_definitions`, recorded by `pub_build_definition`. `pub_station_headroom`, `pub_headroom_load` and `pub_headroom_flags`
merge them on their tables' keys, deleting none. The stage stops the build on a run without its record, no lake rows for the run (trigger
`scenario_run` with `base_run` first), a lake `model_version` other than the build's `estimate_version`, stations other than the run's `pub.station`,
a station without one row per kind, and a map scale the rule refuses; `stg_pub__headroom_stops` checks the flag rows and each duration curve's length
and a row of the run's tables the stage does not hold, which the run's discard alone removes (below), and `pub_headroom_is_the_stage` the md5
of each served row's text. All of it is step 6, with the build definitions (tag `pub_after_headroom`). The series' stage, `stg_pub__station_series`, is a Python model over `dt/publish/station_series.py` (`plan`)
applied to the run's hourly export of `dt/publish/hourly_export.py` (`PGDT_PUB_EXPORT`, each file checked against the manifest's size and sha256)
and its tier file (`PGDT_PUB_TIER_NOTES`, read as bytes); `pub_station_series` merges one row per station whose card draws a line on
`(run_id, station_key)`, updating `net`, `gross` and `pv`, and `pub_station_mean` its two means, deleting none. The stage reads the run's
`pub.station`, so step 4 builds the series after the roster, and step 5's models read the served series. The stage stops the build on a run
without its record, a tier file whose sha256 is not the manifest's, a roster that is not the tier file's stations and every stop of the rule (a file
missing from the manifest, of the wrong size or sha256, or holding a value that is not finite); `stg_pub__station_series_stops` checks each run's
length and a station of the run's tables the stage does not hold, which the run's discard alone removes (below), and
`pub_station_series_is_the_stage` the served md5 of the three runs and both means. The lenses' stage, `stg_pub__lens`, is a Python model over `dt/publish/lens.py` (`prepare`) applied to the run's two
lens files of `dt/publish/lens_inputs.py` (`PGDT_PUB_LENS_INPUTS` and `PGDT_PUB_LENS_GEOMETRY`, read as bytes; `lens_inputs_sha256` is the inputs
file's own hash), its `pub.station` as the register and its `pub.station_series`; `pub_lens_unit` merges one row per unit of each lens on
`(run_id, lens, unit_index)` and `pub_lens_frame` one frame per lens and variable, deleting none, and the definitions, `stg_pub__lens_definition`, are
recorded with the legend scale. The stage stops the build on a run without its record, a series of a station not in the run's `pub.station` and every
stop of the rule (a prefecture code with no name among them); `stg_pub__lens_stops` checks each lens's `unit_index` and `unit_key`, the six frames and
their length, and a unit of the run's `pub.lens_unit` the stage does not hold, which the run's discard alone removes (below), and
`pub_lens_is_the_stage` the served units, the geometry as JSON, and the frames' md5. All of it is step 5. The findings' stage, `stg_pub__finding`, is a Python model over `dt/publish/findings.py` (`opening_finding`,
`peak_finder`, `share_below_zero`) applied to the run's `pub.station` and `pub_internal.station_internal` (the area and both sets), its `pub.area`
order, the net of its `pub.station_series` and its three named definitions from `stg_pub__build_values`; `pub_finding` and `pub_finding_internal`
merge the three bodies of each set on `(run_id, key)`, deleting none. The stage stops the build on a run without its record, no area, a missing or
malformed definition, a strict station outside the member set, a member station with no series, and a member body holding a key only the strict side
may carry (`dt/api/disclose.py`'s `MEMBER_HIDDEN` among them); `stg_pub__finding_stops` checks that each table holds exactly the three keys and that
no member body holds such a key at any depth, a stray key being removed by the run's discard alone (below), and `pub_finding_is_the_stage`
the served bodies as JSON values. All of it is step 5. The ranks' stage, `stg_pub__station_rank`, is a Python model over `dt/publish/station_rank.py` (`plan`) applied
to the run's `pub.station` and `pub_internal.station_internal` (the area and both sets) and the net of its `pub.station_series`; `pub_station_rank`
and `pub_station_rank_strict` merge one row per station of each set, deleting none. The stage stops the build on a strict station outside the member
set, a member station with no series, and ranks that differ from a direct count at 48 fixed hours; `stg_pub__station_rank_stops` checks each rank's
length and a station of the run's tables outside its set, which only the run's discard removes (below), and `pub_station_rank_is_the_stage` the
served md5. All of it is step 5. The frames' stage, `stg_pub__frames`, is a Python model over `dt/publish/station_frames.py` (`build`,
`blank_columns`) applied to the run's served `pub.service_area` in `frame_col` order and its `pub.station_series`; `pub_frames` merges one row per
variable (net, pv, demand), deleting none, and its definitions, `stg_pub__frames_definition`, are recorded with the legend scale. The stage stops the
build on units that are not 0 to n-1, not the register's count or not the run's `pub.station`, on a series of no unit, and when pv or demand is not
the net frame's twin; `stg_pub__frames_stops` checks the three variables, their column order and length, `pub_frames_is_the_stage` the served md5
and column order, and `pub_frames_hash_is_recorded` each frame's sha256 against the run's `frames_sha256` and `frames_<variable>_sha256`, which a
rebuilt frame under a stale hash fails. All of it is step 5 but the hash test, which reads the definitions `pub_build_definition` records and so
runs with it in step 6 (tag `pub_after_headroom`). The service areas' stage, `stg_pub__service_area`, is a Python model over `dt/publish/service_areas.py`
(`parse_input`, `build`) applied to the export of `db/pub/service_area_input.sql` (`PGDT_PUB_SERVICE_AREA_INPUT`) in its line order; `pub_service_area`
merges one row per register station, a unit with no geometry as the JSON value null, deleting none. `stg_pub__service_area_stops` stops the build when
the stage's stations are not the run's `pub.station`, when `frame_col` is not 0 to n-1, and on a station of the run's `pub.service_area` the stage
does not hold, which the run's discard alone removes (below); `pub_service_area_is_the_stage` compares
the served rows with the stage, the geometry as JSON. The rule's definitions, `stg_pub__service_area_definition`, are recorded with the legend scale
in step 5. The areas' stage, `stg_pub__area`, is a Python model over `dt/publish/area_lines.py` (`area_rows`);
`pub_area` merges the ten areas into the run's rows, deleting none, and the roster's stops test reads that model. `pub_build_w` holds no
DELETE on `pub.area`, so an area of the run that the stage does not hold (a stray: `stg_pub__area_stops` stops the build) is removed by the
run's rollback alone, by the Operator in an Operator slot (`ALLOW_DB_WRITE=1`) and only for an unsealed run: the other tables' rollbacks in
the reverse of the load order, then `ALLOW_DB_WRITE=1 python db/pub/seal_run.py --run-id <run> --discard`, which deletes the run's
`pub.station_headroom`, `pub.headroom_load` and `pub.headroom_flags` rows first, then its
`pub.station_rank`, `pub_internal.station_rank_strict`, `pub.station_typical`, `pub.station_mean` and `pub.station_series` rows, then its
`pub.lens_frame`, `pub.lens_unit`, `pub.finding`, `pub_internal.finding`, `pub.frames`, `pub.service_area` and `pub.area` rows, in one transaction with `metadata.build_info` and `metadata.build_definition`. Then the record is built again (step 4's `tag:pub_record`) and the run built by steps 4 to 6. The copy's stage, `stg_pub__product_text`, is a Python
model over the one reader (`dt/publish/product_text.py`) and reads the copy order from git, so it runs in a full clone whose HEAD is on
`origin/main` with `docs/product/copy` committed. The roster's stage, `stg_pub__station_roster`, is a Python model over
`dt/publish/station_roster.py` and `register_municipality.py`; it reads the facts export of `db/pub/station_roster_input.sql`
(`PGDT_PUB_ROSTER_INPUT`), the run's tier file (`PGDT_PUB_TIER_NOTES`) and municipality file (`PGDT_PUB_MUNICIPALITY`). The primary voltage's
stage, `stg_pub__station_primary_kv`, reads the export of `db/pub/station_primary_kv_input.sql` (`PGDT_PUB_PRIMARY_KV_INPUT`). JEPX's area
prices (#2082): the Operator's read slot runs `docker exec -i pgdt-db psql -U pgdt_ops_ro -d lab_database -X -A -t < db/pub/area_price_input.sql >
<the run's area_price_input.jsonl>` (every held year's area rows, never the system row), and `stg_pub__area_price`, a Python model over
`dt/publish/price_areas.py`, keeps the run's fiscal year (`PGDT_PUB_AREA_PRICE_INPUT`); `stg_pub__area_price_stops` stops the build unless each of
the nine utilities has two rows per hour of the year, and `pub_area_price` replaces the run's `pub.area_price` rows (delete+insert). `pub_station`
and `pub_station_internal` merge the stages into the run's rows: a station already there is updated, a new one inserted, none deleted; a
station of the run that the roster does not hold stops the build. `metadata.build_definition`'s writers are the seal and dbt's
`pub_build_definition`, which records the run's build values, named choices and estimate run ids, lens, frame and service-area definitions,
legend scale and headroom map definitions: the legend scale's stage, `stg_pub__legend_scale`, is a Python model over `dt/publish/legend_scale.py` applied to `pub.station_series`
of the run's ranking-eligible stations, so it carries the tag `pub_after_series` and runs in step 5, after step 4 builds the series;
`pub_build_definition` carries the tag `pub_after_headroom` and runs in step 6, after the headroom is in the lake, which selects the definitions'
in-memory stages again. The merge inserts the row and never
overwrites one, and `pub_build_definition_is_the_stage` stops the build when the run records another value. The typical days are written by
dbt's `pub_station_typical` in step 5 too: its stage, `stg_pub__station_typical`, is a Python model over `dt/publish/station_typical.py` and
`dt/publish/hourly_export.py` applied to the run's `pub.station_series`; the merge updates a row's three arrays or inserts it and deletes none.
`stg_pub__station_typical_stops` stops the build on a station of the run's table without a series, which only the run's discard
(above, which deletes the run's ranks and typical days before its series) removes. No unsealed run is built by it until steps 1 to 3
have run clean for each table. The Operator's steps, once per table, in this order:

```bash
# 1. Flyway applies the role's migrations (Migrations through Flyway); then set pub_build_w's password out of band and write its DSN file (mode 0600)
# 2. the stages and their tests alone, which write nothing: they read the files and may name the latest sealed run (that run's exports and files)
cd dbt && DBT_ENV_SECRET_PUB_DSN_BUILD="$(cat <pub_build_w's DSN file>)" PGDT_PUB_RUN_ID=<the latest sealed run> \
  PGDT_PUB_PRIMARY_KV_INPUT=<that run's station_primary_kv_input.jsonl> PGDT_PUB_ROSTER_INPUT=<that run's station_roster_input.jsonl> \
  PGDT_PUB_TIER_NOTES=<that run's tier_notes.json> PGDT_PUB_MUNICIPALITY=<that run's register_municipality.json> \
  PGDT_PUB_SERVICE_AREA_INPUT=<that run's service_area_input.jsonl> PGDT_PUB_AREA_PRICE_INPUT=<that run's area_price_input.jsonl> \
  PGDT_PUB_LENS_INPUTS=<that run's lens_inputs.json> PGDT_PUB_LENS_GEOMETRY=<that run's lens_geometry.json> PGDT_PUB_EXPORT=<that run's hourly export folder> \
  PGDT_PUB_BUILD_VALUES=<that run's build_values.sql output> \
  PYICEBERG_CATALOG__DEFAULT__URI=<the lake's catalog> PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=<the lake's client id:secret> \
  .venv/bin/dbt build --target pub --select stg_pub__key_number stg_pub__product_text stg_pub__station_primary_kv stg_pub__station_roster stg_pub__area \
  stg_pub__station_series stg_pub__build_values stg_pub__area_price \
  stg_pub__legend_scale stg_pub__station_typical stg_pub__service_area stg_pub__service_area_definition stg_pub__frames stg_pub__frames_definition \
  stg_pub__station_rank stg_pub__finding stg_pub__lens stg_pub__lens_frame stg_pub__lens_definition stg_pub__headroom stg_pub__headroom_definition
# 3. read-only: each stage's rows against that run's table (symmetric difference, count, and the fingerprint line of that
#    release's expected.tsv; the service areas' geometry compared as jsonb; each frame's md5 and column order; each rank's md5 in both tables;
#    the six findings' bodies as JSON values in both tables; the lens units with their geometry as jsonb, the six lens frames' md5, and the
#    lens_* definitions, lens_inputs_sha256 among them; the build values' rows against that run's loader-written definitions of the same names;
#    each station's md5(net || gross || pv) and both means; the headroom's three tables row
#    by row, reals as real and each duration curve's md5, and headroom_map_scale_mw and headroom_gridlines_mw; scenario_run with base_run first
#    writes that run to the lake if it lacks it). All must match before dbt builds an unsealed run.
# 4. each run after that, before the seal. First the run's build record, its own step (tag pub_record): the champion's commit and version
#    from the registry (in a slot with the MLflow settings, from the repository's root), then pub_build_info with its test. Then the run: its
#    ten areas (pub_area) before the roster that reads them, and the service areas and the series and means (pub_station_series,
#    pub_station_mean, from the hourly export) after the roster; the legend scale, the typical days, the frames, the ranks, the findings
#    and the lenses read the series (step 5), the headroom and the build definitions the lake (step 6):
.venv/bin/python -m dt model-registry resolve --provenance > <the run's champion.json>
cd dbt && DBT_ENV_SECRET_PUB_DSN_BUILD=... PGDT_PUB_RUN_ID=<the unsealed run> PGDT_PUB_CHAMPION=<the run's champion.json> \
  PGDT_PUB_TIER_NOTES=<the run's tier_notes.json> \
  PYICEBERG_CATALOG__DEFAULT__URI=<the lake's catalog> PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=<the lake's client id:secret> \
  .venv/bin/dbt build --target pub --select tag:pub_record
cd dbt && DBT_ENV_SECRET_PUB_DSN_BUILD=... PGDT_PUB_RUN_ID=<the unsealed run> \
  PGDT_PUB_PRIMARY_KV_INPUT=<the run's station_primary_kv_input.jsonl> PGDT_PUB_ROSTER_INPUT=<the run's station_roster_input.jsonl> \
  PGDT_PUB_TIER_NOTES=<the run's tier_notes.json> PGDT_PUB_MUNICIPALITY=<the run's register_municipality.json> \
  PGDT_PUB_SERVICE_AREA_INPUT=<the run's service_area_input.jsonl> PGDT_PUB_AREA_PRICE_INPUT=<the run's area_price_input.jsonl> \
  PGDT_PUB_LENS_INPUTS=<the run's lens_inputs.json> PGDT_PUB_LENS_GEOMETRY=<the run's lens_geometry.json> PGDT_PUB_EXPORT=<the run's hourly export folder> \
  PYICEBERG_CATALOG__DEFAULT__URI=<the lake's catalog> PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=<the lake's client id:secret> \
  .venv/bin/dbt build --target pub --select tag:pub_build --exclude tag:pub_after_series tag:pub_after_headroom tag:pub_record
# 5. each run, after step 4 (which builds the series) and before the seal: the run's legend scale, typical days, frames (stg_pub__frames, pub_frames),
#    ranks (stg_pub__station_rank, pub_station_rank, pub_station_rank_strict), findings (stg_pub__finding, pub_finding, pub_finding_internal)
#    and lenses (stg_pub__lens, pub_lens_unit, pub_lens_frame), from its series and the two lens files of dt/publish/lens_inputs.py (the service
#    areas' stages are in memory, so step 5 builds them again from the same export); the findings read the build values' stage
#    (stg_pub__build_values, tag pub_after_series)
cd dbt && DBT_ENV_SECRET_PUB_DSN_BUILD=... PGDT_PUB_RUN_ID=<the unsealed run> PGDT_PUB_SERVICE_AREA_INPUT=<the run's service_area_input.jsonl> \
  PGDT_PUB_LENS_INPUTS=<the run's lens_inputs.json> PGDT_PUB_LENS_GEOMETRY=<the run's lens_geometry.json> \
  PGDT_PUB_BUILD_VALUES=<the run's build_values.sql output> \
  PYICEBERG_CATALOG__DEFAULT__URI=<the lake's catalog> PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=<the lake's client id:secret> \
  .venv/bin/dbt build --target pub --select tag:pub_after_series stg_pub__key_number stg_pub__service_area stg_pub__service_area_definition \
  --exclude tag:pub_after_headroom
# 6. each run, after step 5, after `scenario_run` with base_run has written the run's headroom to the lake ("The headroom of a build"), and before
#    the seal: the run's headroom (stg_pub__headroom, pub_station_headroom, pub_headroom_load, pub_headroom_flags) from the lake, and the build
#    definitions (pub_build_definition), whose in-memory stages step 6 builds again from the same files, with every test that reads them
#    (pub_build_definition_is_the_stage, stg_pub__build_values_stops, pub_frames_hash_is_recorded against step 5's served frames)
cd dbt && DBT_ENV_SECRET_PUB_DSN_BUILD=... PGDT_PUB_RUN_ID=<the unsealed run> PGDT_PUB_SERVICE_AREA_INPUT=<the run's service_area_input.jsonl> \
  PGDT_PUB_LENS_INPUTS=<the run's lens_inputs.json> PGDT_PUB_LENS_GEOMETRY=<the run's lens_geometry.json> \
  PGDT_PUB_BUILD_VALUES=<the run's build_values.sql output> \
  PYICEBERG_CATALOG__DEFAULT__URI=<the lake's catalog> PYICEBERG_CATALOG__DEFAULT__CREDENTIAL=<the lake's client id:secret> \
  .venv/bin/dbt build --target pub --select tag:pub_after_headroom stg_pub__key_number stg_pub__legend_scale stg_pub__service_area \
  stg_pub__service_area_definition stg_pub__frames stg_pub__frames_definition stg_pub__lens stg_pub__lens_definition stg_pub__build_values
```

## Warehouse of record on ESI (2026-12-03)

The **warehouse of record on ESI** (to-do E13) is the warehouse database restored on the ESI server under the service account
`pgdt-svc`: the same allowed schemas as the development database on ESI, without `archive` and `exp_estimation`, in the
container `pgdt-db` of that account's rootless Docker, on the volume `pgdt-db-data` and the docker network `pgdt-svc`, published on
`127.0.0.1:15432` alone. Over TCP only the role `dbt_runner` may connect, by scram-sha-256; every other role is rejected, the superuser
included; the local socket inside the container is as the image made it. It is `db/dev_database.py`'s profile `record`, run as
`archive_warehouse.py record`: one module for both copies, one allowlist, one guard, one set of checks of the table of contents, so
nothing more leaves Windows for the record than for the development database (`docs/DATA_CONTRACT.md` §5).

**It is restored only into an empty slot, and never swapped.** `record restore` refuses to start while the container `pgdt-db` or the
volume `pgdt-db-data` exists, before it makes anything. There is no second volume and no rename: no run of the program replaces a system of
record. Clearing the slot is by hand (below). A restore does not touch the Windows warehouse. **The cut-over is done**: the record
is the warehouse of record, the one the pipeline writes to, and the Windows copy is frozen from T0 2026-12-04T01:24:11Z ("Freezing
the Windows warehouse"; "The data platform on ESI", The cut-over). The record's `system_identifier` is `7715257019992313899`, the
value dbt pins (`dbt/dbt_project.yml`).

**The order, at the cut-over: freeze at T0, then the dump.** The Windows warehouse was frozen first ("Freezing the Windows warehouse"),
so the dump was its state at T0 and nothing wrote its allowed schemas after it. The record is the warehouse that is written to, and dbt logs in to
it over TCP, so it drops what the freeze made:

- the database's `default_transaction_read_only = on` and the freeze's comment do not travel: a dump of the allowed schemas carries no
  database-level setting or comment, and `restore.sh` makes the database itself ("Development database on ESI"). `check.sql` fails
  the start all the same while the database sets `default_transaction_read_only` or a new session on it starts read-only;
- `dbt_runner` NOLOGIN does travel, in the roles file (`pg_dumpall --globals-only`): the record's roles file gives `dbt_runner` LOGIN
  (`roles_sql` in `db/dev_database.py`) and changes nothing else, no role added or removed and the role's other attributes as they
  were. `record_check.sql` fails the start while `dbt_runner` cannot log in (LOGIN, a SCRAM password, no expiry, a connection limit
  other than 0, `CONNECT` on the database).

| part | where | what |
|---|---|---|
| dump | none since #1355 | the Windows dump path (`record --check`, `record send`) is retired; the empty-slot restore below has no dump source until a follow-up decides one. It reads a `<db>_record_<stamp>` pair already in `~pgdt-svc/pgdt/setup/record` |
| restore | `archive_warehouse.py record restore`, as `pgdt-svc`, by hand | the empty slot checked; the table of contents read again; the container made, its init files run by the image's entrypoint; trusted only on both check lines in its log |
| init files | `db/dev_database_init/` | `record_hba.sh` (pg_hba.conf), the roles (`dbt_runner` with LOGIN), `restore.sh` (`createdb` of the database from `template0`, as the warehouse's: owner `postgres`, `UTF8`, locale `C`; then `pg_restore --jobs 16` into it, without `--create`, with the dump's table of contents less its `CREATE SCHEMA public` entry; owners kept; then `vacuumdb --analyze-only --jobs 8`), `check.sql` (as for the development database, less the CI role's password, its `work_mem` and the copy's mark) and `record_check.sql` (`dbt_runner`'s password, the 14 row-security policies of `substation_master` and `estimation_run` by name and no other, row security on both, `dbt_runner` able to log in, and pg_hba.conf read back) |
| server settings | the container's command line, for as long as it lives | the Windows warehouse's: `timezone=Asia/Tokyo`, `datestyle=ISO,YMD`, `autovacuum_analyze_scale_factor=0.05`, `autovacuum_naptime=30s` (`docker-compose.yml`'s command) and its tuning, `shared_buffers=16GB`, `effective_cache_size=40GB`, `work_mem=64MB`, `maintenance_work_mem=2GB`, `max_parallel_workers_per_gather=4` (that command's comment; a test holds both equal) |
| user unit `pgdt-db.service` | `conf/deploy/host_tasks.yaml`, `svc_host_services` | `docker start -a pgdt-db`; `docker stop --time 900` on stop, the warehouse's own 15 minutes for a shutdown checkpoint; it never makes or removes the container, whose one definition is the profile `record`; written by `install_user_env.sh --role svc`, enabled by hand (below) |

**Restore it.** The record was restored once, 2026-12-04, from the frozen Windows warehouse's dump; that dump path is retired (#1355)
and the empty-slot restore has no dump source until a follow-up decides it (pgBackRest's own restore, "Point-in-time recovery", is
the record's recovery today). With a `<db>_record_<stamp>` pair in `~pgdt-svc/pgdt/setup/record` (0700), on ESI as `pgdt-svc` (a
user-space host: `install_user_env.sh` has run for it, linger is on, and `~/pgdt/repo` is a clone at a commit that has this section):

```bash
sudo -iu pgdt-svc
export XDG_RUNTIME_DIR=/run/user/$(id -u)                      # systemctl --user and rootless Docker in a sudo shell
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc   # writes pgdt-db.service among the units; enables no service
python3 ~/pgdt/repo/db/archive_warehouse.py record restore     # into the empty slot; prints both check lines, then ok:
systemctl --user enable --now pgdt-db.service                  # attaches to the running container; starts it after a restart of the server
```

The restore takes hours (the development copy's first run on ESI, 2026-12-03). The secrets are in `~/.config/pgdt/db` of `pgdt-svc`
(mode 0700, each file 0600, never printed): `superuser` (postgres's password) and `dbt_runner`, made on the first restore and kept. Each
reaches Docker in the environment of one command, by name; the container keeps them in its own environment, which only that account can
read. `PGDT_DB_DIR` names another folder.

**The checks that prove it**, on ESI as `pgdt-svc`:

```bash
docker logs pgdt-db 2>&1 | grep -E 'pgdt-dev-db check passed|pgdt-db record check passed'   # two lines, below
docker port pgdt-db                                            # one line: 5432/tcp -> 127.0.0.1:15432
docker exec -i pgdt-db sh -c 'psql -U postgres -d "$PGDT_DEV_DB_NAME" -XAt' <<'SQL'
select count(*) from pg_policies where tablename in ('substation_master', 'estimation_run');        -- 14
show timezone; show datestyle; show shared_buffers; show work_mem;                                  -- Asia/Tokyo, ISO, YMD, 16GB, 64MB
show default_transaction_read_only;                                                                 -- off
select rolcanlogin from pg_roles where rolname = 'dbt_runner';                                      -- t
SQL
docker exec pgdt-db psql -h 127.0.0.1 -U postgres -d postgres -c 'select 1'   # fails: pg_hba.conf rejects connection ... user "postgres"
```

The two check lines: `pgdt-dev-db check passed: <n> tables, as the table of contents lists; the extensions; <n>
rows in <the register>` and `pgdt-db record check passed: 14 row-security policies on substation_master and estimation_run; TCP admits
dbt_runner, pgdt_migrator, pgdt_engine, dbt_dev_runner and pgdt_verify_ro alone, by scram-sha-256`. The 14 are the restored warehouse's; migrate_078's,
migrate_080's and migrate_081's policy changes come later, through Flyway. A record restored earlier printed `TCP admits dbt_runner alone`,
`dbt_runner and pgdt_migrator alone` or `dbt_runner, pgdt_migrator and pgdt_engine alone`; the lines it lacks come from `record
admit-tcp-roles` ("Migrations through Flyway").

The dev target's login, `dbt_dev_runner` (migrate_081), is set the same way as `dbt_runner` once Flyway has made it: its password from the
file `dbt_dev_runner` in `~/.config/pgdt/db` of `pgdt-svc` (mode 600), by `ALTER ROLE dbt_dev_runner PASSWORD ...` as `pgdt_migrator`, and
its pg_hba.conf line, `host all dbt_dev_runner all scram-sha-256`, by `record admit-tcp-roles`, then `select pg_reload_conf()`.

**Exact row counts of the five largest tables, equal on both sides.** On the Windows host (Git Bash, the warehouse's container in
`DT_DB_CONTAINER`), the five largest tables of the allowed schemas become five count queries, `top5.sql` (table names only), which run there
and then, unchanged, on ESI:

```bash
docker exec -i "$DT_DB_CONTAINER" sh -c 'psql -U postgres -d "$POSTGRES_DB" -XAt' > top5.sql <<'SQL'
select format('select %L, count(*) from %I.%I;', n.nspname || '.' || c.relname, n.nspname, c.relname)
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where c.relkind = 'r' and n.nspname not in ('archive', 'exp_estimation', 'information_schema') and n.nspname !~ '^pg_'
order by pg_total_relation_size(c.oid) desc limit 5;
SQL
docker exec -i "$DT_DB_CONTAINER" sh -c 'psql -U postgres -d "$POSTGRES_DB" -XAt' < top5.sql      # five lines: <table>|<rows>
```

Then on ESI as `pgdt-svc`, with the five lines of `top5.sql` pasted into a file of the same name:

```bash
docker exec -i pgdt-db sh -c 'psql -U postgres -d "$PGDT_DEV_DB_NAME" -XAt' < top5.sql             # the same five lines, the same numbers
```

The counts are equal: the dump was taken after the freeze, and nothing writes the allowed schemas on Windows after T0. A difference
is a finding, and the record is not used until it is understood.

**Clearing the slot.** Everything above is on ESI under `pgdt-svc`. Since the cut-over the record is the warehouse of record:
clearing the slot removes it, with every write since its newest archive (`pgdt-warehouse-backup`, "The nightly backup"). It is a
one-way door, the project lead's call, and is followed by a restore of that archive, or by `freeze --undo` on Windows to make the
frozen copy the one written to again ("Freezing the Windows warehouse"), with dbt's pins changed back in the same pull request.

```bash
systemctl --user disable --now pgdt-db.service
docker rm -f pgdt-db
docker volume rm pgdt-db-data          # one-way: the record is gone; pgBackRest's restore makes it again
rm -f ~/pgdt/setup/record/*            # dumps and .partial files a run left (the setup folder's retention removes them after 14 days)
```

The network `pgdt-svc` and the secrets folder stay: other units of the account may use the network, and a new restore reuses the
passwords. A failed restore needs no rollback: it removes the container and the volume it made and leaves the slot empty; only a record
whose log lacks a check line is left, stopped, for inspection, and then the steps above clear the slot.

## Freezing the Windows warehouse (to-do E13, 2026-12-03)

At **T0** the warehouse of record moves to the ESI server, under the service account `pgdt-svc`. The Windows host keeps its copy,
and from T0 that copy is read-only for the warehouse, so there is exactly one writer. The **warehouse
freeze** is three changes in one transaction (`db/e13_freeze.py`, run through the backups' entry point as `archive_warehouse.py freeze`).
The Windows warehouse is frozen: **T0 is 2026-12-04T01:24:11Z**, and `freeze --check` says so.

1. `ALTER DATABASE <the warehouse database> SET default_transaction_read_only = on`: every new session, the superuser's included,
   starts read-only;
2. `ALTER ROLE dbt_runner NOLOGIN`: dbt no longer connects here;
3. `COMMENT ON DATABASE` with `E13 freeze: T0 <UTC time>; <the reason> before=<JSON>`, the JSON being what the three held before,
   which is what the undo puts back.

**Before T0.** The writers on Windows are stopped first (the Airflow DAGs and timers that write the warehouse, a dbt run). The
setting binds new sessions only: a session already connected keeps its own default until it reconnects, and NOLOGIN does not end
a dbt session that is open. `--check` counts the other client sessions on the database, and reports any role with its own
`default_transaction_read_only` (`--apply` refuses one set to off, since the freeze would not bind it).

**Freeze**, as the superuser opt-in (logged by `dt/db`), under the database lock:

```bash
python db/archive_warehouse.py freeze --check                     # not frozen; the role dbt_runner LOGIN; the sessions still connected
DT_DB_SUPERUSER=1 python db/archive_warehouse.py freeze --apply   # one transaction, then a new session reads it back; exit 1 if it did not take
```

A second `--apply` writes nothing. `--apply` refuses a freeze it did not make (the setting on with no freeze comment) and a freeze
comment whose parts no longer all hold (run `--undo`, then `--apply`).

**Verify**, in a new session (`docker exec -it <the warehouse's container> psql -U pgdt_platform -d <the warehouse database>`):

```sql
SHOW default_transaction_read_only;          -- on
CREATE TEMP TABLE e13_probe (x int);         -- ERROR:  cannot execute CREATE TABLE in a read-only transaction
\c - dbt_runner                              -- FATAL:  role "dbt_runner" is not permitted to log in
```

and `python db/archive_warehouse.py freeze --check` says `frozen: T0 <time>` (exit 0; `partly frozen` is exit 1).

**Then the record.** Only after the freeze was the frozen warehouse dumped (by `record send`, retired with the Windows dump path, #1355) for the warehouse of record on ESI ("Warehouse of
record on ESI"). The freeze stays on the Windows warehouse alone: the dump of the allowed schemas carries neither its database setting
nor its comment, and the record's roles file gives `dbt_runner` LOGIN where the frozen source has NOLOGIN. The record's checks fail
its start while its database starts read-only or `dbt_runner` cannot log in.

**Undo**, exactly: `DT_DB_SUPERUSER=1 python db/archive_warehouse.py freeze --undo` puts back what the comment recorded (the setting
reset or as it was, the role's LOGIN as it was, the earlier comment or none), in one transaction that begins `READ WRITE`, and reads
it back; a second `--undo` writes nothing. Without the program, `db/rollback/e13_freeze_before.sql` does the same by hand for the
state the warehouse had before T0 (no database setting, `dbt_runner` LOGIN, no comment); where the comment's `before=` says otherwise,
write that instead.

**A research session opts out for itself.** The setting is a session default, not a lock. A research session that
writes `exp_estimation` on the Windows host runs, in its own session and nowhere else:

```sql
SET default_transaction_read_only = off;    -- this session only; or BEGIN READ WRITE for one transaction
```

and writes only that schema. **This is a rule, not a control**: any session can do the same, and nothing on the server stops a
write elsewhere once it has. The warehouse's tables are written on ESI only.

## Point-in-time recovery of the warehouse (pgBackRest) (2026-12-06)

The warehouse of record, `pgdt-db` of `pgdt-svc`, is the only irreplaceable state. Its nightly 7-Zip dump has a recovery point of 24
hours and a recovery time nobody measured. Decision 0062 (to-do E13t) adds **pgBackRest inside the container**: WAL archiving every
five minutes at most (`archive_timeout=300`), point-in-time recovery (PITR) to any moment since the oldest full backup, two fulls kept
by the tool, and a monthly restore drill that measures the recovery time (RTO) and the recovery point (RPO). The repository is the
named volume `pgdt-db-pgbackrest` on the same server, encrypted with the backups' key (`BACKUP_ENCRYPT_PASSWORD` of the `.env` the host
setting `PGDT_BACKUP_ENV_FILE` names, handed to the container by environment name only). It is **not** an off-site copy: a lost server
loses it. The 7-Zip dump and its off-site copy ("Off-site copy (OneDrive)") stay as the off-site feed and the logical copy until E24;
they are no longer the backup of record. The small stores move to restic ("restic for the small stores", decision 0071); the glossary has the terms.

**This change is written, not applied.** The merge changes no host. The Lead applies it on the development account first ("The
rehearsal"), and only a clean rehearsal leads to the record.

| what | where |
|---|---|
| image | `db/pgbackrest/Dockerfile` on `pgdt-postgis-h3:16-3.4-h3.4.2.2`; tag `pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3`; configuration `db/pgbackrest/pgbackrest.conf` (no secret) |
| container swap | `~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record upgrade [--check \| --undo]` (`db/dev_database.py`) |
| timers, written disabled | `pgdt-warehouse-pitr-full` Saturday 20:00, `-diff` Sunday to Friday 00:30, `-incr` 08:30, 14:30 and 20:30 (not Saturday 20:30), `-check` hourly at :20, Tokyo time |
| judge | `governance/check_backup_fresh.py --pgbackrest pgdt-db` (or the host setting `PGDT_PITR_CONTAINER`): fails when the stanza is missing or its status is not 0, there is no backup, the newest backup of any type is over 26 hours old or the newest full over 8 days, the repository is not encrypted, the last archive attempt failed after the last success, or `archive_mode` is not `on` |
| drill, weekly, disabled | `pgdt-restore-drill`, Sunday 06:00: `db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --devdb-dump` (the development database's dump, "Development database on ESI") |
| weak subkeys (#1112) | A repository encrypted by pgBackRest before 2.59.3 may hold weak subkeys and salts (pgBackRest security notice "Weak Encryption Subkeys and Salts", 2026-10-04, https://pgbackrest.org/news.html). Its remediation: upgrade to the 2.59.3 image; run the notice's check script on the repository's `archive.info` and `backup.info` (a subkey with six or more zero bytes is weak); if a subkey is weak, create the stanza in a new repository and keep the old one only while its backups are needed; take a new full backup, since differential and incremental backups use their full's subkey |

### The rehearsal on ESI development (for the Lead)

As the development account, never as `pgdt-svc`, with the checkout of the merged commit. Nothing here touches `pgdt-db` or a volume of
the record; every object is a throwaway (`pgdt.throwaway=true`, `--network none`). Use a key of its own, never the record's.

```bash
export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
IMAGE=pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3
DB="$(.venv/bin/python -c 'from dt.db.client import DEFAULT_DB; print(DEFAULT_DB)')"       # the warehouse's database name, which the drill checks by
docker build -t "$IMAGE" -f db/pgbackrest/Dockerfile db/pgbackrest/        # the base image pgdt-postgis-h3:16-3.4-h3.4.2.2 must exist (db/Dockerfile)
docker volume create --label pgdt.throwaway=true pgdt-pitr-rehearsal-repo
export PGBACKREST_REPO1_CIPHER_PASS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"   # a key for this rehearsal only, never printed
docker run -d --name pgdt_pitr_rehearsal --label pgdt.throwaway=true --network none --shm-size=1g \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB="$DB" -e PGBACKREST_REPO1_CIPHER_PASS -e PGBACKREST_PG1_PATH=/var/lib/postgresql/data \
  --volume pgdt-pitr-rehearsal-repo:/var/lib/pgbackrest "$IMAGE" postgres -c wal_level=replica -c archive_mode=on \
  -c 'archive_command=pgbackrest --stanza=pgdt-rehearsal archive-push %p' -c archive_timeout=300 -c max_connections=200
```

The rehearsal's `archive_command` is `PITR_SETTINGS`' (`db/dev_database.py`) with its own stanza, `pgdt-rehearsal`; the other three
settings are the same. Then, each command as `docker exec -u postgres pgdt_pitr_rehearsal ...` (written `pg` below):

```bash
pg() { docker exec -u postgres pgdt_pitr_rehearsal "$@"; }
pg /usr/lib/postgresql/16/bin/pgbench -i -s 50 "$DB"                          # about 750 MB of rows
docker exec -i pgdt_pitr_rehearsal psql -U postgres -d "$DB" -v ON_ERROR_STOP=1 <<'SQL'
-- the stand-in for the register and its 14 policies, which the drill checks by name (db/dev_database_init/record_check.sql)
CREATE TABLE substation_master (id int); INSERT INTO substation_master SELECT generate_series(1, 100);
CREATE TABLE estimation_run (id int);
ALTER TABLE substation_master ENABLE ROW LEVEL SECURITY; ALTER TABLE estimation_run ENABLE ROW LEVEL SECURITY;
DO $$ DECLARE p text; BEGIN
  FOREACH p IN ARRAY ARRAY['p_sub_student','p_sub_research','p_sub_pgdt_estimation_read','p_sub_pgdt_platform_read','p_sub_pgdt_platform_insert','p_sub_pgdt_platform_update','p_sub_dbt_runner_read','p_sub_pgdt_ci_ro_read']
  LOOP EXECUTE format('CREATE POLICY %I ON substation_master USING (true)', p); END LOOP;
  FOREACH p IN ARRAY ARRAY['p_run_student','p_run_research','p_run_pgdt_estimation_read','p_run_pgdt_platform_read','p_run_pgdt_platform_update','p_run_pgdt_ci_ro_read']
  LOOP EXECUTE format('CREATE POLICY %I ON estimation_run USING (true)', p); END LOOP;
END $$;
SQL
pg pgbackrest --stanza=pgdt-rehearsal stanza-create
pg pgbackrest --stanza=pgdt-rehearsal check
pg pgbackrest --stanza=pgdt-rehearsal --type=full backup
pg /usr/lib/postgresql/16/bin/pgbench -T 30 "$DB"                              # a write
pg pgbackrest --stanza=pgdt-rehearsal --type=diff backup
pg /usr/lib/postgresql/16/bin/pgbench -T 30 "$DB"                              # a write
pg pgbackrest --stanza=pgdt-rehearsal --type=incr backup
pg /usr/lib/postgresql/16/bin/pgbench -T 30 "$DB"                              # writes after the last backup: what the drill replays
pg pgbackrest --stanza=pgdt-rehearsal check                                   # switches the WAL segment, so the writes are in the archive
pg pgbackrest --stanza=pgdt-rehearsal info
(umask 077; printf 'BACKUP_ENCRYPT_PASSWORD=%s\n' "$PGBACKREST_REPO1_CIPHER_PASS" > "$HOME/rehearsal.env")   # the drill reads its key from a .env file
python db/pub/restore_drill.py --pgbackrest pgdt-rehearsal --container pgdt_pitr_rehearsal --env-file "$HOME/rehearsal.env"
rm -f "$HOME/rehearsal.env"
```

The drill restores the newest backup and replays the archive to its end (`--type=default`), as a disaster restore does, then promotes
the copy. The RPO it prints is the drill's start minus the copy's last replayed transaction: on a quiet database, the time since its
last write. Should a psql call in the copy fail, the drill prints the last 30 lines of the copy's server log first. The drill's last
lines are `RTO: restore ... s, recovery ... s, checks ... s, total ... s; RPO: ...` and `warehouse restore drill of
pgdt-rehearsal clean`; record both lines in the pull request that applies the record. Then remove the throwaway and its volume:
`docker rm -f -v pgdt_pitr_rehearsal` and `docker volume rm pgdt-pitr-rehearsal-repo` (both carry the label; check it first with
`docker inspect`), and `unset PGBACKREST_REPO1_CIPHER_PASS`. A drill that does not end `clean` is a stop: nothing below is done
until it does. `db/pub/restore_drill.py` refuses to start while less than 1.2 times the newest backup's database size is free on
Docker's data root, plus, with `--devdb-dump`, twice the last dump's files (the database size before the first).

### The record upgrade, as `pgdt-svc`

Outside 01:45-07:00 Tokyo time, with the DAGs that write the warehouse paused (the container restarts: dbt and Airflow's writers lose
their connections for the length of a stop and a start).

```bash
~/pgdt/repo/.venv/bin/python -I ~/pgdt/repo/governance/host_tasks.py checkout --target clone --role svc --to <tag>
docker build -t pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3 -f ~/pgdt/repo/db/pgbackrest/Dockerfile ~/pgdt/repo/db/pgbackrest/
~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record upgrade --check      # reports only; exit 1 on anything that blocks
~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record upgrade
```

The run stops `pgdt-db.service`, renames `pgdt-db` to `pgdt-db-before-<stamp>` (kept; this verb never removes it), makes the volume
`pgdt-db-pgbackrest` when it is missing, creates the new `pgdt-db` on the same data volume with everything the record has today, the
repository volume, the key by environment name and `PITR_SETTINGS`, starts the unit and reads back `wal_level`, `archive_mode`,
`archive_command`, `archive_timeout` and `system_identifier` (equal to dbt's pin, `dbt/dbt_project.yml`). The init files do not run
again: the data volume is made. **Undo**, at any point before the first full backup is trusted: `record upgrade --undo` stops the
unit, renames the new container to `pgdt-db-upgraded-<stamp>` (kept), renames `pgdt-db-before-<stamp>` back and starts the unit; it
refuses while both would run on the volume. No run of either direction removes a volume or a container. Removing
`pgdt-db-before-<stamp>` once the upgrade is trusted is a hand step and a one-way door.

Then the first stanza, check and full backup (the full copies the whole database to the repository; it takes at least the time a dump of
the warehouse takes, under the unit's nice and idle I/O class):

```bash
docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse stanza-create
docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse check
systemctl --user start pgdt-warehouse-pitr-full.service            # the full backup, once; `journalctl --user -u pgdt-warehouse-pitr-full -f`
python ~/pgdt/repo/governance/check_backup_fresh.py --pgbackrest pgdt-db     # exit 0
systemctl --user start pgdt-restore-drill.service                  # one drill by hand; its journal prints the RTO and the RPO
```

Then one pull request adds `[Install]` with `WantedBy=timers.target` to the four `pgdt-warehouse-pitr-*.timer` files of `conf/deploy/systemd/svc`, and
another to `pgdt-restore-drill.timer` after the drill ended clean: the next deploy's `install_user_env.sh --role svc` enables each (decision 0079).
That second pull request carries the clean drill's last lines and the Lead's approval, since the drill with `--devdb-dump` also refreshes
the development database the gates read every week.

The timers are `Persistent=true`. Healthchecks monitors the outcome, not each run: the hourly `check` unit pings
`pgdt-warehouse-pitr-check-svc` and the restore drill `pgdt-restore-drill-svc`; the full, diff and incr backup units ping nothing. The
`check` unit runs `check_backup_fresh.py --pgbackrest`, which fails when the newest backup is over 26 h old, the newest full over 8
days, or WAL archiving fails, so a failed or missing backup of any type turns `pgdt-warehouse-pitr-check-svc` red at the first hourly
run past that threshold. Each pinging unit pings `start` before the run, then success or `/fail` by its result (`ExecStartPre`,
`ExecStopPost`), so a failed run alerts at once and a run that never starts goes silent past its period. A check's period is the
longest gap between two runs of its timer; its grace, in `infra/terraform/healthchecks/main.tf`, covers the unit's longest run with margin (2 h for the hourly
check, 14 h for the drill, past its 12-hour limit). The three nightly backups of `pgdt-svc` ping `pgdt-warehouse-backup-svc`, `pgdt-airflow-db-backup-svc`
and `pgdt-offsite-backup-svc` the same way, each its own check, so a success of one job never clears another's failure ("The outside
dead-man switch").

The account has no state folder, so its ping URLs reach it by one hand step, the only one. `terraform apply` in
`infra/terraform/healthchecks`, run by the Lead, creates the checks, and the Lead writes each URL from its output as
`healthchecks_<key>.url` in the Lead's state folder ("The outside dead-man switch", "Applying the checks"). The checks are 20, the
free plan's 20; a create refused at the limit fails that check's apply. Nothing there deletes a check (`prevent_destroy`), so before
the first apply the Lead deletes, by hand in Healthchecks, the retired WSL checks and
the paused `pgdt-frozen-exposure` ("The outside dead-man switch", The free plan's limit).
The Lead then copies each of the five `-svc` files into `pgdt-svc`'s folder `~/.config/pgdt/healthchecks`, as `<key>.url`, mode 0600, and
sets the host setting `PGDT_HEALTHCHECKS_DIR` to that folder in the account's host env file:

```bash
install -d -m 700 ~/.config/pgdt/healthchecks       # as pgdt-svc
install -m 600 <copied file> ~/.config/pgdt/healthchecks/<key>.url   # one per check: warehouse-backup-svc, airflow-db-backup-svc, offsite-backup-svc, warehouse-pitr-check-svc, restore-drill-svc
```

Until a file is there, `liveness_ping.py` prints `no url file (warning: ...)` in the unit's journal and exits 0: the backup runs on,
and the check, never pinged, stays new on Healthchecks and raises nothing. The hourly `check` unit runs `pgbackrest check`,
then the freshness judge, and ends failed on either's failure. While `pgdt-warehouse-pitr-full.service` runs (up to six hours on
Saturday evening) it holds the backup lock, so the `check` unit skips `pgbackrest check` with one line in its journal
(`... pgbackrest check skipped`) and runs only the freshness judge: its own check stays green, and a full backup that fails or never
ends shows once the newest full passes 8 days.

### Reading `info`

```bash
docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse info
```

prints the stanza's `status: ok`, the repository's size, and each backup's label (`<date>F` a full, `..._<date>D` a differential,
`..._<date>I` an incremental), its start and stop time, its database size and what it references, then the WAL range
(`wal archive min/max`). A restore to a time needs a backup that ended before it and every WAL segment from it to that time.

### A point-in-time restore by hand, to a named time

A manual procedure: the weekly drill recovers to the end of the archive, never to a named time. Never over the record's data volume. Restore into a new volume, look at it, and only then decide with the Lead what replaces what
(deleting the record's volume is a one-way door):

```bash
. ~/pgdt/repo/conf/deploy/host_env.sh; env_file="$(pgdt_setting PGDT_BACKUP_ENV_FILE)"
DB="$(~/pgdt/repo/.venv/bin/python -c 'from dt.db.client import DEFAULT_DB; print(DEFAULT_DB)')"      # the warehouse's database name
export PGBACKREST_REPO1_CIPHER_PASS="$(sed -n 's/^BACKUP_ENCRYPT_PASSWORD=//p' "$env_file")"      # never printed
IMAGE=pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3
docker volume create pgdt-db-restore-<stamp>
docker run -d --name pgdt_restore_by_hand --network none --shm-size=1g -e PGBACKREST_REPO1_CIPHER_PASS -e PGBACKREST_PG1_PATH=/var/lib/postgresql/data \
  --volume pgdt-db-pgbackrest:/var/lib/pgbackrest:ro --volume pgdt-db-restore-<stamp>:/var/lib/postgresql/data --entrypoint sleep "$IMAGE" infinity
docker exec -u postgres pgdt_restore_by_hand pgbackrest --stanza=pgdt-warehouse --type=time --target='2026-12-06 14:30:00+09' \
  --target-action=promote --archive-mode=off restore
docker exec -u postgres pgdt_restore_by_hand pg_ctl -D /var/lib/postgresql/data -w -t 3600 -o '-c shared_buffers=2GB -c max_connections=200 -c archive_mode=off' start
docker exec pgdt_restore_by_hand psql -U postgres -d "$DB" -At -c 'select pg_is_in_recovery(), pg_last_xact_replay_timestamp()'
```

`--type=time --target` takes a time with its offset; `--target-action=promote` ends recovery there, and `--archive-mode=off` keeps the
copy from ever writing WAL into the live stanza. The restore is physical: the roles and the row-level security policies come back with
the cluster, so there is no roles step (a logical restore has one: "The restore order, on any host"). The repository is mounted read-only, so the restore cannot change it. When the copy is
the state wanted, stop `pgdt-db.service`, set `pgdt-db` aside as `record upgrade` does (a rename, never a removal), create the
container on the new volume with `archive_mode=on` and the other settings, and start the unit: the next archive then needs a new
stanza or `stanza-upgrade` and a new full backup, since the timeline changed. That step is the Lead's decision.

### What a failed `check` means

`pgbackrest check` forces a WAL switch and waits for the segment to reach the repository: it proves the whole archive path. If it fails
(or the judge says `the last archive attempt failed after the last success`), PostgreSQL keeps every WAL segment it could not archive
in `pg_wal`, which **grows until the archive works again** and can fill the data volume's disk. Read `pgbackrest ... info`, the
container's log (`docker logs pgdt-db --tail 50`) and `select * from pg_stat_archiver` first. pgBackRest's own queue cap,
`archive-push-queue-max=64GiB` in `db/pgbackrest/pgbackrest.conf`, drops WAL past that size so that the disk is not filled: that **breaks
PITR across the gap** until the next full backup, and the check timer is what reports it. After such a gap, take a full backup at once
(`pgbackrest --type=full backup`); do not trust a restore to a time inside the gap.

**Disk.** The repository and the dump's folder are on the same server as the data. `pgdt-disk-budget` ("A user-space host (no sudo)")
counts the repository volume in Docker's data root; two fulls and their WAL are about the size of the database, compressed with zstd,
twice over plus a week's change. `expire` runs with each backup and removes what the retention no longer needs.

### Major upgrade rehearsal (PostgreSQL 16 to 18, #786)

The warehouse runs PostgreSQL 16 on Debian 11, which PGDG no longer updates. The way to 18 is `pg_upgrade --link` in place, rehearsed
on a restore of the warehouse of record from its pgBackRest repository. As the development account, with the checkout of the merged
commit; nothing here changes `pgdt-db`, its volumes, its stanza or its timers.

The images first. One `db/Dockerfile` builds every major, chosen by the build argument `PG_MAJOR`; `db/base_images.json` holds each
major's base image and digest. A plain build is the 18 image `pgdt-pubdb` runs (its defaults are the table's `18` entry); the
warehouse's 16 image is built with `PG_MAJOR=16` and the table's `16` base, as below. The drill's `--build` builds
the three 18 images it runs, through the module `db/build_image.py`, each `--no-cache`: the 18 server on the base the table names for 18
(tagged as `--new-image` without its `-pgbackrest<v>` suffix), the `upgrade` target (`--upgrade-image`), and `db/pgbackrest/Dockerfile`
with `BASE` the 18 server (`--new-image`). The PGDG trixie packages of those files (`libh3-1`, `postgresql-18-h3`, `postgresql-16`,
`postgresql-16-postgis-3`, `postgresql-16-h3` and `pgbackrest`) are not pinned yet: each build prints their installed versions
(`dpkg-query -W`), and the commit after the first build pins them exactly. The 16 image stays as it is:

```bash
export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
docker build --no-cache --build-arg PG_MAJOR=16 --build-arg BASE_IMAGE=postgis/postgis:16-3.4@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5 -t pgdt-postgis-h3:16-3.4-h3.4.2.2 -f db/Dockerfile db/
docker run --rm pgdt-postgis-h3:16-3.4-h3.4.2.2 postgres --version                # still 16
docker run --rm pgdt-postgis-h3:16-3.4-h3.4.2.2 dpkg-query -W postgresql-16-h3      # still h3 4.2.2
```

Then the drill, against the stanza of the development warehouse (or the rehearsal container of "The rehearsal on ESI development");
`--build` on the first run, and again whenever `db/Dockerfile`, `db/pgbackrest/Dockerfile` or `db/base_images.json` changes:

```bash
python db/pub/restore_drill.py --pgbackrest <stanza> --container <container> [--env-file FILE] \
  --upgrade-to 18 --build --upgrade-image pgdt-pg-upgrade:16-to-18 --new-image pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest<v>
```

The builds come first and print each `docker build` command before it runs; a build that fails stops the drill before anything is
restored. It then runs the usual drill, on the labelled named volume `pgdt_wh_drill_data`, mounted at the 16 PGDATA as the record's data volume
is. Only a copy that comes back whole is upgraded: a throwaway stanza `pgdt-upgrade-drill` in the throwaway repository volume
`pgdt_wh_drill_repo`, the copy stopped, its files moved into `16/data` on the same volume, `initdb` of `18/data` with the old cluster's
encoding, locale, WAL segment size and checksum setting (`--no-data-checksums` for ours: 18 turns them on by default), `pg_upgrade --link
--check` then `--link` in `pgdt_wh_upgrade` with no network, `stanza-upgrade`, the 18 server, the PostGIS, h3 and h3_postgis updates,
`vacuumdb --analyze-in-stages --missing-stats-only`, the same judge as the drill's plus the 18 checks, and a full backup into the
throwaway stanza. Both containers and both volumes are removed at the end, by name and label. On top of the 1.2 times the database size
every drill needs, the run needs the newest full backup's repository size free on Docker's data root, and refuses to start without it.

A clean run's last lines are `downtime: stop ... s, move ... s, pg_upgrade ... s, start ... s, extension updates ... s; total ... s`, the
ANALYZE and pgBackRest times apart, `columns with an explicit collation other than C or POSIX: none`, and `warehouse restore drill and
16 to 18 upgrade rehearsal of <stanza> clean`. Paste the last 30 lines into the pull request. Anything but `clean` is a stop.

### Moving the publication database to PostgreSQL 18 (#1357)

`pgdt-pubdb` is a plain build of `db/Dockerfile`, so from #1357 it is the 18 image on trixie. No data is upgraded in place: every release
restores its own snapshot into its own new volume (`pgdt-stg-pub-<tag>`, `pgdt-prd-pub-<tag>`), so the first release built from #1357 on
initialises an 18 cluster on a new volume, and the volumes of earlier releases keep their 16 clusters for the rollback. The 18 image keeps
its cluster under its VOLUME `/var/lib/postgresql`; every start of it on a named volume (the units of `host_tasks.yaml`, the restore's load
server of `staging_deploy.py`, `conf/gateway/compose.yaml`) sets `PGDATA=/var/lib/postgresql/data`, the 16 layout, so the cluster is on
the release's volume and an earlier release's image reads its own volume as before. The access log, the tenancy rows and the scenario runs
of a served volume stay on that volume, as at every release; `db/pub/archive_pub.py` keeps them nightly.

1. Before the first deploy of an 18 release: as each account that runs the units, `bash orchestration/host/install_user_env.sh --role
   <its role>` writes them with `PGDATA`, then `systemctl --user daemon-reload`. The 16 image's own `PGDATA` is the same path, so the
   served release is unchanged by it.
2. Take a fresh backup of the served database: `python db/pub/archive_pub.py`, then `python db/pub/restore_drill.py` against it.
3. Deploy and promote as for any release ("Staging on ESI", "Production on ESI"). `docker exec <pubdb container> postgres --version`
   names 18.
4. Rollback: `python conf/deploy/staging_deploy.py rollback --environment <staging or production>` serves the release before. Its units
   start its 16 image on its own volume, which no 18 server has opened. Should that volume be gone, restore the backup of step 2 into a
   container of the 16 image ("The publication database backup", Restore).

### Upgrading the warehouse of record to PostgreSQL 18 (#1124; not yet run)

The warehouse of record runs PostgreSQL 16 on `postgis/postgis:16-3.4`, a Debian 11 (bullseye) base whose support, LTS included, ended
on 2026-08-31: nothing under the only store that cannot be rebuilt receives patches. pgBackRest 2.59.3 built from source (#1118) is the
stop-gap, not the fix. In code, 18 on Debian 13 (trixie) is already the default for a new development database: `db/dev_database.py`
`SERVERS` and `DEFAULT_MAJOR`, `devdb restore --pg-major 16` while 16 is still needed. `record restore` takes 16 alone (`Profile.majors`)
until the cut: a record restored on 18 would have no PITR, and the record changes major only in the window below. Two production
containers still stand on bullseye: the record and `pgdt_airflow_db` run the 16 image of `db/Dockerfile`. `pgdt-pubdb` is built from the
18 image (#1357), and a release's database moves to it through the release's own snapshot ("Moving the publication database to
PostgreSQL 18"). The date by which the other two move is the project lead's, set with the window.

**A one-way door: the project lead runs it**, with a rollback plan, after every proof below is green. Out of the window, nothing here
changes `pgdt-db`, its volumes, its stanza or its timers.

**Method.** `pg_upgrade --link`, in place on `pgdt-db-data`: hard links, so no second copy of the data and a window of catalog work
alone. The rehearsal above runs exactly that on a restore of the record. Dump and restore is not taken. It holds the writers for a whole
`pg_restore` of the warehouse and its index builds, needs a second volume the size of the database, and gives a new
`system_identifier` all the same.

**Downtime.** No rehearsal on the record's own stanza has been logged yet, and no figure is written here until one is. The estimate is
the `downtime: stop ... s, move ... s, pg_upgrade ... s, start ... s, extension updates ... s; total ... s` line of the clean rehearsal
on `pgdt-warehouse` (proof P2). Book a window of at least that total, plus the pre-cut full backup's duration from `pgbackrest info`
(its start and stop) and the time to read the checks of steps 8 to 12. Without that line, no window is booked.

**Versions.** The rehearsal's judge holds every extension at the 18 image's default after the updates (step 9):

| | 16, today | 18, after the cut |
|---|---|---|
| base (`db/base_images.json`, with its Debian release) | `postgis/postgis:16-3.4`, bullseye | `postgis/postgis:18-3.7`, trixie |
| PostGIS, `postgis_raster` | 3.4, the base's | 3.7, the base's; the catalog is moved with `postgis_extensions_upgrade()` |
| `h3`, `h3_postgis` | `postgresql-16-h3=4.2.2-1.pgdg110+1` | PGDG trixie `postgresql-18-h3`, unpinned until the first build prints it (the tag says 4.2.3); `ALTER EXTENSION ... UPDATE` |
| pgBackRest | 2.59.3 from source (`db/pgbackrest/Dockerfile`) | the PGDG trixie package, unpinned; 2.59.3 or later (the security notice of 2026-10-04) |

**Collation.** The cluster and the database use the locale C (`POSTGRES_INITDB_ARGS --locale=C`; `restore.sh`'s `createdb --locale C`).
C and POSIX order by byte under every glibc, so the move from bullseye's glibc to trixie's reorders nothing in them. Only an object with
an explicit libc collation can need a REINDEX. Read both lists on 16 before the window and on 18 at step 10. Each must be empty, or name
what gets reindexed:

```sql
SELECT datname, datlocprovider, datcollate, datctype FROM pg_database;                  -- every row c, C, C
SELECT DISTINCT i.indexrelid::regclass AS index, c.collname                             -- indexes on a libc collation other than C or POSIX
  FROM pg_index i CROSS JOIN LATERAL unnest(i.indcollation::oid[]) AS k(coll) JOIN pg_collation c ON c.oid = k.coll
 WHERE c.collprovider = 'c' AND c.collname NOT IN ('C', 'POSIX');
```

The rehearsal prints the same rule for columns: `columns with an explicit collation other than C or POSIX: none`. A database that is not
C is a stop: it would need `REINDEX DATABASE`, and the rehearsal's `initdb` carries the libc provider alone. Every index of the second
list is rebuilt on 18 with `REINDEX INDEX CONCURRENTLY <index>;` before the writers resume.

#### What is still missing, in the repository

Each item is its own pull request, merged before proof P1:

1. **The trixie pins.** Once the first `--build` has printed them (`dpkg-query -W`), pin the 18 packages: `db/Dockerfile` (the `18` arm and
   the `upgrade` target) and `db/pgbackrest/Dockerfile` (the `trixie` arm and the 18 tag). Then set `SERVERS["18"].pitr` in
   `db/dev_database.py` to that tag. Until then `record upgrade` refuses an 18 container.
2. **The 18 container of the record.** No verb makes it today: `record upgrade` changes the image within one major. Its definition is
   `pgdt-db` from the 18 pgBackRest image, `pgdt-db-data` at `/var/lib/postgresql`, `PGDATA` and `PGBACKREST_PG1_PATH` at
   `/var/lib/postgresql/18/data` (`db/pgbackrest/pgbackrest.conf` names the 16 path), the cipher key by name, `PITR_SETTINGS`,
   `RECORD_SETTINGS`, `TUNING`, `127.0.0.1:15432` and the network `pgdt-svc`. The 16 container renamed aside is kept, never removed.
3. **The system identifier.** `initdb` gives the 18 cluster a new `system_identifier`, and `pg_upgrade` does not carry the old one. dbt
   (`dbt/dbt_project.yml` `pinned_system_identifier`), Flyway (`db/flyway/migrate.py` `WAREHOUSE_SYSTEM_IDENTIFIER`),
   `db/dev_database.py` (`SYSTEM_IDENTIFIER`) and every new migration's guard refuse the upgraded record until they name the new value.
   Prepare that pull request before the window and fill in the value at step 12. Migrations already applied keep their text (Flyway's
   checksums).
4. **The weekly restore drill on an 18 record.** `db/pub/restore_drill.py --pgbackrest` mounts its copy at the 16 `PGDATA`. It needs
   the 18 layout before `pgdt-restore-drill.timer` runs against the upgraded record.
5. **After the cut,** in one pull request: remove the `16` entry of `db/base_images.json`, the `bullseye` arm of
   `db/pgbackrest/Dockerfile`, and `SERVERS["16"]` with `--pg-major 16`; `RECORD.majors` becomes 18. Before that, move
   `pgdt_airflow_db`, which runs the same 16 image, with its own dump and restore (it is not a store of record).

#### Proofs before the window

Each one is a stop if it fails:

- **P1, the images.** Built from the merged pins: `docker run --rm <18 pgBackRest image> postgres --version` prints 18, and
  `pgbackrest version` prints 2.59.3 or later.
- **P2, the rehearsal.** `restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --upgrade-to 18 --build ...` ("Major upgrade
  rehearsal") ends `clean` within the last 7 days. Its last 30 lines, the `downtime:` line among them, go into the cut's pull request.
- **P3, backup and PITR.** `check_backup_fresh.py --pgbackrest` is green. `pgbackrest --stanza=pgdt-warehouse info` shows `status: ok`
  and a full of the last 8 days. The latest weekly restore drill (`pgdt-restore-drill.timer`'s journal) is clean; when it is older
  than 7 days, run it once by hand. Free space on Docker's data root holds one restore of the database (the rollback R1).
- **P4, the collation lists** above, read on 16, are empty or name every index to reindex.
- **P5, the window.** Outside 01:45-07:00 Tokyo time, and announced to the roles whose DAGs write the warehouse.

#### The steps

Run as `pgdt-svc`, with `DOCKER_HOST` set to its socket. `<stamp>` is the window's own `%Y%m%d_%H%M%S`.

1. **Writers stopped.** Pause every DAG that writes the warehouse, and stop the PITR and drill timers
   (`systemctl --user stop pgdt-warehouse-pitr-{full,diff,incr,check}.timer pgdt-restore-drill.timer`). Check: `select usename,
   application_name from pg_stat_activity where backend_type = 'client backend' and pid <> pg_backend_pid()` returns no writer's
   session. Stop: a writer is still connected.
2. **The pre-cut full backup, the rollback point R1.** `systemctl --user start pgdt-warehouse-pitr-full.service`, then
   `docker exec -u postgres pgdt-db pgbackrest --stanza=pgdt-warehouse check`. Check: `info` lists a new full and `check` passes; write
   the full's label into the pull request. Stop: either fails.
3. **The 16 server stopped and set aside.** `systemctl --user stop pgdt-db.service`; `docker rename pgdt-db pgdt-db-pg16-<stamp>` (kept,
   never removed). Check: `docker ps --filter volume=pgdt-db-data` lists nothing. Stop: anything runs on the volume. **R0 begins**: the
   16 cluster is whole.
4. **The move.** In a throwaway container of the 16 image with the volume at `/var/lib/postgresql/data` and `--network none`, run the
   drill's `move_argv` script: every entry of the volume's root into `16/data`, renames on one filesystem. Check:
   `16/data/PG_VERSION` reads 16 and the root holds `16` alone. Stop: anything else.
5. **pg_upgrade.** `docker run -d --name pgdt_pg_upgrade --network none -v pgdt-db-data:/var/lib/postgresql --entrypoint sleep
   pgdt-pg-upgrade:16-to-18 infinity`. Run `initdb` of `18/data` as the drill's `initdb_argv` builds it: template1's encoding and
   locale, and from `pg_controldata` the WAL segment size and `--no-data-checksums`. Then, as postgres in `/var/lib/postgresql`, run
   `pg_upgrade --link --check` and then `pg_upgrade --link --jobs=4` (the drill's `pg_upgrade_argv`). Copy `16/data/pg_hba.conf` over
   `18/data/pg_hba.conf`. Check: `Clusters are compatible`, then `Upgrade Complete`. Stop: anything else, and go to R0.
6. **The 18 container.** Remove `pgdt_pg_upgrade` and create `pgdt-db` from the definition of missing item 2. Do not start it yet.
7. **The stanza.** In a throwaway container of the 18 pgBackRest image (`--network none`, `--entrypoint sleep`, the data volume at
   `/var/lib/postgresql`, the repository volume at `/var/lib/pgbackrest`, the cipher key by name, `PGBACKREST_PG1_PATH` at
   `18/data`), run `pgbackrest --stanza=pgdt-warehouse --no-online stanza-upgrade` as postgres, then remove that container. Check: `info` lists the 16 and the 18 database histories. Stop: it fails, and go to R0. A rollback
   after this step also needs the stanza handled (R0, below).
8. **The 18 server starts.** `systemctl --user start pgdt-db.service`. **R0 ends here**: once 18 has written to the linked files, the
   16 cluster must never start again. Check: `select version()` names 18, `select pg_is_in_recovery()` is false, and
   `pgbackrest ... check` passes. Stop: go to R1.
9. **Extensions.** In the warehouse database, run `SELECT postgis_extensions_upgrade();`, `ALTER EXTENSION h3 UPDATE;` and `ALTER
   EXTENSION h3_postgis UPDATE;` (the drill's `EXTENSION_UPDATES`). Check: `select name from pg_available_extensions where
   installed_version is distinct from default_version and installed_version is not null` returns nothing. Stop: a row, and go to R1.
10. **Collation.** Read the two lists again. Run `REINDEX INDEX CONCURRENTLY` on every index of the second. Check: as P4. Stop: a
    database that is not C, and go to R1.
11. **Statistics.** `vacuumdb --all --analyze-in-stages --missing-stats-only` (18's `pg_upgrade` carries the planner statistics; this
    fills what it could not). Check: it exits 0.
12. **Identity.** `select system_identifier from pg_control_system()`. Put that value into the pull request of missing item 3 and
    merge it. Check: `dbt debug` and dbt's guard (`dbt/macros/guards.sql`) accept the server, and `db/flyway/migrate.py --target warehouse info` names it
    the warehouse of record. Stop: either refuses, with the DAGs still paused.
13. **Backups again.** `systemctl --user start pgdt-warehouse-pitr-full.service`, `check_backup_fresh.py --pgbackrest`, then start the
    timers of step 1 again (the drill timer only after missing item 4). Check: a full of the 18 history in `info`, and the judge green.
14. **Writers resume.** This is the last point at which R1 loses nothing: decide it before unpausing the DAGs. Check: the first run of
    each DAG ends green.

#### Rollback

- **R0, from step 3 until step 8 starts the 18 server.** The 16 cluster is whole. Stop and remove `pgdt_pg_upgrade` and any 18 `pgdt-db`
  container, never the volume. In a throwaway 16 container on the volume:
  1. Rename `16/data/global/pg_control.old` back to `pg_control` (`pg_upgrade --link` adds the suffix once linking starts).
  2. Remove `18/`.
  3. Move the entries of `16/data` back to the root, and remove `16`.

  Then `docker rename pgdt-db-pg16-<stamp> pgdt-db`, start the unit, and resume the timers and DAGs. If step 7 ran, the stanza names the
  18 cluster and the 16 server's `archive-push` is refused. Start it with `-c archive_mode=off`. Whether to delete and recreate the
  stanza (that loses its history) or to retry the cut is the lead's decision.
- **R1, after the 18 server started.** Restore R1's label from the repository into a new volume, on the 16 pgBackRest image, with
  `--set <label> --type=immediate` ("A point-in-time restore by hand", which names what replaces what and who decides). Before step 14,
  nothing is lost. After it, every write since the cut is lost, and that is the lead's call. **The window is short.** With
  `repo1-retention-full=2` (`db/pgbackrest/pgbackrest.conf`), step 13's full is the first of the 18 history and R1 the second newest:
  the next full, the first run of `pgdt-warehouse-pitr-full.timer` (Saturday 20:00 Tokyo time) after step 13, expires R1. The rollback
  window closes then, at most one week after the cut and less when the window is late in the week. To keep R1 longer, the lead decides
  before step 13, and a pull request merged before the window adds `--repo1-retention-full=<2 + extra weeks>` (3 keeps R1 one more
  week) to the full unit's command (`conf/deploy/host_tasks.yaml`, `pgdt-warehouse-pitr-full.service`; an option on the command line
  wins over the file), and a later one removes it. Every extra full kept costs one more full's space on the repository volume. `pgdt-db-pg16-<stamp>`
  shares its files with 18 through the links. It is kept for reference, never started, and removed by the after-cut pull request
  (missing item 5).

## The data platform on ESI (2026-12-03)

The data platform of record (the warehouse, Airflow and its metadata database, their nightly backups and the
off-site copy) runs on the **data platform account `pgdt-svc`** of the ESI server (to-do E13; "The cut-over", below): no sudo,
linger on, its own rootless Docker, its clone `~/pgdt/repo`. Its timers are the unit files of `conf/deploy/systemd/svc` (decision 0079) and its services `conf/deploy/host_tasks.yaml` `svc_host_services`, written by
`install_user_env.sh --role svc` with the two housekeeping timers of "A user-space host (no sudo)". Each unit that runs Docker sets `DOCKER_HOST` to the
account's own socket; a host setting comes from the account's host env file (`~/.config/pgdt/host.env`), never from a unit's text.

| unit | what | state after the installer |
|---|---|---|
| `pgdt-db.service` | `docker start -a pgdt-db`, the container `archive_warehouse.py record restore` made ("Warehouse of record on ESI"); 127.0.0.1:15432 for dbt | written; enabled once `record restore` has made the container |
| `pgdt-airflow-db.service` | `docker run` of `pgdt_airflow_db` on `pgdt_airflow_data`; 127.0.0.1 at `PGDT_AIRFLOW_DB_PORT` (55434 unset); the password file `PGDT_AIRFLOW_DB_PASSWORD_FILE`, read only to make a new cluster | written; enabled below |
| `pgdt-airflow.service` | `orchestration/wsl/start_airflow.sh`; the UI on 127.0.0.1 at `PGDT_AIRFLOW_API_PORT` | written; enabled below |
| `pgdt-mlflow-db.service`, `pgdt-mlflow.service`, `pgdt-mlflow-proxy.service` | the platform's MLflow: its PostgreSQL, the server on 127.0.0.1:15501 and oauth2-proxy on 127.0.0.1:15500 ("MLflow on ESI", below) | written; enabled by hand in that section |
| `pgdt-lake-db.service`, `pgdt-lake-s3.service`, `pgdt-polaris.service` | the lake of decision 0060: the catalog's PostgreSQL, SeaweedFS on 127.0.0.1:18333 and Apache Polaris on 127.0.0.1:18181, storage in `~/pgdt/lake` ("The lake on ESI") | written; enabled by hand in that section |
| `pgdt-prometheus.service`, `pgdt-otelcol.service`, `pgdt-grafana.service` | the metrics store, its gateway collector and its diagnosis surface, native binaries ("Observability on ESI (decision 0058)") | written; enabled by hand in that section |
| `pgdt-alert-github.service`, `pgdt-alertmanager.service` | the incident issue receiver and the alert router, containers ("Incident issues", decision 0076) | written; enabled by hand in that section |
| `pgdt-warehouse-backup.timer` 02:00, `pgdt-airflow-db-backup.timer` 03:15, `pgdt-offsite-backup.timer` 04:00 | `db/archive_warehouse.py` and its `offsite` mode, from this clone, logs in `~/pgdt/logs`; no Healthchecks ping | written and enabled: the backups of record and the off-site writer of the kinds `warehouse` and `airflow` ("The cut-over", below) |
| `pgdt-warehouse-pitr-full.timer`, `-diff`, `-incr`, `-check` | pgBackRest's backups and the hourly check of the warehouse of record, `docker exec` in `pgdt-db` ("Point-in-time recovery of the warehouse (pgBackRest)"); no Healthchecks ping | written disabled; the Lead enables them after the first full backup |
| `pgdt-restore-drill.timer`, Sunday 06:00 | `db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --devdb-dump`, a weekly restore to the end of the archive into `pgdt_wh_drill`, then the development database's dump of that copy into `PGDT_DEVDB_HANDOFF_DIR` ("Development database on ESI") | written disabled until the Lead has run it once |
| `pgdt-airflow-db-restic.timer` 03:45 | `resticprofile --name airflow backup`: `pgdt_airflow_db`'s dump streamed into the restic repository `~/pgdt/backups/restic`, then `forget --keep-daily 7 --keep-monthly 12 --prune`; log `~/pgdt/logs/restic_airflow.log`; no Healthchecks ping | written disabled until the Lead's first run by hand ("restic for the small stores", below) |
| `pgdt-lineage-restic.timer` 04:15 | `resticprofile --name lineage backup`: `pgdt_marquez_db`'s dump streamed into the same repository, then the same forget; log `~/pgdt/logs/restic_lineage.log`; no Healthchecks ping | written disabled until the Lead's first run by hand ("Lineage on ESI (Marquez)") |
| `pgdt-restic-check.timer`, Sunday 05:00 | `resticprofile --name repository check`: `restic check --read-data-subset=10%`; log `~/pgdt/logs/restic_check.log`; no Healthchecks ping | written disabled, enabled with the backup above |
| `pgdt-airflow-restic-drill.timer`, the first Saturday 06:00 | `conf/deploy/restic/drill.sh airflow`: the newest snapshot restored into `pgdt_airflow_drill` and counted against `pgdt_airflow_db`; no Healthchecks ping | written disabled, enabled after the first drill by hand ("restic for the small stores", below) |

**What an administrator does, once**: the account, then the lines `install_user_env.sh --role svc --check` prints (subordinate ids,
linger).

The same `--check` runs every day as the task `host_drift` of `pgdt_verify`: a difference fails the run, and the rule
`PgdtAirflowDagRunFailed` opens an issue. The fix is a deploy, or a change that makes git say what is wanted, never a hand edit.

**As `pgdt-svc`**, once rootless Docker answers (`dockerd-rootless-setuptool.sh install`) and `~/pgdt/repo` is a clone:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc --check   # reports only; exit 1 while anything differs or is missing
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc           # tools, PATH, layout, units; enables the housekeeping timers and the backups
bash ~/pgdt/repo/orchestration/wsl/install_linux_env.sh --env                # .venv and dbt/.venv of the clone, with the uv of ~/.local/bin
install -d -m 700 ~/.config/pgdt && cp ~/pgdt/repo/conf/deploy/host.env.template ~/.config/pgdt/host.env   # then fill in its values (below)
docker build -t pgdt-postgis-h3:16-3.4-h3.4.2.2 ~/pgdt/repo/db               # the image both databases run; --pull never fetches none
docker volume create pgdt_airflow_data
systemctl --user enable --now pgdt-airflow-db.service
bash ~/pgdt/repo/orchestration/wsl/install_airflow.sh                        # Airflow's venv in ~/airflow-pgdt
systemctl --user enable --now pgdt-airflow.service                           # every DAG starts paused on a new Airflow
```

This account's values that differ from the WSL host's: `PGDT_AIRFLOW_API_PORT=18080`, `PGDT_DBT_PASSWORD_FILE`,
the full path of the file `dbt_runner` in `~/.config/pgdt/db` (the password `record restore` set), and the off-site copy's settings
with `PGDT_OFFSITE_KINDS=warehouse,airflow` ("Off-site copy (OneDrive)", the one-time setup on ESI). `PGDT_DBT_PORT` stays empty:
the DAG `pgdt_dbt` then connects to 15432, the port the warehouse of record publishes and dbt's `pinned_port`.

The installer puts 7-Zip 26.06 (`7zz`, from 7-Zip's own GitHub release `ip7z/7zip`, sha256 as GitHub publishes it for the asset
`7z2606-linux-x64.tar.xz`) and rclone 1.76.1 (the `.deb` the WSL root installer pins, unpacked with `dpkg-deb -x`) into `~/.local/bin`,
where the backup units find them on PATH, and restic (its release's `restic_<version>_linux_amd64.bz2`, sha256 from the release's
`SHA256SUMS`) as `~/.local/bin/restic`, once its pin is filled in: while `RESTIC_VERSION` or `RESTIC_SHA256` is empty, the summary's
`not done` names restic and nothing of it is installed.

**Not done by these steps**: the warehouse itself ("Warehouse of record on ESI": `record restore`, then
`systemctl --user enable --now pgdt-db.service`); the rclone configuration, which is the project lead's ("Off-site copy
(OneDrive)"); the pgBackRest upgrade of the warehouse, its first full backup and the enabling of its timers and of the restore drill ("Point-in-time
recovery of the warehouse (pgBackRest)"); the first restic run and the enabling of its two timers ("restic for the small stores", below).

**Check it.** `systemctl --user list-timers 'pgdt-*'`, `systemctl --user --failed`, `journalctl --user -u pgdt-airflow.service -n 50`.

**Undo.** `systemctl --user disable --now pgdt-airflow.service pgdt-airflow-db.service`; the unit files go with the next run's
`.before_<stamp>` copies, or by `rm ~/.config/systemd/user/pgdt-*` and `systemctl --user daemon-reload`. The volumes are kept:
`docker volume rm` of one is one-way.

### restic for the small stores (decision 0071)

restic backs up the small stores into one local repository per account, `~/pgdt/backups/restic`, driven by resticprofile from
`conf/deploy/restic/profiles.yaml`: one resticprofile profile per store, each inheriting the profile `repository` (the repository, the
key, the check). The key is the backups' key, `BACKUP_ENCRYPT_PASSWORD` of the `.env` the host setting `PGDT_BACKUP_ENV_FILE` names, by
reference: restic runs `db/archive_warehouse.py --print-key` as its password command, so the key is never in the configuration, on a
command line or in restic's environment. Each store is a kind; its snapshots hold one file, `<kind>.dump`, tagged `<kind>`: an
uncompressed `pg_dump -Fc` streamed into restic by the profile's `stdin-command`, which restic compresses and deduplicates against the
night before (the glossary has restic repository, restic snapshot, forget policy and resticprofile profile). The kinds are `airflow` on
`pgdt-svc` (the pilot), `lineage` there too (Marquez's database in `pgdt_marquez_db`, whose only backup this is) and, on `pgdt-prd` (slice 2), `keycloak` (Keycloak's database in `pgdt-prd-kcdb`) and `pub` (the five schemas of
`pgdt_pub_prd` that its 7-Zip backup holds). Each store's 7-Zip backup stays the backup of record and the off-site copy's only feed
(decision 0054 sends 7-Zip archives alone) until two clean monthly restic drills of that store; the follow-up that retires its timer
comes after them. Like the pgBackRest repository, this one is on the same server as the data: it is **not** an off-site copy.

| account | timer | runs | limit |
|---|---|---|---|
| `pgdt-svc` | `pgdt-airflow-db-restic` 03:45 | `resticprofile --name airflow backup`, log `~/pgdt/logs/restic_airflow.log` | 30 min |
| `pgdt-svc` | `pgdt-lineage-restic` 04:15 | `resticprofile --name lineage backup`, log `~/pgdt/logs/restic_lineage.log` | 30 min |
| `pgdt-svc` | `pgdt-restic-check` Sunday 05:00 | `resticprofile --name repository check`, log `~/pgdt/logs/restic_check.log` | 6 h |
| `pgdt-svc` | `pgdt-airflow-restic-drill` the first Saturday 06:00 | `conf/deploy/restic/drill.sh airflow`, its journal the record | 1 h; on Saturday, clear of the Sunday check's 6 h |
| `pgdt-prd` | `pgdt-prd-keycloak-restic` 02:05 | `resticprofile --name keycloak backup`, log `~/pgdt/logs/restic_keycloak.log` | 15 min |
| `pgdt-prd` | `pgdt-prd-pub-restic` 02:30 | `resticprofile --name pub backup`, log `~/pgdt/logs/restic_pub.log` | 2 h |
| `pgdt-prd` | `pgdt-prd-restic-check` Sunday 05:00 | `resticprofile --name repository check`, log `~/pgdt/logs/restic_check.log` | 50 min, so the repository is free for the 06:00 drill |

Every unit runs `~/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml` from the clone. `install_user_env.sh --role svc`
and `--role prd` write them all disabled; none pings Healthchecks (the free plan's 20 are in use). Every backup runs
`forget --keep-daily 7 --keep-monthly 12 --prune` on its own kind after it (the profile's `retention`, `after-backup`), and the first
backup makes the repository (`initialize`). Each run's result is also in resticprofile's status file `~/pgdt/logs/restic_status.json`.

**resticprofile itself** is not installed by `install_user_env.sh` yet: its pin (version and sha256 from the release's
`checksums.txt`) is the Lead's. Until it is, put the release's `resticprofile` binary in `~/.local/bin` by hand, checked against that
file, on each account that takes these backups.

**The first run**, as `pgdt-svc`, the clone at a commit with this change, `install_user_env.sh --role svc` run (restic in
`~/.local/bin`) and resticprofile in `~/.local/bin`:

```bash
cd ~/pgdt/repo
rp() { ~/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml "$@"; }
rp --name airflow show                                          # the profile as resticprofile reads it: no key in it
rp --name airflow backup                                        # the first run makes the repository (restic init), then backs up and forgets
rp --name airflow snapshots --tag airflow                       # time, id and paths of each snapshot
.venv/bin/python governance/check_backup_fresh.py --restic airflow   # exit 0: the newest snapshot is under 26 h old
bash conf/deploy/restic/drill.sh airflow                        # the drill, below; its last line says `clean`
```

After the drill ended clean, one pull request adds `[Install]` with `WantedBy=timers.target` to `pgdt-airflow-db-restic.timer`,
`pgdt-restic-check.timer` and `pgdt-airflow-restic-drill.timer` of `conf/deploy/systemd/svc`; the next deploy enables the three (decision 0079).

**On `pgdt-prd`**, the same, with its two kinds, once the clone is at a release with this change (`checkout --target clone --role prd`,
"The clone of an ESI account") and `install_user_env.sh --role prd` has run; the host env file already names `PGDT_BACKUP_ENV_FILE`
for the 7-Zip backups:

```bash
sudo -iu pgdt-prd
export XDG_RUNTIME_DIR=/run/user/$(id -u) && export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
cd ~/pgdt/repo && bash orchestration/host/install_user_env.sh --role prd      # restic in ~/.local/bin, the three units written disabled
rp() { ~/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml "$@"; }
rp --name keycloak backup && rp --name pub backup               # the first makes the repository
.venv/bin/python governance/check_backup_fresh.py --restic keycloak; .venv/bin/python governance/check_backup_fresh.py --restic pub
bash conf/deploy/restic/drill.sh keycloak                       # last line: restic restore drill of keycloak clean: ...
bash conf/deploy/restic/drill.sh pub                            # last line: restic restore drill of pub clean: ...
rp --name repository check
```

After the drills ended clean, one pull request adds `[Install]` with `WantedBy=timers.target` to `pgdt-prd-keycloak-restic.timer`, `pgdt-prd-pub-restic.timer` and
`pgdt-prd-restic-check.timer` of `conf/deploy/systemd/prd`; the next `install_user_env.sh --role prd` enables the three (decision 0079).

A failed run exits non-zero and leaves its unit failed (`systemctl --user --failed`); its lines are in its log under `~/pgdt/logs`.

**The drill.** `conf/deploy/restic/drill.sh airflow` prints the newest snapshot (its time is the recovery point), starts
`pgdt_airflow_drill` from the running `pgdt_airflow_db`'s own image (labelled `pgdt.throwaway=true`, `--network none`, no published
port, only its anonymous volume) with the running database's roles (`pg_dumpall --roles-only --no-role-passwords`, run by the image's
entrypoint at its first start), streams `resticprofile --name airflow dump latest airflow.dump --tag airflow` into `pg_restore
--exit-on-error` in a database `airflow_drill` made from `template0` (the image's init puts PostGIS and its schema `tiger` in
`POSTGRES_DB`, where the restore fails), counts the rows of every table on both sides from `pg_dump --data-only` (the running side in a
read-only session; no psql), prints the restore and total times, and removes only its own labelled
container with its volume. A failed `pg_restore`, a missing table or more rows in the copy fails; fewer rows is a note, since Airflow
writes all the time. `pg_restore` stops reading after the archive's last entry, so restic may die of SIGPIPE on a clean restore: the
drill judges `pg_restore`'s exit status and the row counts, never the pipeline's. `drill.sh keycloak` and `drill.sh pub` do the same
against `pgdt-prd-kcdb` and `pgdt_pub_prd`, in the 7-Zip drills' copies `pgdt_kc_drill` and `pgdt_pub_drill`; for `pub` only its four
schemas are counted. On `pgdt-svc` `pgdt-airflow-restic-drill` runs it on the first Saturday of each month; on `pgdt-prd` the monthly
drill unit runs both ("Restore drills on ESI"). Record two clean runs of a store in the follow-up issue that retires its 7-Zip timer.

**A restore by hand**, never over the running database. Into a new throwaway, then look at it with the Lead before anything replaces
anything:

```bash
cd ~/pgdt/repo; rp() { ~/.local/bin/resticprofile --config conf/deploy/restic/profiles.yaml "$@"; }
IMAGE="$(docker inspect --format '{{.Config.Image}}' pgdt_airflow_db)"
docker run -d --name pgdt_airflow_restore --label pgdt.throwaway=true --network none -e POSTGRES_USER=airflow -e POSTGRES_DB=airflow \
  -e POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(16))')" "$IMAGE"
rp --name airflow snapshots --tag airflow                       # pick a snapshot id, or take `latest`
rp --name airflow dump <id> airflow.dump --tag airflow | docker exec -i pgdt_airflow_restore pg_restore -U airflow -d airflow --exit-on-error
```

For `keycloak` and `pub` on `pgdt-prd`, the same with that kind's profile, tag and file name, the image of `pgdt-prd-kcdb` or
`pgdt_pub_prd`, and its role and database (`keycloak`, or the publication database's administrative role and `pgdt_pub`); for `pub`,
create the running database's roles in the throwaway first, as the drill does.

**Integrity.** `pgdt-restic-check` runs `restic check --read-data-subset=10%` each Sunday (the profile `repository`'s `check`): the
repository's structure, and a tenth of its data read back. A failure there is a stop: run `rp --name repository check --read-data` by
hand (all of it), and do not forget or prune until it passes.

**Not here**: removing a 7-Zip writer (after the drills above; the warehouse's stays, decision 0062), an off-site copy of the restic
repositories (E24) and key escrow (E19).

### The cut-over (to-do E13)

The cut-over is done in the repository. The Windows warehouse is frozen from **T0 2026-12-04T01:24:11Z** ("Freezing the Windows
warehouse"), and the warehouse of record is `pgdt-db` of `pgdt-svc`, on 127.0.0.1:15432, `system_identifier` **7715257019992313899**
(`select system_identifier from pg_control_system()`). What follows from it:

- **dbt** pins that server: `pinned_port: 15432` and `pinned_system_identifier: "7715257019992313899"` in `dbt/dbt_project.yml`,
  which `dbt/macros/guards.sql` holds every run to. The frozen Windows warehouse (5432, `7652183840304943142`) is refused. The DAG `pgdt_dbt`'s own `DBT_PORT` is 15432. The applied migrations and their rollbacks keep the
  Windows warehouse's identifier in their first statement: they ran there, and their ledger rows came to the record with the dump.
- **The timers** (`conf/deploy/host_tasks.yaml`):

  | backup | runs on | of what |
  |---|---|---|
  | warehouse, 02:00 | ESI, `pgdt-warehouse-backup` of `pgdt-svc` | the warehouse of record: the off-site feed and logical copy, not the backup of record (pgBackRest, below) |
  | warehouse, WAL archiving and PITR | ESI, the four `pgdt-warehouse-pitr-*` timers of `pgdt-svc`, written disabled | the warehouse of record: the backup of record once the Lead has applied "Point-in-time recovery of the warehouse (pgBackRest)" |
  | Airflow metadata database, 03:15 | ESI, `pgdt-airflow-db-backup` of `pgdt-svc`, the one backup | Airflow's metadata of record |
  | off-site copy, 04:00 | ESI, `pgdt-offsite-backup` of `pgdt-svc` | the kinds `warehouse` and `airflow` |
  | restore drill, Sunday 06:00 | ESI, `pgdt-restore-drill` of `pgdt-svc`, written disabled until the Lead has run it once | the warehouse of record's pgBackRest repository, restored to the end of its archive into `pgdt_wh_drill`; that copy is the development database's source |

- **Each off-site kind has exactly one writer on the remote**: `PGDT_OFFSITE_KINDS=warehouse,airflow` in `pgdt-svc`'s host env file
  and `PGDT_OFFSITE_KINDS=pub,keycloak` in `pgdt-prd`'s and in that of the WSL account that runs the transition backups, each into a
  `PGDT_OFFSITE_FOLDER` of its own, which is the RUNBOOK's one-writer rule per kind ("Off-site copy (OneDrive)").
- **The off-site timer on ESI needs `rclone config` by the project lead, as `pgdt-svc`, before its first run** (04:00 after the
  timers are enabled): "Off-site copy (OneDrive)", the one-time setup on ESI. Until then each run stops at the preflight and the
  unit is failed.
- **Healthchecks.** The ESI backup units ping `warehouse-backup-svc`, `airflow-db-backup-svc` and `offsite-backup-svc`, the
  pgBackRest check unit `warehouse-pitr-check-svc` (which carries the outcome of the full, diff and incr backups) and the drill
  `restore-drill-svc`, from URL files the Lead copies into the account ("The record upgrade, as `pgdt-svc`").
  The WSL warehouse backup's check is retired; the `-wsl` checks of the transition backups stay until #744's retirement of the Windows site
  ("The outside dead-man switch", The free plan's limit).
- **Open**: the warehouse of record's archives are not sealed, and the pgBackRest timers and the restore drill are written disabled until the Lead has applied "Point-in-time recovery of the warehouse (pgBackRest)".

**Applying it on the hosts**, after the merge, in this order, outside 01:45 to 07:00 Tokyo time (the night's backups and the
off-site copy's 3-hour limit):

1. ESI, as `pgdt-svc`: `~/pgdt/repo/.venv/bin/python -I ~/pgdt/repo/governance/host_tasks.py checkout --target clone --role svc --to <tag>`, so the clone is at the release tag that holds the merged commit.
2. WSL host: `PGDT_OFFSITE_KINDS=pub,keycloak` in the host env file of the account that runs the off-site copy of the transition backups (it stays
   until that timer retires).
3. ESI, the project lead as `pgdt-svc`: the off-site copy's one-time setup on ESI, steps 2 to 4 ("Off-site copy (OneDrive)").
4. WSL host: `systemctl list-timers 'pgdt-*' --all`: the publication and off-site timers of the transition backups are active.
5. ESI, as `pgdt-svc`: `bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc --check`, then without `--check`; it
   enables the three backup timers. `systemctl --user list-timers 'pgdt-*'` lists five: the two housekeeping timers and the three
   backups.
6. ESI, as `pgdt-svc`: one run of each now, in order, `systemctl --user start pgdt-warehouse-backup.service`, then
   `pgdt-airflow-db-backup.service`, then `pgdt-offsite-backup.service`; each log in `~/pgdt/logs` ends `ok:`.
7. ESI Airflow: trigger `pgdt_dbt` once by hand; its guard lets the record through (no `refusing to run` line). Then unpause the
   DAGs that write the warehouse, on ESI only (the next `pgdt_verify`'s `dag_states` reads it back). The WSL Airflow's writing DAGs stay paused: their dbt runs refuse 5432 and
   `dbt_runner` cannot log in to the frozen copy.

**Undo**, while nothing has written the record since T0: step 5 reversed (`systemctl --user disable --now` the three ESI
timers), `PGDT_OFFSITE_KINDS` emptied on WSL, and this pull request reverted, pins included. The WSL Airflow database timer is
retired (#744): an undo leaves Airflow's metadata database without a nightly backup until that timer is restored from git. After writes on the record, the undo is a one-way door ("Warehouse of record on ESI",
Clearing the slot).

## MLflow on ESI (2026-12-15)

The platform's MLflow, tracking and model registry only (no AI gateway, no model serving), runs on the data platform account
`pgdt-svc` as three units of `conf/deploy/host_tasks.yaml` (`svc_host_services`, MLflow), each a container on the Docker network
`pgdt-mlflow`, images pinned by digest:

| unit | what | reached at |
|---|---|---|
| `pgdt-mlflow-db.service` | `pgdt_mlflow_db`, PostgreSQL 16 on the volume `pgdt_mlflow_data`: the role `mlflow`, the database `mlflow` (runs, experiments, the registry) and `mlflow_auth` (users and permissions; `conf/deploy/mlflow/initdb.sql`, run once on a new volume) | the network only |
| `pgdt-mlflow.service` | `pgdt-mlflow`, MLflow 3.18 with its basic-auth app (`conf/deploy/mlflow/basic_auth.ini`: READ by default), `--serve-artifacts` into `~/pgdt/mlflow/artifacts`, so no client holds storage credentials | `127.0.0.1:15501`, for MLflow service accounts |
| `pgdt-mlflow-proxy.service` | oauth2-proxy, the identity-aware proxy for people: signs in through the members' Keycloak (realm `pgdt`, client `mlflow`, client role `user`), then hands MLflow the person's e-mail with the proxy's password | `127.0.0.1:15500`, for a browser |

Who may do what is MLflow's, never the proxy's: an experiment's or a registered model's creator manages it, everyone signed in may read.
The engines' registered models are created by the MLflow service account `promotion`, which alone may write `<engine>`, the model
that holds `@champion`; `airflow` registers versions at `@challenger` of `<engine>-candidates` ("Registering a model version" below). Clients use the `mlflow` package of `requirements_lock.txt`, at the host setting `MLFLOW_TRACKING_URI`
(`orchestration/wsl/airflow_env.sh` exports it to Airflow), and sign in from MLflow's own `~/.mlflow/credentials`; the Astronomer
MLflow provider for Airflow is deprecated and not used. From another machine, both ports are reached with `ssh -L`.

**The Lead's host steps, once, in order**, after a deploy of a release with this change (the deploy's `install_user_env.sh --role svc`
writes the units):

1. **Keycloak, as `pgdt-prd`** (`sudo -iu pgdt-prd`, `XDG_RUNTIME_DIR` and `DOCKER_HOST` set as in "restic for the small stores"): the client and its role, from the partial import; then the role for each person who may use MLflow.
   ```bash
   kc() { docker exec -i pgdt-prd-keycloak /opt/keycloak/bin/kcadm.sh "$@"; }
   docker exec -it pgdt-prd-keycloak /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080/auth --realm master --user <named administrator>
   kc create partialImport -r pgdt -f - < ~/pgdt/repo/conf/gateway/realm-pgdt.mlflow.json
   id="$(kc get clients -r pgdt -q clientId=mlflow --fields id --format csv --noquotes)"
   kc get "clients/$id/roles" -r pgdt --fields name                    # user; if the list is empty: kc create "clients/$id/roles" -r pgdt -s name=user
   kc add-roles -r pgdt --uusername <person> --cclientid mlflow --rolename user
   docker exec pgdt-prd-keycloak rm -f /opt/keycloak/.keycloak/kcadm.config
   ```
   The client's secret goes from `pgdt-prd` to `pgdt-svc` in one pipe from an administrator's shell, never through a file of another
   account: `sudo -u pgdt-prd -H bash -lc 'DOCKER_HOST=unix:///run/user/$(id -u)/docker.sock ~/bin/docker exec pgdt-prd-keycloak
   /opt/keycloak/bin/kcadm.sh get clients/<id>/client-secret -r pgdt --fields value --format csv --noquotes' | sudo -u pgdt-svc -H sh
   -c 'umask 077; mkdir -p ~/.config/pgdt/mlflow; head -n 1 > ~/.config/pgdt/mlflow/client.secret'` (sign in with `config credentials`
   in that container first, as above).
2. **The secrets, as `pgdt-svc`**, in the folder `PGDT_MLFLOW_SECRETS_DIR` names (host env file, an absolute path), with
   `PGDT_MEMBERS_SITE_ORIGIN` (`pgdt-prd`'s value) and `MLFLOW_TRACKING_URI=http://127.0.0.1:15501`:
   ```bash
   install -d -m 700 ~/.config/pgdt/mlflow && cd ~/.config/pgdt/mlflow && umask 077
   for f in db.password admin.password proxy.password; do openssl rand -hex 24 > "$f"; done
   openssl rand -hex 32 > flask.secret
   openssl rand -base64 32 | tr -- '+/' '-_' > cookie.secret
   ```
3. **Images and volume**: `docker pull` each of the three references the units name (by digest), then `docker volume create pgdt_mlflow_data`.
4. **Start**: `systemctl --user enable --now pgdt-mlflow-db.service pgdt-mlflow.service pgdt-mlflow-proxy.service`. MLflow makes its
   tables and its first administrator, `pgdt-admin`, on the first start.
5. **Accounts**, as the administrator: the three MLflow service accounts, and one user per person, named by their Keycloak e-mail,
   whose password is `proxy.password` (only the proxy sends it):
   ```bash
   cd ~/pgdt/repo && MLFLOW_TRACKING_USERNAME=pgdt-admin MLFLOW_TRACKING_PASSWORD="$(head -n 1 ~/.config/pgdt/mlflow/admin.password)" .venv/bin/python - <<'EOF'
   import pathlib, secrets
   from mlflow.server import get_app_client
   c, d = get_app_client("basic-auth", tracking_uri="http://127.0.0.1:15501"), pathlib.Path.home() / ".config/pgdt/mlflow"
   for name in ("airflow", "promotion", "research"):
       pw = secrets.token_hex(24); c.create_user(name, pw); (d / f"{name}.password").write_text(pw + "\n")
   c.create_user("<person's e-mail>", (d / "proxy.password").read_text().split()[0])
   EOF
   chmod 600 ~/.config/pgdt/mlflow/*.password
   ```
   Then `~/.mlflow/credentials` (mode 0600) of each account that runs a client: `pgdt-svc`'s as `airflow`, the research lane's as
   `research`, and the account that promotes the engines as `promotion`, each `[mlflow]` with `mlflow_tracking_username` and
   `mlflow_tracking_password`.
6. **Check it**:
   ```bash
   curl -fsS http://127.0.0.1:15501/health; curl -fsS http://127.0.0.1:15500/ping                         # OK, OK
   curl -s -o /dev/null -w '%{http_code}\n' 'http://127.0.0.1:15501/api/2.0/mlflow/experiments/search?max_results=1'   # 401: no account, no answer
   .venv/bin/python -c 'import mlflow; mlflow.set_tracking_uri("http://127.0.0.1:15501"); print(mlflow.search_experiments(max_results=1))'   # as airflow
   ```
   The Keycloak test, from the Lead's machine: `ssh -L 15500:127.0.0.1:15500` to `pgdt-svc`, open `http://localhost:15500`, sign in at
   Keycloak: MLflow's UI opens; a Keycloak user without the role `mlflow:user` gets 403, and one with it but no MLflow user gets 401.
   The alias test: once `promotion` has created an engine's two registered models (below), setting an alias of `<engine>` as
   `airflow` answers 403 (`PERMISSION_DENIED`).

**Registering a model version.** `dt/registry/model_registry.py` registers a logged pyfunc (its `models:/m-...` URI, or `runs:/...`)
as a version of the engine's candidates model, `<engine>-candidates`, tagged `git_sha` (the source run's `mlflow.source.git.commit`)
and `image_digest`, and points `@challenger` at it; a consumer resolves an alias with its `resolve`, never a version number. The digest
comes from the build's record, never typed: `gh run download <the publish run of the version's commit> -n image-digests`, then `gh
attestation verify oci://ghcr.io/zetrach-solution/pgdt-substation-load@<its digest> --repo Zetrach-Solution/power-demand-digital-twin`,
then `python -m dt model-registry register <uri> --name <engine> --engine-class <class> --image-record image-digests.json`, which refuses
a record of another commit than the source run's (`--image-digest` is for a test store only). It runs as
the MLflow service account `airflow`, the training pipeline's (decision 0080 point 2), from `pgdt-svc`'s `~/.mlflow/credentials`.
In MLflow 3.18.1's basic auth, `CreateModelVersion` and `SetRegisteredModelAlias` both need `can_update` on the registered model
(`validate_can_create_model_version` and `validate_can_set_model_or_prompt_version_alias` in `mlflow/server/auth/__init__.py`), and
permissions are granted per registered model, never per alias: an account that may set `@challenger` on a model may set `@champion` on
it too. So each engine has **two registered models**, MLflow's own pattern for promotion between models (`copy_model_version`):
`<engine>-candidates`, on which `airflow` holds EDIT and sets `@challenger`, and `<engine>`, which holds `@champion` and on which
`airflow` holds READ only, so the server refuses it `@champion` (the alias test of step 6). A registered model's creator is made its
MANAGE, and a MANAGE holder may grant on it (`GRANT_USER_PERMISSION` needs `validate_can_manage_resource`), so `promotion` creates both:
```bash
cd ~/pgdt/repo && MLFLOW_TRACKING_USERNAME=promotion MLFLOW_TRACKING_PASSWORD="$(head -n 1 ~/.config/pgdt/mlflow/promotion.password)" .venv/bin/python - <<'EOF'
from mlflow import MlflowClient
from mlflow.server import get_app_client
auth = get_app_client("basic-auth", tracking_uri="http://127.0.0.1:15501")
for name, permission in (("<engine>", "READ"), ("<engine>-candidates", "EDIT")):
    MlflowClient().create_registered_model(name)
    auth.grant_user_permission("airflow", "registered_model", name, permission)
EOF
```
`register` then finds the candidates model and tags it `engine_class`.
Every new version carries its validation status, `validation_status` = `pending`, which the promotion gate sets to `validated` or
`rejected`; the inventory query is `MlflowClient().search_model_versions("tags.validation_status = 'validated'")`, and `promote` refuses
a version gated before the tag existed until it is gated again ("Comparing @challenger with @champion").

**Promoting and rolling back** (decision 0080 point 4) run as `promotion`, in a release the project lead approves, and nowhere else.
The release names one gate run: the promotion gate run that `python -m dt challenger compare` left for the version now at
`<engine>-candidates@challenger` (its `promotion_gate_run_id` tag), the one whose report the lead approved. The release's last pull
request writes the release's entry from that gate run:
```bash
.venv/bin/python -m dt model-registry fragment <engine> --gate-run <gate run id> --issue <n>
```
It writes `changelog.d/data-platform/<n>.changed.md`, only for a gate run that `promote` accepts at that moment (exit 2 otherwise, or
when the file exists): the candidate version with its `git_sha` and `image_digest`, the version it replaces (or the baseline run), the gate
run and its verdict, the shadow run, the evaluation set and its digest, and `in_sample`. It holds no KPI figure; those are the gate run's
`promotion_gate/comparison.json`. Once the release is cut, its `promote.yml` run promotes in that release:
```bash
cd ~/pgdt/repo && MLFLOW_TRACKING_USERNAME=promotion MLFLOW_TRACKING_PASSWORD="$(head -n 1 ~/.config/pgdt/mlflow/promotion.password)" .venv/bin/python -m dt model-registry promote <engine> --gate-run <gate run id> --release data-platform-X.Y.Z
```
`promote` refuses (exit 2, one line, nothing changed) a release that is not `data-platform-X.Y.Z`, or whose section of this checkout's
`docs/changelog/data-platform.md` does not name the gate run; the same gate run under another release is refused too. Who approved the
promotion, and when, is the `production` environment approval of that release's `promote.yml` run: MLflow keeps the copy's creation
time and records no person. It also refuses unless that gate run is finished, passed and names its characterization baseline,
is the latest gate of the version at `@challenger`, scored that version, and was held against the champion now in place (or, while
`@champion` is unset, the baseline run); and unless its challenger run names a shadow run (`estimate_run_id`, from `compare
--estimate-run`) that is `estimate_outputs=complete` (dbt's output tests passed), of the version at `@challenger`, with every area of
`substation_load.config.AREAS` in its param `areas`. It then copies the version into `<engine>` with its tags (`copy_model_version`), tags the copy
`promoted_from` = `<engine>-candidates/<n>`, points `@champion` at it and tags the copy `promotion_release` = the release; run again in
the same release, it creates no second copy. `resolve("<engine>")`
follows the copy to its candidate for the logged model's id. Within the one-release window of decision 0080 point 4, the way back is
`rollback`, which points `@champion` at an earlier promoted version and prints the version it replaced:
```bash
cd ~/pgdt/repo && MLFLOW_TRACKING_USERNAME=promotion MLFLOW_TRACKING_PASSWORD="$(head -n 1 ~/.config/pgdt/mlflow/promotion.password)" .venv/bin/python -m dt model-registry rollback <engine> --version <n>
```
It refuses a version that does not exist, was never promoted (no `promoted_from`), or already holds `@champion`. Any other account gets
`PERMISSION_DENIED` from the server, which both commands report as a refusal.

**Back up.** Until a timer does it, a backup by hand before each upgrade: `docker exec pgdt_mlflow_db pg_dump -Fc -U mlflow mlflow`
and the same of `mlflow_auth`, into `~/pgdt/backups`, and the artifact folder. It joins restic for the small stores as two more kinds of
`RESTIC_STORES` in `db/archive_warehouse.py`, `mlflow` and `mlflow_auth`, each the same `docker exec pgdt_mlflow_db pg_dump -Fc -Z 0 -U
mlflow <database>` the `airflow` kind runs, with a timer beside `pgdt-airflow-db-restic`; the artifact folder is a path, not a dump, so
it needs `restic backup ~/pgdt/mlflow/artifacts --tag mlflow-artifacts`, which the stdin kinds do not express yet. Neither is built here.

**Upgrade**, every minor release (MLflow supports no mixed-version rolling upgrade): one pull request raises `mlflow` in
`requirements_lock.txt` and the image's tag and digest together (a test holds the two minors equal). After its deploy, as `pgdt-svc`:
pull the new image; back up as above; stop every writer, `systemctl --user stop pgdt-mlflow-proxy.service pgdt-mlflow.service` (a DAG
task that logs fails and is retried); migrate with the new image, `docker run --rm --network pgdt-mlflow --env PGPASSWORD="$(head -n 1
~/.config/pgdt/mlflow/db.password)" <new image> mlflow db upgrade postgresql+psycopg2://mlflow@mlflow-db:5432/mlflow` (the auth
database migrates itself at start); then `systemctl --user start pgdt-mlflow.service pgdt-mlflow-proxy.service` and the checks of step 6.

**Undo.** `systemctl --user disable --now pgdt-mlflow-proxy.service pgdt-mlflow.service pgdt-mlflow-db.service`. The volume and the
artifact folder are kept: removing either is one-way.

**Scoring a model version** (decision 0080 point 4) is an MLflow evaluation run, never a printed table:
`dt.validate.evaluation_mlflow.evaluate(estimate, truth, capacity, model_uri=..., protocol=..., dataset_name=...)` runs
`mlflow.models.evaluate` with `model_type=None` and the harness's eight KPIs as custom metrics, logs the evaluation set as the run's
input dataset with a full-content digest (MLflow's own reads 10,000 rows), and tags the run `kpi_set` (a hash of
`dt/validate/evaluation_harness.py`), `evaluation_protocol`, `model_uri` and `evaluation_set_digest` (the same hash without the estimate
column). The model is not loaded: the estimate is its output, already computed. The metrics' definitions stay the harness's; the
promotion gate reads them from the run.

**The promotion gate** (decision 0080 point 4) holds a challenger's evaluation run to the champion's:
`dt.validate.promotion_gate.gate(challenger_run_id, champion_run_id)`, or as a task `dt.validate.promotion_gate:main` with the two run
ids (exit 0 passed, 1 failed, 2 refused). It refuses two runs that differ in `kpi_set`, `evaluation_protocol`,
`evaluation_set_digest`, `evaluation_set` or `evaluation_set_version` (with `--baseline`, the baseline's set too), or that lack a KPI. `mlflow.validate_evaluation_results` then decides on the figures of `all`: the challenger's
hourly error rate must be strictly below the champion's, and each of the seven other KPIs may be worse than the champion's by at most
half the width of the champion's bootstrap interval for it. One gate run in the challenger's experiment records the thresholds, both
run ids, `promotion_gate` = `passed` or `failed`, each KPI's two values and margin, and every stratum's figures of both runs, reported
and not gated. A registered version named by the challenger's `model_uri` gets the tags `validation_status` (`validated` or `rejected`) and `promotion_gate_run_id`.
The gate moves no alias. A TEPCO score of an engine calibrated on TEPCO is in-sample: its pass says the challenger fits the data it was
calibrated on better, not that it generalises to the other areas.

**Registering the evaluation set** (decision 0080 point 4, `dt/validate/evaluation_set.py`, #1254). The versioned dbt model
`evaluation_set` (`dbt/models/evaluation/`, an enforced contract) states which substations and which hours a scoring covers, one row per
member substation; version 1 is the calibration area's `T1_measured` substations over FY2024, hourly, JST. An operator's step on ESI,
never CI, before the baseline is pinned. As `pgdt-svc`: build the version (`dbt build --select evaluation_set.v1` in `dbt/`, which writes
`target/manifest.json`), export its rows through `dt/db` to a Parquet file (never into git: decision 0057), then
`MLFLOW_TRACKING_URI=<the server> .venv/bin/python -m dt evaluation-set register <members.parquet> --version 1 --manifest
dbt/target/manifest.json`. It writes one run in the experiment `evaluation-sets`: the members as its input dataset with a full-content
digest and as the artifact `members.parquet`, tagged `evaluation_set`, `evaluation_set_version`, `dbt_model` and `dbt_manifest_sha256`.
Registering the same rows again prints the existing run; other rows under a registered version are refused (exit 2): a changed rule is a
new model version in a file of its own named by its rule (`defined_in`), never an edit of a registered one. `python -m dt evaluation-set show evaluation_set@1`
prints the version's run, digest, size and period. The pin, the challenger and an experiment load it as `evaluation_set@<version>`.

**The characterization baseline** (decision 0082 point 1, `dt/validate/characterization.py`) is the champion pinned as one MLflow run:
the harness's KPIs with their intervals, golden output samples (hourly net flow, total demand and PV of a fixed sample stratified by area,
measurement layer and capacity tercile, as artifacts, never in git), `governance/golden.py`'s per-area aggregates, and three invariants
(`invariant_<name>`, 1 pass, 0 fail). Pinning is an operator step on ESI, never CI. As `pgdt-svc`, with the frames written as Parquet
(hours x substations in MW; the substations file indexed by substation with `area`, `layer`, `capacity_mw`), and dbt's test of the
published capacity columns run (`dbt test --select published_capacity_columns_name_a_unit_and_a_concept` in `dbt/`, which writes
`target/manifest.json` and `target/run_results.json`): `MLFLOW_TRACKING_URI=<the server> .venv/bin/python -m dt baseline pin --net N
--gross G --pv P --truth T --substations S --evaluation-set evaluation_set@1 --protocol <protocol> --manifest dbt/target/manifest.json
--run-results dbt/target/run_results.json --git-sha "$(git rev-parse HEAD)" --known-failure pv_shapes_differ=<issue>` (`--key-map M`,
a Parquet file of `utility`, `substation` and `key`, when the truth's columns are not the members' node ids: `substation` is the
member's register identifier). It refuses truth whose columns are not the set's members or whose hours are not the set's period, a
failing invariant that names no issue, a named one that passes, and run results without that test's verdict; the run carries the tags
`evaluation_set`, `evaluation_set_version` and `evaluation_set_run_id`. The release that pins it names the run id in its changelog entry.
The run also carries its evaluation files, so a scorer needs only its run id: the artifacts `evaluation/truth.parquet`,
`evaluation/substations.parquet` (and `evaluation/key_map.parquet` with a key map), `dbt/manifest.json` and `dbt/run_results.json`; the
truth and substations as MLflow input datasets (context `evaluation`) with full-content digests; and the tags `dbt_run_results_sha256`
and `key_map_sha256`. A baseline pinned before they existed takes them, once, as `pgdt-svc`: `MLFLOW_TRACKING_URI=<the server>
.venv/bin/python -m dt baseline attach <baseline run> --truth T --substations S [--key-map M] --manifest F --run-results R`, with the files
it was pinned with. It refuses (exit 2, nothing written) files whose evaluation set digest, manifest sha256 or capacity test verdict is not
the run's, truth that is not the run's set, and files other than those already attached; the same files again exit 0 and write nothing.
A candidate logs its invariants and golden samples in its evaluation run with `characterization.characterize`; then `python -m dt
baseline compare <candidate run> <baseline run> [--byte-identical]` (exit 0 no regression, 1 a regression, 2 refused), or the gate with
`--baseline <baseline run>`: a regression fails the gate, a known failure that now passes is tagged `cleared_pending_promotion` on the
gate run and clears only on promotion. `--byte-identical` compares the golden samples exactly, by `governance/engine_equivalence.py`'s
`first_difference`.

**The substation load engine as @challenger** (decision 0080 phase 2, `dt/validate/challenger.py`): an operator's step on ESI, never
CI, once the baseline is pinned. As `pgdt-svc`, with the engine's input folder of the evaluation set's year (`DT_DB_ROLE=pgdt_engine
PGDT_ENGINE_DSN_FILE=<its file> .venv/bin/python -m dt model-inputs export --fiscal-year N`, as the engine's login, the one role that reads
`dbt_prod`'s engine inputs: the version scores the year of the truth's hours), its ground-truth
folder, the truth and substations files the baseline was pinned with, and dbt's run results as for the pin, take the image's record
from the publish run of the deployed commit and check the image's build provenance (the digest is read from the record, never typed):
`gh run download <the publish run of the deployed commit> -n image-digests`, then `gh attestation verify
oci://ghcr.io/zetrach-solution/pgdt-substation-load@<its digest in image-digests.json> --repo Zetrach-Solution/power-demand-digital-twin`, then
`MLFLOW_TRACKING_URI=<the server> .venv/bin/python -m dt challenger --inputs <input folder> --truth-folder <truth folder> --truth T
--substations S --evaluation-set evaluation_set@1 --protocol <protocol> --manifest dbt/target/manifest.json --run-results dbt/target/run_results.json --git-sha "$(git
rev-parse HEAD)" --image-record image-digests.json --baseline <baseline run>` (a record of another commit is refused; `--champion <run>` when the
champion's evaluation run is not the baseline run; `--key-map M`, a Parquet file of `utility`, `substation` and `key`, when the
engine's substation keys are not the truth's columns). It refuses, before registering anything, truth that is not the evaluation set's,
as the pin does. It logs the engine as a pyfunc in the experiment `substation-load`, registers it
at `substation-load-candidates@challenger`, predicts area by area through that alias, scores the net flow in one evaluation run (the
harness's KPIs with their intervals, the invariants and golden samples, the tag `in_sample`), and runs the gate with `--baseline`. It
prints the version and the two run ids; the gate run is the comparison report and its verdict is not acted on: nothing moves
`@champion`. Exit 0 when the gate run is written, whatever its verdict, 2 when refused.

**Comparing @challenger with @champion** (decision 0080 point 4, `dt/validate/challenger.py`'s `compare`, #1101): an operator's step on
ESI, never CI, for each release that names a challenger. As `pgdt-svc`, with the same files as above:
`MLFLOW_TRACKING_URI=<the server> .venv/bin/python -m dt challenger compare --inputs <input folder> --truth-folder <truth folder> --truth T
--substations S --evaluation-set evaluation_set@1 --protocol <protocol> --manifest dbt/target/manifest.json --run-results
dbt/target/run_results.json --baseline <baseline run>`, and while `substation-load@champion` is unset `--champion <baseline run>` (refused
once it is set). It scores `substation-load-candidates@challenger` and `substation-load@champion`, each through its alias, on the one
evaluation set, each in an evaluation run tagged `model_name`, `model_version`, `input_snapshot_sha256` (over each file's full-content
hash in the input and truth folders, listed in the run's `input_snapshot.json`), `dbt_manifest_sha256`, `dbt_run_results_sha256`,
`key_map_sha256` and `areas`; a FINISHED run of the same version on the same set version and digest, `kpi_set`, protocol, input snapshot,
manifest, run results, key map and areas is reused (`--rescore` scores again). One gate run holds the challenger to the champion and the
baseline, tagged `champion_source` (`registry` or `baseline_run`), with the comparison report: `promotion_gate/comparison.json` and
`promotion_gate/report.md`. It prints the model, both versions and runs, the set, the verdict and the gate run; exit 0 passed, 1 failed,
2 refused. A release's gate run comes from `compare --estimate-run <the challenger's shadow run>` (below), run over every area: `promote`
refuses a gate whose challenger was predicted in the evaluation run ("Registering a model version"). With it the challenger
is not predicted again; its evaluation run scores the rows the shadow run recorded under `hourly/`, and is tagged `estimate_run_id`
(joining the reuse key). The shadow run is refused (exit 2, nothing scored) unless it is `estimate_outputs=complete`, of the version
`@challenger` holds, tagged with the `input_snapshot_sha256` of the folders given, holds every area's file, and every row carries its run id
and version. The report's line "Challenger's output" names the shadow run, or says "predicted in the evaluation run". The release entry's
third placeholder names that gate run and its verdict, and no KPI figure. Nothing moves `@champion`.
The scheduled form, `python -m dt challenger shadow --estimate-run <shadow run>` (`estimate_run`'s `score` task, below), needs nothing
else: `--baseline` defaults to the newest characterization baseline run (refused, exit 2, when none is pinned), the truth,
substations, key map, set, protocol and dbt's files are the baseline run's evaluation files (above; each digest checked again, and an
argument given is used as it is), the input snapshot is the shadow run's `input_snapshot_sha256` tag (its scratch folder is gone after
`record`), and while `@champion` is unset the champion's run is the baseline run (`champion_source=baseline_run`). Once `@champion` is
set it predicts, so the two-id form is refused (exit 2) unless `--inputs` and `--truth-folder` are given. It tags the shadow run
`shadow_scored`, `promotion_gate_run_id` and `gate_verdict`, and exits 0 on either verdict. A shadow run whose param `fiscal_year` is
not the evaluation set's year is refused (exit 2), naming both years.

**A shadow run: `estimate_run`** (decision 0081 point 3, `orchestration/dags/estimate_run.py`, #1328): the generic batch inference DAG
runs a registered version's image by digest, area by area, with Airflow's Docker provider, as one MLflow run. It needs, as `pgdt-svc`:
the provider pins in Airflow's venv (`bash ~/pgdt/repo/orchestration/wsl/install_airflow.sh`, then `stop_airflow.sh` and
`start_airflow.sh`); `docker info` answering as rootless at `DOCKER_HOST` (airflow_env.sh exports the account's socket); the host setting
`PGDT_ENGINE_TRUTH_DIR`, the truth folder; `~/.mlflow/credentials` holding the `airflow` account's MLflow login (mounted read-only into the
container, never passed through Airflow); and what plan needs: the host setting `PGDT_ENGINE_DSN_FILE` (plan runs as `pgdt_engine`, the
one role the engine input models are granted to, by `pgdt_dbt`'s build of the prod target), a complete input export and a version at
`substation-load-candidates@challenger`, and a pinned characterization baseline with its files (`dt baseline attach`). Unpause it (the next
`pgdt_verify`'s `dag_states` reads it back): it then runs after each champion estimate, on the asset `estimates.estimated_demand` that
`pgdt_pipeline`'s `estimate` task emits (a skipped estimate emits none), with the Params' defaults (`model=substation-load`,
`alias=challenger`, all ten areas, the newest complete year). A hand trigger takes the same Params. plan opens the MLflow run, `score_area` runs the image once per area, one at a time, `check_outputs` runs
dbt's tests on the run's files (`dbt build --select tag:estimate_outputs package:elementary --target estimate`, `dbt/models/estimate_outputs/`;
the DuckDB file `<PGDT_DAG_STATE_DIR>/estimate_run/observability.duckdb` keeps the area totals of past runs and elementary's history, so never
delete it by hand; a failing test fails the run, and the task's log names the failing test, whose name names the area), and record logs every
area's `hourly_<AREA>.parquet` and `derived_<AREA>.json` under the run's `hourly/` artifacts, with `outputs.json`, and tags it
`estimate_outputs=complete`. A run that is not recorded (a task failed, or an area was skipped and so nothing was tested) is tagged
`failed` and ended by `fail` or `close_skipped`, which then fail, so the DAG run fails and its alert fires. After record, `score` runs
`challenger shadow --estimate-run <run>` (above): one gate run against the champion (the baseline run while `@champion` is unset). To
read it, open the shadow run in MLflow: its tag `gate_verdict` is `passed` or `failed`, `promotion_gate_run_id` names the gate run (its
`promotion_gate/report.md` is the comparison report) and `shadow_scored` the challenger's evaluation run, with the eight KPIs. A failed
gate is a result and the task succeeds; a refusal (exit 2) fails the task and the DAG run, whose alert fires; `alias=champion` skips it.
That output stays in MLflow: only `challenger shadow` and `challenger compare --estimate-run` (above) read it, no table is written, the
DAG has no outlets and no alias moves.

**The year a shadow run scores** (#1510): the Param `fiscal_year` names it; left empty, plan asks the warehouse once for the newest fiscal
year in which every rows-required input covers every requested area (`model_inputs.ROWS_REQUIRED`, the export's own rule: the line flows
in each requested area, and the area PV potential), and refuses when there is none, naming the models and the areas. Either way plan exports
that year and the requested areas' line flows only (`DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE=<its file> .venv/bin/python -m dt
model-inputs export --out DIR --fiscal-year N --areas A,B` by hand, which
writes `fiscal_year`, the areas and each one's line-flow rows into `MANIFEST.json`, and lists the other areas' files under
`not_requested`), names the run `<model>-<alias>-fy<N>` with `fiscal_year` among its params, and gives every area's container
`--fiscal-year N`; the engine refuses a folder of another year. A requested area with no line flows for the year is not exported ("no
line flows for FY<N>"), nor is a PV potential with no rows for the year ("no rows of <model> for FY<N>"); either way plan refuses the
run: drop the area from `areas`, or score another year. Any other year-bearing file is exported even when empty: an empty Tokyo
duplicate-series list means no duplicate series that year. The calibration area's truth is one fiscal year;
for another year the engine skips the load-factor recompute, uses the version's value and records why in the run's fit report.

## Observability on ESI (decision 0058)

The one metrics store (decision 0058, to-do E28): Prometheus 3 of `pgdt-svc` keeps the host's metrics and the members' API's request
metrics for 35 days or 10 GB, whichever comes first, and evaluates the rules of `conf/observability/rules.yaml`. A gateway collector
(OpenTelemetry Collector Contrib) in the same account takes OTLP on a Unix socket and the host's own metrics, and writes them to the
store's OTLP receiver. Every firing alert goes through Alertmanager into a GitHub issue, routed by its severity ("Incident issues",
"Alert handling"; decisions 0076 and 0077), but the always-firing `PgdtWatchdog`, which goes to Healthchecks as the alerting path's
dead-man ("The outside dead-man switch"). Grafana OSS is where a person reads the store to diagnose (decision 0058 point 2): two
dashboards, the ESI host and the members' API's golden signals and SLO, provisioned read-only from `conf/observability/dashboards/`.

**A change to a rule** changes its test in `conf/observability/rules.test.yaml` too: `promtool test rules conf/observability/rules.test.yaml` (with the promtool of the pinned Prometheus release) gives every alert a firing case and a near miss (`PgdtWatchdog`, which always fires, has none) and every recorded series an expression test. The members' API burn-rate rows are tested in `conf/observability/rules.burn-rate.test.yaml`, and the day-long Airflow cases (a triggered DAG's failure, a stale DAG) in `conf/observability/rules.airflow.test.yaml`, both evaluated every 5 minutes rather than every minute: their cases span a day or more, and promtool evaluates every rule at each step, so a minute's step overran the test's timeout in CI.

| unit | listens on | runs | memory |
|---|---|---|---|
| `pgdt-prometheus.service` | `127.0.0.1:19090`, behind a login | `~/.local/lib/pgdt/prometheus/prometheus`, `conf/observability/prometheus.yml`, data in `~/pgdt/prometheus` | `MemoryMax=1G` |
| `pgdt-otelcol.service` | the socket `$XDG_RUNTIME_DIR/pgdt-otel/otlp.sock` (folder mode 0700); its own telemetry on `127.0.0.1:18888` | `~/.local/lib/pgdt/otelcol-contrib/otelcol-contrib`, `conf/observability/otelcol-gateway.yaml` | `MemoryMax=256M` |
| `pgdt-grafana.service` | `127.0.0.1:19030`, behind its own login; no anonymous access, no sign-up, no Grafana alerting | `~/.local/lib/pgdt/grafana/bin/grafana`, `conf/observability/grafana.ini` and the provisioning of `conf/observability/grafana/`, data in `~/pgdt/grafana` | `MemoryMax=512M` |
| `pgdt-statsd-exporter.service` | `127.0.0.1:19102` behind the store's login; StatsD on `127.0.0.1:19125/udp`, with no login ("Airflow's DAGs") | the image `PGDT_STATSD_EXPORTER_IMAGE` pins, `conf/observability/statsd-mapping.yml` | `MemoryMax=64M` |
| `pgdt-prd-otelcol.service` (of `pgdt-prd`) | port 4318 of its container on the Docker network `pgdt-prd`, published nowhere | the image `PGDT_OTELCOL_IMAGE` pins, `conf/observability/otelcol-agent.yaml` | `--memory 256m` |
| `pgdt-stg-otelcol.service` (of `pgdt-stg`) | port 4318 of its container on the Docker network `pgdt-stg`, published nowhere | the same image and the same `conf/observability/otelcol-agent.yaml` | `--memory 256m` |

The first four are written by `install_user_env.sh --role svc`, the agent by `--role prd`, and none is enabled by it. The installer unpacks the binaries only from pinned
releases whose sha256 it checks, and a release with no pinned version and checksum in its table is a `not done` line: nothing is installed.

**The login.** The loopback is shared by every account of the server, so the store asks every caller for one login: a person, the
store's scrape of itself, and the collector. Make the password and its bcrypt hash **off the server**, for example
`htpasswd -nbBC 10 "" '<password>' | tr -d ':\n'` or Python's `bcrypt.hashpw`. Then, as `pgdt-svc`, put the web config file and
the password beside each other, outside every git repository, and name the web config file in the host env file:

```bash
install -d -m 700 ~/.config/pgdt/prometheus
install -m 600 ~/pgdt/repo/conf/observability/web-config.template.yml ~/.config/pgdt/prometheus/web-config.yml   # then the hash in place of the placeholder
install -m 600 /dev/null ~/.config/pgdt/prometheus/client.password                                             # then the password, one line
install -m 600 /dev/null ~/.config/pgdt/prometheus/grafana.password                                            # Grafana's administrator (pgdt), one line
echo "PGDT_PROMETHEUS_WEB_CONFIG=$HOME/.config/pgdt/prometheus/web-config.yml" >> ~/.config/pgdt/host.env
```

The store's unit links `prometheus.yml` and `rules.yaml` of the clone into that folder at each start, so the relative
`client.password` of `prometheus.yml` is read there. The collector's unit reads `client.password` into the collector's environment,
never onto its command line. Grafana's unit reads `client.password` (its data source's login to the store) and `grafana.password` (the
password of its administrator `pgdt`, used when Grafana makes its database) into its environment the same way. No unit starts without its
files.

**Setup**, as `pgdt-svc`, with the clone at a release that holds this section:

```bash
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc     # Prometheus, otelcol-contrib and Grafana into ~/.local/lib/pgdt, the units written
systemctl --user enable --now pgdt-prometheus.service pgdt-otelcol.service pgdt-grafana.service
```

**Accept it** when `ss -ltn` shows no new listener beyond `127.0.0.1`, `curl -u pgdt -s -o /dev/null -w '%{http_code}\n'
http://127.0.0.1:19090/-/ready` answers 200, every `up` is 1, and a stopped collector (`systemctl --user stop pgdt-otelcol.service`)
fires `PgdtTargetDown` (`up == 0`) within about 10 minutes. For Grafana: `curl -s http://127.0.0.1:19030/api/health` answers
`"database": "ok"`, `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:19030/api/dashboards/uid/pgdt-esi-host` answers 401 (no
anonymous access), and with the login the folder PGDT holds the two dashboards, whose panels show data and refuse a save. Record the result
in the pull request's thread.

**Read it** from a workstation: `ssh -L 19030:127.0.0.1:19030 <pgdt-svc on ESI>`, then `http://localhost:19030` with Grafana's login
(the dashboards), or `ssh -L 19090:127.0.0.1:19090` and `http://localhost:19090` with the store's login (a query by hand). A dashboard
changes only through a pull request to `conf/observability/dashboards/`: Grafana reads the clone's folder every minute and refuses a save
from the browser; export a panel's JSON there to start a change.

**The rules** (`conf/observability/rules.yaml`): group `pgdt-platform-esi`, a filesystem 90 % full or more, available memory under 10 %,
and any scrape target down, each for 10 minutes; group `pgdt-slo-members`, the members' API's 5xx ratio, share of requests over
250 ms and p95 from `http_server_request_duration_seconds` without `/healthz` and `/v1/export/*`, and the burn-rate alerts of
objectives 1 and 2 of "Service levels": a fast burn pages (14.4 times the budget over 1 hour and 5 minutes, or 6 times over 6 hours
and 30 minutes), a slow burn opens a ticket (the budget itself over 3 days and 6 hours), each with at least 20 requests in its long window.
Objective 2 itself is the good-request ratio over 30 days, `pgdt:members_api_latency_good:ratio_30d`: the requests within 250 ms
(`pgdt:http_server_requests_fast:rate5m`, the histogram's bucket `le="0.25"`) over all of them (`pgdt:http_server_requests:rate5m`).
Every alert carries `severity`, `team` and `service` ("Alert handling"); the group `pgdt-incidents` is "Incident issues", and `pgdt-airflow` is "Airflow's DAGs" below. A merged
change to the rules, the scrape jobs or the routes needs no hand step: the deploy's installer reloads every active unit that declares
`ExecReload=` (the store, the router, the blackbox and statsd exporters) once the clone is at the release. A reload of a bad file keeps the
old configuration and opens a ticket (group `pgdt-meta`: `PgdtMetricsStoreReloadFailed`, `PgdtAlertRouterReloadFailed`; the unit's journal
names the bad line). A rule that fails to evaluate opens an issue (`PgdtRuleEvaluationFailing`, a page), and so does a group that skips
evaluations (`PgdtRuleEvaluationsMissed`, a ticket); the store's `/rules` page (`lastError`) and the unit's journal name the rule. A merged change to a unit file needs no hand step either: the installer try-restarts each active
service whose unit text it changed, but a `Type=oneshot` one and the deploy runner it runs in (`docs/architecture/deployment.md`).

**The production API's metrics** (slice 3a). The production API sends `http.server.request.duration` every minute to the agent collector
of `pgdt-prd` (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otelcol:4318`, set in `pgdt-prd-api.service`, with `deployment.environment.name=production`
and `pgdt.audience=members`). The agent, a container on the network `pgdt-prd` with no published port, keeps the six attributes of
decision 0058 point 4 and forwards over the gateway's Unix socket: `pgdt-otelcol.service` opens the socket's folder by a POSIX ACL to the
accounts the host setting `PGDT_OTEL_AGENT_ACCOUNTS` names (search on `pgdt-svc`'s runtime folder, read and write on the socket's folder
and, as its default ACL, on the socket), and to no other. The export is off the request path: while the agent is down the API logs a
failed export each minute and no request waits. Set it up in this order, with both clones at a release that holds this paragraph:

```bash
# as pgdt-svc
command -v setfacl                                                     # the acl package; the gateway's start stops without it
echo "PGDT_OTEL_AGENT_ACCOUNTS=pgdt-prd" >> ~/.config/pgdt/host.env
systemctl --user restart pgdt-otelcol.service
getfacl "$XDG_RUNTIME_DIR/pgdt-otel"                                   # user:pgdt-prd:rwx and default:user:pgdt-prd:rwx; nothing for other accounts
# as pgdt-prd
docker pull otel/opentelemetry-collector-contrib:<OTELCOL_VERSION of install_user_env.sh>@sha256:<the index digest>
echo "PGDT_OTELCOL_IMAGE=otel/opentelemetry-collector-contrib:<version>@sha256:<digest>" >> ~/.config/pgdt/host.env
echo "PGDT_OTEL_GATEWAY_DIR=/run/user/$(id -u pgdt-svc)/pgdt-otel" >> ~/.config/pgdt/host.env
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role prd     # writes pgdt-prd-otelcol.service and the API unit with its endpoint; try-restarts the API
systemctl --user enable --now pgdt-prd-otelcol.service
```

**Accept it** when `ss -ltn` shows no new listener on the host, `journalctl --user -u pgdt-prd-otelcol` shows no export error, and
within a few minutes of a request to the members' site the store answers
`http_server_request_duration_seconds_count{job="pgdt-api", deployment_environment_name="production"}` and the members' API dashboard
shows data. A start of `pgdt-svc`'s gateway after its runtime folder was made again (a restart of the server, or its user manager)
needs a restart of `pgdt-prd-otelcol.service` too: the container holds the old folder's mount. Record the result in the pull request's
thread. From then on `pgdt:members_api_latency_good:ratio_30d` measures objective 2 of "Service levels"; the latency sample there is a
deploy and promotion check, not the measurement.

**The staging API's metrics.** Staging is the same pattern in `pgdt-stg`: `pgdt-stg-api.service` sends to `pgdt-stg-otelcol.service`
(the network `pgdt-stg`, the same `otelcol-agent.yaml`) with `deployment.environment.name=staging`, and the gateway's list names
`pgdt-stg` as well. The members' rules, alerts and dashboard select production only, so staging's series are recorded for diagnosis and
page no one. The role `stg` writes the agent's unit, and `pgdt-stg` is the one account of that role, the one the gateway's list
names. Once production's agent runs, with the clones at a release that holds this paragraph:

```bash
# as pgdt-svc: the last line of the host env file wins
echo "PGDT_OTEL_AGENT_ACCOUNTS=pgdt-prd pgdt-stg" >> ~/.config/pgdt/host.env
systemctl --user restart pgdt-otelcol.service
getfacl "$XDG_RUNTIME_DIR/pgdt-otel"                                   # user:pgdt-prd and user:pgdt-stg, each rwx and default rwx; no other account
# as pgdt-prd: its agent holds the old socket's mount
systemctl --user restart pgdt-prd-otelcol.service
# as pgdt-stg
docker pull otel/opentelemetry-collector-contrib:<the version pgdt-prd's PGDT_OTELCOL_IMAGE names>@sha256:<the same digest>
echo "PGDT_OTELCOL_IMAGE=otel/opentelemetry-collector-contrib:<version>@sha256:<digest>" >> ~/.config/pgdt/host.env
echo "PGDT_OTEL_GATEWAY_DIR=/run/user/$(id -u pgdt-svc)/pgdt-otel" >> ~/.config/pgdt/host.env
bash ~/pgdt/repo/orchestration/host/install_user_env.sh                # writes pgdt-stg-otelcol.service and the API unit with its endpoint; try-restarts the API
systemctl --user enable --now pgdt-stg-otelcol.service
```

**Accept it** when `ss -ltn` shows no new listener on the host, `journalctl --user -u pgdt-stg-otelcol` shows no export error, within a
few minutes of a request to staging the store answers
`http_server_request_duration_seconds_count{job="pgdt-api", deployment_environment_name="staging"}`, and production's series and the
members' API dashboard are as before. A restart of `pgdt-svc`'s gateway after its runtime folder was made again needs a restart of
`pgdt-stg-otelcol.service` too. Record the result in the pull request's thread.

**The members' site's probe** (#1117). The Prometheus blackbox exporter, `pgdt-blackbox.service` of `pgdt-svc`, a container on
`127.0.0.1:19115` behind the store's login (`conf/observability/blackbox.yml`), probes `/healthz`, `/api/v1/copy` and the sign-in page
(#1955) through the site every minute for the store's job `blackbox-members`: 200 within 10 s, the certificate not verified, the connection made to the site's
bind address with the origin's host name for TLS and `Host` (the target's `hostname` parameter, blackbox exporter 0.25 or later). The
group `pgdt-availability-members` records objective 1 of "Service levels" and pages `PgdtMembersSiteDown` after 5 minutes of failed
probes; `PgdtMembersSiteUnseen` opens a ticket for each probe that has not run for 15 minutes. The always-firing `PgdtWatchdog`, which
Alertmanager delivers to the Healthchecks check `alerting-svc` every 5 minutes, is the outside view of the alerting path itself ("The
outside dead-man switch"). Its receiver reads the ping URL with `url_file`, so `PGDT_ALERTMANAGER_IMAGE` must be Alertmanager 0.26 or
later, and the router's unit now mounts the folder `PGDT_HEALTHCHECKS_DIR` names (a missing folder stops its start). As `pgdt-svc`, with
the clone at a release that holds this paragraph:

```bash
docker pull quay.io/prometheus/blackbox-exporter:<version>@sha256:<the index digest>
echo "PGDT_BLACKBOX_IMAGE=quay.io/prometheus/blackbox-exporter:<version>@sha256:<digest>" >> ~/.config/pgdt/host.env
install -m 600 ~/pgdt/repo/conf/observability/blackbox.targets.template.yml ~/.config/pgdt/prometheus/blackbox.targets.yml   # then the serving site's address and host name
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc     # writes pgdt-blackbox.service and the router's unit with the URL folder's mount; try-restarts the router for it, reloads the store
systemctl --user enable --now pgdt-blackbox.service
```

**The sign-in probe** (#1955). After the merge that adds the template's `members-login` group, the operator adds that group, with the
same address and host name as the other two, to `~/.config/pgdt/prometheus/blackbox.targets.yml` as `pgdt-svc`; the store reads the
file again by itself. Until it is there, `PgdtMembersSiteUnseen{probe="members-login"}` keeps a ticket open. The file stays a hand
step: the site's address, `PGDT_MEMBERS_SITE_ADDRESS`, is not a setting `pgdt-svc`'s deploy reads.

**Accept it** when `ss -ltn` shows `127.0.0.1:19115` and no other new listener, the store answers
`probe_success{job="blackbox-members"}` with 1 for the three probes, a probe of a port nothing answers on fails within 10 s, and Alertmanager's
`/api/v2/alerts` (with the store's login) lists `PgdtWatchdog` and no issue was opened for it. Then, and only
then, "The outside dead-man switch", The count, step 2 retires the Windows task and its four checks. Record the result in the pull request's
thread.

**Airflow's DAGs** (#1349, decision 0086). A scheduled data job is judged by Airflow's own metrics. Airflow sends StatsD
(`orchestration/wsl/airflow_env.sh`, the `statsd` extra of `install_airflow.sh`) to `pgdt-statsd-exporter.service`, whose mapping keeps
four series, each DAG run's duration by outcome, the scheduler's heartbeat, the dag processor's import errors and the DAG bag's size, and
drops the rest; the store's job `airflow` scrapes it. The group
`pgdt-airflow` records each run's end and opens a ticket for a daily DAG whose newest run failed (`PgdtAirflowDagRunFailed`, until it next
succeeds), for one that is stale, with no success within its window of a day plus its task limits, a DAG that is paused included
(`PgdtAirflowDagStale`), for a triggered DAG (schedule `None` or an asset expression: `scenario_run`, `estimate_run`, `pgdt_dbt`, each
carrying `pgdt:airflow_dag_triggered:info`) with any failed run in the last day, a later success notwithstanding, until a day after the
last failure (`PgdtAirflowTriggeredDagRunFailed`, #1847), for a scheduler whose heartbeat is flat for 15 minutes (`PgdtAirflowMetricsUnseen`), for a DAG file that does not
import (`PgdtAirflowDagImportErrors`), and for a DAG bag that differs from git's `pgdt:airflow_dags_declared:count`
(`PgdtAirflowDagsOutOfSync`, #1668). A new daily DAG adds its window, a new triggered DAG its `triggered:info`, and any new DAG file raises the declared count, in `rules.yaml` in
the same pull request (`tests/unit/test_observability_config.py` fails otherwise). As `pgdt-svc`, with the clone
at a release that holds this paragraph, and the alert path live (`systemctl --user is-active pgdt-prometheus.service
pgdt-alertmanager.service pgdt-alert-github.service pgdt-airflow.service` answers `active` four times):

```bash
docker pull quay.io/prometheus/statsd-exporter:<the release statsd-mapping.yml names>
echo "PGDT_STATSD_EXPORTER_IMAGE=quay.io/prometheus/statsd-exporter@sha256:<digest>" >> ~/.config/pgdt/host.env
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc     # writes pgdt-statsd-exporter.service; reloads the store
systemctl --user enable --now pgdt-statsd-exporter.service
bash ~/pgdt/repo/orchestration/wsl/install_airflow.sh                  # the statsd extra; when the Airflow UI shows no running DAG run
systemctl --user restart pgdt-airflow.service
```

**Accept it** when `ss -ltnu` shows only `127.0.0.1:19102` (TCP) and `127.0.0.1:19125` (UDP) new, `up{job="airflow"}` is 1,
`airflow_scheduler_heartbeat_total` increases, and within five minutes of the end of `airflow dags trigger pgdt_check_results`
`pgdt:airflow_dagrun_end:timestamp_seconds{dag_id="pgdt_check_results"}` has a sample. A red or late run then shows as an `incident/alert`
issue titled `[ticket] PgdtAirflowDagRunFailed on <dag_id>` or `[ticket] PgdtAirflowDagStale on <dag_id>`; the Airflow UI's task logs say
why. Record the result in the pull request's thread.

**Agent runs** are read where the platforms already keep them; this store holds none of them (issue #1322). Job durations, queue
time and failures of the agent jobs (`claude.yml`, `claude_db.yml`) and the reviews (`reviewer.yml`): GitHub's Actions usage metrics and
Actions performance metrics (the organisation's Insights, filtered by repository and workflow). A run in progress, and the agent's last
message: the run's own page in GitHub Actions. Tokens and spend: Claude's own usage view for the account whose token the jobs use
(`CLAUDE_CODE_OAUTH_TOKEN`). A Grafana panel of agent tokens, if one is wanted, takes Claude Code's own OpenTelemetry exporter pushing
OTLP to a managed endpoint, its token an Actions secret, and adds no step to the pull request path.

**Not yet**: a postgres exporter for `pgdt_pub` (the API probe sees it today), the agent of the personal account, each account's PostgreSQL through the OpenTelemetry `postgresql` receiver as a `pg_monitor` role of that database, and Caddy's metrics.

**Retire** with decision 0058: the four units, the API's `OTEL_` settings and `conf/observability/` leave in one pull request, then
`systemctl --user disable --now` all four and remove `~/pgdt/prometheus` (one-way: the series are gone) and `~/pgdt/grafana`.

## Building a release bundle (2026-11-24)

By hand, on the main checkout's host, by the Operator or the project lead; there is no workflow and no runner for it (it needed Docker, and no pull request may reach a runner with Docker). From a checkout of the tag: `python conf/deploy/build_bundle.py --tag TAG --run-id RUN --basemap FILE [--basemap-sha256 HEX] [--from-record]`. With `--from-record` it builds no image: it saves the ones the build workflow recorded for the tag's commit (previous sections), tagged TAG. Without it, it builds the three images itself; that path is the fallback until the first bundle made with `--from-record` (the retire condition in `build_bundle.py`). What it builds and checks: `docs/runbook/release_bundle.md`.

## When something is wrong

**Contracts fail.** Read which one. Each contract's comment says what incident it
exists to prevent, which is usually enough to locate the cause.

**`golden.py --check` reports drift.** Something changed the numbers. Find out what
before doing anything else. If the change was intended, re-freeze in the same
commit that argues for it — never to make a failing check pass.

The reverse does not hold: **no drift does not mean an engine change left the
numbers alone.** golden reads what is stored, and an engine change moves nothing
stored until it is persisted. `engine_equivalence.py` answers that question
(IWA-102).

**Numbers changed and you do not know why.** Compare provenance:

Open the two estimate runs in MLflow (the run id is in
`lab_data.estimation_run.mlflow_run_id`) and compare them. Each input is logged with
its digest, and its full hash is a tag. The git commit, the params and the derived
constants are logged on the run too, so the comparison shows which one moved.

**A published number cannot be reproduced.** This has happened. In July 2026 the
level calibration lost a closure factor during a migration; the value existed only
in a commit message, so nothing could detect its absence. The structural answer is
in `dt/registry/derived.py` — derived quantities are recorded with their formula at
the moment they are computed. If you find yourself about to write a computed
constant into a comment or a config file, that is the mistake repeating.

**Rolling back.** Each restructuring phase is a single commit; `git revert` works.
Database state rolls back from a dump, which is why you take one first.

## Health checks, cheapest first

```bash
make golden        # seconds  — have the numbers moved?
make tests         # seconds  — pure functions still correct?
make contracts     # ~2 min   — 25 invariants
make verify        # ~3 min   — everything, including the engine actually running
make handover      # ~4 min   — verify, plus materials, memory, raw data, branches
```

## Per-role database login

`db/migrate_018_agent_roles.sql` (IWA-63) creates `pgdt_estimation` and
`pgdt_platform`, able to log in, with no password. A standing agent's session is
bound to its role only when `DT_DSN` is set. `dt.db` then connects through libpq
instead of `docker exec psql -U postgres`: psycopg for `text`/`rows`/`frame`, and
the psql client for `psql`. The client has to exist, or every psql-based module
stops. Installing it and setting passwords are the project lead's to do (IWA-74).

**Layer roles (decision 0065, `db/migrate_078_layer_roles.sql`).** A login role holds
its privileges through its layer's NOLOGIN group role, which it joins with
`INHERIT TRUE`, and holds no table privilege of its own:

| Layer role | Member | Holds |
|---|---|---|
| `pgdt_ingest` | `pgdt_platform` | what migrate_018 and its successors granted the platform engineer, but the projection's writes (migrate_202612181600 moves them to `pgdt_projection`); the grid feature load's INSERT and TRUNCATE (migrate_202612152200: `dt/grid/features.py --apply` runs as `pgdt_platform`, never the superuser); EXECUTE on `metadata.premake_fiscal_year_partitions` (migrate_202612241600: the DAG `pgdt_partition_maintenance` calls it as `pgdt_platform`, which holds no grant of its own) |
| `pgdt_read` | `pgdt_ci_ro`, `pgdt_ops_ro` (pgdt_pipeline's `monthly_blend` and `check_contracts`, `pgdt_check_results`' producer, pgdt_verify's `check_contracts` and `golden_check`, the publication extracts), `pgdt_verify_ro` (pgdt_verify's dbt tests, target `verify_read`; migrate_202612241900), and `pgdt_projection` for its reads | what migrate_072 granted the read-only role, and SELECT on any relation the five publication extracts read that it lacked (migrate_202612181620 names each in its closing notice) |
| `pgdt_transform` | `dbt_runner`, `dbt_dev_runner` | `dbt/grants.yml` (migrate_079, 081) |
| `pgdt_service_ro` | none | the serve layer (migrate_016) |

Five login roles join no layer and hold their own grants by decision (`role_probes.DIRECT_HOLDERS`): `pgdt_engine` (0065, 0075), `pgdt_estimation` (0065), `pgdt_projection` (0083), `pgdt_migrator` and `postgres` (0064); `check_role_grants.py --container` fails on any other login role outside the table above, and names it. `pgdt_projection` also inherits `pgdt_read`, for its reads alone (`role_probes.DIRECT_READS`), and the checker fails it if it does not. A login of the table that a migration creates (`pgdt_ops_ro`, `pgdt_verify_ro`, and `pgdt_projection`'s read) is reported `SKIP`, not checked, on a database where the role does not exist yet (`role_probes.GATES`); every other member missing is a FAIL.

The row-level policies on the two row-secured tables (the run register and the
distribution register) name the layer role, and apply to its member. What a login role owns stays its
own (the tables `pgdt_platform` created in `public_data`, `raw_data` and `staging`).
So do its attributes (`default_transaction_read_only`, its connection limit, NOINHERIT
on `pgdt_ci_ro`). A grant whose grantor is the superuser or another login role, and a default privilege
of another creator, cannot be moved by `pgdt_migrator`. `db/migrate_082_layer_role_grants.sql`
moves them when the superuser runs it once (`DT_DB_SUPERUSER=1`, `psql -1 -v ON_ERROR_STOP=1 -f`);
Flyway's run of the same file lists what is left in a notice and does not stop.
`check_role_grants.py --container` reports any privilege a login role holds directly on a schema, relation, column or routine as a FAIL
("holds no direct privilege"). Grant a new privilege for these login roles to the layer role, never to the login role.

**What the roles stop, and what they do not.** They stop accidents: an agent
writing a table that is not its own, because the
session happened to hold the superuser. They do not stop a determined agent.
Every session runs as the same Windows user, so every agent can read every line of
`pgpass.conf`, and `docker exec … psql -U postgres` is still open to all of them.
IWA-78 proposes a hook that refuses the second in sessions that have a role.

**1. The psql client, once per host.** Command-line tools only: no server, no
pgAdmin, no Stack Builder.

```powershell
winget install --id PostgreSQL.PostgreSQL.16 --source winget `
  --override "--mode unattended --unattendedmodeui minimal --disable-components server,pgAdmin,stackbuilder"
[Environment]::SetEnvironmentVariable("Path",
  [Environment]::GetEnvironmentVariable("Path", "User") + ";C:\Program Files\PostgreSQL\16\bin", "User")
# in a new shell:
psql --version                       # psql (PostgreSQL) 16.x
Get-Service postgresql* -ErrorAction SilentlyContinue   # must list nothing: no second server
```

The `--disable-components` flags are the EDB installer's own. If
`Get-Service` lists a `postgresql-x64-16` service, the server was installed after
all: uninstall it and install again with the flags above.

**2. Passwords, once per role.** Apply `migrate_018` first. Set each password in
an interactive prompt, so it never passes through a command line, a chat or an
agent:

```powershell
docker exec -it "$PGDT_DB" psql -U postgres -d lab_database -c "\password pgdt_estimation"
docker exec -it "$PGDT_DB" psql -U postgres -d lab_database -c "\password pgdt_platform"
```

Then write them to `%APPDATA%\postgresql\pgpass.conf`, one line per role, in the
form `hostname:port:database:username:password`:

```
localhost:5432:lab_database:pgdt_estimation:<password>
localhost:5432:lab_database:pgdt_platform:<password>
```

The hostname must be the same text as in `DT_DSN` (`localhost`); libpq matches it
literally. libpq on Windows does not check the file's permissions, so restrict it
yourself:

```powershell
icacls "$env:APPDATA\postgresql\pgpass.conf" /inheritance:r /grant:r "${env:USERNAME}:(R,W)"
```

A password goes in this file and nowhere else: not in a DSN, not in a settings
file, not in the repository. `check_role_grants.py --agent` refuses a DSN that carries one.

**3. Each agent's `DT_DSN`.** In that agent's worktree, in
`.claude/settings.local.json`:

```json
{ "env": { "DT_DSN": "host=localhost port=5432 dbname=lab_database user=pgdt_estimation" } }
```

The platform engineer's uses `user=pgdt_platform`. There is no password here.
The file is ignored by git, through the repository's `.gitignore`;
`git check-ignore -v .claude/settings.local.json` shows the rule. A session reads
it when it starts, so start a new session afterwards.

The connection goes through Docker's published port, so the server sees it come
from the Docker network rather than loopback. `pg_hba.conf` then requires
scram-sha-256, which is why the password in `pgpass.conf` is actually used.

**4. The agent's own check.** In the agent's new session:

```bash
python governance/check_role_grants.py --agent
```

It confirms that `dt.db` uses the DSN, and that both routes (psycopg and psql)
connect as the role. It then tries the role's allowed and refused actions inside
`BEGIN … ROLLBACK`. For estimation: it reads the estimate and creates a table in
`exp_estimation`, and reads `validation` (decision 0003); it is refused writes to the
estimate. It stops without touching anything if `DT_DSN` is missing or carries a
password, or if there is no psql client. From the superuser side, the same
checker with `--container pgdt-db` instead of `--agent` checks the grants
themselves, and writes nothing.

**Undo.** Remove the `DT_DSN` entry, and the session is back on the superuser
route. Delete the `pgpass.conf` lines. To lock a role again:
`ALTER ROLE pgdt_estimation PASSWORD NULL;`.

### The read-only role (pgdt_ci_ro, migrate_072)

`db/migrate_072_ci_ro_role.sql` makes `pgdt_ci_ro`: LOGIN with no password in the file, SELECT on `canonical`, `grid`,
`lab_data`, `metadata` (four columns of `raw_ingestion`), `public_data` and `validation`, now and for tables added later,
no write anywhere, `default_transaction_read_only` on. It is the identity of the CI contracts job
and of an agent session that only reads. A session asks for it with `DT_DB_ROLE=pgdt_ci_ro`; `dt/db` then connects over the
DSN on the first line of the file the environment variable `PGDT_CI_RO_DSN_FILE` names, and over nothing else. It never falls back
to `DT_DSN` or to `docker exec`: an unset variable, a missing or empty file, a DSN with a password in it, a user other than
`pgdt_ci_ro` or a write opt-in (`ALLOW_DB_WRITE`, `DT_DB_SUPERUSER`) stops the process and says why.

Since migrate_078 the reads are held by the layer role `pgdt_read`, which `pgdt_ci_ro` joins with `INHERIT TRUE` (the role itself is
NOINHERIT, so it inherits only through that grant). The policies `p_run_pgdt_read_read` and `p_sub_pgdt_read_read` replace
`p_run_pgdt_ci_ro_read` and `p_sub_pgdt_ci_ro_read`. The login role keeps `default_transaction_read_only`, its connection limit and its
password. "Per-role database login" above has the layer roles.

The one-time steps, in this order:

1. **The migration is applied** on `pgdt-db`: 072 is Flyway's baseline for the warehouse, applied on the warehouse of record before
   Flyway took over ("Migrations through Flyway"). A database built from `db/` gets it with the rest. It refuses any other server,
   creates the role if it is missing (the CI job's role made by hand from the draft of [Zetrach-Solution/power-grid-dt-history#1756](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1756)
   is kept, with its password), and checks the result before it ends: if a check fails, nothing is applied.
2. **The project lead sets the password**, if the role has none yet, in an interactive prompt so it never passes through a
   command line, a chat or an agent: `docker exec -it "$PGDT_DB" psql -U postgres -d lab_database -c "\password pgdt_ci_ro"`.
   They write it to the pgpass file of each account that connects (`%APPDATA%\postgresql\pgpass.conf` on Windows,
   `~/.pgpass` with mode 600 on Linux): `localhost:5432:lab_database:pgdt_ci_ro:<password>`.
3. **The project lead writes the DSN file** for each such account, outside every git repository, readable by that account
   alone (`icacls <file> /inheritance:r /grant:r "${env:USERNAME}:(R)"`, or `chmod 600`): one line,
   `host=localhost port=5432 dbname=lab_database user=pgdt_ci_ro`, no password.
4. **Then CI and the agent sessions switch**: the contracts job and each agent session that only reads set
   `DT_DB_ROLE=pgdt_ci_ro` and `PGDT_CI_RO_DSN_FILE=<that file>` in their own environment, and drop `DT_DSN`.
   `PGDT_CI_RO_DSN_FILE` is an environment variable of the session, not a host setting: `dt/db` does not read the host env
   file. Check one session with
   `python -c "from dt.db import client; print(client.describe(), client.text('SELECT current_user'))"`: route `dsn`,
   role and `current_user` both `pgdt_ci_ro`. A session that writes keeps its own role.

**Undo.** Unset `DT_DB_ROLE` in the sessions (they are back on their earlier route), then the reversal in the header of
migrate_072, run by the Lead.

### The estimate's role (pgdt_engine, migrate_080)

`pgdt_engine` takes the read-only role's route and writes: a session asks for it with `DT_DB_ROLE=pgdt_engine`, and `dt/db` then
connects over the DSN on the first line of the file the environment variable `PGDT_ENGINE_DSN_FILE` names, and over nothing else,
with the same refusals (an unset variable, a missing or empty file, a DSN with a password, a user other than `pgdt_engine`;
`DT_DSN` and `docker exec` are never used). Its session is not read-only, and a write still needs `ALLOW_DB_WRITE=1`, as on every
route. Only `pgdt_pipeline`'s `estimate` task, and the same step run by hand, set it; every other task pins `DT_DB_ROLE` and
`PGDT_ENGINE_DSN_FILE` empty. What the role may read and write, and its one-time setup, are in "The pipeline", "The estimate's
login". The superuser is break-glass access for the estimate as for everything else.

### The nightly test identity (pgdt_verify_ro)

`pgdt_verify_ro` (migrate_202612241900, #1973) is the login of `pgdt_verify`'s dbt tests (#1482's target `verify_read`) on the
warehouse of record: read-only sessions, a member of `pgdt_read` alone, CONNECTION LIMIT 2, admitted over TCP by `record_hba.sh`'s
fifth line. **No person makes, types or sees its password.** `governance/host_tasks.py migrate`, the release step of `pgdt-svc`,
ends with `dt/db/logins.py`: after every target's Flyway steps passed, it makes the file the host setting
`PGDT_VERIFY_RO_PASSWORD_FILE` names (empty: `~/.config/pgdt/verify_ro/password`) once, at 0600 in a 0700 folder, and reuses it
after that; sets the password as `pgdt_migrator` with a SCRAM verifier computed on the client, on every release (a restored dump
carries no role password); and connects as the login to check that its session is read-only. It prints one line per login and
never the password. A file that is a symlink, another account's, or readable by group or other stops the step (exit 2), untouched.

Once, after the first release that applies the migration, the Lead runs `record admit-tcp-roles` as `pgdt-svc` (above, "Warehouse
of record on ESI"): until then the probe prints a warning naming that command, and the release still passes. If `ALTER ROLE` is
refused (exit 1, permission denied), the superuser runs, once, through the logged route:
`GRANT pgdt_verify_ro TO pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE`, and the release is run again. Never route the
password through the superuser, `docker exec`, an environment variable, Airflow or a GitHub secret.

Why not a product: PGDT has no secret store yet (docs/ARCHITECTURE.md, the Secrets row). HashiCorp Vault's or OpenBao's PostgreSQL
database secrets engine would need that store first, and systemd-creds stores a secret but does not make one or set it on a role.
`dt/db/logins.py`'s docstring gives the full search. When the store exists, its static-role rotation replaces `dt/db/logins.py`.

**Undo.** The reversal in migrate_202612241900's header, the login's entry in `dt/db/logins.py` and its line in `record_hba.sh`, in
one change; then delete the password file through `retention.py`.

## Migrations through Flyway

`db/flyway/migrate.py` is the one entry point to Flyway, for the warehouse and for pgdt_pub (decision 0064).

**A new migration's version is the UTC time it was written, to the minute, as one twelve-digit integer `YYYYMMDDHHMM`**:
`db/migrate_202612151630_<description>.sql`, `db/pub/migrate_pub_202612151630_<description>.sql`. Two branches never need to agree on
a number. No `T` and no inner `_`: the separator is a single `_`, and Flyway reads every version as integers. Flyway compares versions
numerically, so every timestamp sorts after the three-digit files written before the switch, which keep their names and checksums.
`outOfOrder` stays `false`, so if a release has already applied a later version by the time a branch merges, give that branch's
unapplied file the current time before merging. Otherwise Flyway reports it as `Ignored` and the release's `validate` stops.

**The normal route is the release step.** Each account migrates only the database it owns, as a step of its release, over
127.0.0.1; no CI runner reaches a database to migrate it. For the warehouse, as `pgdt-svc`, after the merge and the release tag:

```bash
~/pgdt/repo/.venv/bin/python -I ~/pgdt/repo/governance/host_tasks.py checkout --target clone --role svc --to <tag>
bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc     # installs the pinned Flyway (~/.local/bin/flyway) among the rest
~/pgdt/repo/.venv/bin/python -I ~/pgdt/repo/governance/host_tasks.py migrate
```

`migrate` runs `validate`, then `migrate`, then `info`, as `pgdt_migrator`, on each target the host declares, in this order:

| target | when | DSN file (host setting) | Flyway configuration |
|---|---|---|---|
| `warehouse` | always | `PGDT_MIGRATOR_DSN_FILE` (the operator's part of #552 makes the role and the file) | `db/flyway/warehouse.toml` |
| `pub` (pgdt_pub) | when the setting is set | `PGDT_PUB_MIGRATOR_DSN_FILE` (the operator's one-time pgdt_pub baseline makes the role and the file) | `db/flyway/pub.toml` |

It prints the target list first. Every declared target's DSN is read and checked before any target is migrated, so a wrong pub DSN
stops the step (exit 2) before the warehouse is touched. It calls `migrate.py` with `--release`, whose `validate` adds
`-ignoreMigrationPatterns=*:pending` (`release_flags` in `migrate.py`): the files the release is about to apply are pending, and
Flyway's `validate` counts a pending file as an error otherwise. Nothing else is admitted, on either target. It refuses a DSN that does
not connect to 127.0.0.1, and holds the database write lock (`dt/db/lock.py`: the file in `PGDT_STATE_DIR`, else in the host setting
`PGDT_DAG_STATE_DIR`, and the advisory lock on the database being migrated) from a target's first step to its last, then releases it
before the next target. A failed step stops the release with exit 1, naming its target (`failed: flyway <step> on <target> ...`, then
`the release's migration stopped at <target>; not run: ...`); no later target runs, and nothing retries it.

**The pub target before its baseline.** Set `PGDT_PUB_MIGRATOR_DSN_FILE` on a host only after that host's pgdt_pub has had the operator's
one-time handover and baseline: `db/flyway/handover_pub.sql` as the administrative role in one transaction, then
`migrate.py --target pub baseline` at `pub.toml`'s baseline, after reading the newest applied version in `metadata.schema_migrations`
again (below). That is a separate operator issue (kind/operator), which the Lead files for each live host once #832 is merged. Until then
the setting stays unset there, and the release step migrates the warehouse alone. Rehearse it first (below).

- **Reading `info`**: one row per version. `Success` is applied (the release log shows each with its date), `Pending` is a file above
  the newest applied version that `migrate` has not applied, and `Baseline` is the baseline row. On PostgreSQL a file that fails is
  rolled back with its history row in one transaction, so after a failed `migrate` it is still `Pending`.
- **A failed `validate`** means an applied file and its recorded checksum or name no longer agree, an applied version is missing
  from `db/`, or the history records a version newer than any file in the release. `migrate` was not run. Do not run `repair` from the release: find the commit that changed or removed the applied file
  (`git log -- db/<file>`) and revert it in a pull request (a change to the schema is a new migration), then release again.
  One exception: an unapplied file renumbered as above that a host had applied by hand under its old version (no release does).
  There the operator, not the release, deletes that one row from the target's `metadata.flyway_schema_history` (what `flyway repair`
  does), and the next release applies the new version, which a renumbered file must allow to run twice (`migrate_pub_202612222201`).

The operator calls the same file by hand:

```bash
PYTHONPATH=db/flyway python -c "import sys, migrate; sys.exit(migrate.main(sys.argv[1:]))" --target warehouse|pub info|validate|migrate|baseline
```

The module has no `__main__` guard (the entry-point hook admits no new runnable script), so the launcher calls `main`.

- `info` lists what Flyway knows of the target: the history table `metadata.flyway_schema_history`, and the pending files.
- `validate` checks the applied entries against the files and the file names (`validateMigrationNaming`), and changes nothing.
  Called by hand, without `--release`, it also reports each pending file as an error.
- `migrate` applies the pending files in version order, each in one transaction. It never runs out of order, and `clean` is disabled.
- `baseline` writes the baseline entry (072 for the warehouse, 011 for pgdt_pub) once. It is the operator's, by hand, and
  `baselineOnMigrate` is off: see `operator_478.md`.

The warehouse's baseline is 072 because that is the newest version `metadata.schema_migrations` records as applied on the warehouse of
record, read there on 2026-12-10. 073, 074 and 075 are in `db/` but not applied there, so they stay above the baseline: after `baseline`,
the first `migrate` applies them in order, and no `repair` is needed. Before running `baseline` on either target, read the newest applied
version in that database's `metadata.schema_migrations` again (still the table there: `migrate_077` and `migrate_pub_012`, which rename it
to `metadata.schema_migrations_before_flyway`, sit above the baselines); if it is no longer the baseline in `db/flyway/<target>.toml`, stop and
correct the file first.

The file reads the connection from the DSN file that a host setting names (`PGDT_MIGRATOR_DSN_FILE` for the warehouse,
`PGDT_PUB_MIGRATOR_DSN_FILE` for pgdt_pub; one line, user `pgdt_migrator`, no password: that is in the pgpass file). It stops before Flyway
starts when the setting is unset or its file is wrong, when the DSN does not name one TCP host, one port and a database, when the
warehouse is not the warehouse of record (its `system_identifier`, read over that DSN, is not dbt's pin), or when the publication database
is not `pgdt_pub`. It copies only the files above the baseline into a
temporary folder and points Flyway there, so `db/pub`, `db/rollback` and `db/rehearsal` are never read as warehouse migrations.
A migration runs in Flyway's one transaction: Squawk (`db/squawk.toml`) and the pre-commit hook `migration-not-in-a-transaction`
refuse transaction control, `CONCURRENTLY`, `ALTER SYSTEM` and psql meta-commands in every migration file a pull request adds, and
`tests/unit/test_flyway_config.py` refuses a statement only a superuser runs above the baseline. Flyway is the only route that applies a migration. 013 and 014 (the incident of 2026-07-28 and its reversal) are
below the warehouse's baseline, so Flyway is never handed them; contract C26 holds that. `db/pub/apply_pub.py` is the pgdt_pub library
the loaders share; it applies, lists and validates no migration. Flyway does not checksum pgdt_pub's files at or below its baseline
(pub_001 to pub_011): the restore drill compares their recorded sha256 with this repository ("The publication database backup", step 5). A file above the baseline is rehearsed by hand before
the release that carries it: on `pgdt-svc`, `restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --rehearse-handover` runs the
release's Flyway sequence on a restored copy (below).

**Admit `pgdt_migrator` and `pgdt_engine` in `pg_hba.conf` (#552, #807).** `record_hba.sh` wrote `pgdt-db`'s `pg_hba.conf` at the
record's first start, when it admitted only `dbt_runner` over TCP, so Flyway's connection as `pgdt_migrator` and the estimate's as
`pgdt_engine` are rejected. Both roles are admitted together, in one step. After `handover_warehouse.sql` and before the first Flyway
command, as `pgdt-svc`:

```bash
~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record admit-tcp-roles
```

It inserts each of `record_hba.sh`'s lines the file lacks, `host all pgdt_migrator all scram-sha-256` and `host all pgdt_engine all
scram-sha-256` (the scope of `dbt_runner`'s line), before `host all all all reject` in that order, runs `SELECT pg_reload_conf()`, and
reads the file back through `pg_hba_file_rules` with `record_check.sql`'s own rule; its statements take dt/db's logged superuser route
(`~/pgdt/logs/db_superuser.jsonl` unless `DT_AUDIT_LOG_DIR` or `PGDT_STATE_DIR` names another folder). A line for `pgdt_engine` before
migration 080 makes the role is valid and admits nothing. A second run changes nothing; a read-back that fails puts the old file back.
A record restored from now on has the lines from `record_hba.sh`. Undo: the docstring of `admit_tcp_roles` (`db/dev_database.py`). The
rehearsal below runs the same function on its copy, at the same point.

**Rehearse the handover.** Before #552 runs on the warehouse of record, rehearse it by hand on a pgBackRest restore, as `pgdt-svc`:
`python db/pub/restore_drill.py --pgbackrest pgdt-warehouse --container pgdt-db --rehearse-handover`. A physical restore keeps the
warehouse's `system_identifier`, so `handover_warehouse.sql` and the migrations' pins accept the copy; a pg_dump copy cannot rehearse
it. After the monthly drill's checks come back clean, the same run applies `handover_warehouse.sql` to the throwaway `pgdt_wh_drill`
in one transaction, admits `pgdt_migrator` and `pgdt_engine` in the copy's `pg_hba.conf` with `record admit-tcp-roles`'s own function, gives
`pgdt_migrator` a random password there only (never printed or put on a command line), then runs the
official Flyway image, pinned by digest in `restore_drill.py` (`FLYWAY_DIGEST`, the version of `install_user_env.sh`), inside the
copy's own network namespace against 127.0.0.1, with no network and no port: `info`, `baseline` at the toml's baseline, then the
release step's own sequence with its own flags (`release_flags`): `validate`, `migrate` (every file above it) and `info`; then a second
`migrate` that must apply nothing. The versions are Flyway's history, and `migrate` must apply exactly the files expected; the
warehouse's ledger view is not read. It prints what `pgdt_migrator` owns per schema, the versions applied and the
seconds per step. Any failure is a `FAIL:` line naming the step, and the copy is removed either way. The drill's timer never passes
the flag. Run #552 on production only after a clean rehearsal from the same checkout. The record was handed over on 2026-12-10, so a copy
restored today already holds Flyway's history: on such a copy the same command runs no `baseline` and checks that the history starts with
the one baseline row at the toml's baseline. It applies `handover_warehouse.sql` in one transaction and prints what moved per schema, then
applies it a second time, which must move nothing (#1608). It then rehearses the release's Flyway step (`validate`, `migrate`, `info`, a
second `migrate`), which must apply exactly the pending files. Run it before every release that carries migrations.

**Re-apply the handover.** `handover_warehouse.sql` is re-run on the record whenever a schema joins its list or a superuser-owned object
turns up in one of its schemas; a re-run moves only what a superuser still owns. This is the Lead's break-glass step (decision 0064), never a
pipeline's, and each re-run is a one-way door: it runs only after the Lead's approval of that re-run is recorded (a decision or an issue
comment). `digital_twin`'s place on the list extends decision 0064 and awaits that approval on #1608; the file stops if the schema holds
anything but its two views. Run it as `pgdt-svc` on ESI while no load, estimate or dbt run is in progress: (a) `python db/pub/restore_drill.py --pgbackrest
pgdt-warehouse --container pgdt-db --rehearse-handover`, which must end `clean`, its second apply moving nothing; (b) the file through dt/db's
logged superuser route, as for migrate_082 (`DT_DB_SUPERUSER=1`, `psql -1 -v ON_ERROR_STOP=1 -f db/flyway/handover_warehouse.sql`);
(c) read back, as `pgdt_ci_ro`, `SELECT c.oid::regclass, pg_get_userbyid(c.relowner) FROM pg_class c WHERE c.oid IN
('canonical.v_flow_canon'::regclass, 'digital_twin.v_latest_demand'::regclass, 'digital_twin.v_station_summary'::regclass)`: each is
`pgdt_migrator`'s.

**Rehearse pgdt_pub's handover.** Before the operator baselines pgdt_pub on a host, rehearse it there by hand, on the newest archive, as
the account that takes that host's pgdt_pub backups: `python db/pub/restore_drill.py --rehearse-handover`. After the publication
database's drill comes back whole, the same run applies `handover_pub.sql` to the throwaway `pgdt_pub_drill` in one transaction as the
administrative role, gives `pgdt_migrator` a random password there only, and runs the same pinned Flyway image in the copy's network
namespace, with `db/flyway/pub.toml` and the files above its baseline: `info`, `baseline`, the release's `validate`, `migrate` and `info`
with the release's flags, and a second `migrate` that must apply nothing: the versions are Flyway's history, which that `migrate` is
held to (#2011). The copy is a fresh server of the archive's image, so there is no `pg_hba.conf`
step. A failure is a `FAIL:` line naming the step, and the copy is removed either way. The drill's timer never passes the flag.

### The scenario write role (pub_scenario_w, migrate_pub_202612152201)

The API's scenario write path (decision 0081 point 6) stores each submitted run in `scenario.scenario_run` of pgdt_pub as the login role
`pub_scenario_w`: CONNECT, USAGE on the schema `scenario`, SELECT and INSERT on that one table, nothing else (`db/pub/grants.yml`).
Row-level security is enabled and forced. The role reads and inserts only the rows whose `organisation` is the transaction's setting
`pddt.organisation`, which `dt/api/store.py` (`ScenarioRuns`) sets with `set_config(..., true)` in each request's one transaction. A missing
setting matches no row. The store refuses a connection whose `current_user` is not `pub_scenario_w`. It holds at most
`SCENARIO_OPEN_RUNS_MAX` queued or running runs per organisation, counted under the organisation's transaction-scoped advisory lock.

The Lead's host steps, in this order:

1. **The database owner's two grants**, once per pgdt_pub that was handed over before `handover_pub.sql` gave them, as the superuser:
   `GRANT CREATE ON DATABASE pgdt_pub TO pub_owner; GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION;`.
   Without them the migration stops before it changes anything, and names them.
2. **The migration**: the release step's `migrate` ("Migrations through Flyway").
3. **The password**: `PUB_SCENARIO_W_PASSWORD` in `production.sops.env` (and `staging.sops.env`), set with `ALTER ROLE pub_scenario_w PASSWORD ...`
   over stdin, as for the other login roles. The API reads the role's DSN from `PGDT_PUB_DSN_SCENARIO`, which the staging and production API
   units build from it (`conf/deploy/host_tasks.yaml`); redeploy the API afterwards.
4. **The organisations in the live realms**: `GET /v1/scenarios/runs/{run_id}` takes the caller's organisation from the access token's
   `organization` claim (Keycloak Organizations), exactly one per token. `start --import-realm` does not change a realm that exists, so on each
   live realm (staging, production), in the admin console: Realm settings, turn Organizations on; Organizations, create each organisation and
   add its members; Clients, `pgdt-web` (and `pgdt-web-dev` on staging), Client scopes, add `organization` as Default. The realm files say the
   same for a new realm. Until then the route answers 403 (no organisation in the token) or 503 (no DSN): it fails closed.

The schema `scenario` is one of the publication database's backed-up schemas (`db/pub/archive_pub.py` `SCHEMAS`, which the restore check, the
restore drill and the restic profile and drill take too), so a restore brings back the table, its policies, its grants and its rows with the
migration Flyway's history records. A backup taken before the migration has no `scenario` to dump, and its table of contents is not asked for one.
The release snapshot holds the schema and leaves the table's rows out (`db/pub/make_snapshot.py` `EXCLUDED_DATA`).

### The scenario runner role (pub_scenario_runner, migrate_pub_202612152230)

The Airflow DAG `scenario_run` (decision 0081 point 3) claims and finishes the submitted runs as the login role `pub_scenario_runner`: CONNECT,
USAGE on `scenario`, SELECT on `scenario.scenario_run` and UPDATE of `status`, `updated_at`, `dag_run_id` and `error` only (`db/pub/grants.yml`).
Its two policies cover every organisation, since it runs every member's runs. `pddt_scenarios.job.PgRunStore` refuses a connection whose
`current_user` is not `pub_scenario_runner`.
It also reads `pub.station`, `pub.station_series` and `metadata.build_info` (USAGE on `pub` and `metadata`, migrate_pub_202612181611), for the base case of the resolved model version's published build (`pddt_scenarios.pub_source`).

The Lead's host steps, after the migration: set the role's password with `ALTER ROLE pub_scenario_runner PASSWORD ...` over stdin, as for the other
login roles. Then write its DSN as the first line of a file outside every repository, mode 600, on the Airflow account (`pgdt-svc`), and name
that file in the host setting `PGDT_PUB_DSN_RUNNER_FILE` (`conf/deploy/host.env.template`). The DAG passes the path into its tasks' environment;
its `serve` task (dbt, target `lake`) reads the DSN from the file into `DBT_ENV_SECRET_PUB_DSN_RUNNER` and appends the run's KPIs to
`scenario.scenario_result_kpi` while the run is still `running`, so the Airflow account also needs dbt's environment (`dbt/.venv`, with dbt-duckdb).
Each run is also an MLflow run in the experiment `scenario-engine` (`pddt_scenarios.tracking`), so the host setting `MLFLOW_TRACKING_URI` must
be set for Airflow ("MLflow on ESI"): a step refuses to start without it. A model version with no published build fails the run at its first area, and its row's
`error` names the model URI.

### The headroom of a build (tier 1 of scenario_run, decision 0081 point 7)

Once a build's record, roster and series are in pgdt_pub, trigger `scenario_run` by hand with the build's run id as `base_run` and no `run_id`:
`airflow dags trigger scenario_run --conf '{"base_run": "<run id>"}'`. Its one task, `base_case_headroom` (`dt.publish.base_case_headroom.main`),
reads the build's headroom inputs as `pub_scenario_runner` (migrate_pub_202612211300), plans them with the rule of `dt/publish/headroom.py`, and
appends them to the Iceberg table `scenario.base_case_headroom`, once per build: a second trigger of the same build fails and writes nothing. It
refuses, before it writes, a missing or malformed definition, a roster the rule disagrees with, a station with no value and no member reason, and
a map scale the rule refuses. The lake is the one store of the result: dbt's step 6 of the publication build serves it into `pub.station_headroom`,
`pub.headroom_load`, `pub.headroom_flags` and the map's two build definitions ("Building pub.key_number, ... with dbt", #1671).

### Record retention (pub_retention, migrate_pub_202612242100)

The daily DAG `pgdt_record_retention` (04:20 Asia/Tokyo, outside the warehouse writers' pool) enforces the project lead's ruling of 2026-12-24 on #1314
for the publication database's access log. Its one task, `pub_retention` (`dt.publish.retention.main`), runs as the login `pub_retention`,
which may read only the log's `entry_id` and `at` and delete its rows, nothing else (`db/pub/grants.yml`). It deletes the log's rows older
than the cutoff, in batches of at most 5,000 rows that each commit on their own. The period comes from the table's `retention` meta in
`dbt/models/published/metadata.yml`, and the cutoff is the database's `now()`, read once. The task logs one line
(`retention store=... rule=... cutoff=... rows=... batches=...`), and a second run touches nothing. A member's saved scenario runs are not touched:
the project lead's ruling of 2026-12-24 on #1988 keeps them and member accounts until members exist, then erases them on an event.
`docs/security/retention_schedule.md` lists what the rest of the ruling still needs.

The Lead's host steps, after the migration: set the role's password over stdin (`ALTER ROLE pub_retention PASSWORD ...`) until the
machine-login step makes it. Then write its DSN, with no password (the password goes in the Airflow account's pgpass file), as the first line of
a file outside every repository, mode 600, on `pgdt-svc`. Name that file in the host setting `PGDT_PUB_RETENTION_DSN_FILE`
(`conf/deploy/host.env.template`). With the setting unset, the task fails and names it. pgdt_pub's `pg_hba.conf` is the image's own and admits
a new login role over TCP with a password, as it does `pub_scenario_runner`.

## Things that cost someone an afternoon

- A single non-TEPCO area cannot be estimated alone. TEPCO is the calibration
  basis and must be computed first; `persist ... OKINAWA` fails on its own.
- Layer composition (z1 / z1s / z2) moves by a few stations between runs. That is
  known and tolerated. A level shift of a percent is not.
- Kyushu's January–March data physically sits in the FY2023 partition. Read
  through the view (`migrate_004`) and the year is right; read the physical table
  and it is not. The other traps in the data are in `docs/DATA_CONTRACT.md` §7.
- `docker compose down -v` used to delete the volume — 73 GB, slow to restore. The
  volume is `external: true` now (2026-10-08), so Compose cannot remove it, from this
  project or another. There is still no reason to use `-v` here.
- A git worktree has no `.venv`, no `.env` and only 1% of `data/`. All three are
  expected; `verify.py` (with `--handover`) says so explicitly rather than
  failing in three different confusing ways.
