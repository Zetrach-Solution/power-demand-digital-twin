-- migrate_202612162300: the measured devices with their answer-key flag, one view the read layer pgdt_read alone may read, for the dbt tests that take over
-- contracts C1, C33 and C34 (#1230; the decision on #492 of 2026-12-16)
--
-- Why. Contracts C1, C33 and C34 read labelled data: the answer-key membership (validation.flow_truth_membership), the years decided for it
-- (validation.flow_truth_year, flow_truth_rule), the holds (public_data.flow_input_hold) and the flag on the measured rows (public_data.flow_measured's
-- is_lt_truth). They leave governance/check_contracts.py and become dbt tests (dbt/tests/label_contracts/), run by a separate read-only test identity:
-- the dbt target ci_read (dbt/profiles.yml), which logs in as pgdt_ci_ro and sets the role pgdt_read. They never run as the transform role: pgdt_transform
-- builds production models and gets no grant on label data. The rejected plan (#492, 2026-12-15) granted five views to pgdt_transform; nothing here does.
-- pgdt_read already reads validation and public_data (migrate_072, moved to the layer role by 078), so the tests read the label tables themselves; what
-- they need beside them is the measured devices, each with the year the views give it (Kyushu's January-February rows of the FY2024 files sit in the FY2023
-- partition, DATA_CONTRACT §7) and the flag, which this view states once instead of in every test. The label tables of validation stay out of this file:
-- the role Flyway runs as holds no USAGE on validation (db/flyway/handover_warehouse.sql never hands that schema over), so no view over them can be made
-- here, and none is needed.
--
-- What it does: canonical.v_flow_measured_device, a security_barrier view, one row per (utility, fiscal_year, equipment_id, scope) of
-- public_data.flow_measured, with fiscal_year the year the views give and is_lt_truth true when any row of the group carries the flag. Five columns:
-- utility, fiscal_year, equipment_id, scope, is_lt_truth. No hour, no flow, no other column. It names the devices the old flag marked as the answer key,
-- so it is catalogued evaluation_only (sensitivity lab); C32 then holds that it reads evaluation_only or source relations alone (flow_measured is
-- source), and C43 leaves an evaluation_only relation out of the declared-table rule, so dbt declares no source for it.
--
-- Grants: SELECT to pgdt_read and to no one else. canonical's default privileges hand a new relation to more roles (migrate_083's rehearsal found
-- pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read), so every grant but the owner's is stripped first. pgdt_transform, and its two logins
-- dbt_runner and dbt_dev_runner, hold no privilege on it, and the assertions say so.
--
-- Lock. The preconditions read public_data.flow_measured, so this transaction holds ACCESS SHARE on it to the end; lock_timeout makes the migration fail,
-- not queue, if a writer holds it exclusively. Apply it when no flow reload is in progress.
--
-- Needs 078 (pgdt_read, and pgdt_ci_ro an inheriting member of it), 079 and 081 (pgdt_transform, dbt_runner and dbt_dev_runner) and the handover
-- (pgdt_migrator owns canonical, public_data and metadata). It stops at its first statements if a role, the membership, pgdt_read's USAGE on canonical,
-- public_data.flow_measured or one of the six columns it reads is missing, or if the view already exists (it never replaces a view). It runs on the
-- warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: the view's columns and barrier; SELECT alone to
-- pgdt_read and to no one else but its owner (PUBLIC included); no privilege at all for pgdt_transform, dbt_runner or dbt_dev_runner; pgdt_ci_ro reads it
-- through pgdt_read; the catalogue row.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612162300_label_tests_flow_device_before.sql (DROP VIEW, the catalogue row deleted) and Flyway's history row for 202612162300;
-- revert the pull request of the label tests first, since they read the view.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612162300 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles and the membership, pgdt_read's USAGE on canonical, public_data.flow_measured and its columns; no view yet
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_read', 'pgdt_ci_ro', 'pgdt_transform', 'dbt_runner', 'dbt_dev_runner']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: these roles do not exist: % (migrate_078, migrate_079, migrate_081)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_read') AND m.member = to_regrole('pgdt_ci_ro') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612162300: pgdt_ci_ro is not an inheriting member of pgdt_read (migrate_078 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_read', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612162300: pgdt_read lacks USAGE on canonical (migrate_078 has not been applied)';
  END IF;
  IF to_regclass('public_data.flow_measured') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: public_data.flow_measured does not exist';
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'fiscal_year', 'equipment_id', 'scope', 'is_lt_truth', 'source_file', 'ts']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('public_data.flow_measured') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: public_data.flow_measured lacks the columns the view is written for: % missing', missing;
  END IF;
  IF to_regclass('canonical.v_flow_measured_device') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: canonical.v_flow_measured_device already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM public_data.flow_measured LIMIT 1;
