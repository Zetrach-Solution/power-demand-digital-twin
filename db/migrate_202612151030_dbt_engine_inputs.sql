-- migrate_202612151030: the layer role pgdt_transform may read the four inputs of the substation load engine that dbt could not read yet: the capacity tables
-- (canonical.haihen_roster), the economic census cells (public_data.econ_census_mesh_1km), the area PV potential through one view (canonical.v_pv_regional_gen) and
-- the area PV curtailment through one view without the actual output (canonical.v_pv_curtailment) (#1101, slice 2; #1106)
--
-- Written from dbt/grants.yml (the keys select_by_migration and views_by_migration, "202612151030"); tests/unit/test_migrate_202612151030.py fails if the two
-- disagree.
--
-- Why. The manuscript engine reads every public input from a contracted dbt model (docs/proposals/2026-12-15_engine_input_contracts.md). Four of its inputs sit in
-- relations dbt's layer role cannot read, so their models (dbt/models/engine_inputs/substation_load/) would fail every build until this file is applied:
--   * canonical.haihen_roster, the utilities' capacity lists: SELECT on the table. Public lists, every column;
--   * public_data.econ_census_mesh_1km, the e-Stat economic census on the 1 km grid: SELECT on the table;
--   * lab_data.pv_regional_gen, the hourly potential PV per area: lab_data stays closed to dbt but for the relations 047 opened (dbt/grants.yml,
--     no_access_opened_by_migration), so the table is reached only through canonical.v_pv_regional_gen, every row and its four columns, no filter;
--   * public_data.pv_curtailment_fy2024, the utilities' curtailment: decision 0006 lets the engine read its curtailment column and nothing else, so the table is
--     reached only through canonical.v_pv_curtailment, every row with utility, ts and pv_curtail_mw. pv_actual_mw is not in the view, and dbt's roles get nothing on
--     the table itself: the database, not a model's column list, keeps the actual output out of the engine's inputs.
-- No other relation is granted, no schema is opened, no login role is granted a privilege and no membership changes. Nothing here writes a table. The read layer
-- pgdt_read gets nothing: no dbt test of the ci target reads these relations.
--
-- The two views are owned by the role that runs this file and are security_barrier views (the pattern of 047's, 065's, 083's, 084's, 085's and 089's views).
-- pgdt_transform, the layer role the dbt logins join (decision 0065, migrate_079 and 081), gets SELECT on each and nothing on the table behind it.
--
-- Lock. The preconditions read the four relations, so this transaction holds ACCESS SHARE on them to the end; lock_timeout makes the migration fail, not queue, if a
-- writer holds one exclusively (the roster build, the PV potential generator, a census load). Apply it when none of them runs.
--
-- Needs 079 (pgdt_transform, and dbt_runner an inheriting member of it, with USAGE on canonical and public_data). It stops at its first statements if a role, the
-- membership, a USAGE, one of the four relations or one of the columns the views are written for is missing, or if a view already exists (it never replaces a view).
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), which owns canonical (db/flyway/handover_warehouse.sql).
-- Ends with assertions: each view's column list, text and barrier, its rows equal to its table's, and SELECT alone to pgdt_transform and to no one else; nothing on the
-- two tables behind the views for dbt_runner or pgdt_transform; SELECT and nothing more on the two tables granted; SELECT on exactly the relations of canonical that
-- grants.yml declares; no write and no CREATE in canonical or public_data; still no USAGE on validation or proprietary; last, each granted relation shows a row as
-- dbt_runner wherever its owner sees one. That last block ends in RESET ROLE, which returns to the session user, so nothing follows it.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON canonical.haihen_roster, public_data.econ_census_mesh_1km FROM pgdt_transform; DROP VIEW canonical.v_pv_regional_gen; DROP VIEW canonical.v_pv_curtailment;
-- and Flyway's history row for 202612151030.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612151030 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the two roles and the membership, USAGE on canonical and public_data for the layer role, the four relations and the columns the views are
--    written for; neither view exists yet; then one read of each relation
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these roles do not exist: % (migrate_030, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_transform') AND m.member = to_regrole('dbt_runner') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612151030: dbt_runner is not an inheriting member of pgdt_transform (migrate_079 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'canonical', 'USAGE') OR NOT has_schema_privilege('pgdt_transform', 'public_data', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612151030: pgdt_transform lacks USAGE on canonical or public_data (migrate_079 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['canonical.haihen_roster', 'public_data.econ_census_mesh_1km', 'lab_data.pv_regional_gen', 'public_data.pv_curtailment_fy2024']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these relations do not exist yet: %', missing;
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'ts', 'pv_potential_mw', 'fy']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('lab_data.pv_regional_gen') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: lab_data.pv_regional_gen does not have the columns the view canonical.v_pv_regional_gen is written for (utility, ts, pv_potential_mw, fy): % missing', missing;
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'ts', 'pv_curtail_mw']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('public_data.pv_curtailment_fy2024') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: public_data.pv_curtailment_fy2024 does not have the columns the view canonical.v_pv_curtailment is written for (utility, ts, pv_curtail_mw): % missing', missing;
  END IF;
  IF to_regclass('canonical.v_pv_regional_gen') IS NOT NULL OR to_regclass('canonical.v_pv_curtailment') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_regional_gen or canonical.v_pv_curtailment already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM canonical.haihen_roster LIMIT 1;
  PERFORM 1 FROM public_data.econ_census_mesh_1km LIMIT 1;
  PERFORM 1 FROM lab_data.pv_regional_gen LIMIT 1;
  PERFORM 1 FROM public_data.pv_curtailment_fy2024 LIMIT 1;
