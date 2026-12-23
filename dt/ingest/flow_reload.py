"""The one way the flow loaders replace rows in public_data.flow_measured.

Why this exists. The loaders used to replace data by dropping a whole utility partition
(`DROP TABLE flow_measured_<utility> CASCADE`, every fiscal year) and reinserting every row at
is_lt_truth = false, and the FY2024 loader additionally ran migrate_002, whose first statement
drops the parent table and every utility with it. Nothing in any loader sets is_lt_truth (the flags
were set by an untracked UPDATE), so a reload silently erased that utility's validation answer key
and moved those devices into public_data.flow_estimation_input, and no contract could see it
(decision 0020: membership is to be derived per area, which is the permanent fix; this is the
interim guard).

What it does instead, in one transaction, for one utility:
  1. checks that the utility partition and the fiscal-year leaves it needs exist, and raises if not (migrate_074
     and the DAG pgdt_partition_maintenance create them; the loader issues no partition DDL and drops nothing);
  2. captures the (fiscal_year, equipment_id) pairs flagged is_lt_truth in the leaves about to be
     replaced;
  3. replaces the one fiscal year the caller declares (TRUNCATE of that leaf), and in an adjacent
     year's leaf only the rows that came from this load's own source files (see below), so another
     year's rows (TEPCO's rescued FY2023, a loaded FY2025) are never touched;
  4. loads the rows with the captured flags set;
  5. verifies, in both directions, that the flagged set after equals the set before, and raises,
     rolling everything back, if a single pair was lost or gained.
A device that was flagged and is absent from the new file therefore stops the reload instead of
quietly leaving the truth set; so does any change of the ids a flagged device carries.

One declared year (2026-10-24). A file's rows take their fiscal year from their timestamps, so one
year's file spills into its neighbours: Kyushu's FY2024 January-February rows sit in the FY2023 leaf
(migrate_004), Shikoku's local04_tr carries FY2023 rows, and an hour-ending file's last hour falls on
the next year's 1 April 00:00 (Chugoku). The reload used to TRUNCATE every year present in the rows,
so reloading one year wiped a neighbouring year that had been loaded on its own. Now the caller names
the one fiscal year it replaces. Rows of the year before or after it are accepted as that load's
spill: in their leaf only the rows carrying one of this load's source files, by name and sha256, are
deleted, and a spill row that collides with another file's row on the primary key stops the load (COPY
fails, everything rolls back) rather than replacing it. A row two or more years away is refused. The
name alone is not enough: some publishers reuse a year-less name every year (Chugoku's kikan00_line.csv,
local10_tr.csv), so a FY2024 reload would otherwise delete FY2025's rows from its own file of the same
name (the Reviewer on Zetrach-Solution/power-grid-dt-history#870). A spill row without a sha256 is refused.

Availability is not usage (#1511, the Lead's ruling of 2026-12-22). A released year is loaded, and published after its audit,
whether or not the Validator has declared it in `validation.flow_truth_year`: the reload reads no `validation` table. Whether a
year is used is its consumers' job: `public_data.flow_estimation_input` returns only declared years (migrate_041, contract C1),
and every reader of `flow_measured` scopes by `fiscal_year` (tests/unit/test_dbt_project.py).

Values are bound, never formatted into the SQL (#345): the utility, the source id, the batch id, the source files and
their sha256 and the messages go in as psycopg binds them (`dt.db.bind`), which is the text the old f-strings wrote for
every value the loaders pass. A name (schema, table, leaf) is composed with psycopg.sql (`dt.db.sql`) from parts checked
as plain lower-case names (`plain_name`, which the other loaders use too), so it stays unquoted, as before. The script still runs through psql on stdin
(`run_reload`): the COPY's inline data is psql's, and it is never bound.
"""

import atexit
import csv
import io
import re

from dt.db import bind, sql
from dt.ingest.flow_declaration import LEGACY_YEAR

SCHEMA = "public_data"
# The fiscal years a utility can load are the years of its leaves, read from the catalogue (catalogue_years): migrate_074 made the
# first ones, and the DAG pgdt_partition_maintenance makes each next year's (db/migrate_202612241200_premake_fiscal_year_partitions.sql).
# A year with no leaf is refused (_check), never sent to the default partition.
MAINTENANCE = "the DAG pgdt_partition_maintenance (db/migrate_202612241200_premake_fiscal_year_partitions.sql)"
COPY_COLUMNS = (
    "utility,fiscal_year,equipment_type,equipment_id,ts,flow_mw,equipment_no,equipment_name,"
    "voltage_kv,voltage_kv_sec,flow_positive_dir,scope,source_file,publication_tag,"
    "source_sha256,load_batch_id,is_lt_truth"
)


