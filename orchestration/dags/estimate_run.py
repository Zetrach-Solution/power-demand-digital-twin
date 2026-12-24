"""estimate_run: the one generic batch inference DAG (decision 0081 point 3). It runs a registered model version's image by digest, area by
area, as one tracked shadow run whose output only MLflow holds (decision 0080 point 2, decision 0082 point 2, the glossary's "shadow run").

It runs on whichever comes first (AssetOrTimeSchedule): the asset `estimates.estimated_demand`, the outlet of pgdt_pipeline's
`estimate` task (Airflow's data-aware scheduling), so the challenger shadows the champion on the champion's trigger (a skipped estimate
emits no event); or the clock CADENCE, 21:00 Tokyo time, after the loaders' 15:00 clock and the dbt builds they start, so a newly
registered `@challenger` or new inputs are shadowed within a day. Either runs with the Params' defaults, and plan's `"due": false` ends
it green when there is nothing new to shadow (step 2). A run may also be triggered by hand with five Params: `model` (a key of MODELS), `alias` (`challenger` by default, or `champion`), `areas` (the areas to
score, all ten by default), `kpi_run` (the evaluation run whose KPIs the run records; empty: the version's newest) and `fiscal_year` (the
year to score; null: the newest in which every rows-required input covers every requested area, which plan resolves once and passes to every area).

**How it runs.**

1. **plan**: `dt.registry.estimate_job:plan_main`, the checkout's code (pgdt_pins.task), as the engine's login `pgdt_engine`
   (`DT_DB_ROLE` and `PGDT_ENGINE_DSN_FILE` on its own command line; it refuses when that host setting is unset): resolves `<model>@<alias>` once, exports the inputs
   to the scratch folder `<state>/estimate_run/current/inputs`, opens the MLflow run tagged `estimate_outputs=pending` and prints a JSON
   object, its last line of output, which Airflow keeps: `run_id`, `model_uri`, `model_version`, `image_digest`, `areas`, `fiscal_year`.
   A run the clock or the asset started (a run id not `manual__...`) of `@challenger` scores the evaluation set's year, and prints
   `"due": false` with a `reason` and no run when there is nothing new to shadow (estimate_job's docstring). Its asset inlets are
   the contracted engine input models it exports (pgdt_loaders.engine_inputs, from dbt's YAML), so the MLflow run's `openlineage_run_id`
   leads in Marquez to those inputs and to the clone's commit.
2. **due**: a TaskFlow short circuit (`@task.short_circuit`) that only parses plan's JSON: `"due": false` skips every task after it
   (`ignore_downstream_trigger_rules`, so fail and close_skipped too) and the DAG run is a success; a line without `due` goes on.
3. **areas**: a TaskFlow task that only parses that JSON into one set of DockerOperator arguments per area: the image, the model's
   repository (MODELS, never read from MLflow) at the digest plan read, refused unless it is `sha256:<64 hex>`; and the arguments of the
   image's entry point (`substation-load score --inputs /data/inputs`, packages/substation-load/Dockerfile), with plan's year as
   `--fiscal-year`. It imports nothing of the repository.
4. **score_area**, mapped over those arguments (Airflow's dynamic task mapping, `expand_kwargs`): the provider's DockerOperator runs the
   image, one area at a time (`max_active_tis_per_dagrun=1`: the package's own rule, batch.py), and writes `hourly_<AREA>.parquet` and
   `derived_<AREA>.json` to the scratch folder's `out/`. `@task.docker`, the same provider's TaskFlow form, would replace the entry point
   with a Python callable, which this image does not take.
5. **check_outputs** (#1389): dbt's tests of the run's output, `dbt build --select tag:estimate_outputs package:elementary` on the estimate
   target (dbt/profiles.yml), a DuckDB file of the state folder that reads the areas' `hourly_<AREA>.parquet` in `out/` where they are: the
   physical invariants of every hour, a PV shape that is the same for every station of an area, and each area's annual totals against the runs
   before it (elementary, severity warn). dbt writes its results to `<state>/estimate_run/dbt` (`--target-path`), and
   `dt.publish.freshness_rows --report-warnings` reads them (#2019): each warned test is a gauge, which PgdtDbtTestWarned turns into one
   ticket for the DAG, and the task stays green. A failing test of severity error fails the task, so the run is tagged failed and never
   complete, and the DAG run fails, which the DAG-failure alert turns into an incident issue. It runs before record, because record empties the folder.
6. **record** (trigger rule all_success, Airflow's default): `estimate_job:record_main` checks every area's files and logs them to the MLflow
   run under `hourly/`, tagged `estimate_outputs=complete`. It runs only after check_outputs succeeded: a skipped area skips check_outputs and
   so record, and the run is never tagged complete untested. No outlets: nothing consumes a shadow run.
7. **fail** (trigger rule one_failed, downstream of plan, score_area, check_outputs and record) and **close_skipped** (trigger rule
   all_skipped, downstream of record: an area was skipped, so nothing was tested or recorded): `estimate_job:fail_main` tags the run
   `failed` and ends it, then the task fails. These two are leaves, so every run that is not recorded fails the DAG run.
8. **score** (after record, a leaf, not upstream of fail: fail would tag a complete shadow run failed): `dt.validate.challenger:shadow_main
   --estimate-run <run>` scores the shadow run against the champion (the newest characterization baseline run while `@champion` is
   unset) in one gate run and tags the shadow run `gate_verdict`, `promotion_gate_run_id` and `shadow_scored`. It exits 0 on either
   verdict, a failed gate being a result; 99, skipped, for `alias=champion`; 2 when refused, which fails the task and the DAG run, whose
   alert fires. Nothing is served and no alias moves.

The Params reach plan only as environment variables, quoted in its command; the run id reaches record, score and fail only as plan's output in
their environment, from which the command takes the MLflow run id (32 hex) and nothing else. The container gets its arguments as a list,
never through a shell. One run at a time (`max_active_runs=1`): the scratch folder is the DAG's alone.

**Where things come from.** The Docker daemon: `DOCKER_HOST`, the account's rootless socket (orchestration/wsl/airflow_env.sh). In the
container, as root, which under rootless Docker is the account itself: MLflow at `http://mlflow:5000` on the network `pgdt-mlflow` (the
server's alias, conf/deploy/host_tasks.yaml), with the account's `~/.mlflow/credentials` mounted read-only, so no secret passes through
Airflow; the inputs (read-only), the truth folder, the host setting PGDT_ENGINE_TRUTH_DIR (read-only), and `out/`. MLflow for the checkout
tasks: `MLFLOW_TRACKING_URI`, the host setting airflow_env.sh exports.
"""

