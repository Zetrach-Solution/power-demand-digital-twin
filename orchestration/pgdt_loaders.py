"""pgdt_loaders: the public-data loaders Airflow runs, one DAG per source family (issue #743, data-platform plan P1), declared once, here.

Not a DAG file (orchestration/, not dags/) and it imports no Airflow, like pgdt_pins.py: each family's DAG file, orchestration/dags/pgdt_load_<family>.py,
builds its tasks from FAMILIES, and pgdt_dbt builds its asset schedule from DBT_FEEDS, so a table, a loader or a feed of dbt is written in one place.

**Lineage.** A table of the warehouse, or of the publication database pgdt_pub (named pgdt_pub.schema.table, URI under PUB), is an Airflow asset named
by asset_name and asset_uri, here and nowhere else: the loaders' outlets, pgdt_dbt's schedule, and the inlets and outlets of every other DAG's script
tasks (SCRIPTS, through lineage(); estimate_run's plan reads engine_inputs(); scenario_run's steps read and write pgdt_pub). The OpenLineage provider
sends them to Marquez as datasets (RUNBOOK, "Lineage on ESI (Marquez)"), and tests/unit/test_dag_files.py fails on an asset whose table dbt's YAML does
not declare.

**A family's DAG**, every day at CLOCK (15:00 Tokyo time) and by hand, from the clone at the release tag the deploy put it at (no task moves it):
1. **due**: whether this run loads, from the publication cadence the catalogue records for the tables the family loads from its files
   (`metadata.table_catalog.update_freq`, read by dt/ingest/cadence.py; migrate_076 wrote the words). A manual run always loads; a scheduled run
   loads on the days its cadence names and is skipped (exit 99) on the others; it is red when the cadence cannot be judged. No cadence is typed in a
   DAG file or here: the DAG looks every day, and the catalogue says which days load.
2. **one task per loader**, in the order FAMILIES lists them: the loader's module as it is run by hand, with the arguments that make it write.
   Each declares its tables as Airflow asset outlets (asset_name, asset_uri) and the family's published files as its inlet (source_asset), so the
   asset graph reads source -> loader -> table -> pgdt_dbt. A green loader task records an asset event for each table it declares.
   A landing task (`--fetch`, no outlets, no database: `jepx_land`, `egc_land`, `area_supply_land`, `fit_setsubi_land`, `isj_land`; `flow_land`, `--land`)
   comes before the loader that reads its files.
3. **Write-Audit-Publish**, in a family `wap` (flow, #1460): the loaders run with `--stage` and write the audit table (AUDIT_TABLE, their outlet; a landing has neither);
   `audit` runs dbt's tests of it, read only; `publish` (dt/ingest/flow_publish.py) alone has the family's tables as outlets, so pgdt_dbt starts
   only after a green audit and a publish that wrote a year. `audit` runs unless a loader failed, so a run whose loaders all skipped publishes
   what an earlier run staged. A red audit leaves publish not run; a held year, or nothing staged, makes publish skip.

**A release.** pgdt_release_check reads each publisher's page every morning (dt/ingest/release_check.py) and records a newer fiscal year as an
event of the family's source asset, with the year in its `extra`. A family `on_release` is scheduled on CLOCK or that event, whichever comes first;
`due` treats an asset-triggered run as due, and the loaders get the year as PGDT_RELEASE_FISCAL_YEAR.

**One fiscal year per run** (#1418). A loader that loads a fiscal year (`fiscal_year`) is given `--fiscal-year "$FY"`, resolved once: the triggering
event's `extra.fiscal_year`, else the DAG's Param `fiscal_year` a person sets on a manual run, else none, and with none the task exits SKIPPED:
no loader defaults a year. A loader of named utilities (`utilities`) is given the event's `extra.utility`, else the Param `utilities`, else its own
set; a name of another loader of the family is left to that loader, and a loader left with none is skipped. A loader after one that can skip
also waits on `due`, so it runs when `due` was green and nothing upstream failed.

**The database lock and the pool.** Every loader command first asks `dt.db.lock --status` for FREE, as pgdt_pipeline's writers do: a gate, a
migration or another writer that holds it makes the task red. The loaders that take the lock themselves still do; the older loaders that do not
(ingest's census, climate, economic-census, METI, MSM and register loaders) are covered by the check alone, so they run only while nothing else
writes. Every loader and pgdt_dbt's dbt_build runs in the Airflow pool POOL, one slot: two families due on one day queue instead of meeting
at the lock, and a build never starts while a loader writes. orchestration/wsl/start_airflow.sh sets the pool on every start.

**Which writes are unlocked.** The environment is pgdt_pins.ENV (ALLOW_DB_WRITE pinned empty). ALLOW_DB_WRITE=1 is set on the command line of the
loaders whose write is gated by it (`gated`), and of no other.

**What is not here, and why** (the inventory of docs/runbook/airflow_wsl.md, "The loader DAGs", lists every writer):
- dt/ingest/ingest_official_syscapa.py: its --apply is the project lead's to run (pgdt_platform has no write on the seven tables, migrate_018), and
  it is refused without --ack-iwa-109, an acknowledgement a person gives, until the roster's row order is fixed.
- dt/ingest/ingest_chugoku_capacity.py: a second writer of Chugoku's rows of public_data.haihen_capacity, beside ingest_chugoku_syscapa.py; with
  both scheduled, the order of the two would decide the rows. Which one holds them is the data engineer's call.
- dt/ingest/ingest_landuse_mesh_national.py and ingest_dwelling_mesh.py: superseded by dt/grid/rebuild_mesh_1km.py; the land-use loader's own
  docstring says it must not run again (it would double the counts).
- dt/ingest/ingest_matsuo_capacity.py: a person names the file, and the area, on each run.
- fetch_flow_fy2024.py writes files, not the warehouse (fetch_flow_sources.py lands as flow_land); db/flyway/migrate.py, db/e13_freeze.py,
  db/tuning.py and db/dev_database.py change the server, not public data; db/pub/ writes the publication database.
"""

