-- Reversal of migrate_202612161200: the KSJ railway tables and their staging copies go.
--
-- What it does: drops the seven tables of public_data (ksj_railway_line, ksj_railway_station, ksj_station_ridership and the four code lists) and their
-- seven staging copies, deletes the fourteen catalogue rows, and deletes Flyway's history row for 202612161200. The rows go with the tables: they are
-- public data, reloaded from the pinned files by the loader. dlt's own tables (migrate_202612152330) stay; their rows of the pipeline ksj_railway are
-- dlt's history and harm nothing.
--
-- Order. Revert the loader's pull request first (dt/ingest/ksj_railway.py and its DAG pgdt_load_railway), then run this: the loader stops before it writes
-- when these relations are missing. dbt's sources ksj_railway and ksj_station_ridership, and the model that reads them, go with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612161200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.ksj_railway_line, public_data.ksj_railway_station, public_data.ksj_station_ridership, public_data.ksj_railway_class, public_data.ksj_institution_type, public_data.ksj_ridership_duplicate_code, public_data.ksj_ridership_data_code, staging.ksj_railway_line, staging.ksj_railway_station, staging.ksj_station_ridership, staging.ksj_railway_class, staging.ksj_institution_type, staging.ksj_ridership_duplicate_code, staging.ksj_ridership_data_code;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612161200' AND schema_name IN ('public_data', 'staging') AND table_name LIKE 'ksj\_%';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612161200';
