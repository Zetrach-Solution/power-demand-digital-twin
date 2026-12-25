"""Whether a source family's loaders are due in a run of their Airflow DAG, from the publication cadence the catalogue records. It only reads.

Layer: source/ingest. Single source: the catalogue, `metadata.table_catalog.update_freq` (migrate_076 writes the loaders' rows in the words below).

    python -c 'import sys; from dt.ingest.cadence import main; sys.exit(main())' --run-id "$AIRFLOW_CTX_DAG_RUN_ID" public_data.jepx_spot

Each loader DAG (orchestration/pgdt_loaders.py) looks every day, and its first task asks this module whether the run loads. The cadence is
written once, in the catalogue; neither a DAG file nor this module holds a source's cadence. Exit codes:
  0   due: the loaders run (a manual run, and a run a release started, `asset_triggered__...`, are always due)
  99  not due today: the DAG skips its loaders
  1   cannot be judged: a table has no catalogue row, a cadence outside the words below, the tables disagree, the catalogue cannot be read,
      the run id names no day, or whether an `irregular` or `once` table has a completed load cannot be read. A red task, never a load
      on a guess.

The run's day is read from its run id, `scheduled__<time>`: for a cron schedule Airflow 3 names the run by the time it fires (its default
timetable, CronTriggerTimetable), so the 15:00 Tokyo run of 1 April is `scheduled__<1 April, 06:00 UTC>`, and its day in Tokyo is 1 April.

The words of `update_freq` this module reads (CADENCES), and the day of a scheduled run that is due, in Tokyo time:
  daily               every day
  monthly             the 1st of each month
  quarterly           the 1st of January, April, July and October
  yearly in <Month>   the 1st of that month, the month written in English ("yearly in April")
  irregular           a day on which a table of the family has no completed load (the publisher revises the files without a schedule)
  once                a day on which a table of the family has no completed load (one edition, a census year)

`irregular` and `once` are materialised on missing, as Dagster's `AutomationCondition.on_missing()` does: a scheduled run loads when any
table of the family has no completed load, so a new environment loads them with no person's trigger; a later edition is a manual run.
A table has a completed load when it exists and a row of it carries the load id of a completed dlt load (status 0) in `_dlt_loads` of
its schema; a table without dlt's column `_dlt_load_id` (a loader older than dlt) has one when it holds a row. The probe only reads: the
system catalogue (`pg_class`, `pg_attribute`) and one EXISTS per table, through dt/db. When it fails, the run cannot be judged (exit 1).
"""

import calendar
import datetime as dt
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from typing import Any
from zoneinfo import ZoneInfo

DUE, CANNOT_JUDGE, NOT_DUE = 0, 1, 99
ON_MISSING = ("irregular", "once")  # due by the clock only while a table has no completed load
CADENCES = ("daily", "monthly", "quarterly", "yearly in <Month>") + ON_MISSING
MONTHS = {name: number for number, name in enumerate(calendar.month_name) if name}
QUARTER_STARTS = (1, 4, 7, 10)
TOKYO = "Asia/Tokyo"  # the zone of the DAGs' clock and start_date
TABLE = re.compile(r"[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*")
YEARLY = re.compile(r"yearly in ([A-Z][a-z]+)")
# The run ids Airflow gives: manual__<time>, scheduled__<time>, backfill__<time>; the time is ISO 8601 with its offset.
RUN_ID = re.compile(
    r"(manual|scheduled|backfill)__(\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:\d{2}|Z)?)"
)
# A run an event of the family's source asset started (a release the watcher announced, orchestration/pgdt_loaders.py): due, like a manual run.
ASSET_TRIGGERED = "asset_triggered__"


def is_due(cadence: str, day: dt.date) -> bool:
    """Whether a scheduled run on `day` (Tokyo time) loads a source of this cadence. ValueError for a cadence outside CADENCES."""
    if cadence == "daily":
        return True
    if cadence == "monthly":
        return day.day == 1
    if cadence == "quarterly":
        return day.day == 1 and day.month in QUARTER_STARTS
    yearly = YEARLY.fullmatch(cadence)
    if yearly and yearly.group(1) in MONTHS:
        return day.day == 1 and day.month == MONTHS[yearly.group(1)]
    if cadence in ON_MISSING:
        return False  # never by the date alone: main() asks whether a table misses its load (completed_loads)
    raise ValueError(f"{cadence!r} is not a cadence this module reads ({', '.join(CADENCES)})")


