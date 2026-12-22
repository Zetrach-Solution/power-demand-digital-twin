-- Reversal of migrate_202612222100: the catalogue's rows hold the retired source values again.
--
-- What it does: rewrites every platform row of metadata.table_catalog and metadata.column_catalog back, laboratory on the rows of method_catalog and
-- lab on every other (no row held platform before the migration, laboratory was held only by rows of method_catalog, and no row of method_catalog held
-- lab, so this is exact), and deletes Flyway's history row for 202612222100.
--
-- Order. Revert the pull request of #1542 first: its dbt declarations say platform, and the generated catalogue would disagree with this table.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612222100 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

UPDATE metadata.table_catalog
   SET source = CASE WHEN table_name = 'method_catalog' THEN 'laboratory' ELSE 'lab' END, updated_at = now()
 WHERE source = 'platform';
UPDATE metadata.column_catalog
   SET source = CASE WHEN table_name = 'method_catalog' THEN 'laboratory' ELSE 'lab' END, updated_at = now()
 WHERE source = 'platform';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612222100';
