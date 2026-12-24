"""Record retention of the publication database (#1974, parent #1314): the one task of the DAG pgdt_record_retention, daily.

The project lead's ruling of 2026-12-24 on #1314: a member's personal data is deleted or anonymised 1 year after the member leaves, and audit
events are kept 1 year, both by scheduled deletion, never by hand; a deletion a rule selects needs no per-run approval (decision 0055). Leaving
is recorded only in the identity provider, which this task cannot read, so the rule for a member's runs uses the evidence pgdt_pub holds: a
member who has sent no request for the period (the trigger the Lead's spec on #1974 sets, with anonymising as its ruling of 2026-12-24 defines).
The access log keeps exactly that period, so the check needs no table of its own.

In this order, each batch at most BATCH rows and its own transaction, each loop ended by its first empty batch:

1. **Anonymise** (`scenario.scenario_run`, rule `last_request`): a run created before the cutoff, not yet anonymised, whose subject has no
   `metadata.access_log` row at or after the cutoff. Its subject becomes 'anonymised', its display_name and every string value of
   spec_json's `parameters` null (member free text, the Lead's ruling of 2026-12-24 on #1974), its spec_hash the hash of the redacted spec
   (`pddt_scenarios.spec.document_hash`, the API's function: a hash of personal text is derived personal data, so it is re-keyed), and its
   anonymised_at the time. The run, its results and the scenario lake are kept: they key on run_id.
2. **Delete** (`metadata.access_log`, rule `age`): the rows with `at` before the cutoff.
3. **Report**: one line per store, `retention store=<rel> rule=<rule> cutoff=<ts> rows=<n> batches=<b>`; a second run touches 0 rows.

Each period is the table's `retention` meta in dbt/models/published/metadata.yml, the one source of a period: nothing is typed here. The cutoff of
each store is the database's now(), read once, less that period. The task reaches pgdt_pub only through dt/db, as `pub_retention`
(migrate_pub_202612242100) over the DSN in the file the host setting PGDT_PUB_RETENTION_DSN_FILE names (dt/db/client.py, DSN_FILE_ROLES),
and refuses a session that is any other role.
"""

import datetime
import json
import pathlib
import sys

import yaml

from dt import db as dt_db

REPO = pathlib.Path(__file__).resolve().parents[2]
METADATA = REPO / "dbt" / "models" / "published" / "metadata.yml"
ROLE = "pub_retention"
ENFORCED_BY = "dt/publish/retention.py"
BATCH = 5000
ANONYMISED = "anonymised"
RUNS, LOG = "scenario.scenario_run", "metadata.access_log"
RULES = {RUNS: "last_request", LOG: "age"}  # the order the steps run in

WHOAMI = "SELECT current_user"
NOW = "SELECT to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"')"
# The rule's selection, the same in both statements: a run before the cutoff, not yet anonymised, of a member with no request at or after it
# (the log's (subject, at) index, migrate_pub_202612242100). The update repeats it, so a member who came back after the pick keeps their run.
PICK = (
    "SELECT coalesce(jsonb_agg(jsonb_build_object('run_id', run_id, 'spec', spec_json)), '[]'::jsonb)::text FROM ("
    "SELECT r.run_id, r.spec_json FROM scenario.scenario_run r "
    "WHERE r.created_at < %(cutoff)s::timestamptz AND r.anonymised_at IS NULL AND NOT EXISTS (SELECT 1 FROM metadata.access_log l "
    "WHERE l.subject = r.subject AND l.at >= %(cutoff)s::timestamptz) ORDER BY r.run_id LIMIT %(limit)s) s"
)
ANONYMISE = (
    "UPDATE scenario.scenario_run r SET subject = %(anonymised)s, display_name = NULL, spec_json = v.spec_json, "
    "spec_hash = v.spec_hash, anonymised_at = now() "
    "FROM jsonb_to_recordset(%(batch)s::jsonb) AS v(run_id uuid, spec_json jsonb, spec_hash text) WHERE r.run_id = v.run_id "
    "AND r.created_at < %(cutoff)s::timestamptz AND r.anonymised_at IS NULL AND NOT EXISTS (SELECT 1 FROM metadata.access_log l "
    "WHERE l.subject = r.subject AND l.at >= %(cutoff)s::timestamptz)"
)
DELETE = (
    "DELETE FROM metadata.access_log WHERE entry_id IN "
    "(SELECT entry_id FROM metadata.access_log WHERE at < %(cutoff)s::timestamptz ORDER BY at LIMIT %(limit)s)"
)