import datetime
import json
import os
import pathlib
import re
import sys

import pendulum
from airflow.providers.docker.operators.docker import DockerOperator
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset, AssetOrTimeSchedule, CronTriggerTimetable, Param, task
from docker.types import Mount  # noqa: TID251 (DockerOperator's mount type; no database is reached)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import (  # noqa: E402
    AS_ENGINE,
    DBT_ESTIMATE_TARGET,
    ENGINE_DSN_FILE,
    ENGINE_RUN_ENV,
    NO_ENGINE_DSN,
    OWNER,
    STATE_DIR,
    call,
    dbt_task,
    enable,
    in_repo,
    paths,
)
from pgdt_pins import ENV as PINS_ENV  # noqa: E402
from pgdt_pins import PINNED as PINS_PINNED  # noqa: E402
from pgdt_pins import task as pinned_task  # noqa: E402

DAG_ID = "estimate_run"
JOB = "dt.registry.estimate_job"
MINUTES = {
    "plan": 60,
    "due": 2,
    "areas": 2,
    "score_area": 90,
    "check_outputs": 30,
    "record": 30,
    "score": 30,
    "fail": 10,
}
# The champion's estimate, pgdt_pipeline's `estimate` task's outlet: a skipped estimate (exit 99) emits no event. Never
# estimates.estimation_run, which publish_capture writes every day.
CHAMPION_ESTIMATE = "estimates.estimated_demand"
# The daily clock, after the loaders' 15:00 (pgdt_loaders.CLOCK) and the dbt builds those loads start.
CADENCE = "0 21 * * *"
SHADOW = "dt.validate.challenger:shadow_main"
# The output tests (dbt/models/estimate_outputs/) and elementary's own models, which hold the history its anomaly test reads.
CHECK_OUTPUTS = "build --select tag:estimate_outputs package:elementary"
# Its own dbt target path, so its reporter reads this task's run_results.json and no other dbt task's.
CHECK_OUTPUTS_DIR = f"{STATE_DIR}/estimate_run/dbt"
# The registered models this DAG runs, each with its image's repository: the image is this repository at the version's digest.
MODELS = {"substation-load": "ghcr.io/zetrach-solution/pgdt-substation-load"}
# substation_load.config.AREAS (a test holds them equal): Airflow's own Python has no engine package.
AREAS = (
    "TEPCO",
    "KANSAI",
    "CHUBU",
    "TOHOKU",
    "KYUSHU",
    "CHUGOKU",
    "HOKKAIDO",
    "HOKURIKU",
    "SHIKOKU",
    "OKINAWA",
)
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

