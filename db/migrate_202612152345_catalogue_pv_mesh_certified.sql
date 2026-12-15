-- migrate_202612152345: the catalogue row of public_data.pv_mesh_1km says certified PV capacity, as its view's comment and its dbt model's description do (#30)
--
-- Why. metadata.table_catalog is the catalogue readers are served. migrate_066 set this row's description to "Residential PV capacity (FIT under 10 kW)",
-- without the word certified, while the view's own comment (COMMENT ON VIEW, migrate_066) and the dbt model's description (dbt/models/schema.yml) both say
-- certified. The figures are the feed-in-tariff certified capacity, not installed or operating capacity, so the catalogue says so too. Of the catalogue rows
-- that name PV capacity, this is the one that still does not: migrate_067, 069 and 070 set the other four with the word.
--
-- What it does: one UPDATE of one row of metadata.table_catalog, its description and its source. No table, view, comment, column, grant or role changes,
-- and no other catalogue row.
--
-- Needs 066 (the row) and the handover (pgdt_migrator owns metadata and its tables, db/flyway/handover_warehouse.sql). It stops at its first statements
-- if the row is missing. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: the row
-- holds the new description and names this migration, and the view's own comment says certified.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: UPDATE metadata.table_catalog SET description = 'Residential PV capacity (FIT under 10 kW) of each 1 km mesh cell, spread within each city by
-- detached households: a view over the dbt model pv_mesh_1km as the prod target builds it, rebuilt by a manual Airflow run. Public feed-in-tariff figures
-- and census counts only', source = 'migrate_066' WHERE schema_name = 'public_data' AND table_name = 'pv_mesh_1km'; and Flyway's history row for
-- 202612152345.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612152345 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the row is there
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'pv_mesh_1km') THEN
    RAISE EXCEPTION 'migrate_202612152345: metadata.table_catalog has no row for public_data.pv_mesh_1km (migrate_066 has not been applied)';
  END IF;
END $$;

-- 2. the change: the one row
UPDATE metadata.table_catalog
   SET description = 'Residential PV capacity (FIT certified under 10 kW, kW) of each 1 km mesh cell, spread within each city by detached households: a view over the dbt model pv_mesh_1km as the prod target builds it, rebuilt by a manual Airflow run. Public feed-in-tariff figures and census counts only',
       source = 'migrate_202612152345'
 WHERE schema_name = 'public_data' AND table_name = 'pv_mesh_1km';

-- 3. the assertions
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog
                  WHERE schema_name = 'public_data' AND table_name = 'pv_mesh_1km'
                    AND description LIKE 'Residential PV capacity (FIT certified under 10 kW, kW) %' AND source = 'migrate_202612152345') THEN
    RAISE EXCEPTION 'migrate_202612152345: the catalogue row of public_data.pv_mesh_1km does not say certified or does not name migrate_202612152345';
  END IF;
  IF coalesce(obj_description(to_regclass('public_data.pv_mesh_1km'), 'pg_class'), '') NOT ILIKE '%certified%' THEN
    RAISE EXCEPTION 'migrate_202612152345: the comment on public_data.pv_mesh_1km does not say certified';
  END IF;
END $$;
