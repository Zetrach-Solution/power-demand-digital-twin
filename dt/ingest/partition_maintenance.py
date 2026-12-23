"""The fiscal-year partition maintenance that the DAG pgdt_partition_maintenance runs daily (#1904; decision 0061, decision 0063 point 1).

It calls metadata.premake_fiscal_year_partitions() (db/migrate_202612241200_premake_fiscal_year_partitions.sql) through dt/db as the task's login,
pgdt_platform, which may execute it only through its layer role pgdt_ingest (db/migrate_202612241400_ingest_premake_execute.sql; decision 0065):
the function, SECURITY DEFINER as the owner of the partitioned tables, creates each missing one-year leaf up to the newest year holding a row
plus its premake. This module types no year and issues no DDL itself. It prints the leaves made.
pg_partman's partman.run_maintenance_proc() replaces the call once the warehouse image ships pg_partman.
"""

from dt import db

CALL = "SELECT parent_table, leaf_table, leaf_year FROM metadata.premake_fiscal_year_partitions()"


def run(database=db):
    """The leaves the call created, as (parent, leaf, year) tuples, printed one per line."""
    made = [(p, leaf, int(y)) for p, leaf, y in (r for r in database.rows(CALL) if len(r) == 3)]
    for parent, leaf, year in made:
        print(f"created {leaf} (fiscal year {year}) under {parent}")
    print(f"{len(made)} leaves created")
    return made


def main(argv=None):
    """Takes the database lock for the process (the call writes the catalogue), then runs; exit 0."""
    from dt.db import lock

    lock.acquire_for_process("partition_maintenance")
    run()
    return 0
