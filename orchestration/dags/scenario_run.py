"""scenario_run: the one generic DAG of every scenario run (decision 0081 point 3). It runs one submitted run, triggered with its run id,
or the base case's headroom of one published build (tier 1, decision 0081 point 7), triggered with that build's run id as `base_run`.

**Which tier.** Exactly one of the params `run_id` and `base_run` is given; the first task, **tier** (a branch), refuses any other trigger and
picks the path. With `run_id` the steps below run. With `base_run` one task runs, **base_case_headroom**
(`dt.publish.base_case_headroom:main`): it reads the build's headroom inputs from the publication database as `pub_scenario_runner`, plans
them with `dt.publish.headroom`'s rule and writes them to the Iceberg table `scenario.base_case_headroom`, its outlet. A build already
written is refused, and the task fails. It is triggered by hand once a build is recorded (RUNBOOK.md, "The headroom of a build"); dbt's
step 6 then builds the served headroom tables from that table (stg_pub__headroom, #1671).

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
4. **kpi_snapshot** (after plan and run_area, trigger rule none_failed_min_one_success, so it runs when plan did and no area failed, and is
   skipped with the rest of the path when tier chose the other): prints the KPI table's snapshot that the run's last hourly snapshot names, or an empty
   line when no area wrote, as its last line of output.
5. **serve** (trigger rule none_failed_min_one_success, so a run whose areas were all skipped serves zero rows): `dbt build --select tag:scenario_lake
   --target lake` through `pgdt_pins.dbt_task`, which appends the run's KPIs, read at that snapshot, to `scenario.scenario_result_kpi` in
   the publication database (dbt/profiles.yml, target lake). It runs while the row is still `running`: the runner may append rows of a
   running run only, and a member reads the rows of a succeeded run only, so no member sees half a run. The run id and the snapshot reach
   dbt as environment variables; the runner's DSN is read from its file inside the task's shell, never written in the DAG.
6. **succeed** (trigger rule none_failed_min_one_success, so a spec with no station still succeeds): logs the run's summary metrics to its MLflow run,
   then the row becomes `succeeded`. Its outlets are the two Iceberg result tables, so an asset event means a whole run's results are
   written, and the run row.
7. **fail** (trigger rule one_failed, downstream of every step but areas): a row still `running` becomes `failed`. A step that raised has
   already marked the row with its error; this covers a task stopped at its time limit or by a lost worker, which records nothing itself,
   and kpi_snapshot and serve, which do not mark the row. A row succeed already marked `succeeded` is left as it is.
8. **maintain_lake** (after succeed, fail and base_case_headroom; Airflow's teardown of the run, with no setup, `as_teardown()`, trigger
   rule all_done_setup_success, so it runs after either tier whatever its outcome). Airflow leaves a teardown out of the run's state, so
   a failed step still fails the run: base_case_headroom, tier 1's one task, stays a leaf that decides it. It expires the Iceberg result tables' snapshots older than each table's own retention properties (`pddt_scenarios.lake.expire_snapshots`)
   and prints the count per table as JSON. It is not upstream of fail, so it never changes a run row, and it runs inside this DAG's one
   active run, so no other writer commits meanwhile. No row of a saved run is removed.

The area and the run id reach the command only as environment variables, quoted in it (`"$PGDT_SCENARIO_AREA"`): no value from the row or
the trigger is part of the shell source. The run id param must be a UUID (its JSON Schema pattern), and the job checks it again; so does
`base_run`, a published build's run id (`dt.publish.headroom.BASE_RUN`).

**Where things come from.** The run rows: the login role `pub_scenario_runner` (migrate_pub_202612152230), over the DSN in the file the
host setting `PGDT_PUB_DSN_RUNNER_FILE` names; the DAG passes the path, never the DSN, into each task's environment. The Iceberg catalogue:
PyIceberg's own configuration (`.pyiceberg.yaml`, or `PYICEBERG_CATALOG__...` in the scheduler's environment, which reaches the tasks).
MLflow: `MLFLOW_TRACKING_URI`, the host setting that orchestration/wsl/airflow_env.sh exports to Airflow and its tasks; a step refuses to
start without it. The base cases: the `BaseCaseSource` installed in the entry-point group `pddt.base_cases`, given the model version plan
resolved: the published build of that version in the publication database (`pddt_scenarios.pub_source`).

**The asset URIs.** `iceberg://scenario/<table>`: the Iceberg namespace and table, in whichever catalogue PyIceberg's configuration names. The
publication database's tables each step reads and writes are named by `pgdt_loaders.asset_name` and `asset_uri` (`pgdt_pub.<schema>.<table>`), so a
served result traces in Marquez through serve and the Iceberg tables to run_area and the published build it read.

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
import pgdt_loaders  # noqa: E402
from pgdt_pins import ENV as PINS_ENV  # noqa: E402
from pgdt_pins import LAKE_TARGET, OWNER, dbt_task, enable, paths  # noqa: E402
from pgdt_pins import PINNED as PINS_PINNED  # noqa: E402
from pgdt_pins import task as pinned_task  # noqa: E402

DAG_ID = "scenario_run"
JOB = "pddt_scenarios.job"
SKIPPED = 99  # pddt_scenarios.job.SKIPPED: an area with no station of the spec
MINUTES = {
    "tier": 2,
    "base_case_headroom": 30,
    "plan": 15,
    "areas": 2,
    "run_area": 60,
    "kpi_snapshot": 5,
    "serve": 15,
    "succeed": 5,
    "fail": 5,
    "maintain_lake": 10,
}
SERVE = "build --select tag:scenario_lake"  # dbt/dbt_project.yml var lake_target: the one command and tag dbt/macros/guards.sql admits on the lake target
KPI_SNAPSHOT_VAR = (
    "PGDT_SCENARIO_KPI_SNAPSHOT"  # dbt/dbt_project.yml var lake_target.kpi_snapshot_var
)
RUN_ID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
BASE_RUN_PATTERN = (
    "^[A-Za-z0-9_.-]{1,64}$"  # dt.publish.headroom.BASE_RUN, a published build's run id
)
HEADROOM = "dt.publish.base_case_headroom:main"

# The run id, the base run, the area and the DSN file's path, each a variable of the task's environment: pinned (the area empty but in
# run_area), and listed in WSLENV, so an inherited value is never used.
RUN_ID_VAR, BASE_RUN_VAR, AREA_VAR, DSN_FILE_VAR = (
    "PGDT_SCENARIO_RUN_ID",
    "PGDT_SCENARIO_BASE_RUN",
    "PGDT_SCENARIO_AREA",
    "PGDT_PUB_DSN_RUNNER_FILE",
)
DSN_FILE = paths.setting(DSN_FILE_VAR, required=False) or ""
PINNED = tuple(dict.fromkeys(PINS_PINNED + (RUN_ID_VAR, BASE_RUN_VAR, AREA_VAR, DSN_FILE_VAR)))
ENV = {
    **PINS_ENV,
    RUN_ID_VAR: "{{ params.run_id }}",  # a task's env is templated: Airflow renders the run's param into the variable, never into the command
    BASE_RUN_VAR: "{{ params.base_run }}",
    AREA_VAR: "",
    DSN_FILE_VAR: DSN_FILE,
    "WSLENV": ":".join(PINNED),
}
RUN_ID = f'--run-id "${RUN_ID_VAR}"'

# The result tables of pddt_scenarios.lake, as assets: iceberg://<namespace>/<table>. Tier 0 writes the first two, tier 1 the third.
OUTLETS = [
    Asset(name=f"scenario.{t}", uri=f"iceberg://scenario/{t}")
    for t in ("scenario_result_hourly", "scenario_result_kpi")
]
HEADROOM_OUTLETS = [
    Asset(name="scenario.base_case_headroom", uri="iceberg://scenario/base_case_headroom")
]


def tier_of(run_id, base_run):
    """The first task of the path a trigger asks for: plan for a scenario run, base_case_headroom for a published build. Exactly one of
    the two params is given; anything else raises."""
    if bool(run_id) == bool(base_run):
        raise ValueError(
            "give exactly one of the params run_id (a scenario run) and base_run (a published build)"
        )
    return "plan" if run_id else "base_case_headroom"


def step(name, args=RUN_ID, task_id=None, **kw):
    """The keyword arguments of one step of pddt_scenarios.job, `<name>_main`, for BashOperator (task `task_id`, else `name`), with the publication
    database's tables it reads and writes as its inlets and outlets (pgdt_loaders.SCRIPTS), each given only when it names a table."""
    run, task_id = f"{JOB}:{name}_main", task_id or name
    return {
        **pinned_task(task_id, run, MINUTES[task_id], args=args, env=ENV, **kw),
        **declared(run),
    }


