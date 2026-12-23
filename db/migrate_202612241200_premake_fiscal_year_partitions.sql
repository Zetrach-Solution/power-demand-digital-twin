-- migrate_202612241200: a new fiscal year's leaves come from the data held, not a year list (#1904, epic #1397; decision 0061, decision 0063 point 1)
--
-- Why. The leaves of the tables partitioned RANGE (fiscal_year) were typed in as fixed loops (migrate_074's measured flows, migrate_008's estimated
-- demand), and dt/ingest/flow_reload.py refused any year outside its own list, so a newly published year needed a code edit and a migration before
-- it could load. This migration declares the maintenance that makes the next leaves instead; the DAG pgdt_partition_maintenance calls it daily, and
-- flow_reload reads the years it may load from the catalogue.
--
-- What it does.
--   * declares metadata.premake_fiscal_year_partitions(p_premake int DEFAULT 2, p_schema text DEFAULT NULL), SECURITY DEFINER, owned by the role
--     that applies it, which must own every table partitioned RANGE (fiscal_year) (step 1 refuses otherwise). It takes no year. It finds those tables
--     in the catalogue (pg_partitioned_table, pg_attribute), in every schema or in p_schema alone. For each it takes the newest fiscal year that holds
--     a row (an EXISTS per one-year leaf, newest first; never max() over the table), and creates every missing <table>_fy<y> from that year + 1 to that
--     year + p_premake, FOR VALUES FROM (y) TO (y + 1). A table with no row in any one-year leaf gets nothing. Before a leaf is created under a DEFAULT
--     partition it raises, naming the count, if the DEFAULT holds rows of that year, as migrate_074 does. It returns one row per leaf created. Each new
--     leaf gets its owner's default privileges in the schema, as migrate_074's leaves did.
--   * EXECUTE on it goes to pgdt_platform, the login every Airflow task of orchestration/pgdt_pins.py runs as, and to no one else (not PUBLIC).
--   * calls it once, then asserts that a second call creates nothing.
-- Its shape is pg_partman's premake (number-based, on the integer control fiscal_year), so partman.run_maintenance_proc() can replace it in one
-- task once the image ships pg_partman. Nothing that exists is changed, dropped or detached.
--
-- Lock. Creating a partition takes a lock on its parent; lock_timeout (here and on the function) makes it fail, not queue, if a loader holds one.
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), which owns public_data and the estimates schema
-- after the handover (db/flyway/handover_warehouse.sql); it refuses to run as a superuser, so the function never runs with a superuser's rights.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: DROP FUNCTION metadata.premake_fiscal_year_partitions(int, text); a leaf it created that holds no row may be dropped (DROP TABLE
--           <table>_fy<y>); and Flyway's history row for 202612241200. flow_reload refuses a year whose leaf is missing.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612241200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: not a superuser, the owner of every table partitioned RANGE (fiscal_year), and pgdt_platform exists
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'migrate_202612241200: % is a superuser; a SECURITY DEFINER function it owned would run with a superuser''s rights', current_user;
  END IF;
  SELECT string_agg(c.oid::regclass::text || ' (' || pg_get_userbyid(c.relowner) || ')', ', ') INTO bad
    FROM pg_partitioned_table p
    JOIN pg_class c ON c.oid = p.partrelid
    JOIN pg_attribute a ON a.attrelid = p.partrelid AND a.attnum = p.partattrs[0]
   WHERE p.partstrat = 'r' AND p.partnatts = 1 AND a.attname = 'fiscal_year'
     AND c.relowner <> (SELECT r.oid FROM pg_roles r WHERE r.rolname = current_user);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241200: % does not own these tables partitioned by fiscal year, so it cannot be the definer that makes their leaves: %', current_user, bad;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_platform') THEN
    RAISE EXCEPTION 'migrate_202612241200: the role pgdt_platform, which the Airflow tasks run as, does not exist';
  END IF;
END $$;

-- 2. the function
CREATE OR REPLACE FUNCTION metadata.premake_fiscal_year_partitions(p_premake int DEFAULT 2, p_schema text DEFAULT NULL)
RETURNS TABLE (parent_table text, leaf_table text, leaf_year int)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
SET lock_timeout = '10s'
AS $fn$
DECLARE
  t record;
  k record;
  newest int;
  held boolean;
  dflt regclass;
  y int;
  n bigint;