def _check(util, years, schema, leaf_years=None):
    """The sorted years, after checking the names; with `leaf_years` (catalogue_years) a year without a leaf is refused here. Without
    them the require block (require_sql) refuses it in the database."""
    if not re.fullmatch(r"[A-Z]+", util):
        raise ValueError(f"flow_reload: {util!r} is not an upper-case utility code")
    if not re.fullmatch(r"[a-z_]+", schema):
        raise ValueError(f"flow_reload: {schema!r} is not a plain schema name")
    years = sorted(set(years))
    if not years:
        raise ValueError("flow_reload: no fiscal years in the rows to load")
    outside = [y for y in years if leaf_years is not None and y not in leaf_years]
    if outside:
        # rows of another year would land in the default partition, which holds other years too
        raise ValueError(
            f"flow_reload: fiscal years {outside} have no leaf partition under {schema}.flow_measured_{util.lower()}; "
            f"{MAINTENANCE} makes a year's leaf; refusing to guess"
        )
    return years


def catalogue_years_query(util, schema=SCHEMA):
    """The fiscal years of the one-year leaves under the utility partition, from the catalogue (pg_inherits and each leaf's bound)."""
    _plain_util(util)
    return bind(
        r"SELECT b[1] FROM (SELECT regexp_match(pg_get_expr(c.relpartbound, c.oid), '^FOR VALUES FROM \((\d+)\) TO \((\d+)\)$') AS b "
        "FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = to_regclass(%s)) x "
        "WHERE b[2]::int = b[1]::int + 1 ORDER BY b[1]::int",
        [f"{schema}.flow_measured_{util.lower()}"],
    )


def catalogue_years(db, util, schema=SCHEMA):
    """The fiscal years `util` has a leaf for, as a tuple of ints read through `db` (dt.db); empty when the utility partition is missing."""
    return tuple(int(r[0]) for r in db.rows(catalogue_years_query(util, schema)) if r and r[0])


_FILE = re.compile(r"^[A-Za-z0-9_.\-]+$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_NAME = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?")


def plain_name(name):
    """A table or schema name, `name` or `schema.name`, as a psycopg.sql composition. Only plain lower-case parts pass,
    so the name needs no quoting and is written as the statements always wrote it."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"flow_reload: {name!r} is not a plain lower-case name")
    return sql.SQL(".").join(sql.SQL(part) for part in name.split("."))


def _plain_util(util):
    """Refuse a utility that is not an upper-case code. Inside a DO block's dollar-quoted body a bound literal is
    still text that could close the body, so the blocks take only a plain code, as _check does."""
    if not isinstance(util, str) or not re.fullmatch(r"[A-Z]+", util):
        raise ValueError(f"flow_reload: {util!r} is not an upper-case utility code")


def _ints(values):
    """A comma-separated list of integers, each a psycopg literal (the digits), for an ARRAY[...] or an IN (...)."""
    return sql.SQL(",").join(sql.Literal(int(v)) for v in values)


def spill_plan(fiscal_year, rows):
    """{adjacent fiscal year: sorted (source file name, source sha256)} for the rows outside the declared
    year. Refuses rows of no declared year at all, rows two or more years away, source file names that
    are not plain and sha256 values that are not 64 hex digits (both are written into SQL)."""
    fiscal_year = int(fiscal_year)
    years = {int(r[1]) for r in rows}
    if fiscal_year not in years:
        raise ValueError(
            f"flow_reload: no row belongs to the declared fiscal year {fiscal_year} (rows are {sorted(years)})"
        )
    far = sorted(y for y in years if abs(y - fiscal_year) > 1)
    if far:
        raise ValueError(
            f"flow_reload: rows of fiscal years {far} are not adjacent to the declared year "
            f"{fiscal_year}; a load replaces one year and may only spill into its neighbours"
        )
    # A year other than FY2024 spills one hour only: its last, labelled (year+1)-04-01 00:00 by an hour-ending file.
    # Anything else outside the year is a date the publisher got wrong, and would otherwise land silently in the
    # neighbouring leaf, as Kyushu's FY2024 January-March did (migrate_004): Shikoku's FY2022 prefecture files date
    # January-March 2023 as 2022.
    if fiscal_year != LEGACY_YEAR:
        boundary = f"{fiscal_year + 1}-04-01 00:00:00"
        stray = sorted(
            (r[4], r[12])
            for r in rows
            if int(r[1]) != fiscal_year and not (int(r[1]) == fiscal_year + 1 and r[4] == boundary)
        )
        if stray:
            raise ValueError(
                f"flow_reload: {len(stray):,} rows of a FY{fiscal_year} load are dated outside it and are not its "
                f"last hour ({boundary}), from {stray[0][0]} to {stray[-1][0]}, in "
                f"{sorted({f for _, f in stray})}; a date the publisher got wrong is not loaded into another year"
            )
    spill = {}
    for r in rows:
        y = int(r[1])
        if y != fiscal_year:
            spill.setdefault(y, set()).add((r[12], r[14]))
    for files in spill.values():
        bad = sorted(f for f in files if not _plain_file(f))
        if bad:
            raise ValueError(
                f"flow_reload: spill source files {bad} are not a plain name with a sha256"
            )
    return {y: sorted(f) for y, f in sorted(spill.items())}


def _plain_file(f):
    return (
        isinstance(f, tuple)
        and len(f) == 2
        and bool(_FILE.match(str(f[0])))
        and bool(_SHA.match(str(f[1])))
    )


def leaf(util, year, schema=SCHEMA):
    return f"{schema}.flow_measured_{util.lower()}_fy{year}"


def require_sql(util, years, schema=SCHEMA, leaf_years=None):
    """A DO block that raises, naming the maintenance DAG, unless the utility partition and the leaf of each of `years`
    exist. It issues no DDL: the partitions are declared by migrations and made by the maintenance DAG (decision 0061),
    so the loader role needs no CREATE on the schema."""
    ys = _check(util, years, schema, leaf_years)
    needed = [f"{schema}.flow_measured_{util.lower()}"] + [leaf(util, y, schema) for y in ys]
    query = sql.SQL("""DO $require$
