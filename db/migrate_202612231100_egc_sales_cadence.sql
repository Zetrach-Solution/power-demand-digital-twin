-- migrate_202612231100: the EGC's sales by voltage are published monthly, so the catalogue's cadence of their table is monthly (#1629, epic #1397)
--
-- Why. public_data.area_demand_by_voltage is now loaded one fiscal year per run by pgdt_load_egc (orchestration/pgdt_loaders.py), whose `due`
-- task reads the table's cadence from metadata.table_catalog.update_freq (dt/ingest/cadence.py). The row was written by migrate_028 with no
-- cadence, and a table with none cannot be judged. The dbt declaration (dbt/models/sources.yml, update_freq "monthly") says the same from the
-- same change, so the generated catalogue and this table agree once it is applied. A release event (the `held` rule: the year's twelve
-- workbooks held) starts a run whatever the cadence; the cadence decides only which clock runs load.
--
-- What it does, on metadata.table_catalog alone: sets update_freq to monthly on the one row of public_data.area_demand_by_voltage. No other row,
-- table, view, constraint, grant or role changes.
--
-- Needs 028 (metadata.table_catalog as the catalogue, and this row) and the handover (pgdt_migrator owns metadata and its tables, as
-- migrate_202612222100's update of the same table needs). It stops at its first statements unless the row is there, once, with no cadence: that
-- makes the reversal exact. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with the
-- assertion that the row's cadence is monthly.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: UPDATE metadata.table_catalog SET update_freq = NULL, updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'area_demand_by_voltage'; and Flyway's history row for 202612231100.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612231100 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the row is there, once, with no cadence
DO $$
BEGIN
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'area_demand_by_voltage') <> 1 THEN
    RAISE EXCEPTION 'migrate_202612231100: metadata.table_catalog does not hold exactly one row of public_data.area_demand_by_voltage';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'area_demand_by_voltage' AND update_freq IS NOT NULL) THEN
    RAISE EXCEPTION 'migrate_202612231100: the row of public_data.area_demand_by_voltage already holds a cadence';
  END IF;
END $$;

-- 2. the row
UPDATE metadata.table_catalog SET update_freq = 'monthly', updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'area_demand_by_voltage';

-- 3. the assertion
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'area_demand_by_voltage' AND update_freq = 'monthly') THEN
    RAISE EXCEPTION 'migrate_202612231100: the row of public_data.area_demand_by_voltage does not hold the cadence monthly';
  END IF;
END $$;