END $$;

-- 2. the view: the year the views give (the CASE of public_data.flow_estimation_input, migrate_041), and the flag of any row of the group
CREATE VIEW canonical.v_flow_measured_device WITH (security_barrier = true) AS
  SELECT utility,
         CASE WHEN utility = 'KYUSHU'
                   AND source_file = ANY (ARRAY['jisseki_local00_line_2024_09.csv', 'jisseki_local00_tr_2024_09.csv'])
                   AND ts >= '2024-01-01 00:00:00+09'::timestamptz
                   AND ts <  '2024-03-01 00:00:00+09'::timestamptz THEN 2024
              ELSE fiscal_year END AS fiscal_year,
         equipment_id,
         scope,
         bool_or(is_lt_truth) AS is_lt_truth
    FROM public_data.flow_measured
   GROUP BY 1, 2, 3, 4;

COMMENT ON VIEW canonical.v_flow_measured_device IS
  'The measured devices of public_data.flow_measured, one row per utility, fiscal year as the views give it, device and scope, with is_lt_truth true when a row of the group carries the answer-key flag. Evaluation-only: what the dbt tests of contracts C33 (and the years of C1) read as the read layer pgdt_read, never as pgdt_transform. migrate_202612162300.';

-- 3. the grant: every grant but the owner's is stripped first, so the one below is the whole list
DO $$
DECLARE
  g regrole;
BEGIN
  EXECUTE 'REVOKE ALL ON canonical.v_flow_measured_device FROM PUBLIC';
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'canonical.v_flow_measured_device'::regclass AND a.grantee NOT IN (0, c.relowner)
  LOOP
    EXECUTE format('REVOKE ALL ON canonical.v_flow_measured_device FROM %s', g);
  END LOOP;
END $$;
GRANT SELECT ON canonical.v_flow_measured_device TO pgdt_read;

-- 4. the catalogue row: evaluation_only, so C32 holds what it reads and C43 leaves it out
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, owner, usage)
VALUES ('canonical', 'v_flow_measured_device',
        'The measured devices with the year the views give and the answer-key flag. Read by the label tests of contracts C1, C33 and C34 as pgdt_read alone.',
        'migrate_202612162300', 'lab', 'platform', 'evaluation_only')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the columns and the barrier
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_flow_measured_device'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'utility,fiscal_year,equipment_id,scope,is_lt_truth' THEN
    RAISE EXCEPTION 'migrate_202612162300: canonical.v_flow_measured_device has the columns %, not utility,fiscal_year,equipment_id,scope,is_lt_truth', bad;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = 'canonical.v_flow_measured_device'::regclass AND 'security_barrier=true' = ANY (c.reloptions)) THEN
    RAISE EXCEPTION 'migrate_202612162300: canonical.v_flow_measured_device is not a security_barrier view';
  END IF;

  -- the grants: SELECT to pgdt_read, nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_flow_measured_device'::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_read') AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: a grant on canonical.v_flow_measured_device is not the one this migration makes: %', bad;
  END IF;

  -- the transform layer and its two logins hold no privilege on it, directly or through a membership
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['pgdt_transform', 'dbt_runner', 'dbt_dev_runner']) r
   WHERE has_table_privilege(r, 'canonical.v_flow_measured_device', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162300: these roles of the transform layer hold a privilege on canonical.v_flow_measured_device: %', bad;
  END IF;

  -- the test identity reads it through the read layer
  IF NOT (has_table_privilege('pgdt_read', 'canonical.v_flow_measured_device', 'SELECT') AND has_table_privilege('pgdt_ci_ro', 'canonical.v_flow_measured_device', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_202612162300: pgdt_read, or pgdt_ci_ro through it, cannot read canonical.v_flow_measured_device';
  END IF;

  -- the catalogue row
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'canonical' AND table_name = 'v_flow_measured_device' AND usage = 'evaluation_only') THEN
    RAISE EXCEPTION 'migrate_202612162300: canonical.v_flow_measured_device has no catalogue row with usage evaluation_only';
  END IF;
END $$;
