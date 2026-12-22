"""pgdt_pipeline: the production pipeline of RUNBOOK.md, "The pipeline", as one run, daily at 07:00 Tokyo time (convergence lane D: no class-A production job runs by hand).

It runs every day at 07:00 Tokyo time with the param's default (the estimate skipped), and the Operator triggers it by hand for a run that replaces
the estimate, instead of typing the pipeline's commands. Each task runs the same command, from the Linux clone's root, in the order the runbook
gives; a red task skips the ones after it. The clone is at the release tag the deploy put it at (RUNBOOK, "The clone of an ESI account"); no task
moves it.

1. **station_levels**: `python -m dt.training.p0_phantom_lf`, the estimate's level file `artifacts/out/station_levels_v6.csv` (one of
   persist's REQUIRED_FILES, each an input of the estimate's MLflow run by its sha256), built in the host's private data root from the database, with
   `national_verdict_v6.csv` and the derived constants LF_REAL and PLOAD_SCALE (`artifacts/calibration/v6_5.json`, dt.registry.derived). The
   file is per-station data and is not tracked (DATA_CONTRACT §5.4), so the host that runs the estimate builds it here rather than receive
   it from another host (#846). It runs only when `estimate` is true, and is skipped (exit 99) with it otherwise, so a scheduled run
   rebuilds nothing. dt.registry.derived rewrites the record only when a constant changes, so a rebuild of the same constants leaves
   the clone clean. It reads the database and writes none of it, so it does not read the lock. Contract C16b in check_contracts compares
   the file with its pin, and `p0_phantom_lf.py --check` compares a rebuild with that pin without writing anything.
2. **estimate**: `ALLOW_DB_WRITE=1 pipelines/persist_stage2_fy2024.py` as pgdt_engine (see "Which writes are unlocked"), which replaces the published estimate,
   each area's run an MLflow run (dt/registry/tracking.py, decision 0082 point 2) tagged with this DAG run's id and the task's OpenLineage run id
   (see "The run's ids"). It runs only when the run's param
   `estimate` is true; the default is false, and then the task is skipped (exit 99) and the run re-projects the estimate already stored. Take and
   verify a restore point first (RUNBOOK, "Taking a restore point"): the script replaces the published baseline.
3. **sync_canonical**: `pipelines/sync_canonical.py` as pgdt_projection, the projection to canonical. It runs whether `estimate` ran or was skipped.
4. **publish_capture**: `dt/validate/publish_capture.py` as pgdt_projection, the published capture percentage (the validation side, after 3).
5. **pgdt_dbt**: a manual run of the DAG `pgdt_dbt`, triggered and waited for. Its manual run builds the whole dbt project into `dbt_prod`, so it
   refreshes `dbt_prod.station_features`, which `canonical.station_features` is a view over (migrate_063). This task is green only when that run
   is green; its tasks stay in `pgdt_dbt`, and none is repeated here.
6. **monthly_blend**: `dt/validate/stage2_monthly_blend.py` as pgdt_ops_ro, the blind validation.
7. **key_numbers**: `dt/publish/gen_key_numbers.py`, the published figures. It reads the publication database with the role
   `pub_api_ro`, from the DSN in PGDT_PUB_DSN_RO (see "The publication database's DSN").
8. **claims_accounts**: `dt/publish/claims_check.py --render`, the claims accounts (`docs/product/claims/*.md`) rewritten from their templates
   and the key_numbers.json task 7 wrote. They are views of that file, so this step keeps them from going stale; the claims unit test, which compares them, runs in the
   hand-back pull request's unit job.
9. **check_contracts**: `governance/check_contracts.py` as pgdt_ops_ro, the gates (data checks; the unit suite is not run here).
10. **hand_back**: Airflow's teardown of the run, with no setup (`as_teardown()`, trigger rule all_done_setup_success): once every task before it
   has ended, it runs, whatever they did. Tasks 1, 2, 6, 7 and 8 rewrite tracked files of the clone (`artifacts/out/national_verdict_v6.csv`,
   `artifacts/calibration/v6_5.json`, `artifacts/out/persist_stage2_summary.csv`, `artifacts/out/stage2_*.csv`, `docs/key_numbers.json`,
   `docs/product/claims/*.md`), and a clone with tracked changes makes the next deploy's move of the clone
   refuse (`host_tasks.py checkout --target clone`). The task saves the clone's tracked changes as one patch, `$PGDT_STATE_DIR/pgdt_pipeline/<time>_<commit>.patch`, then
   restores those files to the clone's commit. Nothing is lost: the patch is what reaches main, in a pull request that someone opens by hand
   from it (RUNBOOK, "The pipeline"); nothing opens one, and the check result below says a patch is waiting. Each patch holds every change
   this run made to the clone's release, since the clone is restored to that commit after each run.
   **The generation stamp alone writes no patch.** gen_key_numbers.py stamps `_provenance.generated` with the time it ran, and the claims
   accounts repeat it, so a run whose figures equal main's still changes those lines. When every changed file equals its version at the clone's
   commit once the new stamp is put back to the old one (through `git hash-object --path`, so line endings compare as git stores them), the
   task writes no patch, lists the files in its log as the stamp alone, and restores them: main already holds this run's figures. The manual
   runs of 2026-11-30 and 2026-12-01 each handed back such a patch.
   **Each hand-back records a check result**, the row `pipeline.hand_back` (subject `pipeline`, source `probe`, internal) of the check-result table,
   which GET /v1/checks serves: warn when a patch is kept, its detail naming the patch (`pgdt_pipeline/<time>_<commit>.patch` in the
   state folder) and its measured text the count of changed files; a success when the clone had no tracked change or the stamp alone; a failure
   when no patch could be written or the clone could not be restored. The callable `dt.publish.check_result:write_hand_back` writes the row into
   the landing folder (the host setting PGDT_CHECK_LANDING_DIR: a temporary name, then renamed to `hand_back_<UTC stamp>_<run id>.jsonl`), the
   route of pgdt_check_results; the production account pgdt-prd, which owns the publication database, loads it. GET /v1/checks expects the row
   daily (P1D, from SCHEDULE), so a run that never reached the hand-back shows as stale there too.
   It is red only when the patch cannot be written, and then the clone is left as it is, when the clone cannot be restored, or when its check
   result cannot be recorded.
11. **watcher**: Airflow's watcher pattern, the run's judged leaf: every task 1 to 10 is directly upstream of it, with trigger rule one_failed.
   It is skipped when no task failed (a skipped task, such as the estimate's exit 99, is not a failure), and runs, saying that a task of the
   run failed, and fails when any task, hand_back included, is failed or upstream_failed.

**The run's state.** Airflow judges a run by its leaves, leaves a teardown out of that judgement (on_failure_fail_dagrun false, the default),
and fails the run when a judged leaf is failed. The one judged leaf is watcher: a red task anywhere, hand_back included, makes it red, so the
run is failed and PgdtAirflowDagRunFailed opens the incident; with no red task it is skipped, and the run is a success. hand_back stays a
teardown with no setup, so it still runs after a red task. Clearing a task to retry it clears its teardown too.

**The database lock.** Before each task that writes the development database (2, 3 and 4), `dt.db.lock --status` must say FREE, as before every
task of pgdt_dbt that connects (RUNBOOK, "The database lock"): a gate, a loader or a migration that holds it makes the task red, and the run does
not wait. persist_stage2_fy2024.py then takes the lock itself while it writes.

**Which writes are unlocked.** Every task's environment is pgdt_pins.ENV: `pgdt-db`, DT_DSN, ALLOW_DB_WRITE, DT_DB_SUPERUSER and BASH_ENV empty,
DT_DB_ROLE and PGDT_ENGINE_DSN_FILE empty, PGDT_STATE_DIR pinned; and PGDT_PUB_DSN_RO empty. The estimate task alone sets three of them, on
the command line of persist_stage2_fy2024.py: `DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="<path>" ALLOW_DB_WRITE=1`. The script then runs as
the login role pgdt_engine (db/migrate_080), which writes the estimate, its run records and the run registry and nothing else, over the DSN in
the file the host setting `PGDT_ENGINE_DSN_FILE` names (no password in it: the password is in the account's pgpass file); dt/db refuses docker
exec for that role. With the setting unset and `estimate` true, the task refuses before the lock, naming the setting; with `estimate` false it
skips as before. sync_canonical and publish_capture set one, `DT_DB_ROLE=pgdt_projection`, on their scripts' command lines: the login of
db/migrate_202612181600 (decision 0083), which reads through pgdt_read and writes canonical.demand, canonical.node, the audit trail
canonical.correction_log, the naming bridge validation.station_key_map and the run register's t2_capture_pct, and nothing else. It connects
through docker exec as pgdt_platform does, with no password and no DSN file. Their lock check runs as the pinned session. monthly_blend and
check_contracts, which write no database, set `DT_DB_ROLE=pgdt_ops_ro` on their command lines: the read layer's docker exec login of
db/migrate_202612181620, which joins pgdt_read, holds nothing of its own, and whose sessions are read-only by default; no task that sets it sets
ALLOW_DB_WRITE. Every other script runs as it runs by hand, as dt/db's default pgdt_platform, which no longer writes the projection.

**The run's ids.** The estimate task's environment carries `PGDT_DAG_RUN_ID`, Airflow's `run_id`, and `PGDT_LINEAGE_RUN_ID`, the OpenLineage
run id of the task (the OpenLineage provider's `lineage_run_id` macro; empty where the provider is off). Airflow renders both into the
environment (a task's env is templated), never into the command, since a manual run id is free text. dt/registry/tracking.py tags the MLflow
run with them; no other task here is given them, and elsewhere only estimate_run's plan (both from pgdt_pins.ENGINE_RUN_ENV). MLflow is
the host setting `MLFLOW_TRACKING_URI`, which orchestration/wsl/airflow_env.sh exports to Airflow and its tasks; without it the estimate
stops before it writes.

**Lineage.** Each task that runs a script declares the warehouse tables the script reads and writes as Airflow asset inlets and outlets
(orchestration/pgdt_loaders.py, SCRIPTS), and the OpenLineage provider sends them to Marquez with the task run's code version; the estimate's
OpenLineage run id above is that run's.

**The publication database's DSN** is read by the key_numbers task itself, at run time, from a file by path: the host setting
`PGDT_PUB_DSN_RO_FILE` of dt/paths.py, from the environment or the host env file, a file outside the repository with mode 600 whose first
line is `pub_api_ro`'s DSN. The reader is orchestration/pgdt_pins.py's `read_secret_file`, the one pgdt_dbt reads its password with: the
value is exported into gen_key_numbers.py's environment, never an argument of any command, never printed, never traced (set +x), and only
the path is in the task's logged command. A missing, unreadable or empty file stops the task before the script starts, and so does an
unset setting, which the task names; the other tasks do not need it and run without it. PGDT_PUB_DSN_RO is pinned empty in every task's
environment and listed in WSLENV, so an inherited value cannot be used; no other task reads the file.

**The run of pgdt_dbt.** Its run id starts with `manual__` (pgdt_dbt reads the run's kind from it: only a manual run builds the whole project).
A cleared and retried `pgdt_dbt` task here resets that run and waits for it again. pgdt_dbt runs one run at a time, so a scheduled run in progress
is waited for first.

**Why 07:00.** A run must not overlap pgdt_check_results (04:00 Tokyo time) or pgdt_verify (05:00): pgdt_verify reads the database this run
writes, and checks the clone this run leaves with tracked changes until its hand-back. pgdt_verify's task limits add up to 95 minutes
(45 + 20 + 30), so it ends by 06:35 at the latest, and a 07:00 start never meets it; it usually takes about 35 minutes. This run's longest
path is the sum of its task limits, station_levels 30, estimate 90, sync_canonical 60, publish_capture 15, pgdt_dbt 90, monthly_blend 45,
key_numbers 20, claims_accounts 5, check_contracts 45, hand_back 5 and watcher 1: 406 minutes, so a run ends by 13:46 at the latest, more than 14 hours
before the next 04:00. A scheduled run skips the estimate (the param's default); a
manual run on 2026-12-01 took about 65 minutes. A manual run starts when nothing else holds the clone: before 04:00 if it can end by then, or
after this DAG's scheduled run; max_active_runs 1 makes a scheduled run wait for a manual one in progress.

**No Healthchecks ping.** A red or missed run opens an issue through the metrics store's `pgdt-airflow` rules, from Airflow's own metrics
(decision 0086), and a missed or stopped hand-back shows as a stale `pipeline.hand_back` on GET /v1/checks.

**How it runs.** In Ubuntu, in the Linux clone and its Linux project environment, never through WSL interop (decision 0009). A task is judged by
its command's exit code alone: 0 succeeds, anything else fails, except the estimate task's 99, which skips it.
"""

