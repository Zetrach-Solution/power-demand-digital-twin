"""pgdt_dbt: PGDT's dbt project, by hand (IWA-123), and after each load Airflow runs for what reads the loaded tables (issue #743).

**The prod target.** Every dbt command of this DAG runs with `--target prod`, so it builds the schema `dbt_prod`, the one production
objects read (`public_data.input_coverage` is a view over `dbt_prod.input_coverage`, migrate_062). It is the only caller that builds that target:
`dbt/macros/guards.sql` refuses prod unless AIRFLOW_CTX_DAG_ID, which Airflow sets for each task, is this DAG's id, or pgdt_verify's for a
read-only `dbt test`. An agent's manual run takes the profile's default target, dev, and builds `dbt_dev` (dbt/profiles.yml).

Three tasks. The two after dbt_build both depend on it and not on each other, and a red dbt_build skips both:

1. **dbt_build**: `dbt deps` (the locked packages, `dbt/package-lock.yml`, which the build needs), then
   `dbt build` in `dbt/`: the models, then their tests, only while the development database lock is FREE
   (a gate, a migration or a writer outside Airflow that holds it makes the task red). A run started by a
   load selects what reads the loaded sources, pgdt_loaders.dbt_selection(): `source:<name>+` for each dbt
   source of DBT_FEEDS (the FIT area table among them, so the model fit_pv_installed_capacity and its reconciliation
   with the FY2024 seed; and the flow input, so the model input_coverage, a materialized view that dbt
   refreshes in place and never replaces, so the view `public_data.input_coverage` over it survives). The
   models write the `dbt_prod` schema and nothing else. There is no proof task after it: every hand-built
   table a model was compared with is a view over that model now (the last, canonical.substation_pv, since
   migrate_070). It runs in the Airflow pool of the loaders (pgdt_pins.POOL), so it never starts while a
   loader writes.
2. **confirm_fresh**: `dt/ingest/coverage_refresh.py --check`: red unless the coverage is fresh now.
3. **source_freshness**: `dbt source freshness`, through the same helper and in the same pool as dbt_build, over every source
   with a `freshness` block (the rule is in dbt/models/sources_inputs.yml; #493, slice 3). It reports pass, warn or error for each source:
   a warn leaves the task green, and an error makes it red (dbt's own exit code). It is a sibling of confirm_fresh, so a late
   source never hides the coverage check.

**Scheduled on the loaders' assets, not a clock** (decision 0049, slice 7; issue #743). The public-data
loaders run as Airflow DAGs, `pgdt_load_<family>` (orchestration/pgdt_loaders.py), and each loader task
declares the tables it writes as asset outlets. This DAG's schedule is any update of a table a dbt source
reads (pgdt_loaders.DBT_FEEDS: public_data.flow_measured, the census and climate mesh tables and
public_data.fit_area_pv), so a
green load starts a build; events that arrive while a run is queued or running start one more run after it
(max_active_runs 1). A run's kind is read from `AIRFLOW_CTX_DAG_RUN_ID`, which Airflow gives every task:
only `manual__...` is manual and builds the whole project; any other value, an asset-triggered run or an
unknown one, builds the selection, so a run never builds the whole project by surprise. A load run by hand,
outside Airflow, records no asset event: `public_data.input_coverage` is then stale (the generator's `--check` and
the freshness check say so) until a manual run of this DAG. Two dbt runs at once can exceed dbt_runner's
connection limit; the pool keeps this DAG's builds one at a time.

**Its own environment.** dbt is not in `requirements_lock.txt` (dbt-adapters needs protobuf<7, the
engine's lock has protobuf 7). It has its own uv project, `dbt/pyproject.toml` + `dbt/uv.lock`,
built with `cd dbt && uv sync --frozen`, and the dbt tasks call that venv's `dbt`, never the
engine's Python, through `dbt_task` of orchestration/pgdt_pins.py, the one way a DAG runs dbt; `confirm_fresh`
runs the engine's Linux Python, which reads pgdt-db through dt/db as the default read-only role
(DT_DB_CONTAINER pinned to it). Like pgdt_verify, no task runs through Windows interop (decision 0009).

**Where it writes.** The connection is DBT_PORT (default 15432, the warehouse of record's port, dbt's `pinned_port`) and DBT_DBNAME
(lab_database), each overridable from the scheduler's environment; DBT_HOST defaults to 127.0.0.1. The prod target logs in as
dbt_runner, which dbt/profiles.yml names.
None of them is a secret. Before any model, `dbt/macros/guards.sql` refuses any server but the warehouse of record, a
schema other than the target's own (`dbt_prod` here), and a non-local host. DT_DSN and ALLOW_DB_WRITE are pinned empty so
neither arrives from whoever started Airflow (the same pins as pgdt_verify).

**The password** is read by the task itself, at run time, from a file by path (the host setting
`PGDT_DBT_PASSWORD_FILE` of dt/paths.py, from the environment or the host env file: a file outside the
repository; unset, the tasks refuse). It is never taken from the scheduler's environment
(DBT_ENV_SECRET_PASSWORD is pinned empty, so an inherited value cannot be used), never an argument of any
command, never printed, and never in the task's logged command, which holds only the path. A missing,
unreadable or empty file stops the task before dbt starts (fail closed). Reading a file on a Windows drive is not
running Windows code through interop (decision 0009 is about programs). The state folder the lock is read
in is the host setting `PGDT_DAG_STATE_DIR`, the one orchestration/pgdt_pins.py pins; unset, the tasks refuse.

**How a task is judged.** By its exit code alone: 0 succeeds, anything else fails.
"""