def run_kind(run_id: str) -> tuple[str, dt.date | None]:
    """("manual", None), ("asset", None) for a run a source's release started, or ("scheduled", the run's day in Tokyo time) for a scheduled or
    backfill run. ValueError for any other run id."""
    # Airflow 3 names an asset-triggered run by when it was queued, with a random suffix: there is no day to judge, and none is needed.
    if run_id.strip().startswith(ASSET_TRIGGERED):
        return "asset", None
    m = RUN_ID.fullmatch(run_id.strip())
    if not m:
        raise ValueError(
            f"the run id {run_id!r} is not a manual, scheduled or backfill run of Airflow"
        )
    if m.group(1) == "manual":
        return "manual", None
    when = dt.datetime.fromisoformat(m.group(2).replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)  # Airflow's run ids are in UTC
    return "scheduled", when.astimezone(ZoneInfo(TOKYO)).date()


def judge(cadences: Mapping[str, str | None], day: dt.date) -> tuple[int, str]:
    """(DUE, why), (NOT_DUE, why) or (CANNOT_JUDGE, why) for a scheduled run on `day`, from each table's catalogue cadence (None: no row)."""
    missing = sorted(t for t, c in cadences.items() if c is None)
    if missing:
        return (
            CANNOT_JUDGE,
            f"no catalogue row (metadata.table_catalog) for {', '.join(missing)}: apply migrate_076",
        )
    words = sorted({str(c).strip() for c in cadences.values()})
    if len(words) != 1:
        return (
            CANNOT_JUDGE,
            f"the catalogue gives this family more than one cadence ({'; '.join(words)}); one DAG loads on one cadence",
        )
    try:
        due = is_due(words[0], day)
    except ValueError as e:
        return CANNOT_JUDGE, f"{e}: the catalogue's update_freq of {', '.join(sorted(cadences))}"
    if due:
        return DUE, f"due: the cadence is {words[0]!r}, and {day.isoformat()} is a day it loads"
    if words[0] in ON_MISSING:
        return (
            NOT_DUE,
            f"not due: the cadence is {words[0]!r}, which loads by the clock only a table with no completed load, and in a manual run",
        )
    return (
        NOT_DUE,
        f"not due: the cadence is {words[0]!r}, and {day.isoformat()} is not a day it loads",
    )


# Each table's update_freq; the table names are bound as one text array by dt/db (params=), never written into the statement.
CADENCE_SQL = (
    "SELECT schema_name || '.' || table_name, coalesce(update_freq, '') FROM metadata.table_catalog "
    "WHERE schema_name || '.' || table_name = ANY(%s::text[])"
)


def checked(tables: Iterable[str]) -> list[str]:
    """The table names, sorted and each checked to be schema.table. ValueError for any other, or for none."""
    names = sorted(set(tables))
    bad = [t for t in names if not TABLE.fullmatch(t)]
    if bad or not names:
        raise ValueError(f"not a schema.table name: {bad or 'none given'}")
    return names


def parse(tables: Iterable[str], rows: Iterable[list[str]]) -> dict[str, str | None]:
    """{table: update_freq, or None when the catalogue has no row} from the rows [schema.table, update_freq]."""
    found = {row[0].strip(): "|".join(row[1:]).strip() for row in rows if len(row) >= 2}
    return {t: found.get(t) for t in tables}


def _db() -> Any:
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
    from dt import db

    return db


def read(tables: Iterable[str], db: Any = None) -> dict[str, str | None]:
    """Each table's catalogue cadence, read through dt/db. RuntimeError when the catalogue cannot be read."""
    names = checked(tables)
    db = db or _db()
    try:
        rows = db.rows(CADENCE_SQL, params=[names])
    except SystemExit as e:  # dt/db exits with its message when a query fails
        raise RuntimeError(
            f"metadata.table_catalog could not be read ({str(e.code)[:200]})"
        ) from None
    return parse(names, rows)


