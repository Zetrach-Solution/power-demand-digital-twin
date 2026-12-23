"""The publish step of the flow family's Write-Audit-Publish (#1460): what pgdt_load_flow's `publish` task runs, after the `audit` task's dbt tests
passed on the staged rows.

The loaders run with `--stage` write a (utility, declared fiscal year) into public_data.flow_measured_audit, unpublished, and record the digest of
the rows on their batch (dt/ingest/flow_reload.py, stage_script). For each staged (utility, year) this module:
  1. exits SKIPPED (99) with the hold text while data/flow_sources.yaml holds the year or the utility (flow_declaration.hold_text): a held year is
     staged and audited, never published;
  2. otherwise reads the rows back (flow_reload.staged_rows), checks them against the digest of the staged batch, and reloads them into
     public_data.flow_measured through flow_reload.run_reload, so the truth-flag capture and the spill handling stay in that one path; its
     after_sql marks the batch successful, drops the batches it supersedes and deletes the staged rows, in one transaction. Whether the
     Validator has declared the year is not asked (#1511): the estimation input returns declared years alone.
A run that published something exits 0, and its task's asset event starts pgdt_dbt; a run that published nothing (nothing staged, or only held
years) exits SKIPPED, so no event fires. The held years are printed either way.
"""

import sys

from dt.ingest import flow_declaration as decl
from dt.ingest import flow_reload as fr

SKIPPED = decl.SKIPPED


def batches(db, schema=fr.SCHEMA, meta_schema="metadata"):
    """{(utility, year): (batch, source_id, digest)} of the staged rows, or SystemExit when a (utility, year) holds more than one batch."""
    out = {}
    for util, year, batch, source_id, digest in (
        r for r in db.rows(fr.staged_batches_query(schema, meta_schema)) if len(r) == 5
    ):
        key = (util, int(year))
        if key in out:
            raise SystemExit(
                f"{util} FY{year}: the audit table holds more than one staged batch; nothing published"
            )
        out[key] = (int(batch), source_id, digest)
    return out


def publish_one(
    db,
    util,
    year,
    batch,
    source_id,
    digest,
    schema=fr.SCHEMA,
    meta_schema="metadata",
):
    """Reload the staged rows of (util, year) into flow_measured, after checking them against the staged batch's digest. The years the
    utility can take are its leaves, read from the catalogue (#1904): a year the maintenance DAG has made a leaf for loads with no code edit."""
    rows = fr.staged_rows(db, util, year, schema)
    if not digest or fr.staged_digest(rows) != digest:
        raise SystemExit(
            f"{util} FY{year}: the staged rows of batch {batch} do not match the digest its stage recorded; nothing published"
        )
    if not source_id:
        raise SystemExit(
            f"{util} FY{year}: batch {batch} has no row in metadata.raw_ingestion; nothing published"
        )
    after = (
        fr.finish_sql(source_id, batch, util, schema, meta_schema)
        + "\n"
        + fr.unstage_sql(util, year, schema)
    )
    return fr.run_reload(
        db,
        util,
        rows,
        year,
        schema=schema,
        after_sql=after,
        meta_schema=meta_schema,
        leaf_years=fr.catalogue_years(db, util, schema),
    )


def publish(db, declared, schema=fr.SCHEMA, meta_schema="metadata"):
    """0 when at least one staged year was published, SKIPPED when none was."""
    staged = batches(db, schema, meta_schema)
    if not staged:
        print("nothing is staged in the audit table; nothing to publish", file=sys.stderr)
        return SKIPPED
    held, done = [], []
    for (util, year), (batch, source_id, digest) in sorted(staged.items()):
        text = None if year == decl.LEGACY_YEAR else decl.hold_text(declared, util, year)
        if text:
            held.append(text)
            print(text, file=sys.stderr)
            continue
        years, n_flag = publish_one(db, util, year, batch, source_id, digest, schema, meta_schema)
        print(
            f"  [{util}] FY{year} batch#{batch} published: FY{years}; {n_flag} flagged pairs carried and verified"
        )
        done.append((util, year))
    return 0 if done else SKIPPED


def main(argv=None):
    """Takes the database lock for the process, then publishes; the exit code is publish()'s."""
    from dt import db
    from dt.db import lock

    lock.acquire_for_process("flow_publish")
    return publish(db, decl.load())
