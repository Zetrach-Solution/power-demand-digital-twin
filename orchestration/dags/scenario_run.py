"""scenario_run: the one generic DAG of every scenario run (decision 0081 point 3). It runs one submitted run, triggered with its run id.

A member submits a scenario spec through the API, which validates it and stores it as a `queued` row of `scenario.scenario_run` in the
publication database (migrate_pub_202612152201). A run of this DAG takes that row's `run_id` as its one param and runs the steps of
`pddt_scenarios.job` (packages/scenario-engine), each a task of the checkout's code built with `pgdt_pins.task`:

1. **plan**: claims the row (`queued` becomes `running`; any other status is refused, and the task fails), registers its spec as a
   scenario version in Iceberg, resolves its base case's alias once and starts the run's MLflow run with that resolution
   (`pddt_scenarios.tracking`), and prints the sorted areas of its stations as a JSON list, its last line of output, which Airflow keeps.
2. **areas**: a TaskFlow task that only parses that JSON into one environment per area (the pinned environment, the run id and the area).
   It imports nothing of the repository.
3. **run_area**, mapped over those environments (Airflow's dynamic task mapping): runs the engine at each station of its area, on the
   model version plan resolved, writes the area's deltas to Iceberg under the row's run id and logs the snapshot to the MLflow run. An area
   with no station exits 99 and is skipped. One area at a time
   (`max_active_tis_per_dagrun=1`), and one run of this DAG at a time (`max_active_runs=1`): `lake`'s read-before-write checks let two
   writers at once both pass, and concurrent appends to one Iceberg table are not tested yet.
4. **kpi_snapshot** (trigger rule none_failed): prints the KPI table's snapshot that the run's last hourly snapshot names, or an empty
   line when no area wrote, as its last line of output.
5. **serve** (trigger rule none_failed, so a run whose areas were all skipped serves zero rows): `dbt build --select tag:scenario_lake
   --target lake` through `pgdt_pins.dbt_task`, which appends the run's KPIs, read at that snapshot, to `scenario.scenario_result_kpi` in
   the publication database (dbt/profiles.yml, target lake). It runs while the row is still `running`: the runner may append rows of a
   running run only, and a member reads the rows of a succeeded run only, so no member sees half a run. The run id and the snapshot reach
   dbt as environment variables; the runner's DSN is read from its file inside the task's shell, never written in the DAG.
6. **succeed** (trigger rule none_failed, so a spec with no station still succeeds): logs the run's summary metrics to its MLflow run,
   then the row becomes `succeeded`. Its outlets are the two result tables, so an asset event means a whole run's results are written.
7. **fail** (trigger rule one_failed, downstream of every step but areas): a row still `running` becomes `failed`. A step that raised has
   already marked the row with its error; this covers a task stopped at its time limit or by a lost worker, which records nothing itself,
   and kpi_snapshot and serve, which do not mark the row. A row succeed already marked `succeeded` is left as it is.

The area and the run id reach the command only as environment variables, quoted in it (`"$PGDT_SCENARIO_AREA"`): no value from the row or
the trigger is part of the shell source. The run id param must be a UUID (its JSON Schema pattern), and the job checks it again.

**Where things come from.** The run rows: the login role `pub_scenario_runner` (migrate_pub_202612152230), over the DSN in the file the
host setting `PGDT_PUB_DSN_RUNNER_FILE` names; the DAG passes the path, never the DSN, into each task's environment. The Iceberg catalogue:
PyIceberg's own configuration (`.pyiceberg.yaml`, or `PYICEBERG_CATALOG__...` in the scheduler's environment, which reaches the tasks).
MLflow: `MLFLOW_TRACKING_URI`, the host setting that orchestration/wsl/airflow_env.sh exports to Airflow and its tasks; a step refuses to
start without it. The base cases: the `BaseCaseSource` installed in the entry-point group `pddt.base_cases`, given the model version plan
resolved: the published build of that version in the publication database (`pddt_scenarios.pub_source`).

**The asset URIs.** `iceberg://scenario/<table>`: the Iceberg namespace and table, in whichever catalogue PyIceberg's configuration names.

**How it runs.** In Ubuntu, in the Linux clone and its `.venv`, whose `-e .` install holds `pddt_scenarios` (orchestration/wsl/install_linux_env.sh),
never through WSL interop (decision 0009). Each task is judged by its exit code alone.
"""

import datetime
import json
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset, Param, task

# The pins (checkout, Linux environment, the pinned variables, the task helper) are shared with the other DAGs and live in
# orchestration/pgdt_pins.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pgdt_pins import ENV as PINS_ENV  # noqa: E402
from pgdt_pins import LAKE_TARGET, OWNER, dbt_task, enable, paths  # noqa: E402
from pgdt_pins import PINNED as PINS_PINNED  # noqa: E402
from pgdt_pins import task as pinned_task  # noqa: E402