BEGIN
  IF p_premake IS NULL OR p_premake < 1 OR p_premake > 5 THEN
    RAISE EXCEPTION 'premake_fiscal_year_partitions: p_premake is %, not 1 to 5', p_premake;
  END IF;
  FOR t IN
    SELECT c.oid::regclass AS rel, s.nspname, c.relname
      FROM pg_partitioned_table p
      JOIN pg_class c ON c.oid = p.partrelid
      JOIN pg_namespace s ON s.oid = c.relnamespace
      JOIN pg_attribute a ON a.attrelid = p.partrelid AND a.attnum = p.partattrs[0]
     WHERE p.partstrat = 'r' AND p.partnatts = 1 AND a.attname = 'fiscal_year'
       AND (p_schema IS NULL OR s.nspname = p_schema)
     ORDER BY s.nspname, c.relname
  LOOP
    -- the newest year that holds a row: the one-year leaves, newest first, until one answers EXISTS
    newest := NULL;
    FOR k IN
      SELECT x.leaf, x.b[1]::int AS lo
        FROM (SELECT i.inhrelid::regclass AS leaf,
                     regexp_match(pg_get_expr(l.relpartbound, l.oid), '^FOR VALUES FROM \((\d+)\) TO \((\d+)\)$') AS b
                FROM pg_inherits i JOIN pg_class l ON l.oid = i.inhrelid
               WHERE i.inhparent = t.rel) x
       WHERE x.b[2]::int = x.b[1]::int + 1
       ORDER BY 2 DESC
    LOOP
      EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', k.leaf) INTO held;
      IF held THEN
        newest := k.lo;
        EXIT;
      END IF;
    END LOOP;
    CONTINUE WHEN newest IS NULL;
    SELECT i.inhrelid::regclass INTO dflt FROM pg_inherits i JOIN pg_class l ON l.oid = i.inhrelid
     WHERE i.inhparent = t.rel AND pg_get_expr(l.relpartbound, l.oid) = 'DEFAULT';
    FOR y IN newest + 1 .. newest + p_premake LOOP
      CONTINUE WHEN to_regclass(format('%I.%I', t.nspname, t.relname || '_fy' || y)) IS NOT NULL;
      IF dflt IS NOT NULL THEN
        EXECUTE format('SELECT count(*) FROM %s WHERE fiscal_year = $1', dflt) INTO n USING y;
        IF n > 0 THEN
          RAISE EXCEPTION 'premake_fiscal_year_partitions: % holds % rows of fiscal year %, so the leaf %_fy% cannot be created; move them first', dflt, n, y, t.rel, y;
        END IF;
      END IF;
      EXECUTE format('CREATE TABLE %I.%I PARTITION OF %s FOR VALUES FROM (%s) TO (%s)', t.nspname, t.relname || '_fy' || y, t.rel, y, y + 1);
      parent_table := t.rel::text;
      leaf_table := format('%I.%I', t.nspname, t.relname || '_fy' || y);
      leaf_year := y;
      RETURN NEXT;
    END LOOP;
  END LOOP;
END
$fn$;

COMMENT ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) IS
  'Creates the missing one-year leaves <table>_fy<y> of every table partitioned RANGE (fiscal_year), up to the newest year holding a row plus p_premake; one row per leaf created. Called daily by the DAG pgdt_partition_maintenance; pg_partman''s run_maintenance_proc() replaces it. db/migrate_202612241200_premake_fiscal_year_partitions.sql.';

REVOKE ALL ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION metadata.premake_fiscal_year_partitions(int, text) TO pgdt_platform;

-- 3. the first run
SELECT parent_table, leaf_table, leaf_year FROM metadata.premake_fiscal_year_partitions();

-- 4. the assertions: a second call creates nothing; the function is its owner's, SECURITY DEFINER, and pgdt_platform alone executes it
DO $$
DECLARE
  fn regprocedure := 'metadata.premake_fiscal_year_partitions(int, text)'::regprocedure;
  bad text;
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.premake_fiscal_year_partitions()) THEN
    RAISE EXCEPTION 'migrate_202612241200: a second call of premake_fiscal_year_partitions created leaves';
  END IF;
  IF NOT (SELECT p.prosecdef AND p.proowner = (SELECT r.oid FROM pg_roles r WHERE r.rolname = current_user) FROM pg_proc p WHERE p.oid = fn) THEN
    RAISE EXCEPTION 'migrate_202612241200: premake_fiscal_year_partitions is not SECURITY DEFINER or not owned by %', current_user;
  END IF;
  IF NOT has_function_privilege('pgdt_platform', fn, 'EXECUTE') OR NOT has_schema_privilege('pgdt_platform', 'metadata', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612241200: pgdt_platform cannot execute premake_fiscal_year_partitions';
  END IF;
  SELECT string_agg(CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE x.grantee::regrole::text END, ', ') INTO bad
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) x
   WHERE p.oid = fn AND x.privilege_type = 'EXECUTE' AND x.grantee NOT IN (p.proowner, 'pgdt_platform'::regrole);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241200: premake_fiscal_year_partitions is executable by more than pgdt_platform: %', bad;
  END IF;
END $$;
