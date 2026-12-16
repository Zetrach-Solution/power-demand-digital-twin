-- Reversal of migrate_202612161800: the KSJ zoning tables, the aggregate and the staging copies go.
--
-- What it does: drops the three tables of public_data (ksj_zoning, ksj_zoning_youto, ksj_zoning_mesh500) and the two staging copies, deletes the five
-- catalogue rows, and deletes Flyway's history row for 202612161800. The rows go with the tables: they are public data, reloaded from the pinned files
-- by the loader. dlt's own tables (migrate_202612152330) stay; their rows of the pipeline ksj_zoning are dlt's history and harm nothing.
--
-- Order. Revert the loader's pull request first (dt/ingest/ksj_zoning.py and its DAG pgdt_load_zoning), then run this: the loader stops before it writes
-- when these relations are missing. dbt's source ksj_zoning goes with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612161800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.ksj_zoning, public_data.ksj_zoning_youto, public_data.ksj_zoning_mesh500, staging.ksj_zoning, staging.ksj_zoning_youto;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612161800' AND schema_name IN ('public_data', 'staging') AND table_name LIKE 'ksj\_zoning%';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612161800';
