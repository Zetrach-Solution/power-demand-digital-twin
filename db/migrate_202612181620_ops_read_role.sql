-- migrate_202612181620: the read layer's docker exec login, pgdt_ops_ro, for the production jobs that only read and the publication extracts (#479 slice 3; decision 0065 point 3)
--
-- Why. pgdt_pipeline's monthly_blend (dt/validate/stage2_monthly_blend.py) and check_contracts (governance/check_contracts.py), and
-- pgdt_check_results' producer, ran as dt/db's docker exec default, pgdt_platform, which holds every ingest write through pgdt_ingest. The five
-- publication extracts (db/pub/build_values.sql and the four db/pub/*_input.sql) ran as the superuser. None of them writes the warehouse. The read
-- layer's only login, pgdt_ci_ro (migrate_072), connects over a DSN file alone: dt/db refuses docker exec for it on purpose, and it carries CI's
-- connection limit. After this file those reads run as a login of their own that holds the read layer and nothing else.
--
-- The role. LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 4, and no password: like the roles of
-- migrate_018 it connects only through docker exec inside the container (dt/db/client.py ROLES), so it needs none and is not a new credential. Its
-- sessions are read-only by default (ALTER ROLE ... SET default_transaction_read_only = on) and stop a statement after 45 minutes, above the
-- longest extract's own 30-minute limit. Its one membership is pgdt_read, WITH INHERIT TRUE (PostgreSQL 16's per-grant option, as pgdt_ci_ro's);
-- it holds no grant of its own. Its reads of lab_data.estimation_run and lab_data.substation_master come through pgdt_read's row policies
-- p_run_pgdt_read_read and p_sub_pgdt_read_read (migrate_078).
--
-- What the extracts read, each relation with the extracts that read it (m202612181620_extract_read below):
--   canonical.haihen_roster                  build_values, station_primary_kv_input
--   canonical.mesh_substation_allocation     build_values, station_long_feeder_input, station_roster_input
--   canonical.substation_voronoi             service_area_input
--   lab_data.estimated_demand_fy2024         all five
--   lab_data.estimation_run                  station_roster_input
--   lab_data.substation_master               all five
--   public_data.census_mesh_1km              build_values, station_long_feeder_input
--   validation.station_key_map               all five
-- pgdt_read holds SELECT on every relation of canonical, lab_data, public_data and validation (migrate_072, moved by migrate_078). Where it lacks
-- one of these eight on this server, this file grants SELECT on that relation to pgdt_read and on nothing else: never on proprietary, never outside
-- the list. The closing NOTICE names each grant it made. A relation the running role cannot grant stops the file at its preconditions, naming the
-- superuser's step (through the logged route, DT_DB_SUPERUSER=1): GRANT SELECT ON <relation> TO pgdt_read;
--
-- The proof, at the end: (a) the role's attributes and its two session settings; (b) its one membership is pgdt_read, with INHERIT, and no role
-- inherits it or may SET to it; (c) it holds no direct privilege on a schema, relation, column or routine, and owns nothing; (d) INSERT, UPDATE,
-- DELETE and TRUNCATE on no relation and CREATE on no schema; (e) SELECT on each extract relation, a row policy for it on each that has row
-- security, and nothing in proprietary if that schema exists; (f) as pgdt_ops_ro, lab_data.substation_master and lab_data.estimation_run count what
-- the running role counts (the running role takes SET on pgdt_ops_ro for the count alone and gives it back); (g) what this file granted pgdt_read
-- is exactly the extract relations it lacked, and pgdt_ci_ro reads all it read and writes what it wrote.
--
-- It runs on the warehouse of record and nowhere else, as pgdt_migrator (decision 0064; it holds CREATEROLE, and ADMIN on pgdt_read, which it
-- created in migrate_078), takes no lock longer than 10 s, and has no transaction control: Flyway runs it in one transaction.
--
-- Reversal (as pgdt_migrator, in one transaction):
--   REVOKE pgdt_read FROM pgdt_ops_ro;  DROP OWNED BY pgdt_ops_ro;  DROP ROLE pgdt_ops_ro;
-- the SELECT grants to pgdt_read the closing NOTICE named, if any, and Flyway's history row for 202612181620. The jobs that run as it fail until
-- their command lines (orchestration/dags/pgdt_pipeline.py, orchestration/dags/pgdt_check_results.py) and the extracts' headers are reverted in the
-- same change.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181620 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. what the file declares: the relations the five extracts read, each with the extracts that read it
CREATE TEMP VIEW m202612181620_extract_read (rel, extracts) AS VALUES
  ('canonical.haihen_roster', 'build_values, station_primary_kv_input'),
  ('canonical.mesh_substation_allocation', 'build_values, station_long_feeder_input, station_roster_input'),
  ('canonical.substation_voronoi', 'service_area_input'),
  ('lab_data.estimated_demand_fy2024', 'all five'),
  ('lab_data.estimation_run', 'station_roster_input'),
  ('lab_data.substation_master', 'all five'),
  ('public_data.census_mesh_1km', 'build_values, station_long_feeder_input'),
  ('validation.station_key_map', 'all five');

-- 2. the preconditions: PostgreSQL 16, the roles, the relations and their schemas' USAGE for pgdt_read, and the right to grant what pgdt_read lacks
DO $$
DECLARE
  missing text;
BEGIN
  IF current_setting('server_version_num')::int < 160000 THEN
    RAISE EXCEPTION 'migrate_202612181620: PostgreSQL 16 or later is needed for GRANT ... WITH INHERIT and WITH SET; this server is %', current_setting('server_version');
  END IF;
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_read', 'pgdt_ci_ro']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: these roles do not exist: % (migrate_072, migrate_078)', missing;
  END IF;
  SELECT string_agg(rel, ', ') INTO missing FROM m202612181620_extract_read WHERE to_regclass(rel) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: these relations the extracts read do not exist: %', missing;
  END IF;
  SELECT string_agg(DISTINCT split_part(rel, '.', 1), ', ') INTO missing FROM m202612181620_extract_read
   WHERE NOT has_schema_privilege('pgdt_read', split_part(rel, '.', 1), 'USAGE');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_read has no USAGE on the schemas %, which migrate_072 gave it', missing;
  END IF;
  SELECT string_agg(d.rel, ', ') INTO missing
    FROM m202612181620_extract_read d JOIN pg_class c ON c.oid = to_regclass(d.rel)
   WHERE NOT has_table_privilege('pgdt_read', c.oid, 'SELECT')
     AND NOT pg_has_role(current_user, c.relowner, 'USAGE') AND NOT has_table_privilege(current_user, c.oid, 'SELECT WITH GRANT OPTION');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_read cannot read %, and % cannot grant it; the superuser grants it first through the logged route (DT_DB_SUPERUSER=1): GRANT SELECT ON <relation> TO pgdt_read;', missing, current_user;
  END IF;
END $$;

-- the extract relations pgdt_read lacks, which this file grants it
CREATE TEMP TABLE m202612181620_missing AS
SELECT d.rel, d.extracts FROM m202612181620_extract_read d WHERE NOT has_table_privilege('pgdt_read', to_regclass(d.rel), 'SELECT');

-- pgdt_read's grants now, kept for (g): what this file adds to it is the missing list and nothing else
CREATE TEMP VIEW m202612181620_read_acl AS
SELECT 'schema ' || n.oid::regnamespace::text AS object, x.privilege_type::text AS priv
  FROM pg_namespace n, aclexplode(n.nspacl) x WHERE x.grantee = to_regrole('pgdt_read')
UNION
SELECT 'relation ' || c.oid::regclass::text, x.privilege_type FROM pg_class c, aclexplode(c.relacl) x WHERE x.grantee = to_regrole('pgdt_read')
UNION
SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), x.privilege_type
  FROM pg_attribute a, aclexplode(a.attacl) x WHERE a.attnum > 0 AND NOT a.attisdropped AND x.grantee = to_regrole('pgdt_read');

CREATE TEMP TABLE m202612181620_read_acl_before AS SELECT * FROM m202612181620_read_acl;

-- what pgdt_ci_ro reads and writes now, kept for (g)
CREATE TEMP VIEW m202612181620_ci_reads AS
SELECT 'schema' AS kind, n.nspname::text AS object
  FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND has_schema_privilege('pgdt_ci_ro', n.oid, 'USAGE')
UNION ALL
SELECT 'relation', c.oid::regclass::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND has_table_privilege('pgdt_ci_ro', c.oid, 'SELECT')
UNION ALL
SELECT 'column', c.oid::regclass::text || '.' || quote_ident(a.attname)
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE a.attnum > 0 AND NOT a.attisdropped AND a.attacl IS NOT NULL AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND has_column_privilege('pgdt_ci_ro', c.oid, a.attnum, 'SELECT');

CREATE TEMP VIEW m202612181620_ci_writes AS
SELECT format('%s.%s', n.nspname, c.relname) AS object, p.priv
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p(priv)
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND (CASE WHEN p.priv IN ('INSERT', 'UPDATE') THEN has_any_column_privilege('pgdt_ci_ro', c.oid, p.priv)
             ELSE has_table_privilege('pgdt_ci_ro', c.oid, p.priv) END)
UNION ALL
SELECT n.nspname::text, 'CREATE' FROM pg_namespace n
 WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND has_schema_privilege('pgdt_ci_ro', n.oid, 'CREATE');

CREATE TEMP TABLE m202612181620_ci_reads_before AS SELECT * FROM m202612181620_ci_reads;
CREATE TEMP TABLE m202612181620_ci_writes_before AS SELECT * FROM m202612181620_ci_writes;

-- 3. the role: a login of its own, no password, read-only sessions, reading through pgdt_read
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_ops_ro') THEN
    CREATE ROLE pgdt_ops_ro LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4;
  END IF;
END $$;
COMMENT ON ROLE pgdt_ops_ro IS
  'The read layer''s docker exec login (decision 0065 point 3): pgdt_pipeline''s monthly_blend and check_contracts, pgdt_check_results'' producer and the five publication extracts (db/pub/*.sql) run as it. Reads through pgdt_read alone; read-only sessions; writes and creates nothing. No password. migrate_202612181620.';
ALTER ROLE pgdt_ops_ro SET default_transaction_read_only = on;
ALTER ROLE pgdt_ops_ro SET statement_timeout = '45min';

GRANT pgdt_read TO pgdt_ops_ro WITH INHERIT TRUE;

-- 4. what the extracts read and pgdt_read lacks, granted to pgdt_read: the missing list alone, each named with its extracts in the closing NOTICE
DO $$
DECLARE
  m record;
BEGIN
  FOR m IN SELECT rel FROM m202612181620_missing ORDER BY rel LOOP
    EXECUTE format('GRANT SELECT ON TABLE %s TO pgdt_read', m.rel);
  END LOOP;
END $$;

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- (a) the role's attributes and session settings
  IF NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname = 'pgdt_ops_ro' AND x.rolcanlogin AND NOT x.rolinherit AND NOT x.rolsuper
                   AND NOT x.rolcreatedb AND NOT x.rolcreaterole AND NOT x.rolreplication AND NOT x.rolbypassrls AND x.rolconnlimit = 4) THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro has the wrong attributes (LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 4)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname = 'pgdt_ops_ro'
                   AND 'default_transaction_read_only=on' = ANY(x.rolconfig) AND 'statement_timeout=45min' = ANY(x.rolconfig)) THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro''s sessions are not read-only with a 45-minute statement limit: rolconfig is %',
      (SELECT rolconfig FROM pg_roles WHERE rolname = 'pgdt_ops_ro');
  END IF;

  -- (b) one membership, pgdt_read with INHERIT; no role inherits pgdt_ops_ro or may SET to it
  SELECT string_agg(m.roleid::regrole::text || CASE WHEN m.inherit_option THEN '' ELSE ' (no INHERIT)' END, ', ') INTO bad
    FROM pg_auth_members m WHERE m.member = to_regrole('pgdt_ops_ro');
  IF bad IS DISTINCT FROM 'pgdt_read' THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro''s memberships are %, not pgdt_read with INHERIT alone', coalesce(bad, 'none');
  END IF;
  SELECT string_agg(m.member::regrole::text, ', ') INTO bad
    FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ops_ro') AND (m.inherit_option OR m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: these roles inherit pgdt_ops_ro or may SET to it: %', bad;
  END IF;

  -- (c) no direct privilege on a schema, relation, column or routine (governance/role_probes.DIRECT_GRANTS_SQL's form), and nothing owned
  SELECT string_agg(DISTINCT o.name, ', ') INTO bad
    FROM (SELECT 'schema ' || oid::regnamespace::text, nspowner, nspacl FROM pg_namespace
          UNION ALL SELECT 'relation ' || oid::regclass::text, relowner, relacl FROM pg_class
          UNION ALL SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), c.relowner, a.attacl
                      FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid WHERE a.attnum > 0 AND NOT a.attisdropped
          UNION ALL SELECT 'routine ' || oid::regprocedure::text, proowner, proacl FROM pg_proc) o(name, owner, acl), aclexplode(o.acl) x
   WHERE x.grantee = to_regrole('pgdt_ops_ro') AND x.grantee <> o.owner;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro holds direct privileges, not only pgdt_read''s: %', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_shdepend d WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = to_regrole('pgdt_ops_ro') AND d.deptype = 'o') THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro owns objects';
  END IF;

  -- (d) it writes nothing and creates nothing
  SELECT string_agg(format('%s.%s:%s', n.nspname, c.relname, p.priv), ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p(priv)
   WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
     AND (CASE WHEN p.priv IN ('INSERT', 'UPDATE') THEN has_any_column_privilege('pgdt_ops_ro', c.oid, p.priv)
               ELSE has_table_privilege('pgdt_ops_ro', c.oid, p.priv) END);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro can write: %', bad;
  END IF;
  SELECT string_agg(nspname, ', ') INTO bad FROM pg_namespace
   WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' AND has_schema_privilege('pgdt_ops_ro', oid, 'CREATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro can create objects in: %', bad;
  END IF;

  -- (e) it reads each extract relation, each row-secured one through a policy for it, and nothing in proprietary
  SELECT string_agg(rel, ', ') INTO bad FROM m202612181620_extract_read WHERE NOT has_table_privilege('pgdt_ops_ro', to_regclass(rel), 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro cannot read what the extracts read: %', bad;
  END IF;
  SELECT string_agg(d.rel, ', ') INTO bad
    FROM m202612181620_extract_read d JOIN pg_class c ON c.oid = to_regclass(d.rel)
   WHERE c.relrowsecurity
     AND NOT EXISTS (SELECT 1 FROM pg_policy p, unnest(p.polroles) r
                      WHERE p.polrelid = c.oid AND p.polcmd IN ('r', '*') AND (r = 0 OR pg_has_role('pgdt_ops_ro', r, 'USAGE')));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: row security is on for %, and no SELECT policy lets pgdt_ops_ro see a row', bad;
  END IF;
  IF to_regnamespace('proprietary') IS NOT NULL THEN
    IF has_schema_privilege('pgdt_ops_ro', 'proprietary', 'USAGE') THEN
      RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro holds a privilege on the schema proprietary';
    END IF;
    SELECT string_agg(c.relname, ', ') INTO bad FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'proprietary' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
       AND has_table_privilege('pgdt_ops_ro', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181620: pgdt_ops_ro holds a privilege on relations in proprietary: %', bad;
    END IF;
  END IF;

  -- (g) what this file granted pgdt_read is SELECT on the missing extract relations, exactly; pgdt_ci_ro lost no read and its writes are unchanged
  SELECT string_agg(g.object || ':' || g.priv, ', ') INTO bad
    FROM ((SELECT * FROM m202612181620_read_acl EXCEPT SELECT * FROM m202612181620_read_acl_before)
          EXCEPT SELECT 'relation ' || to_regclass(rel)::text, 'SELECT' FROM m202612181620_missing) g;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_read gained more than SELECT on the extract relations it lacked: %', bad;
  END IF;
  SELECT string_agg(m.rel, ', ') INTO bad FROM m202612181620_missing m
   WHERE NOT EXISTS (SELECT 1 FROM m202612181620_read_acl a WHERE a.object = 'relation ' || to_regclass(m.rel)::text AND a.priv = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_read was not granted SELECT on: %', bad;
  END IF;
  SELECT string_agg(b.kind || ' ' || b.object, ', ') INTO bad
    FROM (SELECT * FROM m202612181620_ci_reads_before EXCEPT SELECT * FROM m202612181620_ci_reads LIMIT 20) b;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ci_ro lost reads it held: %', bad;
  END IF;
  SELECT string_agg(w.object || ':' || w.priv, ', ') INTO bad
    FROM ((SELECT * FROM m202612181620_ci_writes EXCEPT SELECT * FROM m202612181620_ci_writes_before)
          UNION ALL (SELECT * FROM m202612181620_ci_writes_before EXCEPT SELECT * FROM m202612181620_ci_writes)) w;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181620: pgdt_ci_ro''s writes changed: %', bad;
  END IF;
END $$;

-- (f) readable, not only granted: as pgdt_ops_ro the two row-secured tables count what the running role counts. The running role takes SET on
--     pgdt_ops_ro for the count alone, and gives it back.
DO $$
DECLARE
  owner_sub bigint;
  owner_run bigint;
  role_sub bigint;
  role_run bigint;
BEGIN
  EXECUTE format('GRANT pgdt_ops_ro TO %I WITH INHERIT FALSE, SET TRUE', current_user);
  SELECT count(*) INTO owner_sub FROM lab_data.substation_master;
  SELECT count(*) INTO owner_run FROM lab_data.estimation_run;
  SET LOCAL ROLE pgdt_ops_ro;
  SELECT count(*) INTO role_sub FROM lab_data.substation_master;
  SELECT count(*) INTO role_run FROM lab_data.estimation_run;
  RESET ROLE;
  EXECUTE format('REVOKE pgdt_ops_ro FROM %I', current_user);
  IF role_sub IS DISTINCT FROM owner_sub OR owner_sub = 0 THEN
    RAISE EXCEPTION 'migrate_202612181620: as pgdt_ops_ro lab_data.substation_master has % rows; the running role sees %', role_sub, owner_sub;
  END IF;
  IF role_run IS DISTINCT FROM owner_run OR owner_run = 0 THEN
    RAISE EXCEPTION 'migrate_202612181620: as pgdt_ops_ro lab_data.estimation_run has % rows; the running role sees %', role_run, owner_run;
  END IF;
END $$;

-- 6. the closing message, for the operator: the SELECT grants this file gave pgdt_read, each with the extracts that read the relation
DO $$
DECLARE
  msg text;
BEGIN
  SELECT string_agg(format('%s (%s)', rel, extracts), '; ' ORDER BY rel) INTO msg FROM m202612181620_missing;
  RAISE NOTICE 'migrate_202612181620: SELECT granted to pgdt_read on: %', coalesce(msg, 'nothing; it read every extract relation');
END $$;

-- 7. the temporary objects, gone with the file
DROP TABLE m202612181620_missing, m202612181620_read_acl_before, m202612181620_ci_reads_before, m202612181620_ci_writes_before;
DROP VIEW m202612181620_ci_writes, m202612181620_ci_reads, m202612181620_read_acl, m202612181620_extract_read;