DECLARE missing text;
BEGIN
  SELECT string_agg(n, ', ') INTO missing FROM unnest(ARRAY[{names}]) AS n WHERE to_regclass(n) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION %s, missing;
  END IF;
END $require$;""").format(names=sql.SQL(",").join(sql.Placeholder() for _ in needed))
    message = (
        f"flow reload of {util}: these partitions do not exist: %; "
        f"{MAINTENANCE} makes a year's leaf; nothing loaded"
    )
    return bind(query, [*needed, message])  # the names, then the message


def flagged_query(util, years, schema=SCHEMA):
    """Flagged (fiscal_year, equipment_id) pairs now, for the caller to carry into the new rows."""
    ys = _check(util, years, schema)
    query = sql.SQL(
        "SELECT DISTINCT fiscal_year, equipment_id FROM {table} "
        "WHERE utility = %s AND fiscal_year IN ({years}) AND is_lt_truth ORDER BY 1, 2"
    ).format(table=plain_name(f"{schema}.flow_measured"), years=_ints(ys))
    return bind(query, [util])


def rows_to_csv(rows, flagged):
    """CSV text of the 16-column loader tuples plus the is_lt_truth column. `flagged` is a set of
    (fiscal_year, equipment_id). LF line ends: the data travels inline in a psql script."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow(list(r) + ["t" if (int(r[1]), r[3]) in flagged else "f"])
    return buf.getvalue()


def superseded_batches_sql(source_id, new_batch_id, util, schema=SCHEMA, meta_schema="metadata"):
    """Delete the loader's OLD metadata.raw_ingestion batch rows for this source, and only inside the
    reload's own transaction, after the new rows are in and the flagged set verified. The loaders used to
    delete the old batch first, outside any transaction: a refused reload then rolled the rows back but
    left their load_batch_id pointing at a deleted batch. A batch some remaining row still names stays."""
    if not re.fullmatch(r"[a-z0-9_]+", source_id):
        raise ValueError(f"flow_reload: {source_id!r} is not a plain source id")
    query = sql.SQL(
        "DELETE FROM {batches} r WHERE r.source_id = %(source_id)s "
        "AND r.ingestion_id <> %(batch)s "
        "AND NOT EXISTS (SELECT 1 FROM {flows} m WHERE m.utility = %(util)s "
        "AND m.load_batch_id = r.ingestion_id);"
    ).format(
        batches=plain_name(f"{meta_schema}.raw_ingestion"),
        flows=plain_name(f"{schema}.flow_measured"),
    )
    return bind(query, {"source_id": source_id, "batch": int(new_batch_id), "util": util})


