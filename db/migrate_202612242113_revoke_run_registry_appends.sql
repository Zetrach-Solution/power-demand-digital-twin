-- migrate_202612242113: the retired run registration loses its last writers: INSERT on lab_data.run_registration and lab_data.run_input, and USAGE on
-- lab_data.run_registration_reg_id_seq, are revoked from pgdt_engine and pgdt_estimation (#2031, #479)
--
-- Why. The registration retired with decision 0082 point 2 (#1241): MLflow records a run, and dt/registry/runs.py only reads the two tables. No
-- code writes them, yet migrate_019 granted pgdt_estimation INSERT and the sequence, and migrate_080 granted pgdt_engine the same. Least privilege
-- (decision 0065 points 2 and 4): a privilege whose consumer retired is revoked, and governance/role_probes.py now expects the refusal.
--
-- What it does: for each of pgdt_engine and pgdt_estimation that exists, REVOKE INSERT on both tables and USAGE on the sequence. SELECT, the tables,
-- their rows, migrate_019's triggers and lab_data.champion stay. The table comment of lab_data.run_registration gains one sentence naming this
-- migration: role_probes.GATES["registry"] reads it from the catalogue, and the probes of the refusal run once it is there. pgdt_engine's role
-- comment (migrate_080) stops naming the two tables. migrate_019 and migrate_080 are left as applied (Flyway checksums them).
--
-- Lock. REVOKE and COMMENT take a brief lock on each catalogue row; lock_timeout makes the migration fail, not queue, while a session holds one.
--
-- Needs 019 (the tables and the sequence, owned by a role the running role acts for) and 080 (pgdt_engine, where it exists). It runs on the
-- warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), and refuses to run as a superuser. Ends with assertions: neither
-- role can insert into either table or use or set the sequence; both still read both tables; the four triggers of migrate_019 are in place.
--
-- No transaction control in this file; Flyway runs it in one.
-- Reversal: db/rollback/202612242113_revoke_run_registry_appends_before.sql.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242113 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: not a superuser; the two tables and the sequence exist, each owned by a role the running role acts for (as migrate_080 checks)
DO $$
DECLARE
  missing text;
BEGIN
  IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'migrate_202612242113: % is a superuser; the schema changes only as Flyway''s pgdt_migrator (decision 0064)', current_user;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['lab_data.run_registration', 'lab_data.run_input', 'lab_data.run_registration_reg_id_seq']) t
   WHERE to_regclass(t) IS NULL
      OR NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = to_regclass(t)), 'USAGE');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242113: these relations do not exist or are not owned by a role % acts for: % (migrate_019)', current_user, missing;
  END IF;
END $$;

-- 2. the revocation, for each role that exists
DO $$
DECLARE
  r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['pgdt_engine', 'pgdt_estimation'] LOOP
    IF to_regrole(r) IS NOT NULL THEN
      EXECUTE format('REVOKE INSERT ON lab_data.run_registration, lab_data.run_input FROM %I', r);
      EXECUTE format('REVOKE USAGE ON SEQUENCE lab_data.run_registration_reg_id_seq FROM %I', r);
    END IF;
  END LOOP;
END $$;

-- 3. the marker the probes' gate reads, and the engine's role comment without the two tables
COMMENT ON TABLE lab_data.run_registration IS
  'One append-only row per registration of a run: code, model and data versions (IWA-75, migrate_019). estimation_run.run_id is the published slot; this is its history. Retired with decision 0082 point 2: migrate_202612242113 revoked every INSERT on it and on run_input (#2031).';
DO $$
BEGIN
  IF to_regrole('pgdt_engine') IS NOT NULL THEN
    EXECUTE $c$COMMENT ON ROLE pgdt_engine IS 'The published estimate''s login (decision 0065 point 1, as 0075 amends it): pipelines/persist_stage2_fy2024.py as pgdt_pipeline''s estimate task runs it. Reads what the estimate reads; writes lab_data.estimated_demand and lab_data.estimation_run; creates nothing; a member of no role. Connects over the DSN in PGDT_ENGINE_DSN_FILE; the password is the Lead''s. migrate_080, migrate_202612242113.'$c$;
  END IF;
END $$;

-- 4. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(r || ' ' || t, ', ') INTO bad
    FROM unnest(ARRAY['pgdt_engine', 'pgdt_estimation']) r, unnest(ARRAY['lab_data.run_registration', 'lab_data.run_input']) t
   WHERE to_regrole(r) IS NOT NULL AND has_any_column_privilege(r, t, 'INSERT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242113: these roles can still insert: %', bad;
  END IF;
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['pgdt_engine', 'pgdt_estimation']) r
   WHERE to_regrole(r) IS NOT NULL
     AND (has_sequence_privilege(r, 'lab_data.run_registration_reg_id_seq', 'USAGE')
          OR has_sequence_privilege(r, 'lab_data.run_registration_reg_id_seq', 'UPDATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242113: these roles can still use or set lab_data.run_registration_reg_id_seq: %', bad;
  END IF;
  SELECT string_agg(r || ' ' || t, ', ') INTO bad
    FROM unnest(ARRAY['pgdt_engine', 'pgdt_estimation']) r, unnest(ARRAY['lab_data.run_registration', 'lab_data.run_input']) t
   WHERE to_regrole(r) IS NOT NULL AND NOT has_table_privilege(r, t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242113: these roles lost a read they held: %', bad;
  END IF;
  SELECT string_agg(x.tg, ', ') INTO bad
    FROM (VALUES ('lab_data.run_registration', 'run_registration_append_only'), ('lab_data.run_registration', 'run_registration_no_truncate'),
                 ('lab_data.run_input', 'run_input_append_only'), ('lab_data.run_input', 'run_input_no_truncate')) x(rel, tg)
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger g WHERE g.tgrelid = to_regclass(x.rel) AND g.tgname = x.tg AND g.tgenabled = 'O'
                        AND g.tgfoid = 'lab_data.refuse_rewrite()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242113: migrate_019''s append-only triggers are missing or disabled: %', bad;
  END IF;
END $$;