def declared(run, inlets=(), outlets=()):
    """`inlets` and `outlets` of the task that runs `run` (a key of pgdt_loaders.SCRIPTS, else none), with the given assets after them; an empty
    list is left out."""
    lineage = pgdt_loaders.lineage(Asset, run) if run in pgdt_loaders.SCRIPTS else {}
    both = {
        "inlets": lineage.get("inlets", []) + list(inlets),
        "outlets": lineage.get("outlets", []) + list(outlets),
    }
    return {k: v for k, v in both.items() if v}


with DAG(
    dag_id=DAG_ID,
    description="Run one submitted scenario run (scenario.scenario_run) and write its results to Iceberg (decision 0081 point 3)",
    schedule=None,  # triggered, one run per submitted scenario run
    start_date=pendulum.datetime(2026, 12, 15, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,  # one writer of the result tables at a time
    params={
        "run_id": Param(
            None,
            type=["null", "string"],
            pattern=RUN_ID_PATTERN,
            title="run id",
            description="The run_id of the queued row of scenario.scenario_run to run (a UUID). Give this or base_run.",
        ),
        "base_run": Param(
            None,
            type=["null", "string"],
            pattern=BASE_RUN_PATTERN,
            title="base run",
            description="A published build's run_id (metadata.build_info) whose base case headroom to write to the lake (tier 1). Give this or run_id.",
        ),
    },
    default_args={"owner": OWNER},
    tags=["pgdt", "scenario"],
    doc_md=__doc__,
) as dag:

    @task.branch(task_id="tier", execution_timeout=datetime.timedelta(minutes=MINUTES["tier"]))
    def tier(params=None):
        """plan or base_case_headroom, from the run's params (Airflow passes them in by name). Imports nothing of the repository."""
        return tier_of((params or {}).get("run_id"), (params or {}).get("base_run"))

    chosen = tier()
    headroom = BashOperator(
        **pinned_task(
            "base_case_headroom",
            HEADROOM,
            MINUTES["base_case_headroom"],
            args=f'--base-run "${BASE_RUN_VAR}"',
            env=ENV,
        ),
        **declared(HEADROOM, outlets=HEADROOM_OUTLETS),
    )
    plan = BashOperator(**step("plan"))
    chosen >> plan
    chosen >> headroom

    @task(task_id="areas", execution_timeout=datetime.timedelta(minutes=MINUTES["areas"]))
    def areas(planned, run_id):
        """plan's last line of output, a JSON list of area names, as one environment per area for run_area. Parses JSON, nothing else."""
        return [{**ENV, RUN_ID_VAR: run_id, AREA_VAR: area} for area in json.loads(planned)]

    run_kw = step("run_area", args=f'{RUN_ID} --area "${AREA_VAR}"', skip=SKIPPED)
    del run_kw["env"]  # mapped: each area's environment comes from `areas`
    run_area = BashOperator.partial(**run_kw, max_active_tis_per_dagrun=1).expand(
        env=areas(plan.output, "{{ params.run_id }}")
    )

    # none_failed_min_one_success, not none_failed: when tier chose base_case_headroom, plan and every task after it are skipped, and
    # none_failed would run a task whose upstream tasks were all skipped
    AFTER_AREAS = "none_failed_min_one_success"
    kpi_snapshot = BashOperator(**step("kpi_snapshot"), trigger_rule=AFTER_AREAS)

    serve_kw = dbt_task("serve", SERVE, MINUTES["serve"], target=LAKE_TARGET)
    serve_env = serve_kw["env"]
    serve_kw["env"] = {
        **serve_env,
        RUN_ID_VAR: "{{ params.run_id }}",
        KPI_SNAPSHOT_VAR: "{{ ti.xcom_pull(task_ids='kpi_snapshot') or '' }}",  # rendered into the environment, never the command
        "WSLENV": ":".join((serve_env["WSLENV"], RUN_ID_VAR, KPI_SNAPSHOT_VAR)),
    }
    # serve reads the Iceberg results and appends the served ones in pgdt_pub (pgdt_loaders.SCRIPTS, keyed by its dbt command)
    serve = BashOperator(
        **serve_kw, trigger_rule=AFTER_AREAS, **declared(f"dbt {SERVE}", inlets=OUTLETS)
    )

    succeed_kw = step("succeed")
    succeed_kw["outlets"] = succeed_kw.get("outlets", []) + OUTLETS
    succeed = BashOperator(**succeed_kw, trigger_rule=AFTER_AREAS)
    fail = BashOperator(**step("fail"), trigger_rule="one_failed")

    [plan, run_area] >> kpi_snapshot
    kpi_snapshot >> serve >> succeed
    [plan, run_area, kpi_snapshot, serve, succeed] >> fail
    # a teardown with no setup: it runs once the tasks before it have ended, and Airflow leaves it out of the run's state, so a failed step
    # (base_case_headroom, tier 1's leaf with no fail task) still fails the run
    maintain_lake = BashOperator(
        **step("maintain", args="", task_id="maintain_lake")
    ).as_teardown()
    [succeed, fail, headroom] >> maintain_lake
    # the provider sends each task run, its code version and its assets to Marquez: the publication database's tables each step reads and writes
    # (pgdt_loaders.SCRIPTS: the run row, the published build, the served results) and the Iceberg results; no step reads or writes the warehouse
    enable(dag)
