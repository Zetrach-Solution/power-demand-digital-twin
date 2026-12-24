-- Reversal of migrate_202612250002: the old relation of the dbt seed source_catalog, dbt_prod.source_catalog, again.
--
-- What it does: deletes Flyway's history row for 202612250002. It creates no table and inserts no row: the relation is dbt's, and its rows come back
-- from the CSV through dbt once the pull request of #2138 is reverted (the revert brings back dbt/seeds/source_catalog.csv and its YAML, and the
-- three ref('source_catalog') calls). It restores no catalogue row: the census of #2138 found no row of metadata.table_catalog or
-- metadata.column_catalog naming dbt_prod.source_catalog or dbt_dev.source_catalog, and migrate_202612250002 refuses to run if one appears.
--
-- Order. Revert the pull request of #2138 first; then run this file; then trigger the Airflow DAG pgdt_dbt by hand once, whose dbt build loads the
-- seed source_catalog into dbt_prod.source_catalog again, with the owner (dbt_runner) and the grants (none) dbt gave it before. The table
-- dbt_prod.register_source_document that the release built stays, and nothing reads it after the revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612250002 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DELETE FROM metadata.flyway_schema_history WHERE version = '202612250002';