END $$;

-- 2. the two views, and who may read them
CREATE VIEW canonical.v_pv_regional_gen WITH (security_barrier = true) AS
  SELECT utility, ts, pv_potential_mw, fy
    FROM lab_data.pv_regional_gen;

COMMENT ON VIEW canonical.v_pv_regional_gen IS
  'Every row of lab_data.pv_regional_gen, columns utility, ts, pv_potential_mw, fy: the hourly potential PV per area. What the engine input model substation_load_area_pv_potential reads (pgdt_transform), in place of the table, which it cannot reach. Pinned by migrate_202612151030 and tests/unit/test_migrate_202612151030.py.';

CREATE VIEW canonical.v_pv_curtailment WITH (security_barrier = true) AS
  SELECT utility, ts, pv_curtail_mw
    FROM public_data.pv_curtailment_fy2024;

COMMENT ON VIEW canonical.v_pv_curtailment IS
  'Every row of public_data.pv_curtailment_fy2024, columns utility, ts, pv_curtail_mw: the curtailment column alone, never pv_actual_mw (decision 0006). What the engine input model substation_load_area_pv_curtailment reads (pgdt_transform), in place of the table, which it cannot reach. Pinned by migrate_202612151030 and tests/unit/test_migrate_202612151030.py.';

GRANT SELECT ON canonical.v_pv_regional_gen, canonical.v_pv_curtailment TO pgdt_transform;

-- canonical's default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) hand every new relation to more roles than these views may reach
-- (migrate_083's rehearsal found pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read). Strip every grant on each view but its owner's and the layer role's.
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOREACH v IN ARRAY ARRAY['canonical.v_pv_regional_gen'::regclass, 'canonical.v_pv_curtailment'::regclass] LOOP
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
              WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner, 'pgdt_transform'::regrole)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;

-- 3. the two tables the layer role reads as they are
GRANT SELECT ON canonical.haihen_roster, public_data.econ_census_mesh_1km TO pgdt_transform;

-- 4. the assertions
DO $$
DECLARE
  bad text;
  def text;
  path_before text := current_setting('search_path');
