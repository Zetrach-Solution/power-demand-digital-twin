-- migrate_086: the layer role pgdt_transform may read the published runs and the commit each was made at, through one view (canonical.v_published_run_commit), for the dbt test of contract C21, and the read layer may read that view (#1053, #492)
--
-- Written from dbt/grants.yml (the keys select_by_migration and views_by_migration, "086"); tests/unit/test_migrate_086.py fails if the two disagree.
--
-- Why. Contract C21 (the provenance commit of every published run is in this repository, the archived history or the debt ledger) reads
-- lab_data.estimation_run.git_commit. A check of a dataset is a dbt test (decision 0049), and dbt's role reads the run register only through
-- canonical.v_estimation_run_published (migrate_065: run_id and is_published, no commit). This file gives it the two columns C21 reads, of the rows C21
-- looks at, and nothing more. The repository half of C21 (the commit resolves in git) is a pytest over the committed list the dbt test holds the view
-- equal to (tests/unit/test_provenance_archive.py). The CI target of dbt/profiles.yml logs in as pgdt_ci_ro, a member of pgdt_read alone, which does not
-- join pgdt_transform (#942's review); the read layer pgdt_read (decision 0065, migrate_078; its one member is pgdt_ci_ro) gets SELECT on the view and on
-- nothing else. This discloses nothing new: pgdt_read already reads the run register itself (migrate_072's SELECT and row policy, moved by 078).
--
-- What it does: canonical.v_published_run_commit, the rows of lab_data.estimation_run whose is_published is true, with two columns, run_id and git_commit.
-- Not the flag itself, no other column (not params, metrics or notes: the register also holds figures the validation side writes), no other filter and
-- no join. An unpublished run is outside C21 and outside the view. The view is owned by the role that runs this file, which owns the register, so the
-- register's row-level security (migrate_072) does not hide a row from it; it is a security_barrier view (the pattern of 047's, 065's, 083's, 084's and
-- 085's views). pgdt_transform, the layer role the dbt logins join (decision 0065, migrate_079 and 081), gets SELECT on it and nothing on the register, so
-- the view is the only way in for dbt. pgdt_read gets SELECT on it. No login role is granted a privilege and no membership changes. Nothing here writes a
-- table.
--
-- Lock. The preconditions read lab_data.estimation_run, so this transaction holds ACCESS SHARE on it to the end; lock_timeout makes the migration fail,
-- not queue, if a writer holds it exclusively. Apply it when no run is being registered or published.
--
-- Needs 079 (pgdt_transform, and dbt_runner an inheriting member of it), 078 (pgdt_read, and pgdt_ci_ro an inheriting member of it) and 065 (USAGE on
-- canonical, now pgdt_transform's). It stops at its first statements if a role, a membership, the USAGE, lab_data.estimation_run or one of its three
-- columns is missing, or if the view already exists (it never replaces a view). It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064), which owns canonical and the run register (db/flyway/handover_warehouse.sql).
-- Ends with assertions: the view's column list, text and barrier, its rows equal to the published runs, and SELECT alone to pgdt_transform and pgdt_read
-- and to no one else; nothing on lab_data.estimation_run for dbt_runner or pgdt_transform; SELECT on exactly the relations of canonical that grants.yml
-- declares, for dbt_runner and for pgdt_transform; no write and no CREATE in canonical; still no USAGE on validation or proprietary for either;
-- pgdt_ci_ro a member of pgdt_read alone, reading the view, with nothing on proprietary and no write or CREATE on validation (its SELECT there is
-- migrate_072's, unchanged); last, the view shows a row as dbt_runner wherever its owner sees one. That last block ends in RESET ROLE, which returns to
-- the session user, so nothing follows it.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON canonical.v_published_run_commit FROM pgdt_read, pgdt_transform; DROP VIEW canonical.v_published_run_commit; and Flyway's history row for 086.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_086 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the four roles and the two memberships, USAGE on canonical for both layer roles, lab_data.estimation_run and the columns the
--    view is written for; the view does not exist yet; then one read of the table
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'pgdt_transform', 'pgdt_ci_ro', 'pgdt_read']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: these roles do not exist: % (migrate_030, migrate_072, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_transform') AND m.member = to_regrole('dbt_runner') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_086: dbt_runner is not an inheriting member of pgdt_transform (migrate_079 has not been applied)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_read') AND m.member = to_regrole('pgdt_ci_ro') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro is not an inheriting member of pgdt_read (migrate_078 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_086: pgdt_transform lacks USAGE on canonical (migrate_079 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_read', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_086: pgdt_read lacks USAGE on canonical (migrate_078 has not been applied)';
  END IF;
  IF to_regclass('lab_data.estimation_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_086: these relations do not exist yet: lab_data.estimation_run';
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['run_id', 'git_commit', 'is_published']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('lab_data.estimation_run') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: lab_data.estimation_run does not have the columns the view canonical.v_published_run_commit is written for (run_id, git_commit, is_published): % missing', missing;
  END IF;
  IF to_regclass('canonical.v_published_run_commit') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: canonical.v_published_run_commit already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM lab_data.estimation_run LIMIT 1;
END $$;

-- 2. the view, and who may read it
CREATE VIEW canonical.v_published_run_commit WITH (security_barrier = true) AS
  SELECT run_id, git_commit
    FROM lab_data.estimation_run
   WHERE is_published;

COMMENT ON VIEW canonical.v_published_run_commit IS
  'The published runs of lab_data.estimation_run, columns run_id, git_commit. What the dbt test of contract C21 reads (pgdt_transform, and pgdt_read for the ci target), in place of the run register, which it cannot reach. Pinned by migrate_086 and tests/unit/test_migrate_086.py.';

GRANT SELECT ON canonical.v_published_run_commit TO pgdt_transform;

-- canonical's default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) hand every new relation to more roles than this
-- view may reach (migrate_083's rehearsal found pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read). Strip every grant on the view but its
-- owner's and the layer role's; pgdt_read's is granted afresh below, SELECT alone, and the assertions then find the two grants they expect.
DO $$
DECLARE g regrole;
BEGIN
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'canonical.v_published_run_commit'::regclass AND a.grantee NOT IN (0, c.relowner, 'pgdt_transform'::regrole)
  LOOP
    EXECUTE format('REVOKE ALL ON canonical.v_published_run_commit FROM %s', g);
  END LOOP;
END $$;

-- the read layer reads the view, so `dbt test --target ci` (pgdt_ci_ro, dbt/profiles.yml) reads what the contract test reads, and nothing more:
-- pgdt_read already reads the table behind it (migrate_072, 078). The CI login joins no other role.
GRANT SELECT ON canonical.v_published_run_commit TO pgdt_read;

-- 3. the assertions
DO $$
DECLARE
  bad text;
  def text;
  path_before text := current_setting('search_path');
  owner_seen boolean;
  seen boolean;
BEGIN
  IF NOT has_table_privilege('dbt_runner', 'canonical.v_published_run_commit', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_086: dbt_runner cannot read canonical.v_published_run_commit';
  END IF;

  -- canonical.v_published_run_commit: its columns, its text with the filter, its barrier, its rows; then its two grants
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_published_run_commit'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'run_id,git_commit' THEN
    RAISE EXCEPTION 'migrate_086: canonical.v_published_run_commit has the columns %, not run_id,git_commit', bad;
  END IF;
  -- pg_get_viewdef leaves out the schema of a relation on the search_path, and Flyway sets the path to its defaultSchema, metadata
  -- (db/flyway/warehouse.toml): the 0.6.11 deploy stopped here on `FROM table_catalog`. Deparse with pg_catalog alone on the path, so
  -- every relation is schema-qualified and the regular expression pins the schema; then put the path back.
  PERFORM set_config('search_path', 'pg_catalog', true);
  def := btrim(regexp_replace(pg_get_viewdef('canonical.v_published_run_commit'::regclass), '[[:space:]]+', ' ', 'g'));
  PERFORM set_config('search_path', path_before, true);
  IF def !~ $re$^SELECT (estimation_run\.)?"?run_id"?, (estimation_run\.)?"?git_commit"? FROM lab_data\.estimation_run WHERE \(?(estimation_run\.)?"?is_published"?\)?;\Z$re$ THEN
    RAISE EXCEPTION 'migrate_086: canonical.v_published_run_commit is not "SELECT run_id, git_commit FROM lab_data.estimation_run WHERE is_published": %', def;
  END IF;
  IF NOT coalesce((SELECT 'security_barrier=true' = ANY (c.reloptions) FROM pg_class c WHERE c.oid = 'canonical.v_published_run_commit'::regclass), false) THEN
    RAISE EXCEPTION 'migrate_086: canonical.v_published_run_commit is not a security_barrier view';
  END IF;
  IF (SELECT count(*) FROM canonical.v_published_run_commit) <> (SELECT count(*) FROM lab_data.estimation_run WHERE is_published) THEN
    RAISE EXCEPTION 'migrate_086: canonical.v_published_run_commit does not hold every published run of lab_data.estimation_run';
  END IF;
  SELECT string_agg(g.r || ' ' || coalesce(p.privs, 'nothing'), ', ') INTO bad
    FROM (VALUES ('pgdt_transform'), ('pgdt_read')) g(r)
    LEFT JOIN LATERAL (SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type) AS privs
                         FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = 'canonical.v_published_run_commit'::regclass AND a.grantee = g.r::regrole) p ON true
   WHERE p.privs IS DISTINCT FROM 'SELECT';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: the view must grant SELECT alone to pgdt_transform and to pgdt_read; found: %', bad;
  END IF;
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC'), ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_published_run_commit'::regclass AND a.grantee <> c.relowner AND a.grantee NOT IN ('pgdt_transform'::regrole, 'pgdt_read'::regrole);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: the view is granted to more than pgdt_transform and pgdt_read: %', bad;
  END IF;

  -- the table behind the view stays closed: the view is the only way in
  SELECT string_agg(r, ', ') INTO bad FROM (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE has_table_privilege(r, 'lab_data.estimation_run', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(r, 'lab_data.estimation_run', 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: these roles hold a privilege on lab_data.estimation_run, the table behind the view: %', bad;
  END IF;

  -- exactly the declared relations of canonical, and no write or CREATE there, for both roles
  SELECT string_agg(v.r || ' ' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE n.nspname = 'canonical' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege(v.r, c.oid, 'SELECT')
     AND (n.nspname, c.relname) NOT IN (VALUES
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
    ('canonical', 'v_station_key_master'),
    ('canonical', 'v_table_classification'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: these roles can read canonical relations that grants.yml does not declare: %', bad;
  END IF;
  SELECT string_agg(v.r || ' ' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE n.nspname = 'canonical' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege(v.r, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: these roles can write in canonical: %', bad;
  END IF;
  IF has_schema_privilege('dbt_runner', 'canonical', 'CREATE') OR has_schema_privilege('pgdt_transform', 'canonical', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_086: dbt_runner or pgdt_transform can create objects in canonical';
  END IF;

  -- and still nothing on the schemas it must not touch. A schema that does not exist (proprietary, since #728) grants nothing; the CASE asks
  -- has_schema_privilege, which raises on a missing name, only of one that exists (#552)
  SELECT string_agg(v.r || ' ' || w.s, ', ') INTO bad FROM (VALUES ('validation'), ('proprietary')) w(s), (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE CASE WHEN to_regnamespace(w.s) IS NULL THEN false
              ELSE has_schema_privilege(v.r, w.s, 'USAGE') OR has_schema_privilege(v.r, w.s, 'CREATE') END;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: a privilege on a schema it must not touch: %', bad;
  END IF;

  -- the CI target's login: a member of pgdt_read and of no other role (never of pgdt_transform), that reads the view the contract test reads and
  -- gains nothing on the schemas it must not write or reach. Its SELECT on validation is migrate_072's, which this file does not change. Each IF that
  -- asks has_schema_privilege of a schema that may not exist holds its CASE in parentheses: PL/pgSQL ends an IF condition at its first THEN
  SELECT string_agg(m.roleid::regrole::text, ', ') INTO bad FROM pg_auth_members m
   WHERE m.member = to_regrole('pgdt_ci_ro') AND m.roleid <> to_regrole('pgdt_read');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro is a member of more than pgdt_read: %', bad;
  END IF;
  IF pg_has_role('pgdt_ci_ro', 'pgdt_transform', 'USAGE') OR pg_has_role('pgdt_ci_ro', 'pgdt_transform', 'MEMBER') THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro reaches pgdt_transform''s privileges';
  END IF;
  IF NOT has_table_privilege('pgdt_ci_ro', 'canonical.v_published_run_commit', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro cannot read canonical.v_published_run_commit';
  END IF;
  IF (CASE WHEN to_regnamespace('proprietary') IS NULL THEN false ELSE (has_schema_privilege('pgdt_ci_ro', 'proprietary', 'USAGE') OR has_schema_privilege('pgdt_ci_ro', 'proprietary', 'CREATE')) END) THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro holds a privilege on proprietary';
  END IF;
  IF (CASE WHEN to_regnamespace('validation') IS NULL THEN false ELSE has_schema_privilege('pgdt_ci_ro', 'validation', 'CREATE') END) THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro can create objects in validation';
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname IN ('validation', 'proprietary', 'canonical') AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege('pgdt_ci_ro', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro can write these relations: %', bad;
  END IF;
  SELECT string_agg(c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'proprietary' AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND has_table_privilege('pgdt_ci_ro', c.oid, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_086: pgdt_ci_ro can read relations of proprietary: %', bad;
  END IF;

  -- last, readable, not only granted: as dbt_runner the view shows a row wherever its owner sees one. RESET ROLE returns to the session user, not to
  -- the role that ran this file, so nothing comes after it
  SELECT EXISTS (SELECT 1 FROM canonical.v_published_run_commit) INTO owner_seen;
  SET LOCAL ROLE dbt_runner;
  SELECT EXISTS (SELECT 1 FROM canonical.v_published_run_commit) INTO seen;
  RESET ROLE;
  IF owner_seen AND NOT seen THEN
    RAISE EXCEPTION 'migrate_086: dbt_runner is granted canonical.v_published_run_commit but reads no row of it';
  END IF;
END $$;
