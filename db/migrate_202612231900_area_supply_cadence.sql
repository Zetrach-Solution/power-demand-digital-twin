-- migrate_202612231900: the utilities' area supply-demand records are published monthly, so the catalogue's cadence of both tables they load is monthly (#1764, epic #1397)
--
-- Why. public_data.occto_supply_demand and public_data.pv_curtailment are now loaded by pgdt_load_area_supply (orchestration/pgdt_loaders.py), whose
-- `due` task reads both tables' cadence from metadata.table_catalog.update_freq (dt/ingest/cadence.py) and needs one cadence for the two. The row of
-- occto_supply_demand, written by db/init/05_tables_public_data.sql, holds a free-text word the reader does not take, and pv_curtailment has no row.
-- The dbt declaration (dbt/models/sources.yml, update_freq "monthly" on both) says the same from the same change, so the generated catalogue and this
-- table agree once it is applied. A release event (the `held` rule, one utility's twelve monthly files of a year held) starts a run whatever the
-- cadence; the cadence decides only which clock runs load.
--
-- What it does, on metadata.table_catalog alone: sets update_freq to monthly on the one row of public_data.occto_supply_demand, and inserts the row of
-- public_data.pv_curtailment with the columns 05_tables_public_data.sql fills, its facts the dbt declaration's. No other row, table, view, constraint,
-- grant or role changes.
--
-- Needs 05_tables_public_data.sql (the row of occto_supply_demand), 028 (metadata.table_catalog as the catalogue) and the handover (pgdt_migrator owns
-- metadata and its tables, as migrate_202612231100's update of the same table needs). It stops at its first statements unless the row of
-- occto_supply_demand is there, once, with the word it was written with, and pv_curtailment has none: that makes the reversal exact. It runs on the
-- warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with the assertion that both rows' cadence is monthly.
--
-- The word 05_tables_public_data.sql wrote, "monthly" in Japanese, is written as the escape U&'\6708\6B21', so this file holds no CJK character.
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: UPDATE metadata.table_catalog SET update_freq = U&'\6708\6B21', updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'occto_supply_demand'; DELETE FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'pv_curtailment'; and Flyway's history row for 202612231900.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612231900 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: occto_supply_demand's row is there, once, with its free-text word; pv_curtailment has none
DO $$
BEGIN
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'occto_supply_demand') <> 1 THEN
    RAISE EXCEPTION 'migrate_202612231900: metadata.table_catalog does not hold exactly one row of public_data.occto_supply_demand';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'occto_supply_demand' AND update_freq = U&'\6708\6B21') THEN
    RAISE EXCEPTION 'migrate_202612231900: the row of public_data.occto_supply_demand does not hold the cadence 05_tables_public_data.sql wrote';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'pv_curtailment') THEN
    RAISE EXCEPTION 'migrate_202612231900: metadata.table_catalog already holds a row of public_data.pv_curtailment';
  END IF;
END $$;

-- 2. the rows
UPDATE metadata.table_catalog SET update_freq = 'monthly', updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'occto_supply_demand';

INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, description, source, sensitivity, owner) VALUES
  ('public_data', 'pv_curtailment', 'monthly', 'Each utility''s PV output curtailment, from its area supply-and-demand file, every fiscal year in one table.',
   'the utilities'' electricity forecast pages', 'public', 'PI');

-- 3. the assertion
DO $$
BEGIN
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name IN ('occto_supply_demand', 'pv_curtailment') AND update_freq = 'monthly') <> 2 THEN
    RAISE EXCEPTION 'migrate_202612231900: the rows of public_data.occto_supply_demand and public_data.pv_curtailment do not both hold the cadence monthly';
  END IF;
END $$;
