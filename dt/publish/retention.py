"""Record retention of the publication database (#1974, parent #1314): the one task of the DAG pgdt_record_retention, daily.

The project lead's ruling of 2026-12-24 on #1314: audit events are kept 1 year, by scheduled deletion, never by hand; a deletion a rule selects
needs no per-run approval (decision 0055). This task enforces that rule for `metadata.access_log`: it deletes the rows with `at` before the cutoff,
each batch at most BATCH rows and its own transaction, the loop ended by its first empty batch, then reports one line,
`retention store=<rel> rule=<rule> cutoff=<ts> rows=<n> batches=<b>`; a second run touches 0 rows.

A member's saved scenario runs are not touched here: the project lead's ruling of 2026-12-24 on #1988 keeps them, with member accounts, until
members exist, then erases them on an event (docs/security/retention_schedule.md, follow-up (f)). Nothing anonymises scenario.scenario_run.

The period is the table's `retention` meta in dbt/models/published/metadata.yml, the one source of a period: nothing is typed here. The cutoff is
the database's now(), read once, less that period. The task reaches pgdt_pub only through dt/db, as `pub_retention` (migrate_pub_202612242100)
over the DSN in the file the host setting PGDT_PUB_RETENTION_DSN_FILE names (dt/db/client.py, DSN_FILE_ROLES), and refuses a session that is
any other role.
"""

import datetime
import pathlib
import sys

import yaml

from dt import db as dt_db

REPO = pathlib.Path(__file__).resolve().parents[2]
METADATA = REPO / "dbt" / "models" / "published" / "metadata.yml"
ROLE = "pub_retention"
ENFORCED_BY = "dt/publish/retention.py"
BATCH = 5000
LOG, RULE = "metadata.access_log", "age"

WHOAMI = "SELECT current_user"
NOW = "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')"
# PostgreSQL's DELETE has no LIMIT: a batch is deleted by its keys
DELETE = (
    "DELETE FROM metadata.access_log WHERE entry_id IN "
    "(SELECT entry_id FROM metadata.access_log WHERE at < %(cutoff)s::timestamptz ORDER BY at LIMIT %(limit)s)"
)


def period(path=METADATA):
    """The access log's period in days, from its `retention` meta. Refuses a meta that does not name this file and its rule, and a period that
    is not a positive whole number of days."""
    doc = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    meta = {
        f"{s['schema']}.{t['name']}": ((t.get("config") or {}).get("meta") or {}).get("retention")
        or {}
        for s in doc["sources"]
        for t in s.get("tables") or []
    }
    r = meta.get(LOG) or {}
    days = r.get("period_days")
    if r.get("enforced_by") != ENFORCED_BY or r.get("rule") != RULE:
        raise ValueError(
            f"{LOG}: its retention meta does not name {ENFORCED_BY} and the rule {RULE} ({path})"
        )
    if type(days) is not int or days <= 0:
        raise ValueError(
            f"{LOG}: period_days is {days!r}, not a positive whole number of days ({path})"
        )
    return days


def _count(tag):
    """The row count of a command tag, `DELETE 12`."""
    words = tag.split()
    if len(words) != 2 or words[0] != "DELETE" or not words[1].isdigit():
        raise RuntimeError(f"unexpected command tag {tag!r}")
    return int(words[1])


def delete(db, cutoff, limit=BATCH):
    """(rows, batches): the access log's rows before `cutoff`, deleted a batch at a time."""
    rows = batches = 0
    while n := _count(db.text(DELETE, params={"cutoff": cutoff, "limit": limit})):
        rows, batches = rows + n, batches + 1
    return rows, batches


def run(db, path=METADATA, limit=BATCH):
    """(rows, batches) of the deletion, as `db`'s session; one report line on stderr."""
    who = db.text(WHOAMI)
    if who != ROLE:
        raise SystemExit(
            f"refusing to run: the session is {who!r}, not {ROLE} (set DT_DB_ROLE={ROLE} and PGDT_PUB_RETENTION_DSN_FILE)"
        )
    days = period(path)
    now = datetime.datetime.fromisoformat(db.text(NOW))
    cutoff = (now - datetime.timedelta(days=days)).isoformat()
    rows, batches = delete(db, cutoff, limit)
    print(
        f"retention store={LOG} rule={RULE} cutoff={cutoff} rows={rows} batches={batches}",
        file=sys.stderr,
    )
    return rows, batches


def main(argv=None, *, db=None):
    """The DAG's entry point: run() over dt/db (DT_DB_ROLE=pub_retention, the DAG's environment), or over `db` when given. Exit 0."""
    run(dt_db if db is None else db)
    return 0