def batch_finish_sql(batch_id, util, schema=SCHEMA, meta_schema="metadata"):
    """Mark the loader's batch 'success' with the number of rows it loaded, inside the reload's own
    transaction. It used to be a separate call after the reload committed, so a process that died in between
    would have left a committed load marked 'partial' (and then 'failed' by the exit handler)."""
    query = sql.SQL(
        "UPDATE {batches} SET rows_loaded = (SELECT count(*) FROM {flows} m "
        "WHERE m.utility = %(util)s AND m.load_batch_id = %(batch)s), status = 'success' "
        "WHERE ingestion_id = %(batch)s;"
    ).format(
        batches=plain_name(f"{meta_schema}.raw_ingestion"),
        flows=plain_name(f"{schema}.flow_measured"),
    )
    return bind(query, {"util": util, "batch": int(batch_id)})


def finish_sql(source_id, batch_id, util, schema=SCHEMA, meta_schema="metadata"):
    """What a loader runs inside the reload's transaction after the flagged set is verified: mark its batch
    successful, then delete the batches it supersedes."""
    return (
        batch_finish_sql(batch_id, util, schema, meta_schema)
        + " "
        + superseded_batches_sql(source_id, batch_id, util, schema, meta_schema)
    )


def own_year_sql(util, fiscal_year, schema=SCHEMA, meta_schema="metadata"):
    """(replace, check): how a year other than FY2024 replaces its leaf. It deletes only the rows of its own
    earlier loads (the batches of source tso_flow_<utility>_fy<year>), and the check, run after the new rows
    are in, raises unless every other row in the leaf (the FY2024 file's spill into the year's first hour above
    all) has the same count and md5 as before. FY2024 keeps its TRUNCATE. (The Validator, 2026-10-30: a FY2025
    reload keeps the FY2024 files' spill rows.)"""
    fiscal_year = int(fiscal_year)
    if not re.fullmatch(r"[a-z_]+", meta_schema):
        raise ValueError(f"flow_reload: {meta_schema!r} is not a plain schema name")
    _plain_util(util)
    lf, own = (
        plain_name(leaf(util, fiscal_year, schema)),
        f"tso_flow_{util.lower()}_fy{fiscal_year}",
    )
    mine = sql.SQL(
        "EXISTS (SELECT 1 FROM {batches} r "
        "WHERE r.ingestion_id = m.load_batch_id AND r.source_id = %(own)s)"
    ).format(batches=plain_name(f"{meta_schema}.raw_ingestion"))
    digest = sql.SQL(
        "SELECT count(*) AS n, md5(coalesce(string_agg(m::text, chr(10) ORDER BY m.equipment_id, m.ts), '')) AS h "
        "FROM {leaf} m WHERE m.utility = %(util)s AND NOT {mine}"
    ).format(leaf=lf, mine=mine)
    params = {
        "util": util,
        "own": own,
        "changed": f"flow reload of {util}: rows of other loads in the FY{fiscal_year} leaf changed; rolled back",
    }
    replace = sql.SQL(
        "CREATE TEMP TABLE _others_before ON COMMIT DROP AS {digest};\n"
        "DELETE FROM {leaf} m WHERE m.utility = %(util)s AND {mine};"
    ).format(digest=digest, leaf=lf, mine=mine)
    check = sql.SQL("""DO $others$
BEGIN
  IF (SELECT (n, h) FROM ({digest}) a) IS DISTINCT FROM (SELECT (n, h) FROM _others_before) THEN
    RAISE EXCEPTION %(changed)s;
  END IF;
END $others$;""").format(digest=digest)
    return bind(replace, params), bind(check, params)


