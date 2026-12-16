-- Reversal of migrate_202612161600: the 2021 Economic Census half-mesh tables and their staging copies go.
--
-- What it does: drops the three tables of public_data (estat_econ_census_2021_mesh500_industry, estat_econ_census_2021_mesh500_size and
-- estat_econ_census_2021_indicator) and their three staging copies, deletes the six catalogue rows, and deletes Flyway's history row for
-- 202612161600. The rows go with the tables: they are public data, reloaded from the pinned files by the loader. dlt's own tables
-- (migrate_202612152330) stay; their rows of the pipeline estat_econ_census_2021 are dlt's history and harm nothing. The two older tables this
-- source supersedes (public_data.mesh_economic, public_data.econ_census_mesh_1km) were never touched and need nothing.
--
-- Order. Revert the loader's pull request first (dt/ingest/estat_econ_census_2021.py and its DAG pgdt_load_econ_census), then run this: the loader
-- stops before it writes when these relations are missing. dbt's source estat_econ_census_2021, and the model that reads it, go with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612161600 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.estat_econ_census_2021_mesh500_industry, public_data.estat_econ_census_2021_mesh500_size, public_data.estat_econ_census_2021_indicator, staging.estat_econ_census_2021_mesh500_industry, staging.estat_econ_census_2021_mesh500_size, staging.estat_econ_census_2021_indicator;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612161600' AND schema_name IN ('public_data', 'staging') AND table_name LIKE 'estat\_econ\_census\_2021\_%';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612161600';
