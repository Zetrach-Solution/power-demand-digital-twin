-- Reversal of migrate_202612152330: the relations dlt writes for public_data.national_holiday go, and the table is as migrate_042 made it.
--
-- What it does: drops dlt's three tables of public_data (_dlt_loads, _dlt_version, _dlt_pipeline_state) and the two of staging (national_holiday,
-- _dlt_version), drops the two row columns _dlt_load_id and _dlt_id from public_data.national_holiday (its rows, names, kinds and grants stay), deletes
-- the five catalogue rows, and deletes Flyway's history row for 202612152330. The holiday rows themselves are kept: the next load of the reverted
-- loader replaces them whole.
--
-- Order. Revert the loader's pull request first (dt/ingest/national_holidays.py --load goes back to its own SQL), then run this: the dlt loader stops
-- before it writes when these relations are missing, the reverted one never reads them. No load of the holidays meanwhile.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612152330 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data._dlt_loads, public_data._dlt_version, public_data._dlt_pipeline_state, staging.national_holiday, staging._dlt_version;
ALTER TABLE public_data.national_holiday DROP COLUMN _dlt_load_id, DROP COLUMN _dlt_id;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612152330'
   AND (schema_name, table_name) IN (('public_data', '_dlt_loads'), ('public_data', '_dlt_version'), ('public_data', '_dlt_pipeline_state'),
                                     ('staging', 'national_holiday'), ('staging', '_dlt_version'));
DELETE FROM metadata.flyway_schema_history WHERE version = '202612152330';