def build_script(
    util,
    fiscal_year,
    csv_text,
    spill=None,
    schema=SCHEMA,
    transaction=True,
    after_sql="",
    meta_schema="metadata",
    leaf_years=None,
):
    """The whole reload as one psql script: the declared `fiscal_year`'s leaf is replaced whole; in each
    adjacent year of `spill` ({year: [(source file name, sha256)]}, from spill_plan) only that load's own
    files' rows are deleted. With transaction=False the caller supplies BEGIN/COMMIT (the tests wrap it in a
    transaction they roll back). `after_sql` runs inside the transaction after the flagged set is
    verified, so it commits or rolls back with the rows. A declared year other than FY2024 replaces
    only its own earlier rows in its leaf (own_year_sql). `leaf_years` is _check's."""
    fiscal_year, spill = int(fiscal_year), dict(spill or {})
    if any(abs(int(y) - fiscal_year) != 1 for y in spill):
        raise ValueError(
            f"flow_reload: spill years {sorted(spill)} are not adjacent to {fiscal_year}"
        )
    for files in spill.values():
        if not files or any(not _plain_file(tuple(f)) for f in files):
            raise ValueError(
                f"flow_reload: spill files {files} are empty or not plain (name, sha256) pairs"
            )
    ys = _check(util, [fiscal_year] + [int(y) for y in spill], schema, leaf_years)
    flows, years = plain_name(f"{schema}.flow_measured"), _ints(ys)
    spill_sql = "".join(
        bind(
            sql.SQL(
                "\nDELETE FROM {leaf} WHERE utility = %s AND (source_file, source_sha256) IN ({pairs});"
            ).format(
                leaf=plain_name(leaf(util, int(y), schema)),
                pairs=sql.SQL(", ").join(sql.SQL("(%s, %s)") for _ in files),
            ),
            [util, *(v for n, h in files for v in (n, h))],
        )
        for y, files in sorted(spill.items())
    )
    if fiscal_year == LEGACY_YEAR:
        replace_sql = bind(
            sql.SQL("TRUNCATE {leaf};").format(leaf=plain_name(leaf(util, fiscal_year, schema)))
        )
        others_check = ""
    else:
        replace_sql, others_check = own_year_sql(util, fiscal_year, schema, meta_schema)
    params = {
        "util": util,
        "changed": f"flow reload of {util}: the is_lt_truth set changed (% lost, % gained); rolled back",
    }
    capture = bind(
        sql.SQL("""
CREATE TEMP TABLE _flagged ON COMMIT DROP AS
  SELECT DISTINCT fiscal_year, equipment_id FROM {flows}
   WHERE utility = %(util)s AND fiscal_year IN ({years}) AND is_lt_truth;
""").format(flows=flows, years=years),
        params,
    )
    copy = bind(
        sql.SQL("\nCOPY {flows} ({columns}) FROM STDIN WITH (FORMAT csv, NULL '');\n").format(
            flows=flows, columns=sql.SQL(COPY_COLUMNS)
        )
    )
    verify = bind(
        sql.SQL("""\\.
DO $verify$
DECLARE lost bigint; gained bigint;
BEGIN
  SELECT count(*) INTO lost FROM _flagged f
   WHERE NOT EXISTS (SELECT 1 FROM {flows} m
                      WHERE m.utility = %(util)s AND m.fiscal_year = f.fiscal_year
                        AND m.equipment_id = f.equipment_id AND m.is_lt_truth);
  SELECT count(*) INTO gained FROM (SELECT DISTINCT fiscal_year, equipment_id FROM {flows}
                                     WHERE utility = %(util)s AND fiscal_year IN ({years}) AND is_lt_truth) n
   WHERE NOT EXISTS (SELECT 1 FROM _flagged f WHERE f.fiscal_year = n.fiscal_year AND f.equipment_id = n.equipment_id);
  IF lost > 0 OR gained > 0 THEN
    RAISE EXCEPTION %(changed)s, lost, gained;
  END IF;
END $verify$;
""").format(flows=flows, years=years),
        params,
    )
    # Each statement is bound on its own and the script is their text joined: the COPY's inline data (csv_text) is
    # psql's to read, never parsed for placeholders, and nor is after_sql, which its own builder bound.
    body = "".join(
        [
            require_sql(util, ys, schema),
            capture,
            replace_sql,
            spill_sql,
            copy,
            csv_text,
            verify,
            others_check,
            "\n",
            after_sql,
            "\n",
        ]
    )
    return "BEGIN;\n" + body + "COMMIT;\n" if transaction else body


