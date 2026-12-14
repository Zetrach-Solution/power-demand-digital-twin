-- migrate_083: the layer role pgdt_transform may read the decision layer's tier, through one view (canonical.v_demand_tier), for the dbt tests of contracts C4 and C14 (#926, #492)
--
-- Written from dbt/grants.yml (the keys select_by_migration and views_by_migration, "083"); tests/unit/test_migrate_083.py fails if the two disagree.
--
-- Why. migrate_065 left valid_tier out of canonical.v_demand_values because it says which stations have a station-level answer key, a fact on the
-- validation firewall's list. Since #727 (decided 2026-12-10, merged in #731) that firewall is a research rule, not a PGDT gate, and a test that reads the
-- tier to check it is a check that reads truth to analyse (CLAUDE.md, discipline 1); no estimating engine reads it. The Lead's ruling on #926 (reversible):
-- dbt's role may read the tier through a security_barrier view. Two checks move with it: contract C4 (the T1 stations are no more than the station
-- features) becomes dbt/tests/contracts/c04_*.sql, and C14's dbt test gains the part that the decision layer is the T1, T2 and T3 stations together.
-- canonical.station_features, the other side of C4, has been granted since 047.
--
-- What it does: canonical.v_demand_tier, every row of canonical.demand with two columns, node_id and valid_tier. Not confidence, and none of the values:
-- those are in canonical.v_demand_values (065), which stays as it is. The view is owned by the role that runs this file and is a security_barrier view
-- (the pattern of 047's and 065's views). pgdt_transform, the layer role both dbt logins join (decision 0065, migrate_079 and 081), gets SELECT on it and
-- no privilege on canonical.demand itself, so the view is the only way in. No login role is granted anything. Nothing here writes a table.
--
-- Lock. The preconditions read canonical.demand, so this transaction holds ACCESS SHARE on it to the end; lock_timeout makes the migration fail, not queue,
-- if a writer holds it exclusively (pipelines/sync_canonical.py). Apply it when no sync of the decision layer is in progress.
--
-- Needs 079 (pgdt_transform, and dbt_runner an inheriting member of it) and 065 (USAGE on canonical, now pgdt_transform's). It stops at its first
-- statements if a role, the USAGE, canonical.demand or one of its two columns is missing, or if the view already exists (it never replaces a view). It
-- runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), which owns canonical (db/flyway/handover_warehouse.sql).
-- Ends with assertions: the view's column list, text, barrier, row count and one grant; SELECT on exactly the relations of canonical that grants.yml
-- declares, for dbt_runner and for pgdt_transform; none on canonical.demand; no write and no CREATE in canonical; the view shows a row as dbt_runner
-- wherever its owner sees one; and still no USAGE on validation or proprietary.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON canonical.v_demand_tier FROM pgdt_transform; DROP VIEW canonical.v_demand_tier; and Flyway's history row for 083.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_083 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the two roles and the membership, USAGE on canonical, canonical.demand and the columns the view is written for; the view does
--    not exist yet; then one read of the table
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: these roles do not exist: % (migrate_030, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_transform') AND m.member = to_regrole('dbt_runner') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_083: dbt_runner is not an inheriting member of pgdt_transform (migrate_079 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_083: pgdt_transform lacks USAGE on canonical (migrate_079 has not been applied)';
  END IF;
  IF to_regclass('canonical.demand') IS NULL THEN
    RAISE EXCEPTION 'migrate_083: these relations do not exist yet: canonical.demand';
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['node_id', 'valid_tier']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('canonical.demand') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: canonical.demand does not have the columns the view canonical.v_demand_tier is written for (node_id, valid_tier): % missing', missing;
  END IF;
  IF to_regclass('canonical.v_demand_tier') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM canonical.demand LIMIT 1;
END $$;

-- 2. the view, and who may read it
CREATE VIEW canonical.v_demand_tier WITH (security_barrier = true) AS
  SELECT node_id, valid_tier
    FROM canonical.demand;

COMMENT ON VIEW canonical.v_demand_tier IS
  'Every row of canonical.demand, columns node_id, valid_tier. What the dbt tests of contracts C4 and C14 read for the tier (pgdt_transform), in place of the table, which they cannot reach. Pinned by migrate_083 and tests/unit/test_migrate_083.py.';

GRANT SELECT ON canonical.v_demand_tier TO pgdt_transform;

-- canonical's default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) hand every new relation to more roles than this
-- view may reach: on 2026-12-14 pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read, so the engine's own role would read the tier. Strip every
-- grant on the view but its owner's and the layer role's; the assertions below then find the one grant they expect.
DO $$
DECLARE g regrole;
BEGIN
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'canonical.v_demand_tier'::regclass AND a.grantee NOT IN (0, c.relowner, 'pgdt_transform'::regrole)
  LOOP
    EXECUTE format('REVOKE ALL ON canonical.v_demand_tier FROM %s', g);
  END LOOP;
END $$;

-- 3. the assertions
DO $$
DECLARE
  bad text;
  def text;
  owner_seen boolean;
  seen boolean;
BEGIN
  IF NOT has_table_privilege('dbt_runner', 'canonical.v_demand_tier', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_083: dbt_runner cannot read canonical.v_demand_tier';
  END IF;

  -- canonical.v_demand_tier: its columns, its text, its barrier, its rows, its one grant
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_demand_tier'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'node_id,valid_tier' THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier has the columns %, not node_id,valid_tier', bad;
  END IF;
  def := btrim(regexp_replace(pg_get_viewdef('canonical.v_demand_tier'::regclass), '[[:space:]]+', ' ', 'g'));
  IF def !~ $re$^SELECT (demand\.)?"?node_id"?, (demand\.)?"?valid_tier"? FROM canonical\.demand;\Z$re$ THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier is not "SELECT node_id, valid_tier FROM canonical.demand": %', def;
  END IF;
  IF NOT coalesce((SELECT 'security_barrier=true' = ANY (c.reloptions) FROM pg_class c WHERE c.oid = 'canonical.v_demand_tier'::regclass), false) THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier is not a security_barrier view';
  END IF;
  IF (SELECT count(*) FROM canonical.v_demand_tier) <> (SELECT count(*) FROM canonical.demand) THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier does not hold every row of canonical.demand';
  END IF;
  SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type) INTO bad
    FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = 'canonical.v_demand_tier'::regclass AND a.grantee = 'pgdt_transform'::regrole;
  IF bad IS DISTINCT FROM 'SELECT' THEN
    RAISE EXCEPTION 'migrate_083: pgdt_transform holds % on canonical.v_demand_tier, not SELECT alone', bad;
  END IF;
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC'), ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_demand_tier'::regclass AND a.grantee <> c.relowner AND a.grantee <> 'pgdt_transform'::regrole;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: canonical.v_demand_tier is granted to more than pgdt_transform: %', bad;
  END IF;

  -- the table behind the view stays closed: the view is the only way in
  SELECT string_agg(r, ', ') INTO bad FROM (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE has_table_privilege(r, 'canonical.demand', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(r, 'canonical.demand', 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: these roles hold a privilege on canonical.demand, the table behind the view: %', bad;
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
    ('canonical', 'v_station_key_master'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: these roles can read canonical relations that grants.yml does not declare: %', bad;
  END IF;
  SELECT string_agg(v.r || ' ' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE n.nspname = 'canonical' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND has_table_privilege(v.r, c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: these roles can write in canonical: %', bad;
  END IF;
  IF has_schema_privilege('dbt_runner', 'canonical', 'CREATE') OR has_schema_privilege('pgdt_transform', 'canonical', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_083: dbt_runner or pgdt_transform can create objects in canonical';
  END IF;

  -- readable, not only granted: as dbt_runner the view shows a row wherever its owner sees one
  SELECT EXISTS (SELECT 1 FROM canonical.v_demand_tier) INTO owner_seen;
  SET LOCAL ROLE dbt_runner;
  SELECT EXISTS (SELECT 1 FROM canonical.v_demand_tier) INTO seen;
  RESET ROLE;
  IF owner_seen AND NOT seen THEN
    RAISE EXCEPTION 'migrate_083: dbt_runner is granted canonical.v_demand_tier but reads no row of it';
  END IF;

  -- and still nothing on the schemas it must not touch. A schema that does not exist (proprietary, since #728) grants nothing; the CASE asks
  -- has_schema_privilege, which raises on a missing name, only of one that exists (#552)
  SELECT string_agg(v.r || ' ' || w.s, ', ') INTO bad FROM (VALUES ('validation'), ('proprietary')) w(s), (VALUES ('dbt_runner'), ('pgdt_transform')) v(r)
   WHERE CASE WHEN to_regnamespace(w.s) IS NULL THEN false
              ELSE has_schema_privilege(v.r, w.s, 'USAGE') OR has_schema_privilege(v.r, w.s, 'CREATE') END;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_083: a privilege on a schema it must not touch: %', bad;
  END IF;
END $$;
