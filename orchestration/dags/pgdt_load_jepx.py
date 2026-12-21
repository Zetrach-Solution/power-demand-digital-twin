"""pgdt_load_jepx: JEPX's spot market summary files, loaded into public_data.jepx_spot on the cadence the catalogue records (issue #743).

Loader: dt/ingest/jepx_spot.py --load, with ALLOW_DB_WRITE=1 on its command alone; it takes the database lock itself and resumes after any file
already loaded.

The family, its loader and its table are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loader, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its table as an asset outlet.

The family runs on a release too (`on_release`, #1408): a newer fiscal year pgdt_release_check finds on JEPX's page is an event of the source
asset source.jepx, which starts a run that is due whatever the cadence.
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

FAMILY = pgdt_loaders.FAMILIES["jepx"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