def outside_the_year(fiscal_year, rows, leaf_years):
    """(kept rows, dropped rows) for a load of a year other than FY2024; FY2024's own load keeps everything.

    Only the year's last hour is ever dropped, (year+1)-04-01 00:00 (the 24:00 of 31 March in an hour-ending file):
    - when it falls in FY2024. FY2024 is the year the database, the golden reference and every published figure were
      built from, so another year's load never changes it (the Lead, 2026-10-30): 1,239 rows in Tohoku's FY2023 file;
    - when the next year is not among `leaf_years` (catalogue_years): no leaf is made for one hour (the Validator,
      2026-10-30; Tohoku's and Chugoku's FY2025 files).
    Any other row dated in FY2024 is a date the publisher got wrong (an FY2025 file labelling January to March 2026 as
    2025, say) and is refused here, as spill_plan refuses it in any other neighbouring year, never dropped quietly; a
    row outside every leaf is still refused (_check). The dropped rows are reported by count and sha256."""
    fiscal_year = int(fiscal_year)
    if fiscal_year == LEGACY_YEAR:
        return list(rows), []
    boundary = f"{fiscal_year + 1}-04-01 00:00:00"

    def drop(r):
        return (
            int(r[1]) == fiscal_year + 1
            and r[4] == boundary
            and (fiscal_year + 1 == LEGACY_YEAR or fiscal_year + 1 not in leaf_years)
        )

    stray = sorted((r[4], r[12]) for r in rows if int(r[1]) == LEGACY_YEAR and not drop(r))
    if stray:
        raise ValueError(
            f"flow_reload: {len(stray):,} rows of a FY{fiscal_year} load are dated in FY{LEGACY_YEAR} and are "
            f"not its last hour ({boundary}), from {stray[0][0]} to {stray[-1][0]}, in "
            f"{sorted({f for _, f in stray})}; a date the publisher got wrong is not loaded, nor dropped quietly"
        )
    return [r for r in rows if not drop(r)], [r for r in rows if drop(r)]


def rows_digest(rows):
    """sha256 of rows, independent of their order: the sorted (equipment_id, ts, flow_mw, source_file) lines."""
    import hashlib

    lines = sorted(f"{r[3]}|{r[4]}|{r[5]}|{r[12]}" for r in rows)
    return hashlib.sha256(chr(10).join(lines).encode("utf-8")).hexdigest()


def collapse_duplicates(rows, fiscal_year):
    """(rows, number collapsed, sha256 of the collapsed rows), with one row per (equipment_id, ts).

    FY2024 keeps the first row of each key, as its loaders always did. Any other year collapses a repeated key only
    when every value of the repeat equals the first (Chugoku's FY2025 local10_line carries February 2026 twice: 672
    hours x 50 devices = 33,600 identical rows; the Validator, 2026-10-30), and stops when one differs."""
    seen, kept, extra = {}, [], []
    for r in rows:
        k = (r[3], r[4])
        if k not in seen:
            seen[k] = r
            kept.append(r)
            continue
        if int(fiscal_year) != LEGACY_YEAR and tuple(r[5:12]) != tuple(seen[k][5:12]):
            raise ValueError(
                f"flow_reload: {k[0]} at {k[1]} appears twice with different values "
                f"({seen[k][12]}: {seen[k][5]!r}, {r[12]}: {r[5]!r}); nothing loaded"
            )
        extra.append(r)
    return kept, len(extra), (rows_digest(extra) if extra else "")


# ---- Write-Audit-Publish (#1460) ------------------------------------------------------------------------------------------------------
# A scheduled load writes the year into AUDIT, unpublished (stage_script); dbt's tests audit it (pgdt_load_flow's `audit` task); and only a
# green audit lets dt.ingest.flow_publish read the rows back (staged_rows), check them against the digest the stage recorded on its batch,
# and reload them into flow_measured through run_reload, the one way rows enter it, deleting the staged rows in the same transaction (unstage_sql).
AUDIT = "flow_measured_audit"  # db/migrate_202612221200_flow_measured_audit.sql: flow_measured's columns, declared_fiscal_year and staged_at
STAGE_COLUMNS = (  # COPY_COLUMNS with declared_fiscal_year in place of is_lt_truth, which the publish sets
    "utility,fiscal_year,equipment_type,equipment_id,ts,flow_mw,equipment_no,equipment_name,"
    "voltage_kv,voltage_kv_sec,flow_positive_dir,scope,source_file,publication_tag,"
    "source_sha256,load_batch_id,declared_fiscal_year"
)
DIGEST_KEY = "staged_rows_digest"  # in the batch's load_spec (metadata.raw_ingestion)
READ_BACK = (  # the loader's 16-column tuple, ts in the session's zone as the COPY read it
    "utility, fiscal_year, equipment_type, equipment_id, to_char(ts, 'YYYY-MM-DD HH24:MI:SS'), flow_mw, equipment_no, "
    "equipment_name, voltage_kv, voltage_kv_sec, flow_positive_dir, scope, source_file, publication_tag, source_sha256, load_batch_id"
)


