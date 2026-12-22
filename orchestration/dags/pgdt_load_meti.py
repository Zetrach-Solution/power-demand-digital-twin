"""pgdt_load_meti: METI's electric power survey statistics, tables 6-1 and 6-2, loaded into public_data.meti_demand_stats on the cadence the catalogue records (issue #743).

Loader: dt/ingest/ingest_meti_fy2024.py --fiscal-year N, as it runs by hand: it replaces that fiscal year's range of the two tables from the held
workbooks 6-1-N.xlsx and 6-2-N.xlsx, in one transaction. N is the year of the release event that started the run, else the Param
`fiscal_year` of a manual run; with none the loader skips (#1418). It does not take the database lock, so the task's lock check alone keeps it
from meeting another writer.

The family runs on a release (`on_release`, #1581): METI's page refuses automated reads, so pgdt_release_check reads data/meti_demand instead,
and a fiscal year whose two workbooks are both held (the `held` rule, ingest_meti_fy2024.held_years) is an event of the source asset
source.meti, which starts a run that is due whatever the cadence. Landing the two workbooks is all a person does; a manual run with a year
stays the fallback.

The family, its loader and its table are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loader, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its table as an asset outlet.
"""

import pathlib
import sys

import pendulum
from airflow import sdk
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset

# The declarations live in orchestration/pgdt_loaders.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import enable  # noqa: E402

FAMILY = pgdt_loaders.FAMILIES["meti"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