# The Params, each a variable of plan's environment (pinned, and listed in WSLENV); and plan's output, in record's and fail's.
MODEL_VAR, ALIAS_VAR, AREAS_VAR, KPI_RUN_VAR, YEAR_VAR, PLAN_VAR = (
    "PGDT_ESTIMATE_MODEL",
    "PGDT_ESTIMATE_ALIAS",
    "PGDT_ESTIMATE_AREAS",
    "PGDT_ESTIMATE_KPI_RUN",
    "PGDT_ESTIMATE_FISCAL_YEAR",
    "PGDT_ESTIMATE_PLAN",
)
PINNED = tuple(
    dict.fromkeys(
        PINS_PINNED
        + tuple(ENGINE_RUN_ENV)
        + (MODEL_VAR, ALIAS_VAR, AREAS_VAR, KPI_RUN_VAR, YEAR_VAR, PLAN_VAR)
    )
)
ENV = {
    **PINS_ENV,
    **{var: "" for var in PINNED if var not in PINS_ENV},
    "WSLENV": ":".join(PINNED),
}
PLAN_ENV = {
    **ENV,
    **ENGINE_RUN_ENV,
    MODEL_VAR: "{{ params.model }}",
    ALIAS_VAR: "{{ params.alias }}",
    AREAS_VAR: "{{ params.areas | join(',') }}",
    KPI_RUN_VAR: "{{ params.kpi_run }}",
    YEAR_VAR: "{{ '' if params.fiscal_year is none else params.fiscal_year }}",
}
RUN_ENV = {**ENV, PLAN_VAR: "{{ ti.xcom_pull(task_ids='plan') or '' }}"}
PLAN_ARGS = (
    f'--model "${MODEL_VAR}" --alias "${ALIAS_VAR}" --areas "${AREAS_VAR}" '
    f'${{{KPI_RUN_VAR}:+--kpi-run "${KPI_RUN_VAR}"}} '
    f'${{{YEAR_VAR}:+--fiscal-year "${YEAR_VAR}"}}'
)
# plan reads the engine's inputs in dbt_prod as the engine's login, the one reader the models grant (dbt_project.yml, engine_inputs); it writes
# nothing to the warehouse, so no ALLOW_DB_WRITE. Every other task keeps the pinned empty role.
PLAN_AS_ENGINE = f"{AS_ENGINE} {call(f'{JOB}:plan_main', PLAN_ARGS)}"
# The MLflow run id (32 hex) out of plan's JSON line into `run`; bash's own regex match, so nothing of that line is shell source.
RUN_FROM_PLAN = (
    f'[[ "${PLAN_VAR}" =~ \\"run_id\\":\\ \\"([0-9a-f]{{32}})\\" ]] && run="${{BASH_REMATCH[1]}}"'
)

