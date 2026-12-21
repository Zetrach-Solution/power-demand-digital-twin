-- migrate_pub_202612212000: the publication build's role (issue #1439, epic #1395)
--
-- Hand-written. dbt's target pub (dbt/profiles.yml; dbt-duckdb with pgdt_pub attached) builds the read models of dbt/models/pub_build/ for one unsealed
-- publication run, logging in as this role; dbt/macros/guards.sql refuses any other current_user. Its first table is pub.key_number, replaced run by run
-- (incremental delete+insert on run_id); later slices of #1395 add their tables to this same role.
--
-- What it creates:
--   * the login role pub_build_w (no password: the deployment sets one out of band, as for every login role);
--   * CONNECT, USAGE on pub and metadata; SELECT, INSERT and DELETE on pub.key_number; SELECT on metadata.build_info and metadata.build_definition
--     (the guard reads that the run is recorded and not sealed). Nothing else: no UPDATE, no TRUNCATE, no CREATE in any schema.
--   * the seal, enforced in the database and not only by dbt's guard: the trigger key_number_build_refuses_sealed_run on pub.key_number fires for
--     pub_build_w alone and refuses its INSERT or DELETE of a row whose run carries the seal row (metadata.build_definition, name 'run_sealed', value
--     the run id: dt/core/seal.py SEAL_NAME, the row apply_pub.refuse_if_sealed reads), and its INSERT into a run missing from metadata.build_info.
--     A session that holds the role's DSN and skips the guard still cannot change a sealed run. Other writers (the loaders, a restore) are not affected.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates the role (CREATEROLE) and grants the rest as pub_owner,
-- which holds CONNECT WITH GRANT OPTION (db/flyway/handover_pub.sql).
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any build relies on it): REVOKE ALL ON pub.key_number, metadata.build_info, metadata.build_definition FROM pub_build_w;
--   REVOKE USAGE ON SCHEMA pub, metadata FROM pub_build_w;  REVOKE CONNECT ON DATABASE pgdt_pub FROM pub_build_w;  DROP ROLE pub_build_w;
--   DROP TRIGGER key_number_build_refuses_sealed_run ON pub.key_number;  DROP FUNCTION metadata.key_number_build_refuses_sealed_run();
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612212000 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.key_number') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: pub.key_number does not exist (migrate_pub_002 has not been applied)';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: pub_owner cannot grant CONNECT; the database owner runs GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION first';
  END IF;
END $$;

-- 1. the build role (no password). A role restored from a backup's roles.sql (db/pub/grants.yml) is kept as it is.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_build_w') THEN
    CREATE ROLE pub_build_w LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number; SELECT on metadata.build_info and metadata.build_definition. No password in the repository. migrate_pub_202612212000.';

SET ROLE pub_owner;

-- 2. the grants, nothing else
GRANT CONNECT ON DATABASE pgdt_pub TO pub_build_w;
GRANT USAGE ON SCHEMA pub, metadata TO pub_build_w;
GRANT SELECT, INSERT, DELETE ON pub.key_number TO pub_build_w;
GRANT SELECT ON metadata.build_info, metadata.build_definition TO pub_build_w;

-- 3. the seal in the database: pub_build_w never inserts into or deletes from a sealed run, nor inserts into an unrecorded one. Row level, so a COPY
--    (DuckDB's postgres attach inserts with COPY) and a DELETE are both checked. Security invoker: pub_build_w reads both tables (its grants above).
CREATE FUNCTION metadata.key_number_build_refuses_sealed_run() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
DECLARE
  run text := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.build_definition d WHERE d.run_id = run AND d.name = 'run_sealed' AND d.value = run) THEN
    RAISE EXCEPTION 'pub.key_number: % by % refused: run % is sealed, and a sealed run does not change (seal_run.py --rollback first)', TG_OP, current_user, run;
  END IF;
  IF TG_OP = 'INSERT' AND NOT EXISTS (SELECT 1 FROM metadata.build_info i WHERE i.run_id = run) THEN
    RAISE EXCEPTION 'pub.key_number: INSERT by % refused: run % is not in metadata.build_info (load the build record first)', current_user, run;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$f$;
CREATE TRIGGER key_number_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.key_number
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 4. closing assertions: the privileges are read back, nothing more is held, and the seal trigger is in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT (has_table_privilege('pub_build_w', 'pub.key_number', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.key_number', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE') AND has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT')
          AND has_table_privilege('pub_build_w', 'metadata.build_definition', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: pub_build_w lacks a privilege this migration grants';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'pub.key_number'::regclass AND NOT tgisinternal AND tgname = 'key_number_build_refuses_sealed_run'
                 AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure) THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: the seal trigger key_number_build_refuses_sealed_run on pub.key_number is missing or disabled';
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname || ':' || p, ',') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE n.nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario') AND c.relkind IN ('r', 'p', 'v', 'm')
     AND (has_table_privilege('pub_build_w', c.oid, p) OR (p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_build_w', c.oid, p)))
     AND (n.nspname || '.' || c.relname, p) NOT IN (('pub.key_number', 'SELECT'), ('pub.key_number', 'INSERT'), ('pub.key_number', 'DELETE'),
                                                   ('metadata.build_info', 'SELECT'), ('metadata.build_definition', 'SELECT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212000: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