import datetime
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sdk import DAG, Asset, Param

# The pins (checkout, Linux environment, target database, state directory, no WSL interop) are shared with the
# other DAGs and live in orchestration/pgdt_pins.py, which is not a DAG file; the tables each script reads and writes, in orchestration/pgdt_loaders.py.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import (  # noqa: E402
    ENGINE_RUN_ENV,
    OWNER,
    PYTHON,
    READ_ROLE,  # monthly_blend and check_contracts read as it, and write no database
    REFUSED,
    call,
    enable,
    in_repo,
    landing_names,
    paths,
    read_secret_file,
)
from pgdt_pins import ENV as PINS_ENV  # noqa: E402
from pgdt_pins import PINNED as PINS_PINNED

DAG_ID = "pgdt_pipeline"
DBT_DAG = "pgdt_dbt"
SKIPPED = 99
PATCH_DIR = f"$PGDT_STATE_DIR/{DAG_ID}"  # in the pinned state folder, outside the clone
# Daily at 07:00 Tokyo time (start_date's zone), after pgdt_verify's latest end (06:49); the docstring's "Why 07:00" has both bounds.
SCHEDULE = "0 7 * * *"

# The DSN key_numbers reads the publication database with (role pub_api_ro), from a file by path: the host setting PGDT_PUB_DSN_RO_FILE. Pinned empty in every
# task's environment and listed in WSLENV, so an inherited value cannot be used; only the key_numbers command reads the file.
PUB_DSN_FILE = paths.setting("PGDT_PUB_DSN_RO_FILE", required=False) or ""
PINNED = tuple(dict.fromkeys(PINS_PINNED + ("PGDT_PUB_DSN_RO",)))
ENV = {
    **PINS_ENV,
    "PGDT_PUB_DSN_RO": "",
    "WSLENV": ":".join(PINNED),
}
READ_PUB_DSN = (
    read_secret_file("PGDT_PUB_DSN_RO", PUB_DSN_FILE, "the pub_api_ro DSN")
    if PUB_DSN_FILE
    else 'echo "refusing to run: the host setting PGDT_PUB_DSN_RO_FILE is not set, in the environment or in the host env file '
    '(conf/deploy/host.env.template)" >&2; exit 1'
)

