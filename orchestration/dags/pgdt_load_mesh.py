"""pgdt_load_mesh: the national 1 km mesh statistics, loaded into public_data.census_mesh_1km, econ_census_mesh_1km and climate_mesh_1km on the cadence the catalogue records (issue #743).

Loaders: dt/ingest/ingest_census_mesh_national.py, ingest_econ_mesh_national.py and ingest_climate_mesh_national.py, each as it runs by hand. Each
downloads a file it does not hold, and the climate loader rebuilds its table. None takes the database lock, so the task's lock check alone keeps
them from meeting another writer. The catalogue's cadence is `once` (one edition each, migrate_076): the clock loads while a table is empty.

The family, its loaders and their tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loaders in order, each in the pool pgdt_warehouse_write and only while the database lock is FREE. Each loader task declares its table as an asset
outlet; the census and climate tables start pgdt_dbt.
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

FAMILY = pgdt_loaders.FAMILIES["mesh"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
