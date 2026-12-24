-- migrate_202612241900: the nightly test identity, pgdt_verify_ro, a read-only TCP login of its own for pgdt_verify's dbt tests (#1973, for #1482)
--
-- Why. #1482 runs C1, C33 and C34 as dbt tests in pgdt_verify (dbt target verify_read) and needs a read-only login with a password on the warehouse
-- of record. pgdt_ci_ro (migrate_072) is the development copy's CI identity: its password sits in a pgpass mounted into runner containers, its
-- connection limit follows the runner cap, and the record's pg_hba.conf refuses it over TCP. One machine identity per workload keeps the record's
-- log attributable, so the nightly gets this login.
--
-- The role. LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 2, read-only sessions
-- (default_transaction_read_only on), statement_timeout 15min, and no password: this file sets none, and no person does. The release step
-- (governance/host_tasks.py migrate, through dt/db/logins.py) generates it on pgdt-svc, writes it owner-only there, and sets it as pgdt_migrator
-- with a SCRAM verifier computed on the client, on every release. Its one membership is pgdt_read, WITH INHERIT TRUE, SET TRUE; it holds no grant
-- of its own, and no grant pgdt_read holds changes. CONNECT on the database comes through PUBLIC; where PUBLIC lacks it, this file grants it.
--
-- The proof, at the end (any difference stops the migration, and nothing is applied): (a) the role's attributes and its two session settings;
-- (b) its one membership is pgdt_read with INHERIT and SET; (c) no direct privilege on a schema, relation, column or routine, and nothing owned;
-- (d) pgdt_migrator, the running role, holds ADMIN on it (PostgreSQL 16 gives a CREATEROLE role ADMIN on each role it creates: the implicit
-- membership, granted by the bootstrap superuser, oid 10), which is what lets the release step set its password without the superuser;
-- (e) CONNECT on the database; (f) pgdt_read's grants are what they were.
--
-- It runs on the warehouse of record and nowhere else, as pgdt_migrator (decision 0064), takes no lock longer than 10 s, and has no transaction
-- control: Flyway runs it in one transaction.
--
-- Reversal (as pgdt_migrator, in one transaction):
--   REVOKE pgdt_read FROM pgdt_verify_ro;  DROP OWNED BY pgdt_verify_ro;  DROP ROLE pgdt_verify_ro;
-- and Flyway's history row for 202612241900, with dt/db/logins.py's entry and its pg_hba.conf line removed in the same change.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612241900 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: PostgreSQL 16, pgdt_read (migrate_078), and a running role that may create roles
DO $$
BEGIN
  IF current_setting('server_version_num')::int < 160000 THEN
    RAISE EXCEPTION 'migrate_202612241900: PostgreSQL 16 or later is needed for GRANT ... WITH INHERIT and WITH SET; this server is %', current_setting('server_version');
  END IF;
  IF to_regrole('pgdt_read') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612241900: the role pgdt_read does not exist (migrate_078)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND (rolcreaterole OR rolsuper)) THEN
    RAISE EXCEPTION 'migrate_202612241900: % has no CREATEROLE, so it cannot create pgdt_verify_ro or hold ADMIN on it (decision 0064)', current_user;
  END IF;
END $$;

-- pgdt_read's grants now, kept for (f)
CREATE TEMP VIEW m202612241900_read_acl AS
SELECT 'schema ' || n.oid::regnamespace::text AS object, x.privilege_type::text AS priv
  FROM pg_namespace n, aclexplode(n.nspacl) x WHERE x.grantee = to_regrole('pgdt_read')
UNION
SELECT 'relation ' || c.oid::regclass::text, x.privilege_type FROM pg_class c, aclexplode(c.relacl) x WHERE x.grantee = to_regrole('pgdt_read')
UNION
SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), x.privilege_type
  FROM pg_attribute a, aclexplode(a.attacl) x WHERE a.attnum > 0 AND NOT a.attisdropped AND x.grantee = to_regrole('pgdt_read');

CREATE TEMP TABLE m202612241900_read_acl_before AS SELECT * FROM m202612241900_read_acl;

-- 2. the role: a login of its own, no password, read-only sessions, reading through pgdt_read
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_verify_ro') THEN
    CREATE ROLE pgdt_verify_ro LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
  END IF;
END $$;
COMMENT ON ROLE pgdt_verify_ro IS
  'The nightly test identity (#1973): pgdt_verify''s dbt tests (target verify_read, #1482) log in as it over TCP. Reads through pgdt_read alone; read-only sessions; writes and creates nothing. Its password is made and set by the release step (governance/host_tasks.py migrate), never by a person. migrate_202612241900.';