# The run's param, rendered by Airflow into the estimate task's command: 1 when true, else 0.
ESTIMATE = "{% if params.estimate %}1{% else %}0{% endif %}"
# pgdt_dbt builds the whole project only for a run id that starts with manual__ (its RUN_KIND); one per run of this DAG.
DBT_RUN_ID = f"manual__{DAG_ID}__{{{{ run_id }}}}"

# dt.db.lock --status exits 0 only for FREE (1 held, 2 stale, 3 unusable): anything else stops the task before it writes.
CHECK_LOCK = (
    f'"{PYTHON}" -m dt.db.lock --status >&2 || '
    '{ echo "the development database lock is not FREE; refusing to write" >&2; exit 1; }'
)


def step(task_id, body, minutes, skip=None, trigger_rule="all_success", env=None, tables=None):
    """One command from the checkout's root, judged by its exit code; `skip` is the exit code Airflow reads as skipped. `env` adds variables to
    ENV for this task alone (Airflow renders their templates; the pins cannot be overridden). `tables` is the script it runs, a key of
    pgdt_loaders.SCRIPTS: the warehouse tables it reads and writes become its asset inlets and outlets."""
    if env and set(env) & set(ENV):
        raise ValueError(f"{task_id}: {sorted(set(env) & set(ENV))} are pinned")
    return BashOperator(
        task_id=task_id,
        bash_command=in_repo(body),
        env={**ENV, **env} if env else ENV,
        append_env=True,  # keep PATH and HOME; ENV's values win over the caller's
        skip_on_exit_code=skip,  # None: every non-zero exit fails
        execution_timeout=datetime.timedelta(minutes=minutes),
        trigger_rule=trigger_rule,
        **(pgdt_loaders.lineage(Asset, tables) if tables else {}),
    )


