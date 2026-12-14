"""pgdt_verify: PGDT's verification chain, read-only, run daily at 05:00 Tokyo time (IWA-120).

Six tasks. Five run in order, and a red task skips the ones after it; dbt_contracts runs beside check_contracts, after the sync:

1. **sync_clone**: `orchestration/wsl/sync_clone.sh`, which fast-forwards a clone on `main` (the WSL
   host) so the checks never run stale code, and leaves a clone pinned to a release tag (an ESI account,
   RUNBOOK "The clone of an ESI account") at that tag, saying so. It changes the clone's code and, after a
   change of `requirements_lock.txt`, rebuilds the clone's `.venv` from it; nothing else.
2. **check_contracts**: `governance/check_contracts.py`, every contract the runner holds.
   **dbt_contracts**, beside it: `dbt test --target prod --select path:tests/contracts`, the contracts that dbt's tests hold (#492), through
   `dbt_task` of orchestration/pgdt_pins.py, the one way a DAG runs dbt, in the warehouse writers' pool. It writes nothing: the session is
   read only (`default_transaction_read_only`, from PGOPTIONS), and `dbt/macros/guards.sql` admits the prod target here for `dbt test` alone,
   never storing failures, on a read-only session. It logs in as the prod target's dbt_runner with pgdt_dbt's password file
   (`PGDT_DBT_PASSWORD_FILE`). A failed test fails the task, and ping_alive waits for it.
3. **golden_check**: `governance/golden.py --check`, which re-reads the stored state
   and compares it with the frozen golden reference.
4. **verify**: `governance/verify.py --no-contracts`, the handover check: environment, host,
   role permissions, the unit test suite (pytest), published figures and a live engine run.
5. **ping_alive**: `orchestration/liveness_ping.py verify`, one HTTPS GET to the outside dead-man switch (Healthchecks.io) saying the night finished. It runs only when every
   task before it passed, dbt_contracts included, so a red night sends no ping and the missing ping is the alarm. Nothing but the request leaves the host.
   The check is `pgdt-verify` of `infra/terraform/healthchecks`, and its URL file is `$PGDT_STATE_DIR/secrets/healthchecks_verify.url`,
   in the pinned state folder below; the task prints whether the ping went out, never the URL.

The contracts run once, in the second task, where the UI shows them on their own. `verify.py` is
called with its own `--no-contracts` flag, the one the merge gate uses for the same reason: the
caller has just run them on this same tree. Run twice they took about 24 minutes each, which
passed the 30-minute limit of the last task (and, before this, the 20-minute limit of the
second: the 2026-11-05 run was killed by it with no contract failed).

**It writes nothing.** Every script here reads the database and the files, and
changes no data (the last task makes one outbound request, above). It runs no persist, no ingest, and no map build.

**How it runs.** Each task runs in Ubuntu, in the Linux clone (`~/pgdt/repo`) and its
Linux project environment (`.venv/bin/python`, built from `requirements_lock.txt` by
`orchestration/wsl/install_linux_env.sh`), from the checkout's root, against
`pgdt-db`. There is no fallback to the Windows `.venv` through interop (decision
0009): without the Linux environment the task fails and says so. Each task first
prints the branch and commit it checks, which should be `main`.

**How a task is judged.** By its script's exit code alone: 0 passes, anything else
fails. Nothing reads the output text, and exit code 99 is not treated as "skipped".

**Which database role.** These scripts reach the database through `docker exec`. From Zetrach-Solution/power-grid-dt-history#183 that is
the `pgdt_platform` role by default, read-only. The one place the superuser is asked for is
`check_role_grants.py` (run by verify.py: it needs `SET ROLE` to probe each role's grants), and
every such opt-in is logged to `$PGDT_STATE_DIR/logs/db_superuser.jsonl`, so a run that cannot write
that log fails with `[FATAL]`. The project lead approved this DAG's runs on 2026-09-13.

**Where that log lands.** `PGDT_STATE_DIR` is pinned for every task to the project's state folder
(`PGDT_state`) as this host sees it: the host setting `PGDT_DAG_STATE_DIR` (dt/paths.py, from the
environment or the host env file), not a directory of the clone's own. The log is an audit trail of who
asked for the superuser and when, and the operator reads it from the state folder: one kept inside the
clone would put the DAG's opt-ins where nobody looks. Reading or writing it on a Windows drive is data
only (no program runs from there, decision 0009). Unset, every task refuses, saying so. `DT_DB_SUPERUSER`
is pinned empty, so a caller cannot unlock the superuser for every task; only the script that needs it
sets it for itself.
"""

