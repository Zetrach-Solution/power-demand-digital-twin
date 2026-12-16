-- Reversal of migrate_202612162300: the view of the measured devices with their answer-key flag goes.
--
-- What it does: drops canonical.v_flow_measured_device, deletes its catalogue row and Flyway's history row for 202612162300. The view stores nothing.
--
-- Order. Revert the pull request of the label tests first (dbt/tests/label_contracts/), then run this: those tests read the view.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of canonical and metadata), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612162300 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP VIEW canonical.v_flow_measured_device;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612162300' AND schema_name = 'canonical' AND table_name = 'v_flow_measured_device';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612162300';