def script(name, write=False, role=None):
    """A script of the pipeline as the runbook runs it; one that writes the database runs only while the lock is FREE. `role` is the docker
    exec login it runs as (DT_DB_ROLE on its command line alone; the lock check stays the pinned session's)."""
    run = f'DT_DB_ROLE={role} "{PYTHON}" {name}' if role else f'"{PYTHON}" {name}'
    return f"{CHECK_LOCK}; {run}" if write else run


# The canonical projection's login (db/migrate_202612181600, decision 0083): sync_canonical and publish_capture write as it, through docker exec.
PROJECTION_ROLE = "pgdt_projection"


# The estimate's login (db/migrate_080): pgdt_engine, over the DSN in a file by path, the host setting PGDT_ENGINE_DSN_FILE (dt/db/client.py,
# DSN_FILE_ROLES). Read when the DAG file is parsed, as PUB_DSN_FILE is; the file itself is read by dt/db in the estimate's own process.
ENGINE_DSN_FILE = paths.setting("PGDT_ENGINE_DSN_FILE", required=False) or ""
PERSIST_AS_ENGINE = f'{CHECK_LOCK}; DT_DB_ROLE=pgdt_engine PGDT_ENGINE_DSN_FILE="{ENGINE_DSN_FILE}" ALLOW_DB_WRITE=1 "{PYTHON}" pipelines/persist_stage2_fy2024.py'
NO_ENGINE_DSN = (
    "echo \"refusing to run: the host setting PGDT_ENGINE_DSN_FILE (the file that holds pgdt_engine's DSN) is not set, in the environment "
    'or in the host env file (conf/deploy/host.env.template)" >&2; exit 1'
)
# The estimate's level file, built on this host before the estimate (the docstring's task 1, #846): skipped with the estimate.
LEVELS_MODULE = "dt.training.p0_phantom_lf"  # run as a module, never a script path (pgdt_pins.call)
LEVELS_BODY = (
    f'if [ "{ESTIMATE}" != 1 ]; then echo "estimate is false (the default): the level file is not rebuilt"; exit {SKIPPED}; fi; '
    + call(LEVELS_MODULE)
)
ESTIMATE_BODY = (
    f'if [ "{ESTIMATE}" != 1 ]; then echo "estimate is false (the default): the stored estimate is kept, and this run re-projects it"; '
    f"exit {SKIPPED}; fi; " + (PERSIST_AS_ENGINE if ENGINE_DSN_FILE else NO_ENGINE_DSN)
)

