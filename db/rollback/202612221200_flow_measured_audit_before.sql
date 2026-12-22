-- Reversal of migrate_202612221200: the flow family's audit table goes.
--
-- What it does: drops public_data.flow_measured_audit with its staged, unpublished rows (each is reloaded from its files by the next staged load),
-- deletes its catalogue row and Flyway's history row for 202612221200.
--
-- Order. Revert the pull request of the Write-Audit-Publish (#1460) first: a load with --stage and dt/ingest/flow_publish.py stop without the table.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612221200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.flow_measured_audit;
DELETE FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'flow_measured_audit' AND source = 'migrate_202612221200';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612221200';
