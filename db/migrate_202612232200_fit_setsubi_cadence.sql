-- migrate_202612232200: the FIT per-facility list is landed by its fetch, so the catalogue's cadence of public_data.fit_setsubi_pv is monthly (#1835, epic #1397)
--
-- Why. pgdt_load_fit_facilities (orchestration/pgdt_loaders.py) now runs `fit_setsubi_land` (dt/ingest/ingest_fit_setsubi_national.py --fetch), which
-- lands the portal's edition once its year-end one is due; its `due` task reads the cadence from metadata.table_catalog.update_freq
-- (dt/ingest/cadence.py), and `irregular`, written by migrate_076, skips every clock run, so the landing task would never run. The portal says its
-- list is updated monthly. The dbt declaration (dbt/models/sources.yml, update_freq "monthly" on fit_setsubi_pv) says the same from the same change,
-- so the generated catalogue and this table agree once it is applied. A release event (the `held` rule) starts a run whatever the cadence.
--
-- What it does, on metadata.table_catalog alone: sets update_freq to monthly on the one row of public_data.fit_setsubi_pv. No other row, table, view,
-- constraint, grant or role changes.
--
-- Needs migrate_076 (the row) and the handover (pgdt_migrator owns metadata and its tables, as migrate_202612232000's update of the same table needs).
-- It stops at its first statements unless the row is there, once, with the word migrate_076 wrote: that makes the reversal exact. It runs on the
-- warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with the assertion that the row's cadence is monthly.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: UPDATE metadata.table_catalog SET update_freq = 'irregular', updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'fit_setsubi_pv'; and Flyway's history row for 202612232200.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612232200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the precondition: fit_setsubi_pv's row is there, once, with the cadence migrate_076 wrote
DO $$
BEGIN
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'fit_setsubi_pv' AND update_freq = 'irregular') <> 1 THEN
    RAISE EXCEPTION 'migrate_202612232200: metadata.table_catalog does not hold exactly one row of public_data.fit_setsubi_pv with the cadence irregular';
  END IF;
END $$;

-- 2. the row
UPDATE metadata.table_catalog SET update_freq = 'monthly', updated_at = now() WHERE schema_name = 'public_data' AND table_name = 'fit_setsubi_pv';

-- 3. the assertion
DO $$
BEGIN
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'fit_setsubi_pv' AND update_freq = 'monthly') <> 1 THEN
    RAISE EXCEPTION 'migrate_202612232200: the row of public_data.fit_setsubi_pv does not hold the cadence monthly';
  END IF;
END $$;