import datetime
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset, AssetAny

# The host settings (dt/paths.py) and the one way a DAG runs dbt, dbt_task, live in orchestration/pgdt_pins.py; the loaders' assets are declared in
# orchestration/pgdt_loaders.py: neither is a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402

# Under this DAG's own names, which its tests read: the task environment, the password file and its reader, the refusal and the target.
from pgdt_pins import DBT_ENV as ENV  # noqa: E402
from pgdt_pins import DBT_PASSWORD_FILE as PASSWORD_FILE  # noqa: E402,F401
from pgdt_pins import DBT_READ_PASSWORD as READ_PASSWORD  # noqa: E402,F401
from pgdt_pins import DBT_REFUSED as REFUSED  # noqa: E402
from pgdt_pins import DBT_TARGET as TARGET  # noqa: E402,F401
from pgdt_pins import DBT_UNSET as UNSET  # noqa: E402
from pgdt_pins import OWNER, PYTHON, REPO, STATE_DIR, dbt_task, enable, read_secret_file  # noqa: E402,F401

# The schedule: an update of any table a dbt source reads, recorded by a loader task's outlet (the docstring's "Scheduled on the loaders' assets").
FEEDS = [
    Asset(name=pgdt_loaders.asset_name(t), uri=pgdt_loaders.asset_uri(t))
    for t in pgdt_loaders.DBT_FEEDS
]
AFTER_LOAD = (
    pgdt_loaders.dbt_selection()
)  # what a run a load started builds: every node downstream of each dbt source a loader feeds
COVERAGE_CHECK = "dt/ingest/coverage_refresh.py --check"  # exit 0 fresh, 1 stale, 2 cannot be judged (its FRESH, STALE, UNREADABLE)


def engine_step(task_id, body, minutes):
    """A command of the engine's Linux Python from the checkout's root (the dt/db route to pgdt-db)."""
    if REFUSED:
        command = f'echo "refusing to run: {REFUSED}. Tasks run in the Linux clone and its .venv, never through interop (decision 0009)" >&2; exit 1'
    elif UNSET:
        command = (
            f'echo "refusing to run: the host setting {" and ".join(UNSET)} is not set, in the environment or in the '
            f'host env file (conf/deploy/host.env.template)" >&2; exit 1'
        )
    else:
        command = (
            f'cd "{REPO}" || exit 1; '
            f'if [ ! -x "{PYTHON}" ]; then echo "no Linux project environment at {PYTHON}" >&2; exit 1; fi; '
            f'export PGDT_STATE_DIR="{STATE_DIR}"; '  # the state folder every DAG pins (orchestration/pgdt_pins.py)
            f"{body}"
        )
    return BashOperator(
        task_id=task_id,
        bash_command=command,
        env=ENV,
        append_env=True,
        skip_on_exit_code=None,
        execution_timeout=datetime.timedelta(minutes=minutes),
    )


with DAG(
    dag_id="pgdt_dbt",
    description="dbt build into dbt_prod (the prod target), models and their tests, then source freshness: the whole project by hand, and what reads the loaded sources after each load Airflow runs (IWA-123, #743)",
    schedule=AssetAny(*FEEDS),
    start_date=pendulum.datetime(2026, 11, 28, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "dbt"],
    doc_md=__doc__,
) as dag:
    build = BashOperator(
        **dbt_task("dbt_build", "build", 20, scheduled=f"build --select {AFTER_LOAD}")
    )
    confirm = engine_step("confirm_fresh", f'"{PYTHON}" {COVERAGE_CHECK}', 5)
    freshness = BashOperator(**dbt_task("source_freshness", "source freshness", 10))
    build >> confirm
    build >> freshness
    # the provider sends this DAG's task runs, each with its code version, to Marquez: the parent of a dbt run's own events
    enable(dag)