# Whether the clone's tracked changes are the generation stamp alone (the docstring's task 10): the stamp of docs/key_numbers.json at the clone's
# commit and in the file ("YYYY-MM-DD HH:MM", so nothing in it is special to sed), and every changed file equal to its version at the commit once
# the new stamp is put back to the old. A missing stamp, an unchanged one, or any other change leaves only_stamp 0, and the patch is written.
STAMP_ONLY = (
    'stamp() { grep -m 1 -o \'"generated": "[0-9: -]*"\' | cut -d \'"\' -f 4; }; '
    'old="$(git show HEAD:docs/key_numbers.json 2>/dev/null | stamp)"; new="$(stamp 2>/dev/null < docs/key_numbers.json)"; only_stamp=0; '
    'if [ -n "$old" ] && [ -n "$new" ] && [ "$old" != "$new" ]; then only_stamp=1; '
    "while IFS= read -r f; do "
    '[ "$(sed "s/$new/$old/g" "$f" 2>/dev/null | git hash-object --stdin --path="$f")" = "$(git rev-parse -q --verify "HEAD:$f")" ] '
    "|| only_stamp=0; done < <(git diff --name-only HEAD); fi; "
    'if [ "$only_stamp" = 1 ]; then echo "the tracked changes are the generation stamp alone ($old to $new): no patch is written"; '
    "git diff --stat HEAD; "
    'git restore --source=HEAD --staged --worktree -- . || { echo "the clone could not be restored" >&2; record --outcome unrestored --files "$n"; exit 1; }; '
    'echo "the clone is back at its commit, which holds this run\'s figures already"; record --outcome stamp --files "$n" || exit 1; exit 0; fi; '
)