# The container's side (conf/deploy/host_tasks.yaml: pgdt-mlflow.service; RUNBOOK, "MLflow on ESI" step 5, the airflow account).
SCRATCH = f"{STATE_DIR}/estimate_run/current"
TRUTH_DIR = paths.setting("PGDT_ENGINE_TRUTH_DIR", required=False) or ""
CREDENTIALS = str(pathlib.Path.home() / ".mlflow" / "credentials")
MOUNTS = [
    Mount(target="/data/inputs", source=f"{SCRATCH}/inputs", type="bind", read_only=True),
    Mount(target="/data/truth", source=TRUTH_DIR, type="bind", read_only=True),
    Mount(target="/out", source=f"{SCRATCH}/out", type="bind", read_only=False),
    Mount(target="/root/.mlflow/credentials", source=CREDENTIALS, type="bind", read_only=True),
]


def step(name, on_no_run):
    """record or fail: estimate_job's `<name>_main` with `--run` the run plan opened, taken from its output in the environment."""
    run = f"{JOB}:{name}_main"
    return {
        **pinned_task(name, run, MINUTES[name], env=RUN_ENV),
        "bash_command": in_repo(
            f"{RUN_FROM_PLAN} || {{ {on_no_run}; }}; {call(run, '--run "$run"')}"
        ),
    }


def closing(task_id, trigger_rule):
    """fail_main under `task_id`: tags the run `failed`, ends it, then fails the task. The closing tasks are the DAG's only leaves, so a
    closed run fails the DAG run, and its alert fires."""
    kw = step("fail", 'echo "plan opened no run: nothing to mark failed" >&2; exit 1')
    return BashOperator(
        **{**kw, "task_id": task_id, "bash_command": f"{kw['bash_command']}; exit 1"},
        trigger_rule=trigger_rule,
    )