DAG_ID = "scenario_run"
JOB = "pddt_scenarios.job"
SKIPPED = 99  # pddt_scenarios.job.SKIPPED: an area with no station of the spec
MINUTES = {
    "plan": 15,
    "areas": 2,
    "run_area": 60,
    "kpi_snapshot": 5,
    "serve": 15,
    "succeed": 5,
    "fail": 5,
}
SERVE = "build --select tag:scenario_lake"  # dbt/dbt_project.yml var lake_target: the one command and tag dbt/macros/guards.sql admits on the lake target
KPI_SNAPSHOT_VAR = (
    "PGDT_SCENARIO_KPI_SNAPSHOT"  # dbt/dbt_project.yml var lake_target.kpi_snapshot_var
)
RUN_ID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

# The run id, the area and the DSN file's path, each a variable of the task's environment: pinned (the area empty but in run_area), and
# listed in WSLENV, so an inherited value is never used.
RUN_ID_VAR, AREA_VAR, DSN_FILE_VAR = (
    "PGDT_SCENARIO_RUN_ID",
    "PGDT_SCENARIO_AREA",
    "PGDT_PUB_DSN_RUNNER_FILE",
)
DSN_FILE = paths.setting(DSN_FILE_VAR, required=False) or ""
PINNED = tuple(dict.fromkeys(PINS_PINNED + (RUN_ID_VAR, AREA_VAR, DSN_FILE_VAR)))
ENV = {
    **PINS_ENV,
    RUN_ID_VAR: "{{ params.run_id }}",  # a task's env is templated: Airflow renders the run's param into the variable, never into the command
    AREA_VAR: "",
    DSN_FILE_VAR: DSN_FILE,
    "WSLENV": ":".join(PINNED),
}
RUN_ID = f'--run-id "${RUN_ID_VAR}"'

# The two result tables of pddt_scenarios.lake, as assets: iceberg://<namespace>/<table>.
OUTLETS = [
    Asset(name=f"scenario.{t}", uri=f"iceberg://scenario/{t}")
    for t in ("scenario_result_hourly", "scenario_result_kpi")
]


def step(name, args=RUN_ID, **kw):
    """The keyword arguments of one step of pddt_scenarios.job, `<name>_main`, for BashOperator."""
    return pinned_task(name, f"{JOB}:{name}_main", MINUTES[name], args=args, env=ENV, **kw)


with DAG(
    dag_id=DAG_ID,
    description="Run one submitted scenario run (scenario.scenario_run) and write its results to Iceberg (decision 0081 point 3)",
    schedule=None,  # triggered, one run per submitted scenario run
    start_date=pendulum.datetime(2026, 12, 15, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,  # one writer of the result tables at a time
    params={
        "run_id": Param(
            type="string",
            pattern=RUN_ID_PATTERN,
            title="run id",
            description="The run_id of the queued row of scenario.scenario_run to run (a UUID).",
        )
    },
    default_args={"owner": OWNER},
    tags=["pgdt", "scenario"],
    doc_md=__doc__,
) as dag:
    plan = BashOperator(**step("plan"))

    @task(task_id="areas", execution_timeout=datetime.timedelta(minutes=MINUTES["areas"]))
    def areas(planned, run_id):
        """plan's last line of output, a JSON list of area names, as one environment per area for run_area. Parses JSON, nothing else."""
        return [{**ENV, RUN_ID_VAR: run_id, AREA_VAR: area} for area in json.loads(planned)]

    run_kw = step("run_area", args=f'{RUN_ID} --area "${AREA_VAR}"', skip=SKIPPED)
    del run_kw["env"]  # mapped: each area's environment comes from `areas`
    run_area = BashOperator.partial(**run_kw, max_active_tis_per_dagrun=1).expand(
        env=areas(plan.output, "{{ params.run_id }}")
    )

    kpi_snapshot = BashOperator(**step("kpi_snapshot"), trigger_rule="none_failed")

    serve_kw = dbt_task("serve", SERVE, MINUTES["serve"], target=LAKE_TARGET)
    serve_env = serve_kw["env"]
    serve_kw["env"] = {
        **serve_env,
        RUN_ID_VAR: "{{ params.run_id }}",
        KPI_SNAPSHOT_VAR: "{{ ti.xcom_pull(task_ids='kpi_snapshot') or '' }}",  # rendered into the environment, never the command
        "WSLENV": ":".join((serve_env["WSLENV"], RUN_ID_VAR, KPI_SNAPSHOT_VAR)),
    }
    serve = BashOperator(**serve_kw, trigger_rule="none_failed")

    succeed = BashOperator(**step("succeed"), trigger_rule="none_failed", outlets=OUTLETS)
    fail = BashOperator(**step("fail"), trigger_rule="one_failed")

    run_area >> kpi_snapshot >> serve >> succeed
    [plan, run_area, kpi_snapshot, serve, succeed] >> fail
    # the provider sends each task run, the result tables and its code version to Marquez; no step reads or writes the warehouse
    enable(dag)
