"""pgdt_verify: PGDT's verification chain, read-only, run daily at 05:00 Tokyo time (IWA-120).

Nine tasks. Three run in order, and a red task skips the ones after it; dbt_contracts, dbt_label_contracts, source_freshness, host_drift, dag_states and
migration_state run beside them. They run the clone
at the release tag the deploy put it at (RUNBOOK, "The clone of an ESI account"), whose `orchestration/dags` is Airflow's DAG bundle;
no task moves the clone.

1. **check_contracts**: `governance/check_contracts.py`, every contract the runner holds.
   **dbt_contracts**, beside it: `dbt test --target prod --select path:tests/contracts`, the contracts that dbt's tests hold (#492), through
   `dbt_task` of orchestration/pgdt_pins.py, the one way a DAG runs dbt, in the warehouse writers' pool. It writes nothing: the session is
   read only (`default_transaction_read_only`, from PGOPTIONS), and `dbt/macros/guards.sql` admits the prod target here for `dbt test`,
   never storing failures, and `dbt source freshness` alone, on a read-only session. It logs in as the prod target's dbt_runner with pgdt_dbt's password file
   (`PGDT_DBT_PASSWORD_FILE`). A failed test fails the task, and the run.
   **dbt_label_contracts**, beside it: `dbt test --target verify_read --select tag:label_tests`, contracts C1, C33 and C34 and the retirement checks,
   the tests that read labelled data (dbt/tests/label_contracts/, #1482). The target logs in as the nightly test identity `pgdt_verify_ro` with the
   password file the release step makes (`PGDT_VERIFY_RO_PASSWORD_FILE`, dt/db/logins.py) and sets the role `pgdt_read`, so the transform role never
   reads labels; `dbt/macros/guards.sql` admits it inside this DAG alone, for `dbt test`, never storing failures, on a read-only session of the
   warehouse of record. A failed test fails the task, and the run.
   **source_freshness**, beside it the same way: `dbt source freshness --target prod --output $PGDT_DAG_STATE_DIR/dbt/sources.json`, over
   every source with a `freshness` block (the rule is in dbt/models/sources_inputs.yml), which the guard admits here too, read only. It is
   on this clock, not after a load, because a source that stops loading starts no load-triggered run (#1642). One file, overwritten each
   day, holds the last results. Then `dt/publish/freshness_rows.py --report-sources` reads that file (#1816): each partition past its error
   threshold becomes one StatsD gauge naming the source, the utility and the period (a completeness source's own query, run per area as the
   same dbt_runner on the same read-only session), and the store's PgdtSourceStale opens one issue per source. The task's exit is the
   reporter's: 0 when every result was reported, errors included; 1 when dbt itself failed (exit 2), a result is a `runtime error`, or the
   file is missing, unreadable or an earlier run's. So the task is red for a fault of the pipeline alone, and a data gap never hides one.
   The fix of a stale source is a load; never a threshold edit.
2. **golden_check**: `governance/golden.py --check`, which re-reads the stored state
   and compares it with the frozen golden reference.
3. **verify**: `governance/verify.py --no-contracts`, the handover check: environment, host,
   role permissions, the unit test suite (pytest), published figures and a live engine run.

**host_drift**, beside them: `orchestration/host/install_user_env.sh --role svc --check`, the installer's report mode (decision 0079). It
compares what the release tag declares (the units and their enable states, the tool pins, the layout and the administrator items) with
the account, and changes nothing. A red run means the host has drifted from git, or the deploy did not converge it. The fix is a deploy,
or a change that makes git say what is wanted; never a hand edit on the host. `DOCKER_HOST` comes from orchestration/wsl/airflow_env.sh.
**dag_states**, beside them: `dt/publish/dag_states.py` (#1892) reads Airflow's own REST API, `GET /api/v2/dags`, and compares it with the
`dag_id`s of orchestration/dags/, every one declared unpaused. Each DAG missing from Airflow, in Airflow but not in git, or paused, is one line
and one StatsD gauge, and the store's PgdtAirflowDagDrift opens one issue per DAG; the task stays green. It then reads lineage back (#1960):
each DAG whose newest finished run of the last 26 hours left no run in Marquez's API (`GET /api/v1/namespaces/{ns}/jobs`, at the provider's
own transport URL) is `no_lineage`, and PgdtLineageNotReceived opens one issue per DAG; with PGDT_LINEAGE=off nothing is judged. It also
compares Airflow's pools (`GET /api/v2/pools`) with the one git declares (#2112): a pool missing, with other slots, or not declared (Airflow's
own default_pool aside) is one gauge, and PgdtAirflowPoolDrift opens one issue per pool. It sends one gauge for each Healthchecks check
infra/terraform/healthchecks/main.tf declares (#2186), and PgdtCheckGone opens one issue per declared check the store does not read from
Healthchecks; a check on the account that git does not declare is no drift, since an apply runs from main ahead of the release tag. It
is red only when Airflow's API, Marquez or git (main.tf among it) cannot be read. It never pauses, unpauses or triggers a DAG (a new DAG starts paused and a person unpauses it), never sets a pool, and writes
nothing to Marquez.
**migration_state**, beside them: `db/flyway/migrate.py --target <t> --report info` (#2061), for the warehouse, then pgdt_pub (skipped when
its setting has no value), through the launcher the release step uses. It reads Flyway's `info -outputType=json` on a read-only session and
compares the database's schema history with the clone's migration files. Each target and state other than Success, Baseline or Below
Baseline (a migration pending, failed, missing and the like) is one StatsD gauge, and the store's PgdtMigrationDrift opens one issue per
target and state; the task stays green. It is red only when Flyway fails, its JSON cannot be read or the sender cannot be built. The fix is a
deploy (re-run the failed `deploy` job) or a new expand-only migration; never a hand edit of `flyway_schema_history`.

**How a night is judged.** By the run's state alone: Airflow's StatsD metrics carry it to the metrics store, whose `pgdt-airflow` rules open an
issue for a failed run or for no success within the DAG's window (decision 0086, conf/observability/rules.yaml). The DAG sends nothing itself.

The contracts run once, in the first task, where the UI shows them on their own. `verify.py` is
called with its own `--no-contracts` flag, the one the merge gate uses for the same reason: the
caller has just run them on this same tree. Run twice they took about 24 minutes each, which
passed the 30-minute limit of the verify task (and, before this, the 20-minute limit of the
contracts task: the 2026-11-05 run was killed by it with no contract failed).

**It writes nothing.** Every script here reads the database and the files, and
changes no data. It runs no persist, no ingest, and no map build.

**How it runs.** Each task runs in Ubuntu, in the Linux clone (`~/pgdt/repo`) and its
Linux project environment (`.venv/bin/python`, built from `requirements_lock.txt` by
`orchestration/wsl/install_linux_env.sh`), from the checkout's root, against
`pgdt-db`. There is no fallback to the Windows `.venv` through interop (decision
0009): without the Linux environment the task fails and says so. Each task first
prints the branch and commit it checks, the release tag's commit.

**How a task is judged.** By its script's exit code alone: 0 passes, anything else
fails. Nothing reads the output text, and exit code 99 is not treated as "skipped".

**Lineage.** check_contracts, golden_check and verify declare the warehouse tables their scripts read as Airflow asset inlets
(orchestration/pgdt_loaders.py, SCRIPTS), and the OpenLineage provider sends them to Marquez with each task run's code version.

**Which database role.** These scripts reach the database through `docker exec`. check_contracts and golden_check only read, and
read as the read layer's login `pgdt_ops_ro` (`READ_ROLE` of orchestration/pgdt_pins.py, `DT_DB_ROLE` on their command lines alone;
decision 0065 point 3). verify uses dt/db's default, `pgdt_platform`. The one superuser opt-in is
`check_role_grants.py` (run by verify.py: it needs `SET ROLE` to probe each role's grants; decision 0064), and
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
from airflow.sdk import DAG, Asset

# The pins (checkout, Linux environment, target database, state directory, no WSL interop) are shared with the
# other DAGs and live in orchestration/pgdt_pins.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import (  # noqa: E402,F401
    DBT_TARGET,
    ENV,
    OWNER,
    PINNED,
    PYTHON,
    READ_ROLE,
    REFUSED,
    REPO,
    STATE_DIR,
    VERIFY_READ_TARGET,
    _interop,
    call,
    dbt_task,
    enable,
)


def step(task_id, script, minutes, role=None, shell=False):
    """One script from the checkout's root, judged by its exit code. `role`, when given, is the docker exec login it runs as: DT_DB_ROLE
    on its command line alone, as pgdt_pipeline's script() sets it; ENV keeps DT_DB_ROLE pinned empty. The tables the script reads are its
    inlets (pgdt_loaders.SCRIPTS). `shell`: `script` is a shell command line, run as it is, not a Python script."""
    path = script.split()[0]
    lineage = pgdt_loaders.lineage(Asset, path) if path in pgdt_loaders.SCRIPTS else {}
    run = f'DT_DB_ROLE={role} "{PYTHON}" {script}' if role else f'"{PYTHON}" {script}'
    if shell:
        run = script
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
            f"{run}"
        ),
        env=ENV,
        append_env=True,  # keep PATH and HOME; ENV's values win over the caller's
        skip_on_exit_code=None,  # every non-zero exit fails; 99 must not read as "skipped"
        execution_timeout=datetime.timedelta(minutes=minutes),
        **lineage,
    )


# The daily heartbeat of decision 0022 section 4, verification half: 05:00 Tokyo time, clear of the
# nightly backup (02:00) and of working hours, when the gate runs. It reads and checks only; the digest
# of the queue, the sessions and their contexts is the lead assistant's, not this DAG's.
HEARTBEAT = "0 5 * * *"
# governance/host_tasks.py's MIGRATE_LAUNCHER, copied: db/flyway/migrate.py has no __main__ guard (the entry-point hook), and a DAG file
# imports nothing of governance/.
MIGRATE_LAUNCHER = "import sys; sys.path.insert(0, sys.argv.pop(1)); import migrate; sys.exit(migrate.main(sys.argv[1:]))"

with DAG(
    dag_id="pgdt_verify",
    description="Contracts (the runner's and dbt's tests, the label tests among them), source freshness, golden --check and verify.py, daily at 05:00 JST (IWA-120)",
    schedule=HEARTBEAT,
    start_date=pendulum.datetime(2026, 9, 13, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "read-only", "verification"],
    doc_md=__doc__,
) as dag:
    # about 24 min in full (2026-11-05); was 20 and killed the run
    contracts = step("check_contracts", "governance/check_contracts.py", 45, role=READ_ROLE)
    golden = step("golden_check", "governance/golden.py --check", 20, role=READ_ROLE)
    # the contracts ran in the task above
    verify = step("verify", "governance/verify.py --no-contracts", 30)
    # the contracts dbt's tests hold (#492), read only, beside the runner's; each query is bounded by dbt_runner's statement_timeout (15 min)
    dbt_contracts = BashOperator(
        **dbt_task("dbt_contracts", "test --select path:tests/contracts", 30, read_only=True)
    )
    # C1, C33 and C34 (#1482), the tests that read labelled data, as the nightly test identity pgdt_verify_ro through pgdt_read, never as dbt_runner
    BashOperator(
        **dbt_task(
            "dbt_label_contracts",
            "test --select tag:label_tests",
            30,
            read_only=True,
            target=VERIFY_READ_TARGET,
        )
    )
    # every source's age against its freshness block (#1642), daily, read only; each errored partition is reported to the metrics store (#1816),
    # and the task is red only for a fault of the pipeline
    sources = f"{STATE_DIR}/dbt/sources.json"
    report = call(
        "dt.publish.freshness_rows:main", f'--report-sources "{sources}" --dbt-target {DBT_TARGET}'
    )
    freshness = f'source freshness --output "{sources}"'
    BashOperator(**dbt_task("source_freshness", freshness, 10, read_only=True, then=report))
    # the host against the release tag's declared state (#1390), beside the chain; it reads only
    drift = "bash orchestration/host/install_user_env.sh --role svc --check"
    step("host_drift", drift, 15, shell=True)
    # the live DAGs against git (#1892): each one missing, extra, paused or with no lineage in Marquez (#1960) is a gauge, and the task is
    # red only when Airflow, Marquez or git cannot be read
    step("dag_states", call("dt.publish.dag_states:main"), 5, shell=True)
    # each migration target's Flyway history against the clone's files (#2061): each drifted state is a gauge, and the task is red only when
    # Flyway, its JSON or the sender fails. Both targets run; the task's exit is the warehouse's unless pub's failed.
    wh, pub = (
        f'"{PYTHON}" -I -c "{MIGRATE_LAUNCHER}" db/flyway --target {t} --report info'
        for t in ("warehouse", "pub")
    )
    step("migration_state", f"{{ {wh}; w=$?; {pub} && exit $w; }}", 5, shell=True)
    contracts >> golden >> verify
    enable(dag)