import datetime
import functools
import pathlib
import re
from dataclasses import dataclass

from pgdt_pins import DBT_ENV, ENV, OWNER, POOL, PYTHON, call, dbt_task, in_repo

# POOL, from the pins: the one Airflow pool every writer of the warehouse here runs in (the docstring's "The database lock and the pool"), and every dbt task.
POOL_SLOTS = 1
# The time each family's DAG looks, Tokyo time (start_date's zone): after pgdt_pipeline's latest end (13:27, its docstring's "Why 07:00") and long
# before pgdt_check_results at 04:00. It is when the DAG asks the catalogue, not a cadence: the catalogue decides which days load.
CLOCK = "0 15 * * *"
SKIPPED = 99
DUE_MINUTES = 5
# The warehouse as an asset URI's authority and database: the container by its pgdt name (a name, not an address; docs/architecture/model.yaml `names`) and
# the database dbt's profile connects to (DBT_DBNAME), so a loader's outlet and the dbt source that reads it are one OpenLineage dataset; the namespace
# resolver of orchestration/lineage/openlineage.yml makes pgdt-db:5432 and dbt's 127.0.0.1:15432 one namespace.
WAREHOUSE = f"postgres://pgdt-db:5432/{DBT_ENV['DBT_DBNAME']}"
# The publication database likewise: its host is the Compose service and container name pgdt_pub (docker-compose.yml, service pgdt_pub;
# docs/architecture/model.yaml, entry pub_db), on the server's own port, and its database is pgdt_pub (dbt/dbt_project.yml vars pub_target, lake_target).
PUB_DATABASE = "pgdt_pub"
PUB = f"postgres://pgdt_pub:5432/{PUB_DATABASE}"
SOURCE_SCHEME = (
    "pgdt-source"  # a family's published files, as the loaders read them from the private data root
)

# dt.db.lock --status exits 0 only for FREE (1 held, 2 stale, 3 unusable): anything else stops the task before it writes.
CHECK_LOCK = (
    f'"{PYTHON}" -m dt.db.lock --status >&2 || '
    '{ echo "the development database lock is not FREE; refusing to write" >&2; exit 1; }'
)
CADENCE = "dt.ingest.cadence:main"
TABLE = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*")
PUB_TABLE = re.compile(rf"{PUB_DATABASE}\.([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)")


@dataclass(frozen=True)
class Loader:
    """One loader: `run` is pgdt_pins.call's (a module that is an entry point, or pkg.mod:name), `args` what makes it write, `writes` the tables it
    replaces or adds rows to (its asset outlets; the side records metadata.raw_ingestion, source_catalog and canonical.correction_log are not
    listed), `gated` whether its write needs ALLOW_DB_WRITE=1, `minutes` its time limit. `fiscal_year`: it loads the one year
    `--fiscal-year N` names; `utilities`: the utilities it loads, named after that (its module's REGIONS). `derived`: it builds its tables from
    what the family's other loaders wrote, not from published files, so it runs on their cadence and `due` judges only theirs (#1522).
    `reference`: it loads reference data the family's tables are built with, landed with the family and on its cadence, which `due` judges
    without it (MLIT's location reference, #2075)."""

    task_id: str
    run: str
    minutes: int
    writes: tuple[str, ...]
    args: str = ""
    gated: bool = False
    fiscal_year: bool = False
    utilities: tuple[str, ...] = ()
    derived: bool = False
    reference: bool = False


@dataclass(frozen=True)
class Family:
    """One source family: its DAG's id is `pgdt_load_<key>`; `source` names the published files its loaders read. `on_release`: its DAG also
    runs on a release the watcher announces (an event of its source asset, pgdt_release_check), for a family whose loaders read the publisher's
    latest edition with no year in their code."""

    key: str
    source: str
    loaders: tuple[Loader, ...]
    on_release: bool = False
    wap: bool = False  # Write-Audit-Publish (#1460): its loaders stage, `audit` tests the stage, `publish` writes its tables (build)

    @property
    def dag_id(self):
        return f"pgdt_load_{self.key}"

    @property
    def tables(self):
        return tuple(dict.fromkeys(t for loader in self.loaders for t in loader.writes))

    @property
    def source_tables(self):
        """The tables loaded from the family's published files: the ones whose catalogue cadence `due` judges (a derived or reference table
        follows them)."""
        return tuple(
            dict.fromkeys(
                t
                for loader in self.loaders
                if not (loader.derived or loader.reference)
                for t in loader.writes
            )
        )

    @property
    def yearly(self):
        """Whether a loader of the family loads a named fiscal year: its DAG then has the Param `fiscal_year`."""
        return any(loader.fiscal_year for loader in self.loaders)

    @property
    def utilities(self):
        return tuple(u for loader in self.loaders for u in loader.utilities)