# The hand-back's check result (the docstring's task 10): one row of pipeline.hand_back, written by the callable HAND_BACK_ROW of the checkout to a
# temporary name in the landing folder and renamed, the route pgdt_check_results takes; pgdt-prd loads it. `record` returns the first non-zero exit
# code, saying so (an unset landing folder among them, which the clone's restore does not wait for); Airflow renders the run's id.
# HAND_BACK_ROW is dt/publish/check_result.py HAND_BACK_PRODUCER.
HAND_BACK_ROW = "dt.publish.check_result:write_hand_back"
RESULTS_FLAG = "--results-jsonl"  # dt/publish/check_result.py RESULTS_FLAG
RECORD = (
    f"record() {{ {{ {landing_names('hand_back')}; }} || return 1; "
    f'{call(HAND_BACK_ROW)} {RESULTS_FLAG} "$landing" --run-id "{{{{ run_id }}}}" "$@" '
    '&& mv "$landing" "$landed"; rc=$?; rm -f "$landing"; '
    'if [ "$rc" != 0 ]; then echo "the check result of the hand-back could not be recorded (exit $rc)" >&2; '
    'else echo "the check result is in the landing folder: ${landed##*/}"; fi; return "$rc"; }; '
)

# The tracked changes of the clone, saved and then restored (the docstring's task 10). The patch is checked to be non-empty before anything is restored.
# Each way out records its outcome (dt/publish/check_result.py HAND_BACK_STATUS) before it exits; n is the count of changed tracked files, and
# kept the patch named relative to the state folder.
HAND_BACK = (
    f"{RECORD}"
    'changed="$(git status --porcelain --untracked-files=no)"; '
    'if [ -z "$changed" ]; then echo "the clone has no tracked change: nothing to hand back"; record --outcome clean --files 0 || exit 1; exit 0; fi; '
    'n="$(git diff --name-only HEAD | wc -l)"; n=$((n)); '
    f"{STAMP_ONLY}"
    f'dir="{PATCH_DIR}"; mkdir -p "$dir" || {{ echo "cannot create $dir; the clone is left as it is" >&2; record --outcome unsaved --files "$n"; exit 1; }}; '
    'patch="$dir/$(date -u +%Y%m%dT%H%M%SZ)_$(git rev-parse --short HEAD).patch"; '
    f'kept="{DAG_ID}/${{patch##*/}}"; '
    'if ! git diff --binary HEAD > "$patch" || [ ! -s "$patch" ]; then echo "cannot write $patch; the clone is left as it is" >&2; '
    'record --outcome unsaved --files "$n"; exit 1; fi; '
    'echo "tracked files this run changed, saved to $patch:"; git diff --stat HEAD; '
    'git restore --source=HEAD --staged --worktree -- . || { echo "the patch is saved, but the clone could not be restored" >&2; '
    'record --outcome unrestored --files "$n" --patch "$kept"; exit 1; }; '
    'echo "the clone is back at its commit; the changes reach main in a pull request: git apply the patch in a worktree of main (RUNBOOK, The pipeline)"; '
    'record --outcome kept --files "$n" --patch "$kept"'
)


