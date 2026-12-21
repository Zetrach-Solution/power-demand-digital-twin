"""pgdt_load_railway: MLIT's KSJ railway lines and stations (N02) and station ridership (S12), loaded into public_data.ksj_* through dlt (#1217).

Loader: dt/ingest/ksj_railway.py, its callable main with --load, and ALLOW_DB_WRITE=1 on its command alone; it takes the database lock itself and
replaces each table whole. The tables' cadence is `irregular` (migrate_202612161200): a new KSJ edition is a new file to pin, so only a manual run loads.

The family, its loader and its tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loader, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its tables as asset outlets.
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

FAMILY = pgdt_loaders.FAMILIES["railway"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 16, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
