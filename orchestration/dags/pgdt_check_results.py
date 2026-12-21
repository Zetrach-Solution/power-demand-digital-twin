"""pgdt_check_results: the freshness check-result producer, run daily at 04:00 Tokyo time, its rows left in the landing folder (decision 0049, backlog row 30).

Two tasks, run from the clone at the release tag the deploy put it at (no task moves it); ping_alive runs only when the producer passed:

1. **freshness**: `dt/publish/freshness_rows.py --results-jsonl`, one row per utility of what is loaded beside what each utility has published. It reads the
   development database (`pgdt-db`, the view `public_data.input_coverage`) as the default read-only role through dt/db. It exits 0 whatever the rows say:
   a `warn` or `fail` row is a result, not a failed run.
2. **ping_alive**: `orchestration/liveness_ping.py check-results`, the Healthchecks check `pgdt-check-results` of infra/terraform/healthchecks: the
   producer ran and its rows are in the landing folder. A red or missed night sends nothing, and the silence is the alarm.

**Where the rows go.** No task of this account writes the publication database: the account that owns a database is its only writer. The producer writes
its rows to a temporary name in the landing folder (the host setting `PGDT_CHECK_LANDING_DIR`, pgdt_pins.landing_names), then renames the file to
`freshness_<UTC stamp>_<run id>.jsonl`, so the intake never reads half a file. The production account pgdt-prd loads every file of the folder daily
(its unit pgdt-prd-check-results, conf/deploy/systemd/prd), which also runs the restore check of its own
database, and pings `pgdt-check-results-prd`. Loading a file twice adds nothing, and the folder keeps 35 days (install_user_env.sh's age-based
retention), so a fresh production release refills its table on the next intake. The task's exit code is the producer's; a producer that wrote no rows
fails the task. An unset or unwritable landing folder makes the task refuse, naming the setting.

**Where the interval is read.** GET /v1/checks serves each check's expected interval, derived from this DAG's `schedule` (dt/publish/check_result.py
`expected()` reads the DAG files under orchestration/dags as text, beside conf/deploy/host_tasks.yaml). The interval follows a change of SCHEDULE here with
no other change.

**Why 04:00.** After the nightly backups (01:45 to about 03:15, the warehouse backup at 02:00, its seal at 02:30, the publication backup at 02:50) and the
Airflow database backup (03:15, its 30-minute limit ends by 03:45), and early enough to end before pgdt_verify (05:00). The longest path is the sum of
its task limits: freshness 10, ping_alive 2, 12 minutes, so a run ends by 04:12 at the latest, before the production intake at 04:30.
PGDT_Retention (03:40, two-hour limit) may still run at 04:00, as it could at 04:20.

**How it runs.** In Ubuntu, in the Linux clone and its Linux project environment, from the checkout's root; never through WSL interop (decision 0009). The
producer reaches the development database through `docker exec`; the target is pinned to `pgdt-db`, with DT_DSN, ALLOW_DB_WRITE, DT_DB_SUPERUSER and BASH_ENV
empty, as pgdt_pins.ENV gives them. It reads and writes no database, so its command line sets `DT_DB_ROLE=pgdt_ops_ro`: the read layer's docker exec
login (db/migrate_202612181620), which joins pgdt_read, holds nothing of its own, and whose sessions are read-only by default.
"""

import datetime
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import (  # noqa: E402
    ENV,
    OWNER,
    PYTHON,
    READ_ROLE,  # the login the producer reads as, on its command line alone
    REFUSED,
    REPO,
    enable,
    landing_names,
)

RESULTS_FLAG = "--results-jsonl"  # dt/publish/check_result.py RESULTS_FLAG: a producer writes rows only when it is given this file

# The producer of dt/publish/check_result.py producers() this DAG runs: (task id, script, minutes). The restore check runs in pgdt-prd.
PRODUCERS = (("freshness", "dt/publish/freshness_rows.py", 10),)

SCHEDULE = "0 4 * * *"


def _refuse(task_id, minutes):
    return BashOperator(
        task_id=task_id,
        bash_command=(
            f'echo "refusing to run: {REFUSED}. Tasks run in the Linux clone and its '
            f'.venv, never through interop (decision 0009)" >&2; exit 1'
        ),
        env=ENV,
        append_env=True,
        skip_on_exit_code=None,
        execution_timeout=datetime.timedelta(minutes=minutes),
    )


def _task(task_id, command, minutes, lineage=None):
    if REFUSED:
        return _refuse(task_id, minutes)
    return BashOperator(
        task_id=task_id,
        bash_command=command,
        env=ENV,
        append_env=True,  # keep PATH and HOME; ENV's values win over the caller's
        skip_on_exit_code=None,  # every non-zero exit fails; 99 must not read as "skipped"
        execution_timeout=datetime.timedelta(minutes=minutes),
        **(lineage or {}),
    )


def _in_repo(body):
    return (
        f'cd "{REPO}" && '
        f'if [ ! -x "{PYTHON}" ]; then '
        f'echo "no Linux project environment at {PYTHON}: run orchestration/wsl/install_linux_env.sh" >&2; '
        f"exit 1; fi && "
        f'echo "running $(git rev-parse --abbrev-ref HEAD) at $(git rev-parse --short HEAD)" && '
        f"{body}"
    )


def produce_and_land(task_id, script, minutes):
    """The producer into a temporary name of the landing folder, then the file renamed to its final name; see the module's docstring."""
    body = (
        f"{{ {landing_names(task_id)}; }} || exit 1; "
        "trap 'rm -f \"$landing\"' EXIT; "
        f'{{ DT_DB_ROLE={READ_ROLE} "{PYTHON}" {script} {RESULTS_FLAG} "$landing"; rc=$?; }}; '
        'if [ ! -s "$landing" ]; then echo "the producer wrote no rows (exit $rc)" >&2; exit 1; fi; '
        'mv "$landing" "$landed" || exit 1; '
        'echo "rows left in the landing folder: ${landed##*/}"; '
        'exit "$rc"'
    )
    lineage = pgdt_loaders.lineage(Asset, script)  # the tables it reads, as asset inlets
    return _task(task_id, _in_repo(body), minutes, lineage)


with DAG(
    dag_id="pgdt_check_results",
    description="Run the freshness check-result producer and leave its rows in the landing folder for pgdt-prd, daily at 04:00 JST",
    schedule=SCHEDULE,
    start_date=pendulum.datetime(2026, 11, 28, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "check-results"],
    doc_md=__doc__,
) as dag:
    alive = _task(
        "ping_alive", _in_repo(f'"{PYTHON}" orchestration/liveness_ping.py check-results'), 2
    )
    for task_id, script, minutes in PRODUCERS:
        produce_and_land(task_id, script, minutes) >> alive
    enable(dag)  # the provider sends the producer's run, its inlets and its code version to Marquez
