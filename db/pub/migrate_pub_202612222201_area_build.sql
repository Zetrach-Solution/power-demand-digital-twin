-- migrate_pub_202612222201: the publication build writes the areas, pub.area (issue #1549, epic #1395)
--
-- Hand-written. dbt's target pub builds pub.area (dbt/models/pub_build/pub_area.sql, an incremental merge on run_id and utility) for one unsealed
-- publication run, logging in as pub_build_w, as it builds the station roster; db/pub/load_build_record.py no longer writes the table.
--
-- What it does, extending what migrate_pub_202612212000 to 202612222000 created (no second role, no second function):
--   * INSERT on pub.area, and UPDATE of the columns the model writes (name_en, name_ja, north_south): no DELETE, and no UPDATE of run_id or utility;
--   * the trigger area_build_refuses_sealed_run on pub.area, BEFORE INSERT OR UPDATE, on the existing function
--     metadata.key_number_build_refuses_sealed_run(), which is not replaced: pub_build_w never changes a sealed run, and never inserts into a run
--     missing from metadata.build_info. Other writers are not affected.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants as pub_owner, the table's and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false); 2201: 2200 is the warehouse's (#1559).
-- No transaction control: Flyway runs it in one transaction with its history row. Renumbered before any release applied it; it may run twice.
-- Reversal (before any build relies on it): SET ROLE pub_owner;  DROP TRIGGER area_build_refuses_sealed_run ON pub.area;
--   REVOKE INSERT ON pub.area FROM pub_build_w;  REVOKE UPDATE (name_en, name_ja, north_south) ON pub.area FROM pub_build_w;  RESET ROLE;
--   the COMMENT ON ROLE of migrate_pub_202612222000 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, and the table, the function and the roster's grants exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612222201 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.area') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub.area does not exist (migrate_pub_002 has not been applied)';
  END IF;
  IF NOT has_table_privilege('pub_build_w', 'pub.area', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w may not read pub.area (migrate_pub_202612222000 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT and INSERT on pub.station, pub_internal.station_internal and pub.area and UPDATE of the columns the roster and area builds write; SELECT on metadata.build_info and metadata.build_definition. No password in the repository. migrate_pub_202612212000, 202612221200, 202612221500, 202612222000, 202612222201.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT INSERT ON pub.area TO pub_build_w;
GRANT UPDATE (name_en, name_ja, north_south) ON pub.area TO pub_build_w;

-- 2. the seal in the database, on the one function every table the build writes uses
CREATE OR REPLACE TRIGGER area_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.area
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and the five seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT (has_table_privilege('pub_build_w', 'pub.area', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.area', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub.station', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.station', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub_internal.station_internal', 'SELECT') AND has_table_privilege('pub_build_w', 'pub_internal.station_internal', 'INSERT')
          AND has_schema_privilege('pub_build_w', 'pub_internal', 'USAGE')
          AND has_table_privilege('pub_build_w', 'pub.product_copy', 'SELECT') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'INSERT')
          AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE') AND has_table_privilege('pub_build_w', 'pub.key_number', 'SELECT')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'INSERT') AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')
          AND has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT') AND has_table_privilege('pub_build_w', 'metadata.build_definition', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w lacks a privilege it should hold';
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
      ('pub.area', 'name_en'), ('pub.area', 'name_ja'), ('pub.area', 'north_south'),
      ('pub.station', 'utility'), ('pub.station', 'name'), ('pub.station', 'municipality'), ('pub.station', 'municipality_code'),
      ('pub.station', 'operating_capacity_mw'), ('pub.station', 'operating_capacity_source'), ('pub.station', 'rank_eligible_member'),
      ('pub.station', 'reverse_eligible'), ('pub.station', 'primary_kv'),
      ('pub_internal.station_internal', 'validation_tier'), ('pub_internal.station_internal', 'layer'), ('pub_internal.station_internal', 'series_basis'),
      ('pub_internal.station_internal', 'ineligible_reason'), ('pub_internal.station_internal', 'rank_eligible_strict'),
      ('pub_internal.station_internal', 'load_eligible'), ('pub_internal.station_internal', 'radius_km')) AS w(t, c)
   WHERE NOT has_column_privilege('pub_build_w', t, c, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w may not update a column the roster or area build writes (%)', bad;
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad FROM unnest(ARRAY['pub.area', 'pub.station', 'pub_internal.station_internal']) t, unnest(ARRAY['UPDATE', 'DELETE']) p
   WHERE has_table_privilege('pub_build_w', t, p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w may delete from, or update every column of, a merged table (%)', bad;
  END IF;
  SELECT string_agg(a.attname, ',') INTO bad FROM pg_attribute a
   WHERE a.attrelid = 'pub.area'::regclass AND a.attnum > 0 AND NOT a.attisdropped
     AND a.attname IN ('run_id', 'utility') AND has_column_privilege('pub_build_w', a.attrelid, a.attname, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w may update a key column of pub.area (%)', bad;
  END IF;
  SELECT string_agg(t, ',') INTO bad FROM unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = t::regclass AND NOT tgisinternal AND tgname = split_part(t, '.', 2) || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: the seal trigger is missing or disabled on %', bad;
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname || ':' || p, ',') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE n.nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario') AND c.relkind IN ('r', 'p', 'v', 'm')
     AND (has_table_privilege('pub_build_w', c.oid, p) OR (p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_build_w', c.oid, p)))
     AND (n.nspname || '.' || c.relname, p) NOT IN (('pub.key_number', 'SELECT'), ('pub.key_number', 'INSERT'), ('pub.key_number', 'DELETE'),
                                                   ('pub.product_copy', 'SELECT'), ('pub.product_copy', 'INSERT'), ('pub.product_copy', 'DELETE'),
                                                   ('pub.station', 'SELECT'), ('pub.station', 'INSERT'), ('pub.station', 'UPDATE'),
                                                   ('pub_internal.station_internal', 'SELECT'), ('pub_internal.station_internal', 'INSERT'),
                                                   ('pub_internal.station_internal', 'UPDATE'), ('pub.area', 'SELECT'), ('pub.area', 'INSERT'),
                                                   ('pub.area', 'UPDATE'), ('metadata.build_info', 'SELECT'), ('metadata.build_definition', 'SELECT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'pub_internal', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612222201: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
