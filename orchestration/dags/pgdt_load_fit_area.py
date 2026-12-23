"""pgdt_load_fit_area: ANRE's FIT/FIP area tables, loaded into public_data.fit_area_pv on the cadence the catalogue records (issue #743).

Loader: dt/ingest/fit_area_tables.py --fetch --load, with ALLOW_DB_WRITE=1 on its command alone. It first lands each quarter's workbook the
page lists and data/ lacks, with its retrieval record. A refused fetch, or a file data/MANIFEST.yaml does not pin yet, fails the task before
any database write: a landed workbook loads only after a reviewed governance/data_manifest.py --write. Then it takes the database lock
itself, and a workbook that already has a successful batch is skipped.

The family, its loader and its table are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loader, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its table as an asset outlet.

The table is a feed of dbt (pgdt_loaders.DBT_FEEDS), so a green load starts pgdt_dbt, which builds fit_pv_installed_capacity (a new 30 September
snapshot becomes that fiscal year's capacity rows) with its tests, the reconciliation with the FY2024 seed among them.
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

FAMILY = pgdt_loaders.FAMILIES["fit_area"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
