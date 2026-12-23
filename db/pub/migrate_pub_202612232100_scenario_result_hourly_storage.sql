-- migrate_pub_202612232100: the served hours of a scenario run carry the storage operating profile (issue #1832, epic #1123; decision 0081 point 2)
--
-- Hand-written, additive. The engine keeps each hour's flow from the grid and state of charge of the added storage (pddt_scenarios.base_case.Delta),
-- the lake writes them as the optional Iceberg fields storage_kw and storage_soc_kwh of scenario.scenario_result_hourly, and the dbt model
-- models/scenario/scenario_result_hourly.sql selects them. This file adds the two columns to the governed projection, nullable: a null means the run was
-- served before the column, and the hourly file shows it as an empty cell, never zero. No default and no row written: the rows already served keep null.
-- No grant and no policy changes: migrate_pub_202612230200's table grants and row-level security cover every column, the new ones included.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change is made as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any row is relied on): ALTER TABLE scenario.scenario_result_hourly DROP COLUMN storage_kw, DROP COLUMN storage_soc_kwh;
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612231500, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612232100 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_result_hourly') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612232100: scenario.scenario_result_hourly does not exist (migrate_pub_202612230200 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_result_hourly'
             AND column_name IN ('storage_kw', 'storage_soc_kwh')) THEN
    RAISE EXCEPTION 'migrate_pub_202612232100: scenario.scenario_result_hourly already has a storage column';
  END IF;
  IF (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_result_hourly') <> 9 THEN
    RAISE EXCEPTION 'migrate_pub_202612232100: scenario.scenario_result_hourly does not have the nine columns of migrate_pub_202612231500';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the columns: the store's flow and state of charge of the hour, as the lake holds them; null for a run served before this migration
ALTER TABLE scenario.scenario_result_hourly ADD COLUMN storage_kw double precision, ADD COLUMN storage_soc_kwh double precision;
COMMENT ON COLUMN scenario.scenario_result_hourly.storage_kw IS 'Added storage''s flow from the grid in the hour, kW, charge positive (the storage operating profile); null for a run served before migrate_pub_202612232100.';
COMMENT ON COLUMN scenario.scenario_result_hourly.storage_soc_kwh IS 'Added storage''s state of charge at the end of the hour, kWh (the storage operating profile); null for a run served before migrate_pub_202612232100.';

RESET ROLE;

-- 2. closing assertions: the columns are read back, in order, and the readers' privileges are the ones they had
DO $$
BEGIN
  IF (SELECT array_agg(column_name::text || ':' || data_type || ':' || is_nullable ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_result_hourly' AND ordinal_position > 9)
       IS DISTINCT FROM ARRAY['storage_kw:double precision:YES', 'storage_soc_kwh:double precision:YES'] THEN
    RAISE EXCEPTION 'migrate_pub_202612232100: scenario.scenario_result_hourly does not end in the two nullable storage columns';
  END IF;
  IF NOT (has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'storage_soc_kwh', 'SELECT')
          AND has_column_privilege('pub_scenario_runner', 'scenario.scenario_result_hourly', 'storage_soc_kwh', 'INSERT'))
     OR has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'storage_soc_kwh', 'INSERT,UPDATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612232100: the new columns are not read by pub_scenario_w and appended by pub_scenario_runner alone, as the table''s grants say';
  END IF;
END $$;