FLOW = "public_data.flow_measured"
# The ten utilities whose areas the area supply-demand loader loads, as its module names them in capitals (ingest_area_jukyu.AREA)
AREA_UTILITIES = (
    "HOKKAIDO",
    "TOHOKU",
    "TEPCO",
    "CHUBU",
    "HOKURIKU",
    "KANSAI",
    "CHUGOKU",
    "SHIKOKU",
    "KYUSHU",
    "OKINAWA",
)
FAMILIES = {
    f.key: f
    for f in (
        Family(
            "flow",
            "the ten utilities' published power-flow files (data/flow_sources.yaml)",
            (
                # Landing, not loading (#2025): every file data/flow_sources.yaml declares and the data root lacks; no database, no stage.
                Loader("flow_land", "dt.ingest.fetch_flow_sources", 60, (), args="--land"),
                Loader(
                    "flow",
                    "dt.ingest.ingest_flow_measured_fy2024",
                    120,
                    (FLOW,),
                    fiscal_year=True,
                    utilities=("CHUGOKU", "SHIKOKU", "KYUSHU", "CHUBU"),
                ),
                Loader(
                    "flow_rest",
                    "dt.ingest.ingest_flow_measured_rest",
                    120,
                    (FLOW,),
                    fiscal_year=True,
                    utilities=("TOHOKU", "KANSAI", "HOKKAIDO", "HOKURIKU", "OKINAWA"),
                ),
                Loader(
                    "flow_tepco",
                    "dt.ingest.ingest_flow_measured_tepco",
                    90,
                    (FLOW,),
                    fiscal_year=True,
                    utilities=("TEPCO",),
                ),
            ),
            on_release=True,  # PR #1413 announces a utility's newer year; a year on hold is staged and audited, and its publish skips
            wap=True,
        ),
        Family(
            "jepx",
            "JEPX's spot market summary files",
            (
                # Landing, not loading (#1796): the ended years the spot page names after the newest held one; no database.
                Loader("jepx_land", "dt.ingest.jepx_spot", 20, (), args="--fetch"),
                Loader(
                    "jepx_spot",
                    "dt.ingest.jepx_spot",
                    30,
                    ("public_data.jepx_spot",),
                    args="--load",
                    gated=True,
                ),
            ),
            on_release=True,  # dt/ingest/jepx_spot.py pinned_files(): every spot_summary_<FY>.csv held, no year in the code
        ),
        Family(
            "holidays",
            "the Cabinet Office's national-holiday list",
            (
                Loader(
                    "national_holidays",
                    "dt.ingest.national_holidays",
                    10,
                    ("public_data.national_holiday",),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "railway",
            "MLIT's KSJ railway (N02) and station ridership (S12) files",
            (
                Loader(
                    "ksj_railway",
                    "dt.ingest.ksj_railway:main",
                    20,
                    tuple(
                        f"public_data.{t}"
                        for t in (
                            "ksj_railway_line",
                            "ksj_railway_station",
                            "ksj_station_ridership",
                            "ksj_railway_class",
                            "ksj_institution_type",
                            "ksj_ridership_duplicate_code",
                            "ksj_ridership_data_code",
                        )
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "zoning",
            "MLIT's KSJ A55 zoning files (2024 edition)",
            (
                Loader(
                    "ksj_zoning",
                    "dt.ingest.ksj_zoning:main",
                    240,
                    tuple(
                        f"public_data.{t}"
                        for t in ("ksj_zoning", "ksj_zoning_youto", "ksj_zoning_mesh500")
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "econ_census",
            "e-Stat's 2021 Economic Census half-mesh files (T001162, T001165)",
            (
                Loader(
                    "estat_econ_census_2021",
                    "dt.ingest.estat_econ_census_2021:main",
                    180,
                    tuple(
                        f"public_data.{t}"
                        for t in (
                            "estat_econ_census_2021_mesh500_industry",
                            "estat_econ_census_2021_mesh500_size",
                            "estat_econ_census_2021_indicator",
                        )
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "municipal_stats",
            "e-Stat's housing (2023) and manufacturing (2020, 2025) workbooks by municipality",
            (
                Loader(
                    "estat_municipal_stats",
                    "dt.ingest.estat_municipal_stats:main",
                    60,
                    tuple(
                        f"public_data.{t}"
                        for t in (
                            "estat_housing_2023_municipality",
                            "estat_manufactures_2020_municipality",
                            "estat_manufacturing_2025_municipality",
                            "estat_housing_2023_indicator",
                            "estat_manufactures_2020_indicator",
                            "estat_manufacturing_2025_indicator",
                        )
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "plateau",
            "PLATEAU's building data in the lake (bronze.plateau_building, read from the CityGML zips)",
            (
                Loader(
                    "plateau_buildings",
                    "dt.ingest.plateau_buildings:main",
                    120,
                    tuple(
                        f"public_data.{t}"
                        for t in (
                            "plateau_building_mesh500",
                            "plateau_building_usage",
                            "plateau_municipality",
                        )
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "pop_census",
            "e-Stat's 2020 Population Census half-mesh files (T001141, T001144, T001194)",
            (
                Loader(
                    "estat_pop_census_2020",
                    "dt.ingest.estat_pop_census_2020:main",
                    240,
                    tuple(
                        f"public_data.{t}"
                        for t in (
                            "estat_pop_census_2020_mesh500_households",
                            "estat_pop_census_2020_mesh500_labour_commuting",
                            "estat_pop_census_2020_mesh500_housing",
                            "estat_pop_census_2020_indicator",
                        )
                    ),
                    args="--load",
                    gated=True,
                ),
            ),
        ),
        Family(
            "fit_area",
            "ANRE's FIT/FIP area tables",
            (
                Loader(
                    "fit_area_tables",
                    "dt.ingest.fit_area_tables",
                    30,
                    ("public_data.fit_area_pv",),
                    args="--fetch --load",  # lands the quarters the page lists and data/ lacks, then loads (#1734)
                    gated=True,
                ),
            ),
        ),
        Family(
            "fit_facilities",
            "ANRE's FIT per-facility certification lists",
            (
                # Landing, not loading: the portal's edition when FY N-1's year-end one is not held and it is saved in FY N; no database.
                Loader(
                    "fit_setsubi_land",
                    "dt.ingest.ingest_fit_setsubi_national",
                    30,
                    (),
                    args="--fetch",
                ),
                Loader(
                    "fit_setsubi",
                    "dt.ingest.ingest_fit_setsubi_national",
                    120,
                    ("public_data.fit_setsubi_pv",),
                    args="--load",
                    gated=True,
                    fiscal_year=True,
                ),
                # MLIT's location reference, the geocoder of pv_com_mesh (#2075): the edition after the newest held, 47 zips or none; no database.
                Loader(
                    "isj_land",
                    "dt.ingest.isj_location_reference:main",
                    30,
                    (),
                    args="--fetch",
                    reference=True,
                ),
                # The newest edition held, a full refresh of both tables through dlt; skipped when their rows hold it already.
                Loader(
                    "isj",
                    "dt.ingest.isj_location_reference:main",
                    60,
                    ("public_data.isj_chomoku", "public_data.isj_city"),
                    args="--load",
                    gated=True,
                    reference=True,
                ),
                # The year's commercial PV cells, a partition geocoded from the facility list above (#1963): it adds a year with no rows,
                # leaves an equal year as it is and fails on a differing one, as the msm family's pv_potential does (#1522).
                Loader(
                    "pv_com_mesh",
                    "dt.foundation.build_pv_com_mesh:main",
                    60,
                    ("public_data.pv_capacity_commercial_cells",),
                    args="--apply",
                    gated=True,
                    fiscal_year=True,
                    derived=True,
                ),
            ),
            on_release=True,  # its `held` rule: a year whose year-end edition, 47 workbooks, is held (dt/ingest/ingest_fit_setsubi_national.py held_years)
        ),
        Family(
            "meti",
            "METI's electric power survey statistics, tables 6-1 and 6-2",
            (
                Loader(
                    "meti_demand",
                    "dt.ingest.ingest_meti_fy2024",
                    20,
                    ("public_data.meti_demand_stats",),
                    fiscal_year=True,
                ),
            ),
            on_release=True,  # its `held` rule: a year whose two workbooks are held (dt/ingest/ingest_meti_fy2024.py held_years)
        ),
        Family(
            "egc",
            "the EGC's monthly electricity trading report, sales by voltage class and utility area",
            (
                # Landing, not loading (#1784): the ended months the report page links and data/electricity_survey/egc lacks; no database.
                Loader("egc_land", "dt.ingest.ingest_egc_voltage", 20, (), args="--fetch"),
                Loader(
                    "egc_sales",
                    "dt.ingest.ingest_egc_voltage",
                    20,
                    ("public_data.area_demand_by_voltage",),
                    args="--load",
                    gated=True,
                    fiscal_year=True,
                ),
            ),
            on_release=True,  # its `held` rule: a year whose twelve monthly workbooks are held (dt/ingest/ingest_egc_voltage.py held_years)
        ),
        Family(
            "mesh",
            "the national 1 km mesh statistics (e-Stat census and economic census, MLIT climate normals)",
            (
                Loader(
                    "census_mesh",
                    "dt.ingest.ingest_census_mesh_national",
                    120,
                    ("public_data.census_mesh_1km",),
                ),
                Loader(
                    "econ_mesh",
                    "dt.ingest.ingest_econ_mesh_national",
                    120,
                    ("public_data.econ_census_mesh_1km",),
                ),
                Loader(
                    "climate_mesh",
                    "dt.ingest.ingest_climate_mesh_national",
                    120,
                    ("public_data.climate_mesh_1km",),
                ),
            ),
        ),
        Family(
            "msm",
            "JMA MSM-GPV files held from the RISH archive",
            (
                Loader(
                    "msm_weather",
                    "dt.ingest.etl_msm_gpv",
                    180,
                    ("public_data.msm_weather",),
                    fiscal_year=True,
                ),
                # The year's potential PV, a partition of pv_regional_gen built from the weather above (#1522): it adds a year with no
                # rows, leaves an equal year as it is and fails on a differing one, so a scheduled run never replaces a stored year.
                Loader(
                    "pv_potential",
                    "dt.foundation.pv_potential:main",
                    60,
                    ("estimates.pv_regional_gen",),
                    args="--apply",
                    gated=True,
                    fiscal_year=True,
                    derived=True,
                ),
            ),
            on_release=True,  # its `held` rule: a year whose every initial time is held (dt/ingest/etl_msm_gpv.py held_years)
        ),
        Family(
            "area_supply",
            "the utilities' monthly area supply-and-demand record files",
            (
                # Landing, not loading (#1755): the ended months the four listing pages link and data/_area_jukyu lacks; no database.
                Loader("area_supply_land", "dt.ingest.ingest_area_jukyu", 30, (), args="--fetch"),
                # One year of the named utilities' areas, from their twelve held files; it reads no ALLOW_DB_WRITE, so it is not gated.
                Loader(
                    "area_supply",
                    "dt.ingest.ingest_area_jukyu",
                    30,
                    ("public_data.occto_supply_demand", "public_data.pv_curtailment"),
                    fiscal_year=True,
                    utilities=AREA_UTILITIES,
                ),
            ),
            on_release=True,  # its `held` rule, per utility: a utility's year whose twelve monthly files are held (ingest_area_jukyu.held_years)
        ),
        Family(
            "registers",
            "the utilities' published capacity lists and rosters",
            (
                Loader(
                    "chugoku_syscapa",
                    "dt.ingest.ingest_chugoku_syscapa",
                    15,
                    ("public_data.chugoku_syscapa", "public_data.haihen_capacity"),
                ),
                Loader(
                    "tepco_yosochoryu",
                    "dt.ingest.ingest_tepco_yosochoryu",
                    30,
                    ("public_data.tepco_yosochoryu_ss", "public_data.tepco_yosochoryu_line"),
                ),
                Loader(
                    "kansai_roster",
                    "dt.ingest.ingest_kansai_official_roster",
                    30,
                    ("public_data.official_haihen_roster",),
                ),
            ),
        ),
    )
}

# The warehouse tables a loader writes that a dbt source reads, and that source's selector: an event of the table starts pgdt_dbt, which builds
# what reads them (`source:<name>+`). public_data.flow_estimation_input is the view over flow_measured that dbt reads (flow_measured itself is
# outside dbt, usage source); the census, climate and FIT area tables are read as themselves.
DBT_FEEDS = {
    FLOW: "public_data.flow_estimation_input",
    "public_data.census_mesh_1km": "public_data_fit_census.census_mesh_1km",
    "public_data.climate_mesh_1km": "public_data_climate.climate_mesh_1km",
    "public_data.fit_area_pv": "public_data.fit_area_pv",
}


@dataclass(frozen=True)
class Tables:
    """The tables a script of a DAG task reads and writes: its asset inlets and outlets, each a warehouse schema.table by its pgdt name, or a publication
    database pgdt_pub.schema.table (asset_name). Only what dbt's YAML declares (a source or a model) can be named; a table it does not declare is left
    out until it does."""

    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()


_ESTIMATE_INPUTS = (
    "canonical.haihen_roster",
    "canonical.mesh_substation_allocation",
    "canonical.substation_pv",
    "estimates.substation_master",
    "public_data.census_mesh_1km",
    "public_data.econ_census_mesh_1km",
    "public_data.flow_estimation_input",
    "public_data.pv_curtailment",
)
_RUN = "pgdt_pub.scenario.scenario_run"
# What the scripts the DAGs run read and write in the warehouse, by the script (or module) as the task runs it; each DAG declares them through lineage().
SCRIPTS = {
    "dt.training.p0_phantom_lf": Tables(
        reads=(
            "canonical.haihen_roster",
            "canonical.mesh_substation_allocation",
            "estimates.substation_master",
            "public_data.area_demand_by_voltage",
            "public_data.census_mesh_1km",
            "public_data.econ_census_mesh_1km",
            "validation.station_key_map",
            "validation.tepco_bank_fy2024_full",
        )
    ),
    "pipelines/persist_stage2_fy2024.py": Tables(
        reads=_ESTIMATE_INPUTS, writes=("estimates.estimated_demand", "estimates.estimation_run")
    ),
    "pipelines/sync_canonical.py": Tables(
        reads=(
            "canonical.node",
            "estimates.estimated_demand_fy2024",
            "estimates.substation_master",
            "validation.station_key_map",
        ),
        writes=(
            "canonical.correction_log",
            "canonical.demand",
            "canonical.node",
            "validation.station_key_map",
        ),
    ),
    "dt/validate/publish_capture.py": Tables(
        reads=(
            "estimates.estimated_demand",
            "public_data.area_demand_by_voltage",
            "public_data.meti_demand_stats",
            "public_data.occto_supply_demand",
            "public_data.pv_curtailment",
        ),
        writes=("canonical.correction_log", "estimates.estimation_run"),
    ),
    "dt/validate/stage2_monthly_blend.py": Tables(
        reads=(
            *_ESTIMATE_INPUTS,
            "public_data.area_demand_by_voltage",
            "validation.flow_lt_truth",
            "validation.tepco_bank_fy2024_full",
        )
    ),
    "dt/publish/gen_key_numbers.py": Tables(
        reads=(
            "canonical.demand",
            "canonical.station_features",
            "estimates.estimated_demand",
            "estimates.estimation_run",
            "estimates.substation_master",
            "metadata.raw_ingestion",  # four columns: the input_coverage staleness test (dt/ingest/coverage_refresh.py)
            "public_data.input_coverage",
            "validation.station_key_map",
        )
    ),
    "governance/check_contracts.py": Tables(
        reads=(
            "canonical.correction_log",
            "canonical.mesh_grid",
            "canonical.mesh_substation_allocation",
            "estimates.pv1_totalgen_regional",
            "estimates.substation_master",
            "public_data.census_mesh_1km",
            "public_data.econ_census_mesh_1km",
            "public_data.flow_estimation_input",
            "public_data.flow_input_hold",
            "public_data.flow_measured",
            "validation.flow_truth_membership",
            "validation.flow_truth_rule",
            "validation.flow_truth_year",
        )
    ),
    "governance/golden.py": Tables(
        reads=(
            "canonical.demand",
            "estimates.estimated_demand",
            "public_data.area_demand_by_voltage",
        )
    ),
    "governance/verify.py": Tables(
        reads=("canonical.demand", "canonical.flow", "canonical.node", "canonical.station_features")
    ),
    "dt/publish/freshness_rows.py": Tables(reads=("public_data.input_coverage",)),
    # scenario_run's steps, in the publication database: the tables of the SQL constants of pddt_scenarios.job (RunStore) and pub_source
    # (PubBaseCaseSource). plan also reads metadata.build_info, the published build its base case resolves to (PubBaseCaseSource.build).
    "pddt_scenarios.job:plan_main": Tables(
        reads=(_RUN, "pgdt_pub.metadata.build_info"), writes=(_RUN,)
    ),
    "pddt_scenarios.job:run_area_main": Tables(
        reads=(
            "pgdt_pub.pub.station_series",
            "pgdt_pub.pub.station",
            "pgdt_pub.metadata.build_info",
        )
    ),
    "dt.publish.base_case_headroom:main": Tables(
        reads=(
            "pgdt_pub.metadata.build_info",
            "pgdt_pub.metadata.build_definition",
            "pgdt_pub.pub.station",
            "pgdt_pub.pub_internal.station_internal",
            "pgdt_pub.pub.station_series",
        )
    ),
    # serve's dbt build on the lake target: it appends the run's served results in pgdt_pub (its inlets, the Iceberg results, are the DAG's)
    "dbt build --select tag:scenario_lake": Tables(
        writes=("pgdt_pub.scenario.scenario_result_kpi", "pgdt_pub.scenario.scenario_result_hourly")
    ),
    "pddt_scenarios.job:succeed_main": Tables(writes=(_RUN,)),
    "pddt_scenarios.job:fail_main": Tables(writes=(_RUN,)),
}

DBT_DIR = pathlib.Path(__file__).resolve().parents[1] / "dbt"
ENGINE_INPUTS_FILE = (
    DBT_DIR / "models" / "engine_inputs" / "substation_load" / "_substation_load__models.yml"
)


def engine_inputs():
    """The contracted engine input models, <prod schema>.<model>, as dt/registry/model_inputs.py exports them: every model of their properties file
    with `meta.engine_input`, in the prod target's schema (dbt_project.yml vars.target_schemas.prod). Read from dbt's YAML, never listed here."""
    import yaml  # Airflow's own dependency, and the engine's

    schema = yaml.safe_load((DBT_DIR / "dbt_project.yml").read_text(encoding="utf-8"))["vars"][
        "target_schemas"
    ]["prod"]
    found = []
    for m in (yaml.safe_load(ENGINE_INPUTS_FILE.read_text(encoding="utf-8")) or {}).get(
        "models"
    ) or []:
        meta = {**(m.get("meta") or {}), **((m.get("config") or {}).get("meta") or {})}
        if meta.get("engine_input"):
            found.append(f"{schema}.{m['name']}")
    return tuple(found)


def lineage(asset, script):
    """`inlets` and `outlets` of the task that runs `script` (a key of SCRIPTS), for its operator: the tables it reads and writes, as assets."""
    tables = SCRIPTS[script]
    return {"inlets": assets(asset, *tables.reads), "outlets": assets(asset, *tables.writes)}


# The schema written here by its pgdt name, and the dbt source that names the schema it is on the warehouse today (the naming registry, docs/architecture/
# model.yaml `names`; dt.db.client.ESTIMATES_SCHEMA): an asset names the table as the warehouse does, which is what dbt-ol names it too.
ESTIMATES = "estimates"


@functools.cache
def _estimates_schema():
    import yaml

    for p in sorted((DBT_DIR / "models").glob("sources*.yml")):
        for s in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("sources") or []:
            if s["name"] == ESTIMATES:
                return s.get("schema", ESTIMATES)
    raise LookupError(f"dbt's YAML declares no source {ESTIMATES!r}")


def asset_name(table, database=None):
    """The asset's name: the warehouse table, schema.table, the estimates schema written by its pgdt name (ESTIMATES) and named as the warehouse names it;
    or, with `database` PUB_DATABASE (or a name already pgdt_pub.schema.table), the publication database's table as pgdt_pub.schema.table, so it never
    meets a warehouse name. Which tables exist is dbt's YAML (tests/unit/test_dag_files.py holds every asset to it)."""
    if pub := PUB_TABLE.fullmatch(table):
        table, database = pub.group(1), PUB_DATABASE
    if database not in (None, PUB_DATABASE):
        raise ValueError(
            f"{database!r} is not a database an asset names: the warehouse (none) or {PUB_DATABASE}"
        )
    if not TABLE.fullmatch(table):
        raise ValueError(f"{table!r} is not a table, schema.table")
    if database:
        return f"{PUB_DATABASE}.{table}"
    schema, _, name = table.partition(".")
    return f"{_estimates_schema()}.{name}" if schema == ESTIMATES else table


def asset_uri(table, database=None):
    """The asset's URI: the table in its database, postgres://<host>:<port>/<database>/<schema>/<table> (WAREHOUSE or PUB), the form Airflow's postgres
    provider takes and converts into the OpenLineage dataset <database>.<schema>.<table> in the namespace postgres://<host>:<port>."""
    name = asset_name(table, database)
    if pub := PUB_TABLE.fullmatch(name):
        schema, _, rel = pub.group(1).partition(".")
        return f"{PUB}/{schema}/{rel}"
    schema, _, rel = name.partition(".")
    return f"{WAREHOUSE}/{schema}/{rel}"


def assets(asset, *tables):
    """The tables (warehouse schema.table, or pgdt_pub.schema.table) as Airflow assets, built with the Asset class the DAG file passes in: a task's
    `inlets=` or `outlets=`."""
    return [asset(name=asset_name(t), uri=asset_uri(t)) for t in tables]


def source_asset(family):
    """(name, uri) of the family's published files, the loaders' inlet."""
    return f"source.{family.key}", f"{SOURCE_SCHEME}://{family.key}"


def dbt_selection():
    """What an asset-triggered run of pgdt_dbt builds: everything downstream of each dbt source a loader feeds."""
    return " ".join(f"source:{s}+" for s in DBT_FEEDS.values())


def _bash(task_id, body, minutes, skip=None, pool=None):
    kw = {
        "task_id": task_id,
        "bash_command": in_repo(body),
        "env": ENV,
        "append_env": True,  # keep PATH and HOME; ENV's values win over the caller's
        "skip_on_exit_code": skip,  # None: every non-zero exit fails
        "execution_timeout": datetime.timedelta(minutes=minutes),
    }
    if pool:
        kw["pool"] = pool
    return kw


def due_task(family):
    """The keyword arguments of `due`: dt/ingest/cadence.py for the family's source tables and this run's id; exit 99 skips the loaders."""
    tables = " ".join(family.source_tables)
    return _bash(
        "due",
        call(CADENCE, f'--run-id "${{AIRFLOW_CTX_DAG_RUN_ID:-}}" {tables}'),
        DUE_MINUTES,
        skip=SKIPPED,
    )


NO_YEAR = "no fiscal year named: a clock run loads only a year an event or a person names"


def loader_args(loader, stage=False):
    """The loader's arguments in its task: its own, `--stage` in a `wap` family (not for a landing, which writes no table), then
    `--fiscal-year "$FY"` and the utilities `$MINE` the task resolved (resolve_year)."""
    year = '--fiscal-year "$FY"' if loader.fiscal_year else ""
    staged = STAGE if stage and loader.writes else ""
    return " ".join(
        a for a in (loader.args, staged, year, "$MINE" if loader.utilities else "") if a
    )


def resolve_year(loader, family_utilities=()):
    """The shell that resolves the run's year once (the event's, else the Param's) into FY, and the loader's utilities into MINE; it exits
    SKIPPED with no year or no utility of this loader's, and red on a year that is not one or a utility the family does not load. Every
    word in MINE is one of the loader's own, so it is safe unquoted."""
    if not loader.fiscal_year:
        return ""
    sh = (
        f'FY="${{{RELEASE_YEAR_ENV}:-${{{PARAM_YEAR_ENV}:-}}}}"; '
        f'if [ -z "$FY" ]; then echo "{NO_YEAR}" >&2; exit {SKIPPED}; fi; '
        'case "$FY" in [12][0-9][0-9][0-9]) ;; *) echo "fiscal year $FY is not a year" >&2; exit 1 ;; esac; '
    )
    if loader.utilities:
        own, every = " ".join(loader.utilities), " ".join(family_utilities or loader.utilities)
        sh += (
            f'NAMED="${{{RELEASE_UTILITY_ENV}:-${{{PARAM_UTILITIES_ENV}:-{own}}}}}"; MINE=""; '
            "for u in ${NAMED^^}; do "
            f'case " {every} " in *" $u "*) ;; *) echo "$u is not a utility this family loads" >&2; exit 1 ;; esac; '
            f'case " {own} " in *" $u "*) MINE="$MINE $u" ;; esac; done; '
            f'if [ -z "$MINE" ]; then echo "{loader.task_id} loads none of $NAMED" >&2; exit {SKIPPED}; fi; '
        )
    return sh


def loader_task(loader, on_release=False, family_utilities=(), stage=False):
    """The keyword arguments of one loader's task: its year and utilities resolved (resolve_year), the lock must be FREE, then the loader as it
    runs by hand (with `--stage` when `stage`); ALLOW_DB_WRITE=1 on its command alone when its write is gated by it. In a family `on_release`,
    PGDT_RELEASE_FISCAL_YEAR is the fiscal year of the release event that started the run (its `extra`), empty in a run the clock or a person started."""
    unlock = "ALLOW_DB_WRITE=1 " if loader.gated else ""
    kw = _bash(
        loader.task_id,
        f"{resolve_year(loader, family_utilities)}{CHECK_LOCK}; {unlock}{call(loader.run, loader_args(loader, stage))}",
        loader.minutes,
        skip=SKIPPED if loader.fiscal_year else None,
        pool=POOL,
    )
    env = dict(kw["env"])
    if on_release:
        env[RELEASE_YEAR_ENV] = RELEASE_YEAR
    if loader.fiscal_year:
        env[RELEASE_YEAR_ENV] = env.get(RELEASE_YEAR_ENV, "")
        env[PARAM_YEAR_ENV] = PARAM_YEAR
    if loader.utilities:
        env[RELEASE_UTILITY_ENV] = RELEASE_UTILITY if on_release else ""
        env[PARAM_UTILITIES_ENV] = PARAM_UTILITIES
    kw["env"] = env
    return kw


def _release_extra(key):
    """The `extra[key]` of the source asset's event that started an asset-triggered run, read by Airflow's template from the run's context
    (`triggering_asset_events`); empty in a run the clock or a person started."""
    return (
        "{% for events in triggering_asset_events.values() %}{% if loop.first and events %}"
        "{{ events[-1].extra.get('" + key + "', '') }}{% endif %}{% endfor %}"
    )


RELEASE_YEAR_ENV = "PGDT_RELEASE_FISCAL_YEAR"
RELEASE_YEAR = _release_extra("fiscal_year")
RELEASE_UTILITY_ENV = "PGDT_RELEASE_UTILITY"
RELEASE_UTILITY = _release_extra("utility")
# The DAG's Params, which a person sets when triggering a run by hand (dag_kwargs); None renders empty.
PARAM_YEAR_ENV = "PGDT_FISCAL_YEAR"
PARAM_YEAR = "{{ params.fiscal_year if params.fiscal_year is not none else '' }}"
PARAM_UTILITIES_ENV = "PGDT_UTILITIES"
PARAM_UTILITIES = "{{ (params.utilities or []) | join(' ') }}"
# A loader after one that can skip: it waits on `due` too, and runs when one upstream succeeded and none failed.
AFTER_A_SKIP = "none_failed_min_one_success"
TOKYO = "Asia/Tokyo"
# The release watcher's alias: pgdt_release_check's `announce` adds each release as an event of a family's source asset through it.
RELEASE_ALIAS = "source-release"


RELEASE_CHECK = "dt.ingest.release_check:main"
RELEASE_CHECK_MINUTES = 15


def release_check_task():
    """The keyword arguments of pgdt_release_check's `check`: it reads the publishers' pages and writes nothing, so no lock and no pool. Its last
    line of output, the JSON list of rows, is the task's XCom. `--report` sends each page or folder not read to the metrics store (#1885), to
    the StatsD host and port of AIRFLOW__METRICS__STATSD_HOST and _PORT, which the task inherits (append_env) as pgdt_verify's source_freshness does."""
    return _bash("check", call(RELEASE_CHECK, "--report"), RELEASE_CHECK_MINUTES)


def schedule(family, sdk=None):
    """CLOCK; for a family `on_release`, CLOCK or an event of its source asset, whichever comes first (AssetOrTimeSchedule), built from
    `sdk`, the airflow.sdk module the DAG file passes in (this module imports no Airflow)."""
    if not family.on_release:
        return CLOCK
    if sdk is None:
        raise ValueError(
            f"{family.dag_id} runs on a release: its DAG file passes airflow.sdk to dag_kwargs"
        )
    name, uri = source_asset(family)
    return sdk.AssetOrTimeSchedule(
        timetable=sdk.CronTriggerTimetable(CLOCK, timezone=TOKYO),
        assets=sdk.Asset(name=name, uri=uri),
    )


def params(family, sdk=None):
    """The Params of a `yearly` family's DAG, built from `sdk` (airflow.sdk): `fiscal_year`, the year a manual run loads (none: the run's
    loaders skip unless a release event names one), and for a family of utility loaders `utilities` (none: each loader's own)."""
    if not family.yearly:
        return {}
    if sdk is None:
        raise ValueError(
            f"{family.dag_id} loads a named fiscal year: its DAG file passes airflow.sdk to dag_kwargs"
        )
    out = {
        "fiscal_year": sdk.Param(
            None,
            type=["null", "integer"],
            minimum=1000,
            maximum=2999,
            description="The fiscal year to load, April to March. Empty: only a year a release event names is loaded.",
        )
    }
    if family.utilities:
        out["utilities"] = sdk.Param(
            None,
            type=["null", "array"],
            items={"type": "string", "enum": list(family.utilities)},
            description="The utilities to load. Empty: every loader loads its own.",
        )
    return out


def dag_kwargs(family, doc, sdk=None):
    """The DAG's own arguments; `doc` is the DAG file's docstring. start_date and the clock are Tokyo time; catchup runs a day Airflow missed, so
    a due day is never lost, and max_active_runs 1 keeps those runs one after another. `sdk` is airflow.sdk, for a family `on_release` or `yearly`."""
    extra = {"params": params(family, sdk)} if family.yearly else {}
    return {
        **extra,
        "dag_id": family.dag_id,
        "description": f"Load {family.source} into {', '.join(family.tables)}, on the cadence the catalogue records (metadata.table_catalog)",
        "schedule": schedule(family, sdk),
        "catchup": True,
        "max_active_runs": 1,
        "default_args": {"owner": OWNER},
        "tags": ["pgdt", "data-platform", "loader"],
        "doc_md": doc,
    }


# Write-Audit-Publish (#1460), a family `wap`: its loaders write AUDIT_TABLE (`--stage`), `audit` runs dbt's tests of it read only, and `publish`
# alone writes the family's tables, so their asset event, and the pgdt_dbt run it starts, follows a green audit only.
STAGE = "--stage"
AUDIT_TABLE = "public_data.flow_measured_audit"
AUDIT_TESTS = "test --select source:public_data_audit.flow_measured_audit tag:audit"
AUDIT_MINUTES = 20
PUBLISH = "dt.ingest.flow_publish:main"
PUBLISH_MINUTES = 120


# `audit` runs when no loader failed, every one skipped included (#1473): a clock run that loads nothing still audits and publishes what an
# earlier run staged, so a staged batch drains on the next run. A red loader stops both.
DRAIN = "none_failed"


def audit_task():
    """The keyword arguments of `audit`: dbt's tests of the staged rows (the source's tests and tests/audit/), read only; after the loaders,
    whether they staged or skipped (DRAIN)."""
    return {
        **dbt_task("audit", AUDIT_TESTS, AUDIT_MINUTES, read_only=True),
        "trigger_rule": DRAIN,
    }


def publish_task():
    """The keyword arguments of `publish`: dt/ingest/flow_publish.py, in POOL, while the lock is FREE; exit 99 (a held year, or nothing staged)
    skips it, and a skipped task records no asset event."""
    return _bash(
        "publish", f"{CHECK_LOCK}; {call(PUBLISH)}", PUBLISH_MINUTES, skip=SKIPPED, pool=POOL
    )


def build(family, operator, asset):
    """The family's tasks, built inside its `with DAG(...)` from Airflow's BashOperator and Asset, which the DAG file passes in (this module imports
    no Airflow): due >> each loader in order, each loader with the family's source as its inlet and its tables as its outlets; a loader after
    one that can skip also waits on due (AFTER_A_SKIP). In a family `wap` each loader's outlet is AUDIT_TABLE instead (a landing has none), every one is
    followed by `audit` (DRAIN: it runs when every loader staged or skipped), and `audit` by `publish`, whose outlets are the family's
    tables. Returns the tasks in that order."""
    name, uri = source_asset(family)
    source = asset(name=name, uri=uri)
    due = operator(**due_task(family))
    tasks, staging = [due], []
    for prev, loader in zip((None, *family.loaders), family.loaders, strict=False):
        kw = loader_task(loader, family.on_release, family.utilities, stage=family.wap)
        if prev is not None and prev.fiscal_year:
            kw["trigger_rule"] = AFTER_A_SKIP
        writes = (AUDIT_TABLE,) if family.wap and loader.writes else loader.writes
        task = operator(**kw, inlets=[source], outlets=assets(asset, *writes))
        tasks[-1] >> task
        if "trigger_rule" in kw:
            due >> task
        tasks.append(task)
        if loader.writes:
            staging.append(task)
    if family.wap:
        audit = operator(**audit_task(), inlets=assets(asset, AUDIT_TABLE))
        publish = operator(
            **publish_task(),
            inlets=assets(asset, AUDIT_TABLE),
            outlets=assets(asset, *family.tables),
        )
        # every staging loader: the one that staged may be followed by loaders that skipped (a landing stages nothing)
        for task in staging:
            task >> audit
        audit >> publish
        tasks += [audit, publish]
    return tasks
