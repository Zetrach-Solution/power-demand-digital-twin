"""pgdt_load_fit_facilities: ANRE's FIT per-facility certification lists, loaded into public_data.fit_setsubi_pv one fiscal year per run (issue
#743; #1684, epic #1397).

Landing: dt/ingest/ingest_fit_setsubi_national.py --fetch (`fit_setsubi_land`, no database, no outlets) reads the portal's page every run and,
when FY F-1's year-end edition is not held and the portal's edition is saved in FY F (F the current fiscal year), lands its 47 prefecture
workbooks and retrieval.json as data/fit_setsubi/<edition date>, a complete folder or nothing.

Loader: dt/ingest/ingest_fit_setsubi_national.py --load --fiscal-year N, as it runs by hand with ALLOW_DB_WRITE=1: it replaces that fiscal year's
rows (and the rows stored before the table had a year) from the year's held year-end edition, the first complete edition of the 47 prefecture
workbooks saved in FY N+1, in one transaction. N is the year of the release event that started the run, else the Param `fiscal_year` of a
manual run; with none the loader skips (#1418).

Then the location reference, the geocoder of pv_com_mesh (#2075): dt/ingest/isj_location_reference.py's main with --fetch (`isj_land`, no
database, no outlets) lands MLIT's edition after the newest one held as data/isj/<edition>, 47 zips or nothing, and with --load (`isj`)
refreshes public_data.isj_chomoku and isj_city from the newest edition held, through their staging copies and one swap, skipping when every
row's column edition holds it. It is reference data, so `due`
judges the list's cadence without it.

Then pv_com_mesh: dt/foundation/build_pv_com_mesh.py --apply --fiscal-year N, the same N, geocodes that year's facilities into year N's leaf of
public_data.pv_capacity_commercial_cells when it has no rows, leaves an equal year and fails on a differing one (#1963, #1522's rule). It is
derived from the facility list, so `due` judges the list's cadence alone.

The family runs on a release (`on_release`, #1581), as METI's and the EGC's do: pgdt_release_check reads data/fit_setsubi, where the landing
task puts each edition, and a fiscal year whose year-end edition is held (the `held` rule,
ingest_fit_setsubi_national.held_years) is an event of the source asset source.fit_facilities, which starts a run that is due whatever the
cadence. A manual run with a year stays the fallback.

The family, its tasks and its table are declared in orchestration/pgdt_loaders.py, whose docstring says how every loader DAG runs: daily at
15:00 Tokyo time, `due` (the cadence of metadata.table_catalog, monthly here, through dt/ingest/cadence.py; a manual run always loads), then
`fit_setsubi_land`, then the loader, `isj_land`, `isj` and pv_com_mesh, in the pool pgdt_warehouse_write and only while the database lock is FREE. Each writing task
declares its table as an asset outlet.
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

FAMILY = pgdt_loaders.FAMILIES["fit_facilities"]

with DAG(
    **pgdt_loaders.dag_kwargs(FAMILY, __doc__, sdk),
    start_date=pendulum.datetime(2026, 12, 11, tz="Asia/Tokyo"),
) as dag:
    pgdt_loaders.build(FAMILY, BashOperator, Asset)
    enable(dag)  # the provider sends this DAG's runs, its source and its tables to Marquez
