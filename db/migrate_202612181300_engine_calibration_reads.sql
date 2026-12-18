-- migrate_202612181300: the estimate's calibration step reads as pgdt_engine: TEPCO's truth through one TEPCO-only view, and SELECT on what dt/calib/p0_phantom_lf.py reads beyond migrate_080 (#479 slice 1; decision 0065 point 1 as 0075 amends it)
--
-- Why. pgdt_pipeline's station_levels task runs python -m dt.calib.p0_phantom_lf, the production estimate's calibration: it builds the level file
-- artifacts/out/station_levels_v6.csv and the derived constants LF_REAL and PLOAD_SCALE. It runs as dt/db's docker exec default, pgdt_platform, a
-- member of the ingest layer, which reads every schema, all of validation included. This file gives the engine's own login, pgdt_engine
-- (migrate_080), what the step reads and no more of validation than TEPCO's truth, so that the step can run as that login. The switch itself
-- (the step's two truth queries reading the view, and the station_levels task's command line) is a later change of #479 slice 1 that merges
-- only once this file is applied: until then the step keeps reading validation.station_key_map as pgdt_platform, and nothing reads the view.
--
-- What the step reads: every schema-qualified relation in the SQL of dt/calib/p0_phantom_lf.py and of the modules of this repository it imports
-- (dt/calib/regen_check.py, dt/registry/derived.py, and dt/engine/estimate/v6_5 through qdf). migrate_080 already grants canonical.haihen_roster,
-- canonical.mesh_substation_allocation, lab_data.substation_master, public_data.census_mesh_1km and public_data.econ_census_mesh_1km: the
-- preconditions assert them and this file does not grant them again. It grants the rest:
--   validation.tepco_bank_fy2024_full   TEPCO's measured banks (TEPCO-only by source: dt/ingest/ingest_flow_measured_tepco.py)
--   validation.v_tepco_truth_key        new here: the rows of validation.station_key_map with utility = 'TEPCO' and kind = 'truth', a
--                                       security_barrier view owned by pgdt_migrator; the step's two truth queries are to read it in place of
--                                       the table, which holds every area's keys and stays closed to pgdt_engine
--   public_data.area_demand_by_voltage  the examiner statistic of section 3, all ten areas (the national level)
-- and USAGE on validation. No row-level security is made or needed (decision 0065 point 6 does not apply): the view is the only way to the bridge.
--
-- DECISION: area_demand_by_voltage. This file implements the default: SELECT on the whole relation, all ten areas, as decision 0075 point 1 reads
-- ("the engine reads what the estimate reads"). The project lead ruled so on 2026-12-16 (#479): the validation firewall is a research rule since
-- decision 0069, which supersedes the limit of 2026-12-06. The alternative, a TEPCO-only view, would change LF_REAL: a method change, not this file.
--
-- Lock. CREATE VIEW and the grants lock their relations to the end of the transaction, and the assertions read validation.station_key_map;
-- lock_timeout makes the migration fail, not queue, while a load holds one. Apply it when no load of the bridge or of TEPCO's banks is running.
--
-- Needs 080 (pgdt_engine and its grants), and pgdt_migrator's right to create in validation and to grant SELECT on
-- validation.tepco_bank_fy2024_full. db/flyway/handover_warehouse.sql handed public_data to pgdt_migrator but not validation, which the superuser
-- still owns (migrate_082's header): until a superuser step the project lead approves gives pgdt_migrator that right, this file stops at its
-- preconditions and changes nothing. The narrowest such step, as the superuser in one transaction (RUNBOOK.md, "The pipeline", step 5):
--   GRANT CREATE ON SCHEMA validation TO pgdt_migrator;
--   GRANT USAGE ON SCHEMA validation TO pgdt_migrator WITH GRANT OPTION;
--   GRANT SELECT ON validation.tepco_bank_fy2024_full TO pgdt_migrator WITH GRANT OPTION;
-- (pgdt_migrator already reads validation.station_key_map: the handover granted it for canonical.v_station_key_master). The other way is that
-- validation joins the handover. Nothing in this repository reads the view yet, so until one of them is taken nothing that runs today fails;
-- the change that makes the step read the view merges only after this file is applied. It stops at its first statements if a role, a
-- relation, a column of the bridge or the right to create or grant is missing, if one of 080's grants is gone, or if the view already exists. It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064). Ends with assertions: (a) what pgdt_engine reads, and in validation only the two relations; (b) it writes nothing
-- beyond 080's four relations and creates nothing; (c) nothing on proprietary; (d) the view's rows are the bridge's TEPCO truth rows and it is a
-- security_barrier view owned by pgdt_migrator; (e) pgdt_engine joins no role and no one but the owner and pgdt_engine holds a grant on the view;
-- (f) as pgdt_engine the view counts what the running role counts and the bridge itself is refused.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON validation.tepco_bank_fy2024_full, public_data.area_demand_by_voltage FROM pgdt_engine; REVOKE USAGE ON SCHEMA validation FROM pgdt_engine; DROP VIEW validation.v_tepco_truth_key; and Flyway's history row for 202612181300 (once the step reads the view as pgdt_engine, revert its command line and dt/calib/p0_phantom_lf.py's two truth queries to pgdt_platform and the table in the same change).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181300 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles, the relations and the bridge's columns, the right to grant, 080's grants the step relies on, and no view yet
DO $$
DECLARE
  missing text;
BEGIN
  IF current_setting('server_version_num')::int < 160000 THEN
    RAISE EXCEPTION 'migrate_202612181300: PostgreSQL 16 or later is needed for GRANT ... WITH SET; this server is %', current_setting('server_version');
  END IF;
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_engine', 'pgdt_migrator']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: these roles do not exist: % (migrate_080, the handover)', missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['validation.station_key_map', 'validation.tepco_bank_fy2024_full', 'public_data.area_demand_by_voltage']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: these relations do not exist: %', missing;
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'kind', 'src_name', 'key']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('validation.station_key_map') AND a.attname = c.col
                       AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: validation.station_key_map lacks the columns the view is written for: %', missing;
  END IF;
  IF to_regclass('validation.v_tepco_truth_key') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: validation.v_tepco_truth_key already exists; this migration never replaces a view';
  END IF;
  IF NOT has_schema_privilege(current_user, 'validation', 'CREATE') OR NOT has_schema_privilege(current_user, 'validation', 'USAGE WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_202612181300: the running role % cannot create in validation or grant USAGE on it (validation was never handed over: the header''s Needs)', current_user;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['validation.tepco_bank_fy2024_full', 'public_data.area_demand_by_voltage']) t
   WHERE NOT has_table_privilege(current_user, t, 'SELECT WITH GRANT OPTION');
  IF missing IS NULL AND NOT has_table_privilege(current_user, 'validation.station_key_map', 'SELECT') THEN
    missing := 'validation.station_key_map (the view reads it with its owner''s rights)';
  END IF;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: the running role % cannot grant SELECT on: %', current_user, missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['canonical.haihen_roster', 'canonical.mesh_substation_allocation', 'lab_data.substation_master',
                      'public_data.census_mesh_1km', 'public_data.econ_census_mesh_1km']) t
   WHERE to_regclass(t) IS NULL OR NOT has_table_privilege('pgdt_engine', t, 'SELECT');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine cannot read what migrate_080 gives the step: %', missing;
  END IF;
