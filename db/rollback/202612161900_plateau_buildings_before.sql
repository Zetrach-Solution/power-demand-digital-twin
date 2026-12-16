-- Reversal of migrate_202612161900: the PLATEAU half-mesh aggregate, the usage lookup, the cities covered and their staging copies go.
--
-- What it does: drops the three tables of public_data (plateau_building_mesh500, plateau_building_usage and plateau_municipality) and their three
-- staging copies, deletes the six catalogue rows, and deletes Flyway's history row for 202612161900. The rows go with the tables: they are public
-- data, reloaded from the lake by the loader. dlt's own tables (migrate_202612152330) stay; their rows of the pipeline plateau_buildings are dlt's
-- history and harm nothing. The lake's tables (bronze.plateau_building, bronze.plateau_municipality) are not the warehouse's and are not touched.
--
-- Order. Revert the loader's pull request first (dt/ingest/plateau_buildings.py and its DAG pgdt_load_plateau), then run this: the loader stops
-- before it writes when these relations are missing. dbt's source plateau goes with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612161900 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.plateau_building_mesh500, public_data.plateau_building_usage, public_data.plateau_municipality, staging.plateau_building_mesh500, staging.plateau_building_usage, staging.plateau_municipality;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612161900' AND schema_name IN ('public_data', 'staging')
   AND table_name IN ('plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality');
DELETE FROM metadata.flyway_schema_history WHERE version = '202612161900';