def staged_digest(rows):
    """rows_digest with each flow value written as Python writes the float, so the loader's rows (repr of a float or an int) and the same
    rows read back from the numeric column give one digest."""
    return rows_digest(
        [(*r[:5], "" if r[5] in ("", None) else repr(float(r[5])), *r[6:]) for r in rows]
    )


def stage_script(util, fiscal_year, rows, schema=SCHEMA, transaction=True, meta_schema="metadata"):
    """The stage as one psql script: the staged rows of (utility, declared year) are deleted, `rows` are copied into AUDIT with the declared
    year, and each batch the rows name records their staged_digest in its load_spec. No flag capture and no DDL of flow_measured: the
    publish runs the flag capture, through run_reload."""
    _plain_util(util)
    fiscal_year = int(fiscal_year)
    audit = plain_name(f"{schema}.{AUDIT}")
    batches = sorted({int(r[15]) for r in rows})
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow([*r, fiscal_year])
    body = "".join(
        [
            bind(
                sql.SQL(
                    "DELETE FROM {audit} WHERE utility = %s AND declared_fiscal_year = %s;"
                ).format(audit=audit),
                [util, fiscal_year],
            ),
            bind(
                sql.SQL(
                    "\nCOPY {audit} ({columns}) FROM STDIN WITH (FORMAT csv, NULL '');\n"
                ).format(audit=audit, columns=sql.SQL(STAGE_COLUMNS))
            ),
            buf.getvalue(),
            "\\.\n",
            bind(
                sql.SQL(
                    "UPDATE {batches} SET load_spec = coalesce(load_spec, '{{}}'::jsonb) || jsonb_build_object(%(key)s::text, %(digest)s::text) "
                    "WHERE ingestion_id IN ({ids});"
                ).format(batches=plain_name(f"{meta_schema}.raw_ingestion"), ids=_ints(batches)),
                {"key": DIGEST_KEY, "digest": staged_digest(rows)},
            )
            if batches
            else "",
            "\n",
        ]
    )
    return "BEGIN;\n" + body + "COMMIT;\n" if transaction else body


def unstage_sql(util, fiscal_year, schema=SCHEMA):
    """The publish's after_sql: the staged rows of (utility, declared year) go, in the transaction that wrote them into flow_measured."""
    _plain_util(util)
    return bind(
        sql.SQL("DELETE FROM {audit} WHERE utility = %s AND declared_fiscal_year = %s;").format(
            audit=plain_name(f"{schema}.{AUDIT}")
        ),
        [util, int(fiscal_year)],
    )


def staged_batches_query(schema=SCHEMA, meta_schema="metadata"):
    """utility | declared year | batch | its source_id | the digest its stage recorded, one line per staged batch."""
    return bind(
        sql.SQL(
            "SELECT a.utility, a.declared_fiscal_year, a.load_batch_id, coalesce(r.source_id, ''), coalesce(r.load_spec ->> %s, '') "
            "FROM (SELECT DISTINCT utility, declared_fiscal_year, load_batch_id FROM {audit}) a "
            "LEFT JOIN {batches} r ON r.ingestion_id = a.load_batch_id ORDER BY 1, 2, 3"
        ).format(
            audit=plain_name(f"{schema}.{AUDIT}"),
            batches=plain_name(f"{meta_schema}.raw_ingestion"),
        ),
        [DIGEST_KEY],
    )


def staged_rows(db, util, fiscal_year, schema=SCHEMA):
    """The staged rows of (utility, declared year) as the loader's tuples, read back as CSV (a NULL is the empty field, as the stage wrote it)."""
    _plain_util(util)
    query = bind(
        sql.SQL(
            "COPY (SELECT {columns} FROM {audit} WHERE utility = %s AND declared_fiscal_year = %s ORDER BY equipment_id, ts) "
            "TO STDOUT WITH (FORMAT csv);"
        ).format(columns=sql.SQL(READ_BACK), audit=plain_name(f"{schema}.{AUDIT}")),
        [util, int(fiscal_year)],
    )
    p = db.psql(["-v", "ON_ERROR_STOP=1", "-q"], input=query.encode("utf-8"), capture_output=True)
    if p.returncode:
        raise RuntimeError(
            "reading the staged rows failed: " + p.stderr.decode("utf-8", "replace").strip()[:600]
        )
    return [tuple(r) for r in csv.reader(io.StringIO(p.stdout.decode("utf-8")))]


