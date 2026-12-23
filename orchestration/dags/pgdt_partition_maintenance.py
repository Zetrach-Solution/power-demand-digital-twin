"""pgdt_partition_maintenance: the fiscal-year partitions' premake, as an Airflow task (#1904, epic #1397; decision 0061, decision 0063 point 1).

One task, **premake**, daily: dt/ingest/partition_maintenance.py calls metadata.premake_fiscal_year_partitions()
(db/migrate_202612241200_premake_fiscal_year_partitions.sql), which creates, for every table partitioned RANGE (fiscal_year), each missing one-year
leaf up to the newest year holding a row plus two, and logs the leaves it created. So a newly published year has its leaf before its load, and
dt/ingest/flow_reload.py reads the years it may load from the catalogue. It runs in the warehouse writers' pool and takes the database lock.
The task runs as pgdt_platform, which may execute the function only through pgdt_ingest
(db/migrate_202612241600_ingest_premake_execute.sql; decision 0065).

Retire condition: when the warehouse image ships pg_partman, partman.create_parent with p_premake owns these partitions and this task calls
partman.run_maintenance_proc() instead; the function and this stand-in go.
"""

import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pgdt_pins import OWNER, POOL, enable, task  # noqa: E402

with DAG(
    dag_id="pgdt_partition_maintenance",
    description="Create the next fiscal-year leaves of every table partitioned by fiscal year, from the data held",
    schedule="30 5 * * *",
    start_date=pendulum.datetime(2026, 12, 24, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "partitions"],
    doc_md=__doc__,
) as dag:
    BashOperator(**task("premake", "dt.ingest.partition_maintenance:main", 10), pool=POOL)
    enable(dag)
