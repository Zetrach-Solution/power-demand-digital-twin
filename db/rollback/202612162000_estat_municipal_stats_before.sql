-- Reversal of migrate_202612162000: the e-Stat municipal statistics tables (housing 2023, manufacturing 2020 and 2025) and their staging copies go.
--
-- What it does: drops the six tables of public_data (estat_housing_2023_municipality, estat_manufactures_2020_municipality,
-- estat_manufacturing_2025_municipality and the three lookups estat_*_indicator) and their six staging copies, deletes the twelve catalogue rows,
-- and deletes Flyway's history row for 202612162000. The rows go with the tables: they are public data, reloaded from the pinned workbooks by the
-- loader. dlt's own tables (migrate_202612152330) stay; their rows of the pipeline estat_municipal_stats are dlt's history and harm nothing.
--
-- Order. Revert the loader's pull request first (dt/ingest/estat_municipal_stats.py and its DAG pgdt_load_municipal_stats), then run this: the
-- loader stops before it writes when these relations are missing. dbt's sources estat_housing_2023, estat_manufactures_2020 and
-- estat_manufacturing_2025 go with that revert.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator (the owner of the schemas and the tables), in one
-- transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612162000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DROP TABLE public_data.estat_housing_2023_municipality, public_data.estat_manufactures_2020_municipality, public_data.estat_manufacturing_2025_municipality, public_data.estat_housing_2023_indicator, public_data.estat_manufactures_2020_indicator, public_data.estat_manufacturing_2025_indicator, staging.estat_housing_2023_municipality, staging.estat_manufactures_2020_municipality, staging.estat_manufacturing_2025_municipality, staging.estat_housing_2023_indicator, staging.estat_manufactures_2020_indicator, staging.estat_manufacturing_2025_indicator;
DELETE FROM metadata.table_catalog WHERE source = 'migrate_202612162000' AND schema_name IN ('public_data', 'staging');
DELETE FROM metadata.flyway_schema_history WHERE version = '202612162000';