# Each table that exists, and whether it has dlt's row column _dlt_load_id; the names are bound as one text array, never written in.
RELATIONS_SQL = (
    "SELECT n.nspname || '.' || c.relname, EXISTS (SELECT 1 FROM pg_catalog.pg_attribute a WHERE a.attrelid = c.oid "
    "AND a.attname = '_dlt_load_id' AND NOT a.attisdropped) FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'p') AND n.nspname || '.' || c.relname = ANY(%s::text[])"
)


def loaded_sql(table: str, dlt: bool) -> Any:
    """The read of whether `table` has a completed load: a row whose load id is a completed load (status 0) in dlt's `_dlt_loads` of the
    table's schema, or, for a table dlt does not write, any row. The names are composed as identifiers (dt.db.sql, psycopg's sql
    module), never as text."""
    sql = _db().sql

    schema, _, name = checked([table])[0].partition(".")
    if not dlt:
        return sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(schema, name))
    return sql.SQL(
        "SELECT EXISTS (SELECT 1 FROM {} AS t JOIN {} AS l ON l.load_id = t._dlt_load_id WHERE l.status = 0)"
    ).format(sql.Identifier(schema, name), sql.Identifier(schema, "_dlt_loads"))


def _boolean(rows: list[list[str]]) -> bool:
    if len(rows) != 1 or not rows[0] or rows[0][0].strip() not in ("t", "f"):
        raise RuntimeError(f"the probe gave {len(rows)} rows, not one boolean")
    return rows[0][0].strip() == "t"


def completed_loads(tables: Iterable[str], db: Any = None) -> dict[str, bool]:
    """{table: whether it has a completed load}, read through dt/db; a table that does not exist has none. RuntimeError when it cannot be read."""
    names = checked(tables)
    db = db or _db()
    try:
        dlt = {
            row[0].strip(): row[1].strip() == "t"
            for row in db.rows(RELATIONS_SQL, params=[names])
            if len(row) >= 2
        }
        return {t: t in dlt and _boolean(db.rows(loaded_sql(t, dlt[t]))) for t in names}
    except SystemExit as e:  # dt/db exits with its message when a query fails
        raise RuntimeError(f"the completed loads could not be read ({str(e.code)[:200]})") from None


Probe = Callable[[list[str], Any], Mapping[str, bool]]


def on_missing(tables: list[str], probe: Probe, db: Any) -> tuple[int, str]:
    """(DUE, why) when a table has no completed load, (NOT_DUE, why) when every one has one, (CANNOT_JUDGE, why) when the probe fails."""
    try:
        loaded = probe(tables, db)
        missing = [t for t in tables if not loaded[t]]
    except (RuntimeError, KeyError) as e:
        return CANNOT_JUDGE, f"cannot be judged: whether each table has a completed load ({e})"
    if missing:
        return DUE, f"due: {', '.join(missing)} has no completed load, so this run materialises it"
    return NOT_DUE, "not due: every table has a completed load; a new edition loads in a manual run"


def main(argv: list[str] | None = None, db: Any = None, probe: Probe | None = None) -> int:
    """`--run-id <Airflow run id> schema.table ...`: DUE, NOT_DUE or CANNOT_JUDGE, with one line saying why."""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 3 or argv[0] != "--run-id":
        print(
            "usage: --run-id <Airflow run id> schema.table [schema.table ...]  (it only reads)",
            file=sys.stderr,
        )
        return CANNOT_JUDGE
    run_id, tables = argv[1], argv[2:]
    try:
        kind, day = run_kind(run_id)
        checked(tables)  # the names, before anything is read
    except ValueError as e:
        print(f"cannot be judged: {e}", file=sys.stderr)
        return CANNOT_JUDGE
    if kind == "manual":
        print("due: a manual run loads whatever the cadence")
        return DUE
    if kind == "asset":
        print("due: a run a release started loads whatever the cadence")
        return DUE
    try:
        cadences = read(tables, db)
    except RuntimeError as e:
        print(f"cannot be judged: {e}", file=sys.stderr)
        return CANNOT_JUDGE
    code, why = judge(cadences, day or dt.date.min)
    if code == NOT_DUE and {str(c).strip() for c in cadences.values()} <= set(ON_MISSING):
        code, why = on_missing(checked(tables), probe or completed_loads, db)
    print(why, file=sys.stderr if code == CANNOT_JUDGE else sys.stdout)
    return code
