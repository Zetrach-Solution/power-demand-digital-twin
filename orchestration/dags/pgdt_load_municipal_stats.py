"""pgdt_load_municipal_stats: e-Stat's housing (2023 Housing and Land Survey) and manufacturing (2020 Census of Manufactures, 2025 Economic
Structure Survey) statistics by municipality, loaded into public_data.estat_housing_2023_*, estat_manufactures_2020_* and
estat_manufacturing_2025_* through dlt (#1226).

Loader: dt/ingest/estat_municipal_stats.py, its callable main with --load, and ALLOW_DB_WRITE=1 on its command alone; it takes the database lock
itself and replaces each table whole. It reads only the workbooks pinned in data/MANIFEST.yaml; fetching them (--fetch) is the operator's step
before, and it refuses to load until every workbook's layout has been checked against the published file. The tables' cadence is `once`
(migrate_202612162000): an edition is loaded once, so the clock loads while a table has no completed load.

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

FAMILY = pgdt_loaders.FAMILIES["municipal_stats"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 16, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
