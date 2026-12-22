# orchestration/

Airflow DAGs for PGDT, the scripts that run Airflow, and the research lane's local
MLflow tracking server (decision 0019 phase 0). The DAGs run on
ESI, in the Airflow of the data platform account `pgdt-svc` (RUNBOOK, "The data
platform on ESI"), the one data scheduler (decision 0070). Owned by the platform engineer (decision 0007, point 5). How to operate
Airflow: `docs/runbook/airflow_wsl.md`. How to register a research-lane candidate:
`docs/runbook/research_lane.md`.

```
dags/                  the DAGs Airflow loads, its DAG bundle (a LocalDagBundle, airflow_env.sh; the deploy moves the clone)
  pgdt_verify.py         contracts (the runner's and dbt's tests of them), golden --check, verify.py; read-only, daily at 05:00 Tokyo time
  pgdt_dbt.py            PGDT's dbt project, the prod target: build into dbt_prod with the models' tests; the whole project by hand, and what reads
                         the loaded sources whenever a loader DAG updates a table a dbt source reads (its schedule is those assets, no clock)
  pgdt_load_<family>.py  one per source family (flow, jepx, holidays, fit_area, fit_facilities, meti, mesh, msm, registers): the family's
                         public-data loaders, each declaring the tables it writes as asset outlets; daily at 15:00 Tokyo time, loading
                         on the days the catalogue's cadence names (metadata.table_catalog, through dt/ingest/cadence.py), and by hand
  pgdt_pipeline.py       the production pipeline of RUNBOOK.md in one run: the estimate (a param, skipped by default), canonical,
                         capture, a run of pgdt_dbt, blind validation, published figures, claims accounts, contracts; daily at
                         07:00 Tokyo time, and by hand for a run that replaces the estimate
  estimate_run.py        one shadow run of a registered model version (decision 0081 point 3), triggered with its Params: plan, score_area
                         mapped over the areas (the version's image by digest, DockerOperator), record or fail; its output only MLflow holds
  scenario_run.py        one submitted scenario run (decision 0081 point 3), triggered with its run id: plan, run_area mapped over the areas,
                         kpi_snapshot, serve (dbt build --target lake: the KPIs into pgdt_pub), succeed or fail (pddt_scenarios.job);
                         writes the results to Iceberg, its two result tables the asset outlets
airflow_conf/
  pgdt_airflow_db.py     the connection to Airflow's metadata database (PostgreSQL, the container pgdt_airflow_db of
                         docker-compose.yml), from the host settings; Airflow runs it for its URL (airflow_env.sh)
pgdt_loaders.py        the loader DAGs' one declaration: each family, its loaders, the tables they write (the asset names), the tables
                         that start pgdt_dbt, the pool they share, and the inventory of the writers that are not run, with why; not a DAG file
freshness_published.yaml the by-hand record of the utilities' pages, read by dbt/catalogue_facts.py (load_published); the year
                         each page lists is in the dbt catalogue, dbt/models/sources.yml. Loaded beside published is
                         pgdt_check_results on GET /v1/checks; the load's age is pgdt_verify's daily source freshness
archive/               finished change notes (the SQLite lock timeout, retired when the metadata moved to PostgreSQL)
(the heartbeat DAG `pgdt_heartbeat` and the team-health, retention and role-waker tools live in the agents' operating space,
 the private repository pgdt-ops, `$PGDT_OPS/orchestration/`)
wsl/                   running Airflow, and the MLflow tracking server, in WSL2
                         Ubuntu-24.04 on this host
  airflow_env.sh         the environment every Airflow command uses (source it)
  install_airflow.sh     install Airflow into ~/airflow-pgdt, pinned by the official constraints
  install_linux_env.sh   the Linux clone (~/pgdt/repo) and its .venv, from requirements_lock.txt;
                         --env, the environments alone: the deploy's move of the clone runs it
  start_airflow.sh       start in the foreground; checks every listener is on loopback
  status_airflow.sh      is it running, and is every listener local
  stop_airflow.sh        stop it from any window
  check_listeners.sh     the loopback check the two above run
  mlflow_env.sh           the environment every MLflow command uses (source it)
  start_mlflow.sh         start the tracking server in the foreground; loopback-checked
  status_mlflow.sh        is it running, and is its listener local
  stop_mlflow.sh          stop it from any window
  check_mlflow_listener.sh  the loopback check the two above run
                         (the five MLflow scripts retire once the platform's MLflow on ESI, RUNBOOK "MLflow on ESI",
                          has served the research lane for a week)
```

Airflow runs from the Linux clone, and its tasks run the clone's Linux `.venv`. They
never call the Windows Python through interop.

**The rule for a DAG here: it calls the repository's code, it does not replace it.** Each
task runs a command from the repository and is judged by its exit code. The logic stays
in the package, where the contracts and the unit tests see it, so it works the same by
hand and under Airflow.

## Adding a task

New production work is a task here, a dbt model (`dbt/README.md`, "Adding a model or a
source", which `pgdt_dbt` then builds with no task of its own) or a page through the API,
never a new script: the entry-point hook (`no-new-entry-point` in
`.pre-commit-config.yaml`) stops a new `__main__`. Write the work as a function in
the package, `def main(): ... return 0`, reading any arguments with argparse, then add one
line to the DAG it belongs to, inside its `with DAG(...)`:

```python
from pgdt_pins import task   # beside the DAG file's other pgdt_pins imports

station_peaks = BashOperator(**task("station_peaks", "dt.publish.station_peaks:main", 15, args="--fy 2024"))
contracts >> station_peaks   # after the contracts: a red task skips it, and the red run opens an issue (decision 0086)
```

`task` (`orchestration/pgdt_pins.py`) imports the function and calls it, from the Linux
clone's root in its `.venv`, with `args` in `sys.argv[1:]` and its return value as the exit
code; a module that is already an entry point is named without the function,
`"dt.db.lock"`, and run with `python -m`. It refuses a path to a script and a task without
a time limit, and pins the environment every DAG pins (`ENV`; pass the DAG's own `env=`
where it adds to them, `skip=99` where an exit code means skipped). Lineage goes beside it: the
warehouse tables the code reads and writes, as Airflow assets named by `pgdt_loaders.asset_name` and `asset_uri`,
`BashOperator(**task(...), **pgdt_loaders.lineage(Asset, "<its key in pgdt_loaders.SCRIPTS>"))`, and the DAG
calls `pgdt_pins.enable(dag)`.

`tests/unit/test_dag_files.py` holds every task of every DAG to the same conventions: it is
built inside its DAG, has a time limit, the owner `pgdt_pins.OWNER` (each DAG's
`default_args`), the pinned environment and an explicit exit-code judgement, and runs a
module, a function, a dbt command or a shell body, never a Python script by path. The tasks
that predate this are listed there, with what each misses; the list only shrinks.
