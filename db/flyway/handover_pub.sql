-- handover_pub: pgdt_pub's application schemas become reachable to pgdt_migrator, the role Flyway runs as (decision 0064, point 1; issue #550, slice 3
-- of #478)
--
-- Run once, by the operator, before Flyway's baseline (db/flyway/migrate.py --target pub baseline), through the administrative (superuser) route of
-- pgdt_pub (DT_PUB_ADMIN_USER, db/pub/apply_pub.py), as ONE transaction: psql -1 -v ON_ERROR_STOP=1 -d pgdt_pub -f db/flyway/handover_pub.sql.
-- A failed assertion then changes nothing. The file refuses to run outside a transaction block, as a role that is not a superuser, and in any
-- database but pgdt_pub. It is not a migration: Flyway never reads db/flyway/.
--
-- The schemas it hands over: every schema a pub migration creates objects in, read from the files: pub, pub_internal, metadata and tenancy, all four
-- made by migrate_pub_001 (pub_002 to pub_012 create only in them; a schema a later migration creates, such as scenario, is pub_owner's from the
-- start and needs no handing over). pgdt_pub holds no proprietary, dbt_dev, dbt_prod or exp_estimation schema
-- (migrate_pub_001 refuses a database with a schema of the warehouse), and the closing assertions check that it still does not.
--
-- Why it grants pub_owner instead of moving owners. migrate_pub_001 creates the four schemas AUTHORIZATION pub_owner, and every pub migration that
-- creates an object does so after SET ROLE pub_owner (001, 002, 004, 005, 006, 009, 010, 011, 012): the objects of pgdt_pub belong to pub_owner, a
-- NOLOGIN role, not to the superuser. Moving them to pgdt_migrator would break that design and every later migration's SET ROLE. So pgdt_migrator
-- becomes a member of pub_owner, WITH INHERIT TRUE (an owner's rights: ALTER and DROP of pub_owner's objects, CREATE in its schemas, where Flyway's
-- history table goes) and SET TRUE (the migrations' SET ROLE pub_owner). An object of the four schemas that a superuser owns by accident (made by
-- hand, outside a migration) is given to pub_owner, the owner the migrations intend; a NOTICE in the run's output names each.
--
-- What it does, in this order:
--   1. creates pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS, with no password (the operator sets one in an
--      interactive prompt and writes it to the pgpass file; PGDT_PUB_MIGRATOR_DSN_FILE names the DSN);
--   2. stops if a SECURITY DEFINER function a superuser owns is in those schemas (a new owner would change the rights it runs with);
--   3. gives a superuser's objects in the four schemas (schemas, relations, routines, types) to pub_owner, each named in a NOTICE;
--   4. copies every pg_default_acl entry of the superuser in those schemas to pgdt_migrator (Flyway's history table is pgdt_migrator's own);
--   5. grants pub_owner to pgdt_migrator WITH INHERIT TRUE, SET TRUE, and CONNECT on pgdt_pub (migrate_pub_001 revoked it from PUBLIC); grants
--      pub_owner CREATE on pgdt_pub and CONNECT WITH GRANT OPTION, which a migration that adds a schema or a login role needs. No
--      dbt_runner (pgdt_pub has none) and no pg_control_system(): no pub migration and no step of db/flyway/migrate.py for pub calls it;
--   6. asserts the result: the role's attributes and its one membership; no schema, relation, routine or type in those schemas is owned by a
--      superuser; every view there answers SELECT * ... LIMIT 0 as each API role that reads it (pgdt_pub has no pgdt_ci_ro), and as pgdt_migrator
--      through pub_owner; pgdt_migrator owns nothing at all, so nothing in proprietary; no proprietary schema exists.
--
-- Reversal (as the superuser, in one transaction, before Flyway's baseline, or after its history table is dropped):
--   REASSIGN OWNED BY pgdt_migrator TO pub_owner;  DROP OWNED BY pgdt_migrator;  REVOKE pub_owner FROM pgdt_migrator;  DROP ROLE pgdt_migrator;
-- (The objects step 3 gave to pub_owner stay pub_owner's: that is where the migrations meant them to be.)

SELECT set_config('pgdt.handover_schemas', 'pub,pub_internal,metadata,tenancy', true);

-- 0. the refusals: one transaction, a superuser, pgdt_pub
DO $$
BEGIN
  IF now() = statement_timestamp() THEN
    RAISE EXCEPTION 'handover_pub: not inside a transaction block; run it with psql -1 so that a failed assertion changes nothing';
  END IF;
  IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'handover_pub: % is not a superuser; run it through the administrative route of pgdt_pub', current_user;
  END IF;
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'handover_pub refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the schemas and pub_owner exist, none of the schemas is one that is never handed over, and no warehouse schema is here
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(s, ', ') INTO missing FROM unnest(string_to_array(current_setting('pgdt.handover_schemas'), ',')) s
   WHERE NOT EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = s);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these schemas do not exist: % (migrate_pub_001 has not been applied)', missing;
  END IF;
  IF string_to_array(current_setting('pgdt.handover_schemas'), ',') && ARRAY['proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation'] THEN
    RAISE EXCEPTION 'handover_pub: a schema that is never handed over is on the list';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname IN ('proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation', 'validation', 'grid', 'canonical')) THEN
    RAISE EXCEPTION 'handover_pub: this database holds a schema of the warehouse; it is not a publication database';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_owner') THEN
    RAISE EXCEPTION 'handover_pub: the role pub_owner does not exist (migrate_pub_001 has not been applied)';
  END IF;
