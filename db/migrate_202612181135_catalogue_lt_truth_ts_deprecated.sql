-- migrate_202612181135: the catalogue row of validation.lt_truth_ts says the table is deprecated, legacy, and superseded by public_data.flow_measured (#1249)
--
-- Why. validation.lt_truth_ts is the legacy hourly series of TEPCO's distribution-substation truth (channel LT_measured, moved out of the old
-- public_data.utility_flow in 2026-06). The project lead confirmed on 2026-12-18 that its content is held, more completely, in the measured net-flow table
-- public_data.flow_measured, and that it is not NDA (proprietary) data. No code on main reads it. It is retired as a source in steps: this file marks it in
-- metadata.table_catalog, the catalogue readers are served; the dbt test dbt/tests/label_contracts/retirement/legacy_lt_truth_ts_is_covered_by_flow_measured.sql
-- checks the coverage; a later migration, which the project lead approves once that test passes on the warehouse of record, drops the table.
--
-- What it does: one UPDATE of one row of metadata.table_catalog: the deprecation note is put in front of the row's description, which follows it after
-- "Was: ". The usage stays evaluation_only: the table still holds truth until it is dropped, and C32 keeps judging it as such. No table, view, comment,
-- column, grant or role changes, and no other catalogue row. The table's own comment is not changed here: validation is not handed to pgdt_migrator
-- (db/flyway/handover_warehouse.sql), and only the table's owner may comment on it; the drop makes the comment moot.
--
-- Needs 028 (the row) and the handover (pgdt_migrator owns metadata and its tables). It stops at its first statements if the table or its row is missing,
-- or if the row already carries the note; it then keeps the row's description and usage in two transaction-local settings. The table is looked up in pg_class, which needs no USAGE on validation. It runs on the warehouse of record and
-- nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: the row carries the note in front of what it held, and its usage is unchanged.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: UPDATE metadata.table_catalog SET description = substr(description, strpos(description, ' Was: ') + 6) WHERE schema_name = 'validation' AND
-- table_name = 'lt_truth_ts'; and Flyway's history row for 202612181135.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181135 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the table and its row are there, and the row does not carry the note yet
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                  WHERE n.nspname = 'validation' AND c.relname = 'lt_truth_ts') THEN
    RAISE EXCEPTION 'migrate_202612181135: validation.lt_truth_ts does not exist';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'validation' AND table_name = 'lt_truth_ts') THEN
    RAISE EXCEPTION 'migrate_202612181135: metadata.table_catalog has no row for validation.lt_truth_ts (migrate_028 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'validation' AND table_name = 'lt_truth_ts' AND description LIKE 'Deprecated, legacy%') THEN
    RAISE EXCEPTION 'migrate_202612181135: the catalogue row of validation.lt_truth_ts already carries the deprecation note';
  END IF;
  -- the row as it is, for the closing assertion (transaction-local settings)
  PERFORM set_config('pgdt.m202612181135_description', coalesce(description, ''), true),
          set_config('pgdt.m202612181135_usage', coalesce(usage, ''), true)
     FROM metadata.table_catalog WHERE schema_name = 'validation' AND table_name = 'lt_truth_ts';
END $$;

-- 2. the change: the one row
UPDATE metadata.table_catalog
   SET description = 'Deprecated, legacy (#1249): superseded by public_data.flow_measured, which holds its content more completely. No code reads it, and a later migration drops it once the retirement check legacy_lt_truth_ts_is_covered_by_flow_measured passes on the warehouse of record. Was: ' || coalesce(description, '')
 WHERE schema_name = 'validation' AND table_name = 'lt_truth_ts';

-- 3. the assertions
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog c
                  WHERE c.schema_name = 'validation' AND c.table_name = 'lt_truth_ts'
                    AND c.description LIKE 'Deprecated, legacy (#1249): superseded by public_data.flow_measured%'
                    AND substr(c.description, strpos(c.description, ' Was: ') + 6) = current_setting('pgdt.m202612181135_description')
                    AND coalesce(c.usage, '') = current_setting('pgdt.m202612181135_usage')) THEN
    RAISE EXCEPTION 'migrate_202612181135: the catalogue row of validation.lt_truth_ts does not carry the note in front of its description, or its usage changed';
  END IF;
END $$;
