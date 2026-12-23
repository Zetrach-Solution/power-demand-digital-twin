"""pgdt_load_area_supply: the utilities' area supply-and-demand records, landed and then loaded into public_data.occto_supply_demand and
public_data.pv_curtailment one utility and fiscal year at a time (issue #1764, epic #1397).

Landing: dt/ingest/ingest_area_jukyu.py --fetch (area_supply_land) lands every ended month the Hokkaido, Tohoku, Shikoku and Okinawa pages
link and data/_area_jukyu lacks, each with its retrieval record; it reads no database and writes no table (#1755). The other six utilities'
files are landed by a person.

Loader: dt/ingest/ingest_area_jukyu.py --fiscal-year N <utilities> (area_supply), as it runs by hand: it replaces that fiscal year's rows of
each named area in both tables, from the area's twelve held monthly files, in one transaction per area. N and the utilities are those of the
release event that started the run, else the Params `fiscal_year` and `utilities` of a manual run; with no year the loader skips (#1418), so a
clock run lands files and loads nothing.

The family runs on a release (`on_release`), per utility: pgdt_release_check reads data/_area_jukyu instead of the utilities' pages, and a
utility's fiscal year whose twelve monthly files are held (the `held` rule with `utilities`, ingest_area_jukyu.held_years) is an event of the
source asset source.area_supply with that utility in its `extra`, which starts a run that loads that utility's year alone.

The family, its tasks and its tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the tasks in
order, in the pool pgdt_warehouse_write and only while the database lock is FREE. The loader task declares its tables as asset outlets.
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

FAMILY = pgdt_loaders.FAMILIES["area_supply"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 23, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