import datetime
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# The pins (checkout, Linux environment, target database, state directory, no WSL interop) are shared with the
# other DAGs and live in orchestration/pgdt_pins.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import lineage_datasets as lineage  # noqa: E402
from pgdt_pins import (  # noqa: E402,F401
    ENV,
    OWNER,
    PINNED,
    PYTHON,
    REFUSED,
    REPO,
    STATE_DIR,
    SYNC_MINUTES,
    _interop,
    dbt_task,
    sync_command,
)

# What the lineage view shows each task reading, by name (orchestration/lineage_datasets.py; every list is empty where the OpenLineage client is not installed).
_READS = lineage.clone() + lineage.tables(
    "canonical.demand", "canonical.flow", "canonical.node", "canonical.station_features"
)
LINEAGE_INLETS = {"check_contracts": _READS, "golden_check": _READS, "verify": _READS}


def step(task_id, script, minutes):
    """One script from the checkout's root, judged by its exit code."""
    if REFUSED:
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
    return BashOperator(
        task_id=task_id,
        bash_command=(
            f'cd "{REPO}" && '
            f'if [ ! -x "{PYTHON}" ]; then '
            f'echo "no Linux project environment at {PYTHON}: run orchestration/wsl/install_linux_env.sh" >&2; '
            f"exit 1; fi && "
            f'echo "checking $(git rev-parse --abbrev-ref HEAD) at $(git rev-parse --short HEAD)" && '
            f'"{PYTHON}" {script}'
        ),
        env=ENV,
        append_env=True,  # keep PATH and HOME; ENV's values win over the caller's
        skip_on_exit_code=None,  # every non-zero exit fails; 99 must not read as "skipped"
        execution_timeout=datetime.timedelta(minutes=minutes),
        inlets=list(LINEAGE_INLETS.get(task_id, ())),
    )


def sync_step(minutes):
    """First task: fast-forward the Linux clone to main, so the checks below never run stale code.
    It changes the clone's code, and its .venv when requirements_lock.txt changed, and nothing else: no database, no data.
    A clone it cannot fast-forward, or an environment it could not rebuild from the lock, fails the task and everything after it."""
    if REFUSED:
        return step("sync_clone", "", minutes)
    return BashOperator(
        task_id="sync_clone",
        bash_command=sync_command(),
        env=ENV,
        append_env=True,
        skip_on_exit_code=None,
        execution_timeout=datetime.timedelta(minutes=minutes),
        inlets=lineage.repository(),
        outlets=lineage.clone(),
    )


# The daily heartbeat of decision 0022 section 4, verification half: 05:00 Tokyo time, clear of the
# nightly backup (02:00) and of working hours, when the gate runs. It reads and checks only; the digest
# of the queue, the sessions and their contexts is the lead assistant's, not this DAG's.
HEARTBEAT = "0 5 * * *"

with DAG(
    dag_id="pgdt_verify",
    description="Sync the clone, then contracts (the runner's and dbt's tests), golden --check and verify.py, daily at 05:00 JST (IWA-120)",
    schedule=HEARTBEAT,
    start_date=pendulum.datetime(2026, 9, 13, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "read-only", "verification"],
    doc_md=__doc__,
) as dag:
    # the lock wait and, after a lock change, the environment rebuild (pgdt_pins)
    sync = sync_step(SYNC_MINUTES)
    # about 24 min in full (2026-11-05); was 20 and killed the run
    contracts = step("check_contracts", "governance/check_contracts.py", 45)
    golden = step("golden_check", "governance/golden.py --check", 20)
    # the contracts ran in the task above
    verify = step("verify", "governance/verify.py --no-contracts", 30)
    # the outside dead-man switch: the night finished; silence is the alarm
    alive = step("ping_alive", "orchestration/liveness_ping.py verify", 2)
    # the contracts dbt's tests hold (#492), read only, beside the runner's; each query is bounded by dbt_runner's statement_timeout (15 min)
    dbt_contracts = BashOperator(
        **dbt_task("dbt_contracts", "test --select path:tests/contracts", 30, read_only=True)
    )
    sync >> contracts >> golden >> verify >> alive
    sync >> dbt_contracts >> alive
    lineage.enable(dag)
