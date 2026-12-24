"""pgdt_record_retention: the publication database's record retention, as an Airflow task (#1974, parent #1314; decision 0055).

One task, **pub_retention**, daily: dt/publish/retention.py anonymises the scenario runs of a member who has sent no request for the period of
scenario.scenario_run, then deletes the access log's rows older than the period of metadata.access_log, each period read from the table's
`retention` meta (dbt/models/published/metadata.yml), in batches that each commit on their own. It runs as pub_retention
(db/pub/migrate_pub_202612242100_retention_role.sql), over the DSN in the file the host setting PGDT_PUB_RETENTION_DSN_FILE names, which dt/db
reads in the task's own process (dt/db/client.py, DSN_FILE_ROLES): with the setting unset the task fails, naming it. It writes no warehouse
table, so it runs outside the warehouse writers' pool.

Retire condition: when the publication database runs on a managed PostgreSQL service whose scheduled jobs (pg_cron, or the platform's own) run the two batched
statements as pub_retention, the job moves there and this DAG goes.
"""

import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pgdt_pins import ENV, OWNER, PINNED, enable, paths, task  # noqa: E402

DSN_FILE_VAR = "PGDT_PUB_RETENTION_DSN_FILE"
# The role and the DSN file's path, both pinned in the task's environment and listed in WSLENV, so an inherited value is never used.
RETENTION_ENV = {
    **ENV,
    "DT_DB_ROLE": "pub_retention",
    DSN_FILE_VAR: paths.setting(DSN_FILE_VAR, required=False) or "",
    "WSLENV": ":".join((*PINNED, DSN_FILE_VAR)),
}

with DAG(
    dag_id="pgdt_record_retention",
    description="Anonymise the scenario runs of members with no request for a year and delete the access log's rows past their period",
    schedule="20 4 * * *",
    start_date=pendulum.datetime(2026, 12, 25, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "retention"],
    doc_md=__doc__,
) as dag:
    BashOperator(**task("pub_retention", "dt.publish.retention:main", 30, env=RETENTION_ENV))
    enable(dag)