def run_reload(
    db,
    util,
    rows,
    fiscal_year,
    schema=SCHEMA,
    after_sql="",
    meta_schema="metadata",
    stage=False,
    leaf_years=None,
):
    """Replace the declared `fiscal_year` with `rows` (and this load's own spill rows in the adjacent
    years), preserving the flagged set, atomically. `db` is dt.db. A year other than FY2024 never writes
    into FY2024, and drops its own last hour when the next year has no leaf (outside_the_year); the dropped
    rows are printed by count and sha256, the load's record of what it did not load. With `stage` the rows,
    checked the same way, go into AUDIT instead (stage_script), with `after_sql` in the same transaction.
    `leaf_years` are the utility's leaf years; read from the catalogue (catalogue_years) when not given.
    Returns (years touched, number of flagged pairs carried; 0 for a stage)."""
    if leaf_years is None:
        leaf_years = catalogue_years(db, util, schema)
    rows, dropped = outside_the_year(fiscal_year, rows, leaf_years)
    if dropped:
        print(
            f"    dropped {len(dropped):,} rows outside FY{int(fiscal_year)} (in FY{LEGACY_YEAR}, or its last hour with no "
            f"next-year leaf); sha256 {rows_digest(dropped)}"
        )
    spill = spill_plan(fiscal_year, rows)
    years = _check(util, [int(fiscal_year)] + list(spill), schema, leaf_years)
    if stage:
        script = stage_script(
            util, fiscal_year, rows, schema, transaction=False, meta_schema=meta_schema
        )
        script = "BEGIN;\n" + script + after_sql + "\nCOMMIT;\n"
        p = db.psql(
            ["-v", "ON_ERROR_STOP=1", "-q"], input=script.encode("utf-8"), capture_output=True
        )
        if p.returncode:
            raise RuntimeError(
                "flow stage failed and was rolled back: "
                + p.stderr.decode("utf-8", "replace").strip()[:600]
            )
        return years, 0
    out = db.rows(flagged_query(util, years, schema))
    flagged = {(int(a), b) for a, b in (r for r in out if len(r) == 2)}
    script = build_script(
        util,
        fiscal_year,
        rows_to_csv(rows, flagged),
        spill,
        schema,
        after_sql=after_sql,
        meta_schema=meta_schema,
        leaf_years=leaf_years,
    )
    p = db.psql(["-v", "ON_ERROR_STOP=1", "-q"], input=script.encode("utf-8"), capture_output=True)
    if p.returncode:
        raise RuntimeError(
            "flow reload failed and was rolled back: "
            + p.stderr.decode("utf-8", "replace").strip()[:600]
        )
    # The load has committed. public_data.input_coverage follows it through Airflow, not from here: the DAG pgdt_dbt sees this batch in
    # metadata.raw_ingestion and builds the dbt model once the database lock is free (migrate_058). A loader rebuilds nothing.
    return years, len(flagged)


_open_batches = {}
_marker_registered = []


def track_batch(psql, batch_id):
    """A loader records its batch in metadata.raw_ingestion as 'partial' before it parses and loads. If the
    process ends without batch_succeeded(batch_id) (a refused reload, a parse error, a refused file, an
    interrupt), the batch is marked 'failed' on the way out, so a batch still 'partial' means a run that is
    unfinished or died so hard nothing could run, and never one that was refused. Registered after the lock
    is taken, so at exit it runs before the lock is released. `psql` is the loader's own function."""
    _open_batches[int(batch_id)] = psql
    if not _marker_registered:
        _marker_registered.append(True)
        atexit.register(_mark_open_batches_failed)


def batch_succeeded(batch_id):
    _open_batches.pop(int(batch_id), None)


def _mark_open_batches_failed():
    for bid, psql in list(_open_batches.items()):
        try:
            psql(
                bind(
                    "UPDATE metadata.raw_ingestion SET status = 'failed' WHERE ingestion_id = %s AND status = 'partial'",
                    [bid],
                )
            )
        except (
            BaseException
        ):  # the loader's psql exits on an error; nothing more can be done at exit
            pass
        _open_batches.pop(bid, None)