END $$;

-- 2. the role: created when missing, its attributes set either way, no password
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_migrator') THEN
    CREATE ROLE pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
ALTER ROLE pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
COMMENT ON ROLE pgdt_migrator IS
  'The migration role: Flyway applies the merged pub migrations as it (decision 0064). A member of pub_owner, which owns pub, pub_internal, metadata and tenancy; owns nothing itself but Flyway''s history table. No password in the repository. db/flyway/handover_pub.sql.';

-- 3. a SECURITY DEFINER function would change the rights it runs with: a person decides, so the handover stops
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO bad
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles o ON o.oid = p.proowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND p.prosecdef AND o.rolsuper;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these SECURITY DEFINER functions run as a superuser and would run as pub_owner: %', bad;
  END IF;
END $$;

-- 4. a superuser's stray objects in the four schemas go to pub_owner, the owner every pub migration intends
DO $$
DECLARE
  o record;
BEGIN
  FOR o IN SELECT n.nspname FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
  LOOP
    RAISE NOTICE 'handover_pub: the schema % was a superuser''s; it goes to pub_owner', o.nspname;
    EXECUTE format('ALTER SCHEMA %I OWNER TO pub_owner', o.nspname);
  END LOOP;
  FOR o IN SELECT c.oid::regclass AS rel, c.relkind
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
              AND NOT (c.relkind = 'S' AND EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                                                      AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')))
            ORDER BY c.relkind = 'S', c.oid
  LOOP
    RAISE NOTICE 'handover_pub: % was a superuser''s; it goes to pub_owner', o.rel;
    EXECUTE format('ALTER %s %s OWNER TO pub_owner',
                   CASE o.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'S' THEN 'SEQUENCE' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END,
                   o.rel);
  END LOOP;
  FOR o IN SELECT p.oid::regprocedure AS fn, p.prokind
             FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e')
  LOOP
    RAISE NOTICE 'handover_pub: % was a superuser''s; it goes to pub_owner', o.fn;
    EXECUTE format('ALTER %s %s OWNER TO pub_owner',
                   CASE o.prokind WHEN 'a' THEN 'AGGREGATE' WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END, o.fn);
  END LOOP;
  FOR o IN SELECT t.oid::regtype AS typ
             FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_roles r ON r.oid = t.typowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND (t.typtype IN ('e', 'd', 'r') OR (t.typtype = 'c' AND (SELECT relkind FROM pg_class WHERE oid = t.typrelid) = 'c'))
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e')
  LOOP
    RAISE NOTICE 'handover_pub: the type % was a superuser''s; it goes to pub_owner', o.typ;
    EXECUTE format('ALTER TYPE %s OWNER TO pub_owner', o.typ);
  END LOOP;
END $$;

-- 5. the superuser's default privileges in those schemas become pgdt_migrator's too
DO $$
DECLARE
  a record;
BEGIN
  FOR a IN SELECT n.nspname, d.defaclobjtype, x.grantee, x.privilege_type, x.is_grantable
             FROM pg_default_acl d
             JOIN pg_namespace n ON n.oid = d.defaclnamespace
             JOIN pg_roles r ON r.oid = d.defaclrole
             CROSS JOIN LATERAL aclexplode(d.defaclacl) x
            WHERE r.rolsuper AND n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ','))
              AND x.grantee <> d.defaclrole AND x.grantee <> 'pgdt_migrator'::regrole
  LOOP
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE pgdt_migrator IN SCHEMA %I GRANT %s ON %s TO %s%s',
                   a.nspname, a.privilege_type,
                   CASE a.defaclobjtype WHEN 'r' THEN 'TABLES' WHEN 'S' THEN 'SEQUENCES' WHEN 'f' THEN 'FUNCTIONS' WHEN 'T' THEN 'TYPES' END,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(a.grantee::regrole::text) END,
                   CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END);
  END LOOP;
