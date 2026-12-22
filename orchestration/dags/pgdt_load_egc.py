"""pgdt_load_egc: the Electricity and Gas Market Surveillance Commission's (EGC) monthly electricity trading report, sales by voltage class and
utility area, loaded into public_data.area_demand_by_voltage one fiscal year per run (issue #1629, epic #1397).

Loader: dt/ingest/ingest_egc_voltage.py --load --fiscal-year N, as it runs by hand with ALLOW_DB_WRITE=1: it replaces that fiscal year's range of
the table from the twelve held workbooks egc_fy<N>_<YYYY-MM>.xlsx, April N to March N+1, in one transaction. N is the year of the release event
that started the run, else the Param `fiscal_year` of a manual run; with none the loader skips (#1418).

The family runs on a release (`on_release`, #1581), as METI's does: a person fetches and pins the monthly workbooks, so pgdt_release_check reads
data/electricity_survey/egc instead of the EGC's page, and a fiscal year whose twelve workbooks are all held (the `held` rule,
ingest_egc_voltage.held_years) is an event of the source asset source.egc, which starts a run that is due whatever the cadence. Landing the
twelfth workbook is all a person does; a manual run with a year stays the fallback.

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

FAMILY = pgdt_loaders.FAMILIES["egc"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
