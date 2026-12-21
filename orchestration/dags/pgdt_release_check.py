"""pgdt_release_check: the release watcher (#1408, epic #1397). Every morning it reads each public source's publisher page for the latest fiscal
year, and a year newer than what is held and what was announced becomes an Airflow asset event of the family's source asset.

1. **check**: dt/ingest/release_check.py, which reads the pages and writes nothing (no lock, no pool). Its last line of output is a JSON list,
   one row per page read ({inventory, family, utility, page, status, fiscal_year, held, etag, last_modified, checked}); it is green whenever it
   ran, whatever each page answered.
2. **announce**: a TaskFlow task that imports nothing of the repository and only parses that JSON. For each row of a loader family whose
   fiscal year is above both the year held and the year of the latest event already recorded for the same page (its `inlet_events`: every
   source.<family> asset is an inlet), it adds an event of the family's source asset through the alias source-release, with the row as its
   `extra`. So each year is announced once, and the record of a release is the event itself, in Airflow's metadata database and, through the
   OpenLineage provider, in Marquez. A loader DAG whose family is `on_release` (orchestration/pgdt_loaders.py) is scheduled on that asset.
3. **refused**: red when any page was refused, unreachable or matched nothing, so a page that stopped answering is seen. It is its own task
   because Airflow records an asset event only when the task that adds it succeeds: a red `announce` would drop the releases it found.

Which pages are read, and how, is each inventory row's `release` rule in the dbt sources (dbt/catalogue_facts.py releases()).
"""

import datetime
import json
import pathlib
import sys

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Asset, AssetAlias, task

# The declarations live in orchestration/pgdt_loaders.py, which is not a DAG file.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pgdt_loaders  # noqa: E402
from pgdt_pins import OWNER, enable  # noqa: E402

FOUND = "found"
MINUTES = {"announce": 5, "refused": 2}
SOURCES = {key: pgdt_loaders.source_asset(family) for key, family in pgdt_loaders.FAMILIES.items()}


def last_announced(events, utility):
    """The fiscal year of the latest of `events` (one source asset's, oldest first) announced for the same page (its `utility`, None for a
    source with one page), or None."""
    for event in reversed(list(events)):
        extra = event.extra or {}
        if extra.get("utility") == utility and type(extra.get("fiscal_year")) is int:
            return extra["fiscal_year"]
    return None


def releases(rows, events_of):
    """The rows to announce: a loader family's page whose fiscal year is above the year held and the year last announced for it.
    `events_of(family)` is that family's source asset's events, oldest first."""
    out = []
    for row in rows:
        year = row.get("fiscal_year")
        if row.get("status") != FOUND or row.get("family") not in SOURCES or type(year) is not int:
            continue
        bounds = [
            b
            for b in (row.get("held"), last_announced(events_of(row["family"]), row.get("utility")))
            if b is not None
        ]
        if all(year > b for b in bounds):
            out.append(row)
    return out


def _rows(checked):
    return json.loads(checked) if isinstance(checked, str) else list(checked)


with DAG(
    dag_id="pgdt_release_check",
    description="Read each public source's publisher page for its latest fiscal year; a newer year becomes an event of the source's asset",
    schedule="0 6 * * *",
    start_date=pendulum.datetime(2026, 12, 21, tz="Asia/Tokyo"),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": OWNER},
    tags=["pgdt", "data-platform", "release"],
    doc_md=__doc__,
) as dag:
    check = BashOperator(**pgdt_loaders.release_check_task())
    assets = {key: Asset(name=name, uri=uri) for key, (name, uri) in SOURCES.items()}
    alias = AssetAlias(pgdt_loaders.RELEASE_ALIAS)

    @task(
        task_id="announce",
        inlets=list(assets.values()),
        outlets=[alias],
        execution_timeout=datetime.timedelta(minutes=MINUTES["announce"]),
    )
    def announce(checked, *, inlet_events=None, outlet_events=None):
        found = releases(_rows(checked), lambda family: inlet_events[assets[family]])
        for row in found:
            outlet_events[alias].add(assets[row["family"]], extra=row)
        return [
            f"{r['family']} {r.get('utility') or ''} FY{r['fiscal_year']}".replace("  ", " ")
            for r in found
        ]

    @task(task_id="refused", execution_timeout=datetime.timedelta(minutes=MINUTES["refused"]))
    def refused(checked):
        bad = [r for r in _rows(checked) if r.get("status") != FOUND]
        if bad:
            raise RuntimeError(
                "pages not read: "
                + "; ".join(
                    f"{r['inventory']} {r.get('utility') or ''} {r['page']}: {r['status']}"
                    for r in bad
                )
            )

    announce(check.output)
    refused(check.output)
    enable(dag)  # the provider sends this DAG's runs and its source assets to Marquez
