"""pgdt_load_msm: JMA MSM-GPV files held from the RISH archive, loaded into public_data.msm_weather on the cadence the catalogue records (issue #743).

Loader: dt/ingest/etl_msm_gpv.py --fiscal-year N, as it runs by hand: April to March of N, from the held GRIB2 files only, and rows already loaded
are kept. N is the Param `fiscal_year` of a manual run; with none the loader skips (#1418). It does not take the database lock, so the task's lock
check alone keeps it from meeting another writer. The catalogue's cadence is `irregular` (migrate_076): only a manual run of this DAG loads.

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

FAMILY = pgdt_loaders.FAMILIES["msm"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