def periods(path=METADATA):
    """{relation: period in days} of the two stores this task enforces, from their `retention` meta. Refuses a store whose meta does not name
    this file and its rule, a period that is not a positive whole number of days, and an access log kept shorter than the runs' period (the
    last-request check would then read a deleted request as none)."""
    doc = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
    meta = {
        f"{s['schema']}.{t['name']}": ((t.get("config") or {}).get("meta") or {}).get("retention")
        or {}
        for s in doc["sources"]
        for t in s.get("tables") or []
    }
    out = {}
    for rel, rule in RULES.items():
        r = meta.get(rel) or {}
        days = r.get("period_days")
        if r.get("enforced_by") != ENFORCED_BY or r.get("rule") != rule:
            raise ValueError(
                f"{rel}: its retention meta does not name {ENFORCED_BY} and the rule {rule} ({path})"
            )
        if type(days) is not int or days <= 0:
            raise ValueError(
                f"{rel}: period_days is {days!r}, not a positive whole number of days ({path})"
            )
        out[rel] = days
    if out[LOG] < out[RUNS]:
        raise ValueError(
            f"{LOG} is kept {out[LOG]} days, less than the {out[RUNS]} the last-request rule of {RUNS} reads it for"
        )
    return out


def redact(spec):
    """The spec with every string value of its `parameters` null: the member's free text. Nothing else of the spec changes."""
    params = spec.get("parameters")
    if not isinstance(params, dict):
        return spec
    return {**spec, "parameters": {k: None if isinstance(v, str) else v for k, v in params.items()}}


def _count(tag):
    """The row count of a command tag, `UPDATE 12` or `DELETE 0`."""
    words = tag.split()
    if len(words) != 2 or words[0] not in ("UPDATE", "DELETE") or not words[1].isdigit():
        raise RuntimeError(f"unexpected command tag {tag!r}")
    return int(words[1])


def anonymise(db, cutoff, limit=BATCH):
    """(rows, batches): the runs of members with no request since `cutoff`, anonymised a batch at a time."""
    from pddt_scenarios.spec import document_hash

    rows = batches = 0
    while True:
        picked = json.loads(db.text(PICK, params={"cutoff": cutoff, "limit": limit}))
        if not picked:
            return rows, batches
        batch = []
        for p in picked:
            spec = redact(p["spec"])
            batch.append(
                {"run_id": p["run_id"], "spec_json": spec, "spec_hash": document_hash(spec)}
            )
        n = _count(
            db.text(
                ANONYMISE,
                params={"anonymised": ANONYMISED, "batch": json.dumps(batch), "cutoff": cutoff},
            )
        )
        # none updated: every picked run's member came back between the two statements, and nothing is left that the rule selects
        if n == 0:
            return rows, batches
        rows, batches = rows + n, batches + 1


def delete(db, cutoff, limit=BATCH):
    """(rows, batches): the access log's rows before `cutoff`, deleted a batch at a time."""
    rows = batches = 0
    while n := _count(db.text(DELETE, params={"cutoff": cutoff, "limit": limit})):
        rows, batches = rows + n, batches + 1
    return rows, batches


def run(db, path=METADATA, limit=BATCH):
    """{relation: (rows, batches)} after the two steps, in RULES's order, as `db`'s session; one report line per store on stderr."""
    who = db.text(WHOAMI)
    if who != ROLE:
        raise SystemExit(
            f"refusing to run: the session is {who!r}, not {ROLE} (set DT_DB_ROLE={ROLE} and PGDT_PUB_RETENTION_DSN_FILE)"
        )
    days = periods(path)
    now = datetime.datetime.fromisoformat(db.text(NOW))
    steps = {RUNS: anonymise, LOG: delete}
    out = {}
    for rel, rule in RULES.items():
        cutoff = (now - datetime.timedelta(days=days[rel])).isoformat()
        out[rel] = steps[rel](db, cutoff, limit)
        print(
            f"retention store={rel} rule={rule} cutoff={cutoff} rows={out[rel][0]} batches={out[rel][1]}",
            file=sys.stderr,
        )
    return out


def main(argv=None, *, db=None):
    """The DAG's entry point: run() over dt/db (DT_DB_ROLE=pub_retention, the DAG's environment), or over `db` when given. Exit 0."""
    run(dt_db if db is None else db)
    return 0