# The watcher (the docstring's task 11): it runs only when a task of the run failed, and fails, so the run is red.
WATCHER = (
    'echo "a task of this run failed (hand_back included): see the red task\'s log" >&2; exit 1'
)


def dbt_run(minutes):
    """A manual run of pgdt_dbt, waited for; green only when that run is green."""
    if REFUSED:
        return step(DBT_DAG, "", minutes)  # refuses, saying why
    return TriggerDagRunOperator(
        task_id=DBT_DAG,
        trigger_dag_id=DBT_DAG,
        trigger_run_id=DBT_RUN_ID,
        reset_dag_run=True,  # a retried task re-runs that same run instead of failing on its id
        wait_for_completion=True,
        poke_interval=30,
        allowed_states=["success"],
        failed_states=["failed"],
        execution_timeout=datetime.timedelta(minutes=minutes),
    )


with DAG(
    dag_id=DAG_ID,
    description="The production pipeline of RUNBOOK.md, daily at 07:00 JST: the level file and the estimate (param, default skipped), canonical, capture, pgdt_dbt, blind validation, published figures, claims accounts, contracts",
    schedule=SCHEDULE,
    start_date=pendulum.datetime(2026, 11, 28, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    params={
        "estimate": Param(
            False,
            type="boolean",
            description="Replace the published estimate (pipelines/persist_stage2_fy2024.py) first. Take and verify a restore point "
            "before you set it (RUNBOOK, Taking a restore point). False: re-project the stored estimate.",
        ),
    },
    tags=["pgdt", "data-platform", "pipeline"],
    doc_md=__doc__,
) as dag:
    levels = step(
        "station_levels", LEVELS_BODY, 30, skip=SKIPPED, tables=LEVELS_MODULE
    )  # reads the database and fits one classifier; skipped with the estimate
    estimate = step(
        "estimate",
        ESTIMATE_BODY,
        90,
        skip=SKIPPED,
        env=ENGINE_RUN_ENV,
        tables="pipelines/persist_stage2_fy2024.py",
    )  # a full national run took 25 to 40 minutes
    canonical = step(
        "sync_canonical",
        script("pipelines/sync_canonical.py", write=True, role=PROJECTION_ROLE),
        60,
        trigger_rule="none_failed",
        tables="pipelines/sync_canonical.py",
    )  # after a skipped estimate too
    capture = step(
        "publish_capture",
        script("dt/validate/publish_capture.py", write=True, role=PROJECTION_ROLE),
        15,
        tables="dt/validate/publish_capture.py",
    )
    dbt = dbt_run(90)  # pgdt_dbt's four task limits add up to 35 minutes
    blend = step(
        "monthly_blend",
        script("dt/validate/stage2_monthly_blend.py", role=READ_ROLE),
        45,
        tables="dt/validate/stage2_monthly_blend.py",
    )
    figures = step(
        "key_numbers",
        f"{READ_PUB_DSN}; {script('dt/publish/gen_key_numbers.py')}",
        20,
        tables="dt/publish/gen_key_numbers.py",
    )  # the one task given the DSN
    claims = step(
        "claims_accounts", script("dt/publish/claims_check.py --render"), 5
    )  # no database: views of key_numbers.json
    contracts = step(
        "check_contracts",
        script("governance/check_contracts.py", role=READ_ROLE),
        45,
        tables="governance/check_contracts.py",
    )  # pgdt_verify's limit for the same command
    hand_back = step(
        "hand_back", HAND_BACK, 5
    ).as_teardown()  # no setup; the docstring's "The run's state"
    (
        levels
        >> estimate
        >> canonical
        >> capture
        >> dbt
        >> blend
        >> figures
        >> claims
        >> contracts
        >> hand_back
    )
    every_task = [
        levels,
        estimate,
        canonical,
        capture,
        dbt,
        blend,
        figures,
        claims,
        contracts,
        hand_back,
    ]
    watcher = step(
        "watcher", WATCHER, 1, trigger_rule="one_failed"
    )  # the run's judged leaf; the docstring's "The run's state"
    every_task >> watcher
    enable(dag)  # the provider sends each task run, its tables and its code version to Marquez
