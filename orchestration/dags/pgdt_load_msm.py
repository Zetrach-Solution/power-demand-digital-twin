"""pgdt_load_msm: JMA MSM-GPV files held from the RISH archive, loaded into public_data.msm_weather on the cadence the catalogue records (issue #743),
then the year's potential PV built from them (#1522).

Loader: dt/ingest/etl_msm_gpv.py --fiscal-year N, as it runs by hand: April to March of N, from the held GRIB2 files only, and rows already loaded
are kept. N is the year of the release event that started the run, else the Param `fiscal_year` of a manual run; with none the loader skips
(#1418). It does not take the database lock, so the task's lock check alone keeps it from meeting another writer. The catalogue's cadence is
`irregular` (migrate_076): a clock run does not load.

The family runs on a release (`on_release`, #1581): RISH's archive is not read (ARCH_REFUSED), so pgdt_release_check reads data/msm/grib
instead, and a fiscal year whose every initial time is held (the `held` rule, etl_msm_gpv.held_years) is an event of the source asset
source.msm, which starts a run that is due whatever the cadence. Landing the year's files is all a person does; a manual run with a year
stays the fallback.

Then pv_potential: dt/foundation/pv_potential.py --apply --fiscal-year N, the same N, writes the year into the estimates schema's pv_regional_gen
when it has no rows, leaves an equal year and fails on a differing one. It is derived from the weather, so `due` judges the weather's cadence alone.

The family, its loaders and their tables are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, through dt/ingest/cadence.py; a manual run always loads), then the
loaders, in the pool pgdt_warehouse_write and only while the database lock is FREE. Each loader task declares its tables as asset outlets.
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
