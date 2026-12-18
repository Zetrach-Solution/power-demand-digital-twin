-- migrate_202612181400: lab_data.estimation_run gains mlflow_run_id, the MLflow run of each estimate run (decision 0082 point 2, #1241)
--
-- Why. Every estimate run is an MLflow run (dt/registry/tracking.py): its git sha, image digest, inputs' hashes, parameters, derived
-- quantities and KPIs are recorded there, and the homegrown registration (lab_data.run_registration, lab_data.run_input) retires. A published
-- row reaches its run by a join: lab_data.estimated_demand.run_id = lab_data.estimation_run.run_id, and estimation_run.mlflow_run_id names the
-- MLflow run. That is the mainstream run-keyed join; no existing row is rewritten.
--
-- What it does: one nullable text column, added; its comment. pipelines/persist_stage2_fy2024.py fills it with the run's MLflow run id, in the
-- transaction that writes the run's rows (its SLOT_SQL). A run written before this migration keeps NULL: its history is its registration.
-- pgdt_engine's INSERT and UPDATE grants on the table (migrate_080) cover the new column; no grant, policy or view changes. The view
-- canonical.v_estimation_run_published names its columns, so it does not gain this one.
--
-- Needs the estimates schema handed to pgdt_migrator (db/flyway/handover_warehouse.sql). It runs on the warehouse of record and nowhere else, as
-- Flyway's pgdt_migrator (decision 0064). It stops at its first statements if the table is missing or already has the column. Ends with an
-- assertion: the column exists, is text and nullable, and no row has a value in it.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: ALTER TABLE lab_data.estimation_run DROP COLUMN mlflow_run_id; and Flyway's history row for 202612181400.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181400 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the table is there, and the column is not
DO $$
BEGIN
  IF to_regclass('lab_data.estimation_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612181400: lab_data.estimation_run does not exist';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema = 'lab_data' AND table_name = 'estimation_run' AND column_name = 'mlflow_run_id') THEN
    RAISE EXCEPTION 'migrate_202612181400: lab_data.estimation_run already has mlflow_run_id';
  END IF;
END $$;

-- 2. the change: one nullable column
ALTER TABLE lab_data.estimation_run ADD COLUMN mlflow_run_id text;
COMMENT ON COLUMN lab_data.estimation_run.mlflow_run_id IS
  'The MLflow run of this estimate run (decision 0082 point 2): its code, image, inputs, parameters, derived quantities and KPIs. Written by pipelines/persist_stage2_fy2024.py with the run''s rows; NULL for a run written before migrate_202612181400, whose history is lab_data.run_registration.';

-- 3. the assertion
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                  WHERE table_schema = 'lab_data' AND table_name = 'estimation_run' AND column_name = 'mlflow_run_id'
                    AND data_type = 'text' AND is_nullable = 'YES') THEN
    RAISE EXCEPTION 'migrate_202612181400: lab_data.estimation_run.mlflow_run_id is not a nullable text column';
  END IF;
  IF EXISTS (SELECT 1 FROM lab_data.estimation_run WHERE mlflow_run_id IS NOT NULL) THEN
    RAISE EXCEPTION 'migrate_202612181400: a row of lab_data.estimation_run has an mlflow_run_id already';
  END IF;
END $$;