END $$;

-- 2. the view: TEPCO's truth keys alone, and no grant but its owner's
CREATE VIEW validation.v_tepco_truth_key WITH (security_barrier) AS
  SELECT utility, kind, src_name, key FROM validation.station_key_map WHERE utility = 'TEPCO' AND kind = 'truth';

COMMENT ON VIEW validation.v_tepco_truth_key IS
  'The rows of validation.station_key_map with utility = ''TEPCO'' and kind = ''truth'': what dt/calib/p0_phantom_lf.py reads of the naming bridge as pgdt_engine, which cannot read the table. Pinned by migrate_202612181300 and tests/unit/test_migrate_202612181300.py.';

-- validation's default privileges (pg_default_acl) hand a new relation to more roles than this view may reach: strip every grant on it but its owner's
DO $$
DECLARE g text;
BEGIN
  FOR g IN SELECT DISTINCT coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'validation.v_tepco_truth_key'::regclass AND a.grantee <> c.relowner
  LOOP
    EXECUTE format('REVOKE ALL ON validation.v_tepco_truth_key FROM %s', g);
  END LOOP;
END $$;

-- 3. the grants, each with the module that reads it
GRANT USAGE ON SCHEMA validation TO pgdt_engine;                             -- dt/calib/p0_phantom_lf.py (section 1, both truth queries:TEPCO's truth)
GRANT SELECT ON validation.tepco_bank_fy2024_full TO pgdt_engine;            -- dt/calib/p0_phantom_lf.py (section 1, both truth queries:TEPCO's measured banks)
GRANT SELECT ON validation.v_tepco_truth_key TO pgdt_engine;                 -- dt/calib/p0_phantom_lf.py (section 1, both truth queries:TEPCO's truth keys)
GRANT SELECT ON public_data.area_demand_by_voltage TO pgdt_engine;           -- dt/calib/p0_phantom_lf.py (section 3, the national level); DECISION: area_demand_by_voltage (the whole relation, decision 0075)

-- 4. what the step reads, for the proof: 080's five and this file's three
CREATE TEMP VIEW m202612181300_step_reads (rel) AS VALUES
  ('canonical.haihen_roster'),
  ('canonical.mesh_substation_allocation'),
  ('lab_data.substation_master'),
  ('public_data.census_mesh_1km'),
  ('public_data.econ_census_mesh_1km'),
  ('public_data.area_demand_by_voltage'),
  ('validation.tepco_bank_fy2024_full'),
  ('validation.v_tepco_truth_key');

-- migrate_080's writes, which this file leaves as they are
CREATE TEMP VIEW m202612181300_engine_writes (rel, priv) AS VALUES
  ('lab_data.estimated_demand', 'DELETE'),
  ('lab_data.estimated_demand', 'INSERT'),
  ('lab_data.estimation_run', 'INSERT'),
  ('lab_data.estimation_run', 'UPDATE'),
  ('lab_data.run_registration', 'INSERT'),
  ('lab_data.run_input', 'INSERT');

CREATE TEMP VIEW m202612181300_writable (rel, priv) AS
SELECT format('%s.%s', n.nspname, c.relname), p.priv
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
       unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER', 'REFERENCES']) p(priv)
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND (CASE WHEN p.priv IN ('INSERT', 'UPDATE', 'REFERENCES') THEN has_any_column_privilege('pgdt_engine', c.oid, p.priv)
             ELSE has_table_privilege('pgdt_engine', c.oid, p.priv) END);

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- (a) it reads what the step reads; in validation the two relations alone, the whole bridge not at all
  SELECT string_agg(d.rel, ', ') INTO bad FROM m202612181300_step_reads d
   WHERE to_regclass(d.rel) IS NULL OR NOT has_table_privilege('pgdt_engine', to_regclass(d.rel), 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine cannot read what the calibration step reads: %', bad;
  END IF;
  IF NOT has_schema_privilege('pgdt_engine', 'validation', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine cannot use the schema validation';
  END IF;
  IF has_table_privilege('pgdt_engine', 'validation.station_key_map', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine can read the whole naming bridge validation.station_key_map';
  END IF;
  SELECT string_agg(c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'validation' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND c.relname NOT IN ('tepco_bank_fy2024_full', 'v_tepco_truth_key')
     AND has_table_privilege('pgdt_engine', c.oid, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine can read other relations of validation: %', bad;
  END IF;

  -- (b) it writes migrate_080's four relations and nothing else, and creates nothing
  SELECT string_agg(w.rel || ':' || w.priv, ', ') INTO bad
    FROM (SELECT * FROM m202612181300_writable EXCEPT SELECT * FROM m202612181300_engine_writes) w;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine can write more than the estimate writes: %', bad;
  END IF;
  SELECT string_agg(nspname, ', ') INTO bad FROM pg_namespace
   WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' AND has_schema_privilege('pgdt_engine', oid, 'CREATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine can create objects in: %', bad;
  END IF;

  -- (c) nothing on proprietary, if it still exists
  IF to_regnamespace('proprietary') IS NOT NULL THEN
    IF has_schema_privilege('pgdt_engine', 'proprietary', 'USAGE') OR has_schema_privilege('pgdt_engine', 'proprietary', 'CREATE') THEN
      RAISE EXCEPTION 'migrate_202612181300: pgdt_engine holds a privilege on the schema proprietary';
    END IF;
    SELECT string_agg(c.relname, ', ') INTO bad FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'proprietary' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
       AND has_table_privilege('pgdt_engine', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181300: pgdt_engine holds a privilege on relations in proprietary: %', bad;
    END IF;
  END IF;

  -- (d) the view: the bridge's TEPCO truth rows, no more and no fewer; a security_barrier view owned by pgdt_migrator
  IF EXISTS (SELECT utility, kind, src_name, key FROM validation.v_tepco_truth_key
             EXCEPT ALL SELECT utility, kind, src_name, key FROM validation.station_key_map WHERE utility = 'TEPCO' AND kind = 'truth')
     OR EXISTS (SELECT utility, kind, src_name, key FROM validation.station_key_map WHERE utility = 'TEPCO' AND kind = 'truth'
                EXCEPT ALL SELECT utility, kind, src_name, key FROM validation.v_tepco_truth_key) THEN
    RAISE EXCEPTION 'migrate_202612181300: validation.v_tepco_truth_key does not hold exactly the TEPCO truth rows of validation.station_key_map';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = 'validation.v_tepco_truth_key'::regclass AND c.relkind = 'v'
                   AND c.reloptions @> ARRAY['security_barrier=true'] AND c.relowner = 'pgdt_migrator'::regrole) THEN
    RAISE EXCEPTION 'migrate_202612181300: validation.v_tepco_truth_key is not a security_barrier view owned by pgdt_migrator';
  END IF;

  -- (e) a member of no role; and the view is its owner's and pgdt_engine's alone (PUBLIC is grantee 0)
  SELECT string_agg(m.roleid::regrole::text, ', ') INTO bad FROM pg_auth_members m WHERE m.member = to_regrole('pgdt_engine');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: pgdt_engine is a member of a role: %', bad;
  END IF;
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'validation.v_tepco_truth_key'::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_engine') AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181300: validation.v_tepco_truth_key is granted to more than pgdt_engine''s SELECT: %', bad;
  END IF;
END $$;

-- 6. (f) readable, not only granted: as pgdt_engine the view counts what the running role counts, and the bridge itself is refused. The running
--    role takes SET on pgdt_engine for the check alone, and gives it back.
DO $$
DECLARE
  owner_n bigint;
  role_n bigint;
  refused boolean := false;
BEGIN
  EXECUTE format('GRANT pgdt_engine TO %I WITH INHERIT FALSE, SET TRUE', current_user);
  SELECT count(*) INTO owner_n FROM validation.v_tepco_truth_key;
  SET LOCAL ROLE pgdt_engine;
  SELECT count(*) INTO role_n FROM validation.v_tepco_truth_key;
  BEGIN
    PERFORM 1 FROM validation.station_key_map LIMIT 1;
  EXCEPTION WHEN insufficient_privilege THEN
    refused := true;
  END;
  RESET ROLE;
  EXECUTE format('REVOKE pgdt_engine FROM %I', current_user);
  IF role_n IS DISTINCT FROM owner_n OR owner_n = 0 THEN
    RAISE EXCEPTION 'migrate_202612181300: as pgdt_engine validation.v_tepco_truth_key has % rows; the running role sees %', role_n, owner_n;
  END IF;
  IF NOT refused THEN
    RAISE EXCEPTION 'migrate_202612181300: as pgdt_engine validation.station_key_map was not refused';
  END IF;
END $$;

-- 7. the temporary objects, gone with the file
DROP VIEW m202612181300_writable, m202612181300_engine_writes, m202612181300_step_reads;
