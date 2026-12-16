-- Reversal of migrate_202612162200: the 2020 Population Census half-mesh tables and their staging copies go.
--
-- What it does: drops the four tables of public_data (estat_pop_census_2020_mesh500_households, estat_pop_census_2020_mesh500_labour_commuting,
-- estat_pop_census_2020_mesh500_housing and estat_pop_census_2020_indicator) and their four staging copies, deletes the eight catalogue rows, and
-- deletes Flyway's history row for 202612162200. The rows go with the tables: they are public data, reloaded from the pinned files by the loader.
-- dlt's own tables (migrate_202612152330) stay; their rows of the pipeline estat_pop_census_2020 are dlt's history and harm nothing.
--
-- Order. Revert the loader's pull request first (dt/ingest/estat_pop_census_2020.py and its DAG pgdt_load_pop_census), then run this: the loader
-- stops before it writes when these relations are missing. dbt's source estat_pop_census_2020, and the model that reads it, go with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612162200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.estat_pop_census_2020_mesh500_households, public_data.estat_pop_census_2020_mesh500_labour_commuting, public_data.estat_pop_census_2020_mesh500_housing, public_data.estat_pop_census_2020_indicator, staging.estat_pop_census_2020_mesh500_households, staging.estat_pop_census_2020_mesh500_labour_commuting, staging.estat_pop_census_2020_mesh500_housing, staging.estat_pop_census_2020_indicator;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612162200' AND schema_name IN ('public_data', 'staging') AND table_name LIKE 'estat\_pop\_census\_2020\_%';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612162200';