ALTER ROLE pgdt_verify_ro SET default_transaction_read_only = on;
ALTER ROLE pgdt_verify_ro SET statement_timeout = '15min';

GRANT pgdt_read TO pgdt_verify_ro WITH INHERIT TRUE, SET TRUE;

DO $$
BEGIN
  IF NOT has_database_privilege('pgdt_verify_ro', current_database(), 'CONNECT') THEN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO pgdt_verify_ro', current_database());
  END IF;
END $$;

-- 3. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- (a) the attributes and the session settings
  IF NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname = 'pgdt_verify_ro' AND x.rolcanlogin AND NOT x.rolinherit AND NOT x.rolsuper
                   AND NOT x.rolcreatedb AND NOT x.rolcreaterole AND NOT x.rolreplication AND NOT x.rolbypassrls AND x.rolconnlimit = 2) THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro has the wrong attributes (LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 2)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname = 'pgdt_verify_ro'
                   AND 'default_transaction_read_only=on' = ANY(x.rolconfig) AND 'statement_timeout=15min' = ANY(x.rolconfig)) THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro''s sessions are not read-only with a 15-minute statement limit';
  END IF;

  -- (b) one membership: pgdt_read, with INHERIT and SET
  SELECT string_agg(m.roleid::regrole::text || CASE WHEN m.inherit_option AND m.set_option THEN '' ELSE ' (no INHERIT or SET)' END, ', ') INTO bad
    FROM pg_auth_members m WHERE m.member = to_regrole('pgdt_verify_ro');
  IF bad IS DISTINCT FROM 'pgdt_read' THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro''s memberships are %, not pgdt_read with INHERIT and SET alone', coalesce(bad, 'none');
  END IF;

  -- (c) no direct privilege on a schema, relation, column or routine, and nothing owned
  SELECT string_agg(DISTINCT o.name, ', ') INTO bad
    FROM (SELECT 'schema ' || oid::regnamespace::text, nspowner, nspacl FROM pg_namespace
          UNION ALL SELECT 'relation ' || oid::regclass::text, relowner, relacl FROM pg_class
          UNION ALL SELECT 'column ' || a.attrelid::regclass::text || '.' || quote_ident(a.attname), c.relowner, a.attacl
                      FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid WHERE a.attnum > 0 AND NOT a.attisdropped
          UNION ALL SELECT 'routine ' || oid::regprocedure::text, proowner, proacl FROM pg_proc) o(name, owner, acl), aclexplode(o.acl) x
   WHERE x.grantee = to_regrole('pgdt_verify_ro') AND x.grantee <> o.owner;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro holds direct privileges, not only pgdt_read''s: %', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_shdepend d WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = to_regrole('pgdt_verify_ro') AND d.deptype = 'o') THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro owns objects';
  END IF;

  -- (d) the running role holds ADMIN on it, and no role inherits it or may SET to it
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolsuper)
     AND NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_verify_ro') AND m.member = to_regrole(current_user) AND m.admin_option) THEN
    RAISE EXCEPTION 'migrate_202612241900: % holds no ADMIN on pgdt_verify_ro, so the release step cannot set its password; the superuser runs once: GRANT pgdt_verify_ro TO % WITH ADMIN TRUE, INHERIT FALSE, SET FALSE', current_user, current_user;
  END IF;
  SELECT string_agg(m.member::regrole::text, ', ') INTO bad
    FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_verify_ro') AND (m.inherit_option OR m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241900: these roles inherit pgdt_verify_ro or may SET to it: %', bad;
  END IF;

  -- (e) it may connect
  IF NOT has_database_privilege('pgdt_verify_ro', current_database(), 'CONNECT') THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_verify_ro cannot connect to the database';
  END IF;

  -- (f) pgdt_read's grants are unchanged
  SELECT string_agg(g.object || ':' || g.priv, ', ') INTO bad
    FROM ((SELECT * FROM m202612241900_read_acl EXCEPT SELECT * FROM m202612241900_read_acl_before)
          UNION ALL (SELECT * FROM m202612241900_read_acl_before EXCEPT SELECT * FROM m202612241900_read_acl)) g;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241900: pgdt_read''s grants changed: %', bad;
  END IF;
END $$;

-- 4. the temporary objects, gone with the file
DROP TABLE m202612241900_read_acl_before;
DROP VIEW m202612241900_read_acl;
