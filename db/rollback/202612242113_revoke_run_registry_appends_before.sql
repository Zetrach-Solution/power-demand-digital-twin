-- Reversal of migrate_202612242113: pgdt_engine and pgdt_estimation append to the run registration again.
--
-- What it does: for each of the two roles that exists, grants INSERT on lab_data.run_registration and lab_data.run_input and USAGE on
-- lab_data.run_registration_reg_id_seq, as the census of #2031 read them (migrate_019 and migrate_080 granted them, not grantable); writes the table
-- comment of lab_data.run_registration and pgdt_engine's role comment back as the census read them (migrate_019's and migrate_080's); and deletes
-- Flyway's history row for 202612242113.
--
-- Order. Revert the pull request of #2031 first: it brings back role_probes.APPENDS and the probes that expect the appends.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242113 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DO $$
DECLARE
  r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['pgdt_engine', 'pgdt_estimation'] LOOP
    IF to_regrole(r) IS NOT NULL THEN
      EXECUTE format('GRANT INSERT ON lab_data.run_registration, lab_data.run_input TO %I', r);
      EXECUTE format('GRANT USAGE ON SEQUENCE lab_data.run_registration_reg_id_seq TO %I', r);
    END IF;
  END LOOP;
  IF to_regrole('pgdt_engine') IS NOT NULL THEN
    EXECUTE $c$COMMENT ON ROLE pgdt_engine IS 'The published estimate''s login (decision 0065 point 1, as 0075 amends it): pipelines/persist_stage2_fy2024.py as pgdt_pipeline''s estimate task runs it. Reads what the estimate reads; writes lab_data.estimated_demand, lab_data.estimation_run, lab_data.run_registration and lab_data.run_input; creates nothing; a member of no role. Connects over the DSN in PGDT_ENGINE_DSN_FILE; the password is the Lead''s. migrate_080.'$c$;
  END IF;
END $$;
COMMENT ON TABLE lab_data.run_registration IS
  'One append-only row per registration of a run: code, model and data versions (IWA-75, migrate_019). estimation_run.run_id is the published slot; this is its history.';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242113';