END $$;

-- 6. pub_owner's rights and its SET ROLE, and the connection. A database privilege is its owner's to give, so the superuser also lets pub_owner create a
--    schema and grant CONNECT to a login role a migration creates (migrate_pub_202612152201: the schema scenario and pub_scenario_w); pub_owner cannot log in.
GRANT pub_owner TO pgdt_migrator WITH INHERIT TRUE, SET TRUE;
GRANT CONNECT ON DATABASE pgdt_pub TO pgdt_migrator;
GRANT CREATE ON DATABASE pgdt_pub TO pub_owner;
GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION;

-- 7. the assertions
DO $$
DECLARE
  bad text;
  v record;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_migrator' AND rolcanlogin AND NOT rolsuper AND rolcreaterole AND NOT rolcreatedb
                 AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'handover_pub: pgdt_migrator has the wrong attributes';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = 'pgdt_migrator'::regrole AND m.roleid = 'pub_owner'::regrole
                 AND m.inherit_option AND m.set_option) THEN
    RAISE EXCEPTION 'handover_pub: pgdt_migrator is not a member of pub_owner WITH INHERIT TRUE, SET TRUE';
  END IF;
  SELECT string_agg(m.roleid::regrole::text, ', ') INTO bad FROM pg_auth_members m
   WHERE m.member = 'pgdt_migrator'::regrole AND m.roleid <> 'pub_owner'::regrole;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: pgdt_migrator is a member of other roles: %', bad;
  END IF;
  IF NOT has_database_privilege('pgdt_migrator', 'pgdt_pub', 'CONNECT') THEN
    RAISE EXCEPTION 'handover_pub: pgdt_migrator cannot connect to pgdt_pub';
  END IF;
  IF NOT (has_database_privilege('pub_owner', 'pgdt_pub', 'CREATE') AND has_database_privilege('pub_owner', 'pgdt_pub', 'CONNECT WITH GRANT OPTION')) THEN
    RAISE EXCEPTION 'handover_pub: pub_owner cannot create a schema in pgdt_pub or grant CONNECT on it';
  END IF;

  -- nothing in the listed schemas is owned by a superuser
  SELECT string_agg(n.nspname, ', ') INTO bad FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these schemas are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these relations are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO bad
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these routines are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(t.oid::regtype::text, ', ') INTO bad
    FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_roles r ON r.oid = t.typowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_pub: these types are still a superuser''s: %', bad;
  END IF;

  -- every view answers: as each API role that reads it, and as pgdt_migrator through pub_owner
  FOR v IN SELECT c.oid::regclass AS rel, r.rolname
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             CROSS JOIN (VALUES ('pub_api_ro'), ('pub_api_internal'), ('pgdt_migrator')) r(rolname)
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND c.relkind IN ('v', 'm')
              AND (c.relkind <> 'm' OR c.relispopulated)
              AND EXISTS (SELECT 1 FROM pg_roles WHERE pg_roles.rolname = r.rolname)
              AND has_schema_privilege(r.rolname, c.relnamespace, 'USAGE') AND has_table_privilege(r.rolname, c.oid, 'SELECT')
  LOOP
    EXECUTE format('SET LOCAL ROLE %I', v.rolname);
    BEGIN
      EXECUTE format('SELECT * FROM %s LIMIT 0', v.rel);
    EXCEPTION WHEN insufficient_privilege THEN
      RESET ROLE;
      RAISE EXCEPTION 'handover_pub: the view % does not answer as %: %', v.rel, v.rolname, SQLERRM;
    END;
    RESET ROLE;
  END LOOP;

  -- pgdt_migrator owns nothing (so nothing in proprietary), and there is no proprietary schema
  SELECT string_agg(n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relowner = 'pgdt_migrator'::regrole;
  IF bad IS NOT NULL OR EXISTS (SELECT 1 FROM pg_namespace WHERE nspowner = 'pgdt_migrator'::regrole) THEN
    RAISE EXCEPTION 'handover_pub: pgdt_migrator owns something already: %', coalesce(bad, 'a schema');
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'proprietary') THEN
    RAISE EXCEPTION 'handover_pub: pgdt_pub holds a proprietary schema';
  END IF;
END $$;
