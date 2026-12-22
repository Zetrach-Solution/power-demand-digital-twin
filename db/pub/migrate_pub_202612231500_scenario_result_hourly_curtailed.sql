-- migrate_pub_202612231500: the served hours of a scenario run carry the curtailment profiles (issue #1704, epic #1123; decision 0081 point 2)
--
-- Hand-written, additive. The engine keeps each hour's curtailed kW of an added PV and of a flexible added load (pddt_scenarios.base_case.Delta), the lake
-- writes them as the optional Iceberg fields pv_curtailed_kw and load_curtailed_kw of scenario.scenario_result_hourly, and the dbt model
-- models/scenario/scenario_result_hourly.sql selects them. This file adds the two columns to the governed projection, nullable: a null means the run was
-- served before the column, and the hourly file shows it as an empty cell, never zero. No default and no row written: the rows already served keep null.
-- No grant and no policy changes: migrate_pub_202612230200's table grants and row-level security cover every column, the new ones included.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change is made as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any row is relied on): ALTER TABLE scenario.scenario_result_hourly DROP COLUMN pv_curtailed_kw, DROP COLUMN load_curtailed_kw;
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612230200, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612231500 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_result_hourly') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231500: scenario.scenario_result_hourly does not exist (migrate_pub_202612230200 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_result_hourly'
             AND column_name IN ('pv_curtailed_kw', 'load_curtailed_kw')) THEN
    RAISE EXCEPTION 'migrate_pub_202612231500: scenario.scenario_result_hourly already has a curtailment column';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the columns: the curtailed kW of the hour, as the lake holds them; null for a run served before this migration
ALTER TABLE scenario.scenario_result_hourly ADD COLUMN pv_curtailed_kw double precision, ADD COLUMN load_curtailed_kw double precision;
COMMENT ON COLUMN scenario.scenario_result_hourly.pv_curtailed_kw IS 'Added PV curtailed in the hour, kW (the curtailment profile); null for a run served before migrate_pub_202612231500.';
COMMENT ON COLUMN scenario.scenario_result_hourly.load_curtailed_kw IS 'Flexible added load curtailed in the hour, kW (the curtailment profile); null for a run served before migrate_pub_202612231500.';

RESET ROLE;

-- 2. closing assertions: the columns are read back, in order, and the readers' privileges are the ones they had
DO $$
BEGIN
  IF (SELECT array_agg(column_name::text || ':' || data_type || ':' || is_nullable ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_result_hourly' AND ordinal_position > 7)
       IS DISTINCT FROM ARRAY['pv_curtailed_kw:double precision:YES', 'load_curtailed_kw:double precision:YES'] THEN
    RAISE EXCEPTION 'migrate_pub_202612231500: scenario.scenario_result_hourly does not end in the two nullable curtailment columns';
  END IF;
  IF NOT (has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'load_curtailed_kw', 'SELECT')
          AND has_column_privilege('pub_scenario_runner', 'scenario.scenario_result_hourly', 'load_curtailed_kw', 'INSERT'))
     OR has_column_privilege('pub_scenario_w', 'scenario.scenario_result_hourly', 'load_curtailed_kw', 'INSERT,UPDATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612231500: the new columns are not read by pub_scenario_w and appended by pub_scenario_runner alone, as the table''s grants say';
  END IF;
END $$;
