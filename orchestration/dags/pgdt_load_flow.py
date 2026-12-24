"""pgdt_load_flow: the ten utilities' published power-flow files, loaded into public_data.flow_measured on the cadence the catalogue records (issue #743).

Landing first (#2025): `flow_land` runs dt/ingest/fetch_flow_sources.py `--land`, which fetches every file data/flow_sources.yaml declares
and the data root lacks, through the polite client, writes each once with a <filename>.json retrieval record beside it, and touches no
database and no tracked file; a refused file is named and the task is red. A second run makes no request.

Write-Audit-Publish (#1460). Loaders: dt/ingest/ingest_flow_measured_fy2024.py, ingest_flow_measured_rest.py and ingest_flow_measured_tepco.py (tasks
flow, flow_rest, flow_tepco), each as it runs by hand with `--stage`, `--fiscal-year N` and its utilities: each stages one (utility, fiscal year) into
public_data.flow_measured_audit in one transaction (flow_reload), takes the database lock itself and refuses a clone with tracked changes. `audit` runs
dbt's tests of the staged rows; `publish` (dt/ingest/flow_publish.py) reloads each audited year into public_data.flow_measured through flow_reload,
and a year on hold in data/flow_sources.yaml is staged and audited, and its publish skips with the hold's text.
The year is the release event's (`on_release`, #1408: pgdt_release_check announces a utility's newer year as an event of source.flow, with
`utility` and `fiscal_year` in its `extra`), else the Param `fiscal_year` of a manual run, else none and the loaders skip (#1418). The
catalogue's cadence is `irregular` (migrate_076), so a clock run loads nothing.

The family, its loaders and their tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loaders in order, each in the pool pgdt_warehouse_write and only while the database lock is FREE. Only `publish` declares public_data.flow_measured
as its asset outlet, which starts pgdt_dbt.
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

FAMILY = pgdt_loaders.FAMILIES["flow"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