BEGIN
  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['canonical.haihen_roster', 'public_data.econ_census_mesh_1km', 'canonical.v_pv_regional_gen', 'canonical.v_pv_curtailment']) r
   WHERE NOT has_table_privilege('dbt_runner', r, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: dbt_runner cannot read: %', bad;
  END IF;

  -- the views: their columns, their text, their barrier, their rows
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_pv_regional_gen'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'utility,ts,pv_potential_mw,fy' THEN
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_regional_gen has the columns %, not utility,ts,pv_potential_mw,fy', bad;
  END IF;
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_pv_curtailment'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'utility,ts,pv_curtail_mw' THEN
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_curtailment has the columns %, not utility,ts,pv_curtail_mw', bad;
  END IF;
  -- pg_get_viewdef leaves out the schema of a relation on the search_path, and Flyway sets the path to its defaultSchema, metadata (db/flyway/warehouse.toml).
  -- Deparse with pg_catalog alone on the path, so every relation is schema-qualified and the regular expressions pin the schema; then put the path back.
  PERFORM set_config('search_path', 'pg_catalog', true);
  def := btrim(regexp_replace(pg_get_viewdef('canonical.v_pv_regional_gen'::regclass), '[[:space:]]+', ' ', 'g'));
  IF def !~ $re$^SELECT (pv_regional_gen\.)?"?utility"?, (pv_regional_gen\.)?"?ts"?, (pv_regional_gen\.)?"?pv_potential_mw"?, (pv_regional_gen\.)?"?fy"? FROM lab_data\.pv_regional_gen;\Z$re$ THEN
    PERFORM set_config('search_path', path_before, true);
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_regional_gen is not "SELECT utility, ts, pv_potential_mw, fy FROM lab_data.pv_regional_gen": %', def;
  END IF;
  def := btrim(regexp_replace(pg_get_viewdef('canonical.v_pv_curtailment'::regclass), '[[:space:]]+', ' ', 'g'));
  IF def !~ $re$^SELECT (pv_curtailment_fy2024\.)?"?utility"?, (pv_curtailment_fy2024\.)?"?ts"?, (pv_curtailment_fy2024\.)?"?pv_curtail_mw"? FROM public_data\.pv_curtailment_fy2024;\Z$re$ THEN
    PERFORM set_config('search_path', path_before, true);
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_curtailment is not "SELECT utility, ts, pv_curtail_mw FROM public_data.pv_curtailment_fy2024": %', def;
  END IF;
  PERFORM set_config('search_path', path_before, true);
  SELECT string_agg(c.oid::regclass::text, ', ') INTO bad FROM pg_class c
   WHERE c.oid IN ('canonical.v_pv_regional_gen'::regclass, 'canonical.v_pv_curtailment'::regclass)
     AND NOT coalesce('security_barrier=true' = ANY (c.reloptions), false);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: not a security_barrier view: %', bad;
  END IF;
  IF (SELECT count(*) FROM canonical.v_pv_regional_gen) <> (SELECT count(*) FROM lab_data.pv_regional_gen) THEN
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_regional_gen does not hold every row of lab_data.pv_regional_gen';
  END IF;
  IF (SELECT count(*) FROM canonical.v_pv_curtailment) <> (SELECT count(*) FROM public_data.pv_curtailment_fy2024) THEN
    RAISE EXCEPTION 'migrate_202612151030: canonical.v_pv_curtailment does not hold every row of public_data.pv_curtailment_fy2024';
  END IF;

  -- the views' grants: SELECT alone to pgdt_transform, and nothing to anyone else but the owner
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ' ' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid IN ('canonical.v_pv_regional_gen'::regclass, 'canonical.v_pv_curtailment'::regclass) AND a.grantee <> c.relowner
     AND NOT (a.grantee = 'pgdt_transform'::regrole AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: the views are granted more than SELECT to pgdt_transform: %', bad;
  END IF;

  -- the two tables granted as they are: SELECT and no write
  SELECT string_agg(v.r || ' ' || t, ', ') INTO bad
    FROM unnest(ARRAY['canonical.haihen_roster', 'public_data.econ_census_mesh_1km']) t, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE has_table_privilege(v.r, t, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these roles can write a table this migration grants: %', bad;
  END IF;

  -- the tables behind the views stay closed: the views are the only way in, and pv_actual_mw is out of reach
  SELECT string_agg(v.r || ' ' || t, ', ') INTO bad
    FROM unnest(ARRAY['lab_data.pv_regional_gen', 'public_data.pv_curtailment_fy2024']) t, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE has_table_privilege(v.r, t, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(v.r, t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these roles hold a privilege on a table behind a view: %', bad;
  END IF;

  -- exactly the declared relations of canonical, and no write or CREATE in canonical or public_data, for both roles
  SELECT string_agg(v.r || ' ' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE n.nspname = 'canonical' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege(v.r, c.oid, 'SELECT')
     AND (n.nspname, c.relname) NOT IN (VALUES
    ('canonical', 'haihen_roster'),
    ('canonical', 'hosting_capacity'),
    ('canonical', 'japan_land'),
    ('canonical', 'mesh_city_map'),
    ('canonical', 'mesh_grid'),
    ('canonical', 'mesh_substation_allocation'),
    ('canonical', 'station_features'),
    ('canonical', 'substation_mesh'),
    ('canonical', 'substation_pv'),
    ('canonical', 'v_demand_tier'),
    ('canonical', 'v_demand_values'),
    ('canonical', 'v_estimation_run_published'),
    ('canonical', 'v_fit_city_xwalk'),
    ('canonical', 'v_flow_secondary_voltage'),
    ('canonical', 'v_published_run_commit'),
    ('canonical', 'v_pv_curtailment'),
    ('canonical', 'v_pv_regional_gen'),
    ('canonical', 'v_station_key_master'),
    ('canonical', 'v_table_classification'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these roles can read canonical relations that grants.yml does not declare: %', bad;
  END IF;
  SELECT string_agg(v.r || ' ' || n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE n.nspname IN ('canonical', 'public_data') AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege(v.r, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: these roles can write in canonical or public_data: %', bad;
  END IF;
  IF has_schema_privilege('dbt_runner', 'canonical', 'CREATE') OR has_schema_privilege('pgdt_transform', 'canonical', 'CREATE')
     OR has_schema_privilege('dbt_runner', 'public_data', 'CREATE') OR has_schema_privilege('pgdt_transform', 'public_data', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_202612151030: dbt_runner or pgdt_transform can create objects in canonical or public_data';
  END IF;

  -- and still nothing on the schemas it must not touch. A schema that does not exist (proprietary, since #728) grants nothing; the CASE asks
  -- has_schema_privilege, which raises on a missing name, only of one that exists (#552)
  SELECT string_agg(v.r || ' ' || w.s, ', ') INTO bad FROM (VALUES ('validation'), ('proprietary')) w(s), (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE CASE WHEN to_regnamespace(w.s) IS NULL THEN false
              ELSE has_schema_privilege(v.r, w.s, 'USAGE') OR has_schema_privilege(v.r, w.s, 'CREATE') END;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612151030: a privilege on a schema it must not touch: %', bad;
  END IF;
END $$;

-- 5. last, readable, not only granted: as dbt_runner each granted relation shows a row wherever its owner sees one. RESET ROLE returns to the session user, not to
--    the role that ran this file, so nothing comes after this block
DO $$
DECLARE
  rels text[] := ARRAY['canonical.haihen_roster', 'public_data.econ_census_mesh_1km', 'canonical.v_pv_regional_gen', 'canonical.v_pv_curtailment'];
  owner_seen boolean[] := ARRAY[]::boolean[];
  seen boolean[] := ARRAY[]::boolean[];
  one boolean;
  i int;
BEGIN
  FOR i IN 1 .. array_length(rels, 1) LOOP
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', rels[i]) INTO one;
    owner_seen := owner_seen || one;
  END LOOP;
  SET LOCAL ROLE dbt_runner;
  FOR i IN 1 .. array_length(rels, 1) LOOP
    EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', rels[i]) INTO one;
    seen := seen || one;
  END LOOP;
  RESET ROLE;
  FOR i IN 1 .. array_length(rels, 1) LOOP
    IF owner_seen[i] AND NOT seen[i] THEN
      RAISE EXCEPTION 'migrate_202612151030: dbt_runner is granted % but reads no row of it', rels[i];
    END IF;
  END LOOP;
END $$;
