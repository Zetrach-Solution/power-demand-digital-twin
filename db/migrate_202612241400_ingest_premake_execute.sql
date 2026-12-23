-- migrate_202612241400: the fiscal-year premake runs through the ingest layer: EXECUTE on metadata.premake_fiscal_year_partitions moves from the login pgdt_platform to pgdt_ingest (#479, #1904)
--
-- Why. Decision 0065 point 3 puts each layer's privileges on its NOLOGIN group role, and a login of governance/role_probes.py LAYERS holds nothing
-- directly. migrate_202612241200 (#1904) granted EXECUTE on the premake function to pgdt_platform, a login, so governance/check_role_grants.py reads it
-- as a direct routine grant and its line "pgdt_platform holds no direct privilege" goes red. The ingest layer's role is pgdt_ingest; pgdt_platform is
-- its inheriting member (migrate_078), so the DAG pgdt_partition_maintenance keeps calling the function as pgdt_platform, through pgdt_ingest.
--
-- What it does: GRANT EXECUTE on the function TO pgdt_ingest, then REVOKE it FROM pgdt_platform. Nothing else is granted; no role, login, membership or
-- function body changes. migrate_202612241200 is left as applied (Flyway checksums it).
--
-- Lock. GRANT and REVOKE on a function lock its catalogue row briefly; lock_timeout makes the migration fail, not queue, while a call holds it.
--
-- Needs 078 (pgdt_ingest, and pgdt_platform an inheriting member of it) and 202612241200 (the function, owned by pgdt_migrator, which granted the EXECUTE
-- it revokes). It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), and refuses to run as a superuser.
-- Ends with assertions: EXECUTE is held by the owner and pgdt_ingest alone (no PUBLIC); pgdt_platform still executes through inheritance; pgdt_ingest
-- holds no other routine grant.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: GRANT EXECUTE ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) TO pgdt_platform; then
--           REVOKE EXECUTE ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) FROM pgdt_ingest; and Flyway's history row for 202612241400.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612241400 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: not a superuser, the function exists and is the running role's, and pgdt_platform inherits pgdt_ingest
DO $$
DECLARE
  missing text;
BEGIN
  IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'migrate_202612241400: % is a superuser; the schema changes only as Flyway''s pgdt_migrator (decision 0064)', current_user;
  END IF;
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241400: these roles do not exist: % (migrate_018, migrate_078)', missing;
  END IF;
  IF to_regprocedure('metadata.premake_fiscal_year_partitions(int, text)') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612241400: the function metadata.premake_fiscal_year_partitions(int, text) does not exist (migrate_202612241200)';
  END IF;
  IF (SELECT p.proowner FROM pg_proc p WHERE p.oid = to_regprocedure('metadata.premake_fiscal_year_partitions(int, text)'))
     IS DISTINCT FROM (SELECT r.oid FROM pg_roles r WHERE r.rolname = current_user) THEN
    RAISE EXCEPTION 'migrate_202612241400: % does not own metadata.premake_fiscal_year_partitions, so it was not the grantor and may not revoke', current_user;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612241400: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
END $$;

-- 2. the move: the layer role gets EXECUTE, the login loses its own
GRANT EXECUTE ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) TO pgdt_ingest;
REVOKE EXECUTE ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) FROM pgdt_platform;

-- 3. the assertions
DO $$
DECLARE
  fn regprocedure := 'metadata.premake_fiscal_year_partitions(int, text)'::regprocedure;
  bad text;
BEGIN
  -- EXECUTE: the owner and pgdt_ingest, and nobody else (PUBLIC is grantee 0)
  SELECT string_agg(CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE x.grantee::regrole::text END, ', ') INTO bad
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) x
   WHERE p.oid = fn AND x.privilege_type = 'EXECUTE' AND x.grantee NOT IN (p.proowner, 'pgdt_ingest'::regrole);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241400: premake_fiscal_year_partitions is executable by more than its owner and pgdt_ingest: %', bad;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) x
                  WHERE p.oid = fn AND x.privilege_type = 'EXECUTE' AND x.grantee = 'pgdt_ingest'::regrole) THEN
    RAISE EXCEPTION 'migrate_202612241400: pgdt_ingest holds no EXECUTE on premake_fiscal_year_partitions';
  END IF;

  -- the login the DAG runs as still calls it, through pgdt_ingest
  IF NOT has_function_privilege('pgdt_platform', fn, 'EXECUTE') THEN
    RAISE EXCEPTION 'migrate_202612241400: pgdt_platform cannot execute premake_fiscal_year_partitions through pgdt_ingest';
  END IF;

  -- pgdt_ingest holds no other routine grant
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO bad
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) x
   WHERE p.oid <> fn AND x.grantee = 'pgdt_ingest'::regrole;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241400: pgdt_ingest holds a grant on another routine: %', bad;
  END IF;
END $$;
