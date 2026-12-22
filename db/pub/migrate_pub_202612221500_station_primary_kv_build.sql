-- migrate_pub_202612221500: the publication build sets pub.station.primary_kv (issue #1504, epic #1395)
--
-- Hand-written. dbt's target pub sets pub.station.primary_kv (dbt/models/pub_build/pub_station_primary_kv.sql, an incremental merge on run_id and
-- station_key) for one unsealed publication run, logging in as pub_build_w, as it builds pub.key_number and pub.product_copy; the column's Python
-- loader is retired. The roster loader (load_station_roster.py) still writes every other column and every row.
--
-- What it does, extending what migrate_pub_202612212000 and 202612221200 created (no second role, no second function):
--   * SELECT on pub.station, and UPDATE of the one column primary_kv, to pub_build_w: no INSERT, no DELETE, no other column;
--   * the trigger station_build_refuses_sealed_run on pub.station, BEFORE UPDATE OF primary_kv, on the existing function
--     metadata.key_number_build_refuses_sealed_run(), which is not replaced (it reads NEW.run_id on UPDATE): pub_build_w never changes a sealed run.
--     Other writers are not affected.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants as pub_owner, the table's and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any build relies on it): DROP TRIGGER station_build_refuses_sealed_run ON pub.station;
--   REVOKE ALL ON pub.station FROM pub_build_w;  REVOKE UPDATE (primary_kv) ON pub.station FROM pub_build_w;  the COMMENT ON ROLE of
--   migrate_pub_202612221200 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, and the build role and its function exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612221500 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.station') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub.station does not exist (migrate_pub_002 has not been applied)';
  END IF;
  IF to_regprocedure('metadata.key_number_build_refuses_sealed_run()') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: metadata.key_number_build_refuses_sealed_run() does not exist (migrate_pub_202612212000 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT on pub.station and UPDATE of its primary_kv; SELECT on metadata.build_info and metadata.build_definition. No password in the repository. migrate_pub_202612212000, migrate_pub_202612221200, migrate_pub_202612221500.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT SELECT ON pub.station TO pub_build_w;
GRANT UPDATE (primary_kv) ON pub.station TO pub_build_w;

-- 2. the seal in the database, on the one function every table the build writes uses
CREATE TRIGGER station_build_refuses_sealed_run BEFORE UPDATE OF primary_kv ON pub.station
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and the three seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT (has_table_privilege('pub_build_w', 'pub.station', 'SELECT') AND has_column_privilege('pub_build_w', 'pub.station', 'primary_kv', 'UPDATE')
          AND has_table_privilege('pub_build_w', 'pub.product_copy', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE') AND has_table_privilege('pub_build_w', 'pub.key_number', 'SELECT')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'INSERT') AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')
          AND has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT') AND has_table_privilege('pub_build_w', 'metadata.build_definition', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub_build_w lacks a privilege it should hold';
  END IF;
  IF has_table_privilege('pub_build_w', 'pub.station', 'INSERT') OR has_table_privilege('pub_build_w', 'pub.station', 'DELETE')
     OR has_table_privilege('pub_build_w', 'pub.station', 'UPDATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub_build_w may insert into, delete from, or update every column of pub.station';
  END IF;
  SELECT string_agg(a.attname, ',') INTO bad FROM pg_attribute a
   WHERE a.attrelid = 'pub.station'::regclass AND a.attnum > 0 AND NOT a.attisdropped AND a.attname <> 'primary_kv'
     AND has_column_privilege('pub_build_w', 'pub.station', a.attname, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub_build_w may update a column of pub.station other than primary_kv (%)', bad;
  END IF;
  SELECT string_agg(t, ',') INTO bad FROM unnest(ARRAY['key_number', 'product_copy', 'station']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = ('pub.' || t)::regclass AND NOT tgisinternal AND tgname = t || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: the seal trigger is missing or disabled on pub.%', bad;
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname || ':' || p, ',') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE n.nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario') AND c.relkind IN ('r', 'p', 'v', 'm')
     AND (has_table_privilege('pub_build_w', c.oid, p) OR (p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_build_w', c.oid, p)))
     AND (n.nspname || '.' || c.relname, p) NOT IN (('pub.key_number', 'SELECT'), ('pub.key_number', 'INSERT'), ('pub.key_number', 'DELETE'),
                                                   ('pub.product_copy', 'SELECT'), ('pub.product_copy', 'INSERT'), ('pub.product_copy', 'DELETE'),
                                                   ('pub.station', 'SELECT'), ('pub.station', 'UPDATE'),
                                                   ('metadata.build_info', 'SELECT'), ('metadata.build_definition', 'SELECT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612221500: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
