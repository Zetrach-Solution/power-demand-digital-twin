"""pgdt_load_registers: the utilities' published capacity lists and rosters, loaded on the cadence the catalogue records (issue #743).

Loaders, each as it runs by hand: dt/ingest/ingest_chugoku_syscapa.py (public_data.chugoku_syscapa, and Chugoku's rows of haihen_capacity),
ingest_tepco_yosochoryu.py (public_data.tepco_yosochoryu_ss and tepco_yosochoryu_line) and ingest_kansai_official_roster.py, run without `apply`,
so it writes public_data.official_haihen_roster and does not touch the station register. None takes the database lock, so the task's lock
check alone keeps them from meeting another writer. The catalogue's cadence is `irregular` (migrate_076): the clock loads while a table is empty.

The family, its loaders and their tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loaders in order, each in the pool pgdt_warehouse_write and only while the database lock is FREE. Each loader task declares its tables as asset
outlets.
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

FAMILY = pgdt_loaders.FAMILIES["registers"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
