-- migrate_pub_202612221200: the publication build writes pub.product_copy (issue #1483, epic #1395)
--
-- Hand-written. dbt's target pub builds pub.product_copy (dbt/models/pub_build/pub_product_copy.sql) for one unsealed publication run, logging in as
-- pub_build_w, as it builds pub.key_number (migrate_pub_202612212000); db/pub/load_product_text.py is retired.
--
-- What it does, extending what migrate_pub_202612212000 created (no second role, no second function):
--   * SELECT, INSERT and DELETE on pub.product_copy to pub_build_w;
--   * CREATE OR REPLACE of metadata.key_number_build_refuses_sealed_run(): the same refusals, its messages now naming the table that fired it
--     (TG_TABLE_SCHEMA.TG_TABLE_NAME);
--   * the trigger product_copy_build_refuses_sealed_run on pub.product_copy, which uses it: pub_build_w never inserts into or deletes from a sealed
--     run, nor inserts into a run missing from metadata.build_info. Other writers are not affected.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants and replaces as pub_owner, the function's and table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any build relies on it): DROP TRIGGER product_copy_build_refuses_sealed_run ON pub.product_copy;
--   REVOKE ALL ON pub.product_copy FROM pub_build_w;  then re-run section 3 of migrate_pub_202612212000 as CREATE OR REPLACE (its messages name
--   pub.key_number), and Flyway's history row of this version.

-- 0. the refusal: this is the publication database, and the build role exists
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612221200 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.product_copy') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: pub.product_copy does not exist (migrate_pub_002 has not been applied)';
  END IF;
  IF to_regprocedure('metadata.key_number_build_refuses_sealed_run()') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: metadata.key_number_build_refuses_sealed_run() does not exist (migrate_pub_202612212000 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT on metadata.build_info and metadata.build_definition. No password in the repository. migrate_pub_202612212000, migrate_pub_202612221200.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT SELECT, INSERT, DELETE ON pub.product_copy TO pub_build_w;

-- 2. the seal in the database, the one function for every table the build writes
CREATE OR REPLACE FUNCTION metadata.key_number_build_refuses_sealed_run() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
DECLARE
  run text := CASE WHEN TG_OP = 'DELETE' THEN OLD.run_id ELSE NEW.run_id END;
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.build_definition d WHERE d.run_id = run AND d.name = 'run_sealed' AND d.value = run) THEN
    RAISE EXCEPTION '%.%: % by % refused: run % is sealed, and a sealed run does not change (seal_run.py --rollback first)', TG_TABLE_SCHEMA, TG_TABLE_NAME, TG_OP, current_user, run;
  END IF;
  IF TG_OP = 'INSERT' AND NOT EXISTS (SELECT 1 FROM metadata.build_info i WHERE i.run_id = run) THEN
    RAISE EXCEPTION '%.%: INSERT by % refused: run % is not in metadata.build_info (load the build record first)', TG_TABLE_SCHEMA, TG_TABLE_NAME, current_user, run;
  END IF;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$f$;
CREATE TRIGGER product_copy_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.product_copy
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and both seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT (has_table_privilege('pub_build_w', 'pub.product_copy', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE') AND has_table_privilege('pub_build_w', 'pub.key_number', 'SELECT')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'INSERT') AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')
          AND has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT') AND has_table_privilege('pub_build_w', 'metadata.build_definition', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: pub_build_w lacks a privilege it should hold';
  END IF;
  SELECT string_agg(t, ',') INTO bad FROM unnest(ARRAY['key_number', 'product_copy']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = ('pub.' || t)::regclass AND NOT tgisinternal AND tgname = t || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: the seal trigger is missing or disabled on pub.%', bad;
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname || ':' || p, ',') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE n.nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario') AND c.relkind IN ('r', 'p', 'v', 'm')
     AND (has_table_privilege('pub_build_w', c.oid, p) OR (p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_build_w', c.oid, p)))
     AND (n.nspname || '.' || c.relname, p) NOT IN (('pub.key_number', 'SELECT'), ('pub.key_number', 'INSERT'), ('pub.key_number', 'DELETE'),
                                                   ('pub.product_copy', 'SELECT'), ('pub.product_copy', 'INSERT'), ('pub.product_copy', 'DELETE'),
                                                   ('metadata.build_info', 'SELECT'), ('metadata.build_definition', 'SELECT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221200: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
