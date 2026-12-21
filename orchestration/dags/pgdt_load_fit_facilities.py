"""pgdt_load_fit_facilities: ANRE's FIT per-facility certification lists, loaded into public_data.fit_setsubi_pv on the cadence the catalogue records (issue #743).

Loader: dt/ingest/ingest_fit_setsubi_national.py, as it runs by hand. It reads the publisher's page on every run and downloads a workbook it does
not hold; it does not take the database lock, so the task's lock check alone keeps it from meeting another writer.

The family, its loader and its table are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loader, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its table as an asset outlet.
"""

import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset

# The declarations live in orchestration/pgdt_loaders.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import enable  # noqa: E402

FAMILY = pgdt_loaders.FAMILIES["fit_facilities"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
