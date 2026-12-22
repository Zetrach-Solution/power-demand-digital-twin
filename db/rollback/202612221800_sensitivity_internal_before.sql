-- Reversal of migrate_202612221800: the catalogue's rows hold the retired sensitivity value again, and the CHECK accepts the three values it did.
--
-- What it does: rewrites every internal row of metadata.table_catalog back to the retired value (no row held internal before the migration, so this
-- is exact), restores the CHECK table_catalog_sensitivity_check without internal, rewrites the notes of the column_catalog row (metadata,
-- column_catalog, sensitivity) to list the three values in English, and deletes Flyway's history row for 202612221800.
--
-- Order. Revert the pull request of #1502 first: its dbt declarations say internal, and the generated catalogue would disagree with this table.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612221800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

UPDATE metadata.table_catalog SET sensitivity = 'lab', updated_at = now() WHERE sensitivity = 'internal';
ALTER TABLE metadata.table_catalog
  DROP CONSTRAINT table_catalog_sensitivity_check,
  ADD CONSTRAINT table_catalog_sensitivity_check CHECK (sensitivity IN ('public','lab','proprietary'));
UPDATE metadata.column_catalog
   SET notes = 'One of public, lab or proprietary.', updated_at = now()
 WHERE schema_name = 'metadata' AND table_name = 'column_catalog' AND column_name = 'sensitivity';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612221800';