with DAG(
    dag_id=DAG_ID,
    description="Run a registered model version's image by digest, area by area, as one shadow run whose output only MLflow holds",
    # the champion's trigger or the daily clock, whichever comes first (0080.2)
    schedule=AssetOrTimeSchedule(
        timetable=CronTriggerTimetable(CADENCE, timezone=pgdt_loaders.TOKYO),
        assets=pgdt_loaders.assets(Asset, CHAMPION_ESTIMATE),
    ),
    start_date=pendulum.datetime(2026, 12, 21, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,  # the scratch folder is the DAG's alone
    params={
        "model": Param(
            "substation-load",
            type="string",
            enum=list(MODELS),
            title="model",
            description="The registered model whose version runs.",
        ),
        "alias": Param(
            "challenger",
            type="string",
            enum=["challenger", "champion"],
            title="alias",
            description="The alias whose version runs, resolved once by plan.",
        ),
        "areas": Param(
            list(AREAS),
            type="array",
            items={"type": "string", "enum": list(AREAS)},
            minItems=1,
            uniqueItems=True,
            title="areas",
            description="The areas to score, one at a time.",
        ),
        "kpi_run": Param(
            "",
            type="string",
            pattern="^[0-9a-f]*$",
            title="KPI run",
            description="The evaluation run whose KPIs the run records; empty: the version's newest.",
        ),
        "fiscal_year": Param(
            None,
            type=["null", "integer"],
            title="fiscal year",
            description="The fiscal year to score; empty: the newest in which every rows-required input covers every requested area.",
        ),
    },
    default_args={"owner": OWNER},
    tags=["pgdt", "model"],
    doc_md=__doc__,
) as dag:
    plan = BashOperator(
        **{
            **pinned_task("plan", f"{JOB}:plan_main", MINUTES["plan"], env=PLAN_ENV),
            "bash_command": in_repo(PLAN_AS_ENGINE if ENGINE_DSN_FILE else NO_ENGINE_DSN),
        },
        # the contracted inputs it exports
        inlets=pgdt_loaders.assets(Asset, *pgdt_loaders.engine_inputs()),
    )

    @task.short_circuit(
        task_id="due",
        ignore_downstream_trigger_rules=True,  # fail and close_skipped are skipped too: nothing to do is a green run
        execution_timeout=datetime.timedelta(minutes=MINUTES["due"]),
    )
    def due(planned):
        """False when plan printed `"due": false`. Parses JSON, nothing else."""
        p = json.loads(planned)
        return p.get("due", True)

    @task(task_id="areas", execution_timeout=datetime.timedelta(minutes=MINUTES["areas"]))
    def areas(planned, model):
        """plan's last line of output, a JSON object, as one set of DockerOperator arguments per area. Parses JSON, nothing else."""
        p = json.loads(planned)
        if not isinstance(p.get("image_digest"), str) or not DIGEST.fullmatch(p["image_digest"]):
            raise ValueError(
                f"plan's image digest {p.get('image_digest')!r} is not sha256:<64 hex>"
            )
        if type(p.get("fiscal_year")) is not int:
            raise ValueError(f"plan's fiscal year {p.get('fiscal_year')!r} is not an integer")
        image = f"{MODELS[model]}@{p['image_digest']}"
        return [
            {
                "image": image,
                "command": [
                    "--area",
                    area,
                    "--fiscal-year",
                    str(p["fiscal_year"]),
                    "--truth",
                    "/data/truth",
                    "--out",
                    "/out",
                    "--model-uri",
                    p["model_uri"],
                    "--run-id",
                    p["run_id"],
                    "--model-version",
                    p["model_version"],
                ],
            }
            for area in p["areas"]
        ]

    score_area = DockerOperator.partial(
        task_id="score_area",
        docker_url=os.environ.get("DOCKER_HOST"),  # None: the provider's default
        user="0:0",
        network_mode="pgdt-mlflow",
        environment={"MLFLOW_TRACKING_URI": "http://mlflow:5000", "HOME": "/root"},
        mounts=MOUNTS,
        mount_tmp_dir=False,
        auto_remove="success",
        force_pull=False,
        do_xcom_push=False,
        max_active_tis_per_dagrun=1,
        execution_timeout=datetime.timedelta(minutes=MINUTES["score_area"]),
    ).expand_kwargs(planned := areas(plan.output, "{{ params.model }}"))
    due(plan.output) >> planned

    # each warned test a gauge, PgdtDbtTestWarned's ticket; a fail or error still fails the task (#2019)
    report_warnings = call(
        "dt.publish.freshness_rows:main",
        f'--report-warnings "{CHECK_OUTPUTS_DIR}/run_results.json" --dag {DAG_ID}',
    )
    check_outputs = BashOperator(
        **dbt_task(
            "check_outputs",
            f'{CHECK_OUTPUTS} --target-path "{CHECK_OUTPUTS_DIR}"',
            MINUTES["check_outputs"],
            target=DBT_ESTIMATE_TARGET,
            then=report_warnings,
        )
    )
    # all_success, Airflow's default: record runs only after check_outputs succeeded, never after a skip (#1389)
    record = BashOperator(**step("record", 'echo "plan printed no run id" >&2; exit 1'))
    # a leaf, not upstream of fail: fail_main would tag a complete shadow run failed. 99 is shadow_main's skip (alias=champion).
    score = BashOperator(
        **{
            **pinned_task("score", SHADOW, MINUTES["score"], env=RUN_ENV, skip=99),
            "bash_command": in_repo(
                f'{RUN_FROM_PLAN} || {{ echo "plan printed no run id" >&2; exit 1; }}; '
                + call(SHADOW, '--estimate-run "$run"')
            ),
        }
    )
    fail = closing("fail", "one_failed")
    # a skipped area skips check_outputs and record: this closes the run that fail, which fires on failures only, would leave open
    close_skipped = closing("close_skipped", "all_skipped")

    score_area >> check_outputs >> record >> close_skipped
    record >> score
    [plan, score_area, check_outputs, record] >> fail
    # plan's OpenLineage run, the MLflow run's openlineage_run_id, names its inputs and its code version in Marquez
    enable(dag)
