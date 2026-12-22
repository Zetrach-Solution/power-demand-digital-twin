-- migrate_pub_202612230900: the publication build writes the run's hourly series, pub.station_series and pub.station_mean (issue #1613, epic #1395)
--
-- Hand-written. dbt's target pub builds the run's series from its hourly export, each file verified against the export's manifest
-- (dbt/models/pub_build/stg_pub__station_series.py), and merges them into pub.station_series (pub_station_series.sql) on run_id and station_key,
-- updating net, gross and pv, and into pub.station_mean (pub_station_mean.sql) on the same key, updating mean_net_mw and mean_pv_mw, for one unsealed
-- publication run, logging in as pub_build_w. The Operator's hand-run series loader is retired.
--
-- What it does, extending what migrate_pub_202612212000 to 202612230800 created (no second role, no second function):
--   * SELECT and INSERT on both tables (pub_build_w held SELECT on pub.station_series already), UPDATE of net, gross and pv of pub.station_series and
--     of mean_net_mw and mean_pv_mw of pub.station_mean: no UPDATE of a key column and no DELETE;
--   * the triggers station_series_build_refuses_sealed_run and station_mean_build_refuses_sealed_run, BEFORE INSERT OR UPDATE, on the existing function
--     metadata.key_number_build_refuses_sealed_run(), which is not replaced: pub_build_w never writes into a sealed run, nor inserts into a run missing
--     from metadata.build_info. The run's removal stays with db/pub/load_build_record.py --rollback, as the table owner's.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants as pub_owner, the tables' and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row. It may run twice.
-- Reversal (before any build relies on it): SET ROLE pub_owner;  DROP TRIGGER station_series_build_refuses_sealed_run ON pub.station_series;
--   DROP TRIGGER station_mean_build_refuses_sealed_run ON pub.station_mean;
--   REVOKE UPDATE (net, gross, pv) ON pub.station_series FROM pub_build_w;
--   REVOKE UPDATE (mean_net_mw, mean_pv_mw) ON pub.station_mean FROM pub_build_w;
--   REVOKE INSERT ON pub.station_series FROM pub_build_w;  REVOKE SELECT, INSERT ON pub.station_mean FROM pub_build_w;
--   RESET ROLE;  the COMMENT ON ROLE of migrate_pub_202612230800 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the tables exist, and the lenses' grants exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612230900 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.station_series') IS NULL OR to_regclass('pub.station_mean') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub.station_series or pub.station_mean does not exist';
  END IF;
  IF NOT has_table_privilege('pub_build_w', 'pub.lens_unit', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w may not insert into pub.lens_unit (migrate_pub_202612230800 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT and INSERT on pub.station, pub_internal.station_internal, pub.area, pub.station_series, pub.station_mean, pub.station_typical, pub.service_area, pub.frames, pub.station_rank, pub_internal.station_rank_strict, pub.finding, pub_internal.finding, pub.lens_unit and pub.lens_frame and UPDATE of the columns the roster, area, series, typical-day, service-area, frame, rank, finding and lens builds write; SELECT and INSERT on metadata.build_definition; SELECT on metadata.build_info. No password in the repository. migrate_pub_202612212000, 202612221200, 202612221500, 202612222000, 202612222201, 202612222300, 202612230100, 202612230300, 202612230400, 202612230500, 202612230600, 202612230800, 202612230900.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT SELECT, INSERT ON pub.station_series, pub.station_mean TO pub_build_w;
GRANT UPDATE (net, gross, pv) ON pub.station_series TO pub_build_w;
GRANT UPDATE (mean_net_mw, mean_pv_mw) ON pub.station_mean TO pub_build_w;

-- 2. the seal in the database, on the one function every table the build writes uses
CREATE OR REPLACE TRIGGER station_series_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.station_series
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();
CREATE OR REPLACE TRIGGER station_mean_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.station_mean
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and the seventeen seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.station_series', 'pub.station_mean', 'pub.lens_unit', 'pub.lens_frame', 'pub.finding', 'pub_internal.finding',
                      'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.frames', 'pub.service_area', 'pub.station_typical', 'pub.area', 'pub.station', 'pub_internal.station_internal',
                      'pub.product_copy', 'pub.key_number', 'metadata.build_definition']) t,
         unnest(ARRAY['SELECT', 'INSERT']) p
   WHERE NOT has_table_privilege('pub_build_w', t, p);
  IF bad IS NOT NULL OR NOT (has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT')
          AND has_schema_privilege('pub_build_w', 'pub_internal', 'USAGE') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')) THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w lacks a privilege it should hold (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
      ('pub.station_series', 'net'), ('pub.station_series', 'gross'), ('pub.station_series', 'pv'),
      ('pub.station_mean', 'mean_net_mw'), ('pub.station_mean', 'mean_pv_mw'),
      ('pub.lens_unit', 'name_ja'), ('pub.lens_unit', 'parent'), ('pub.lens_unit', 'grain'), ('pub.lens_unit', 'coverage_demand'),
      ('pub.lens_unit', 'coverage_pv'), ('pub.lens_unit', 'centre_lon'), ('pub.lens_unit', 'centre_lat'), ('pub.lens_unit', 'geometry'),
      ('pub.lens_frame', 'frame'),
      ('pub.finding', 'body'), ('pub_internal.finding', 'body'),
      ('pub.station_rank', 'rank'), ('pub_internal.station_rank_strict', 'rank'),
      ('pub.frames', 'frame'), ('pub.frames', 'column_order'),
      ('pub.service_area', 'geometry'), ('pub.service_area', 'label_lon'), ('pub.service_area', 'label_lat'), ('pub.service_area', 'frame_col'),
      ('pub.station_typical', 'net'), ('pub.station_typical', 'gross'), ('pub.station_typical', 'pv'),
      ('pub.area', 'name_en'), ('pub.area', 'name_ja'), ('pub.area', 'north_south'),
      ('pub.station', 'utility'), ('pub.station', 'name'), ('pub.station', 'municipality'), ('pub.station', 'municipality_code'),
      ('pub.station', 'operating_capacity_mw'), ('pub.station', 'operating_capacity_source'), ('pub.station', 'rank_eligible_member'),
      ('pub.station', 'reverse_eligible'), ('pub.station', 'primary_kv'),
      ('pub_internal.station_internal', 'validation_tier'), ('pub_internal.station_internal', 'layer'), ('pub_internal.station_internal', 'series_basis'),
      ('pub_internal.station_internal', 'ineligible_reason'), ('pub_internal.station_internal', 'rank_eligible_strict'),
      ('pub_internal.station_internal', 'load_eligible'), ('pub_internal.station_internal', 'radius_km')) AS w(t, c)
   WHERE NOT has_column_privilege('pub_build_w', t, c, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w may not update a column the roster, area, series, typical-day, service-area, frame, rank, finding or lens build writes (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
      ('pub.station_series', 'run_id'), ('pub.station_series', 'station_key'), ('pub.station_mean', 'run_id'), ('pub.station_mean', 'station_key')) AS k(t, c)
   WHERE has_column_privilege('pub_build_w', t, c, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w may update a key column of the series or the means (%)', bad;
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.area', 'pub.station', 'pub_internal.station_internal', 'metadata.build_definition', 'pub.station_series', 'pub.station_mean',
                      'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.finding', 'pub_internal.finding',
                      'pub.lens_unit', 'pub.lens_frame']) t,
         unnest(ARRAY['UPDATE', 'DELETE']) p
   WHERE has_table_privilege('pub_build_w', t, p) OR (p = 'UPDATE' AND t = 'metadata.build_definition' AND has_any_column_privilege('pub_build_w', t, p));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w may delete from, or update, a table it merges into or reads (%)', bad;
  END IF;
  SELECT string_agg(t, ',') INTO bad
    FROM unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition',
                      'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.finding',
                      'pub_internal.finding', 'pub.lens_unit', 'pub.lens_frame', 'pub.station_series', 'pub.station_mean']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = t::regclass AND NOT tgisinternal AND tgname = split_part(t, '.', 2) || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: the seal trigger is missing or disabled on %', bad;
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
                                                   ('pub.area', 'UPDATE'), ('pub.station_series', 'SELECT'), ('pub.station_series', 'INSERT'),
                                                   ('pub.station_series', 'UPDATE'), ('pub.station_mean', 'SELECT'), ('pub.station_mean', 'INSERT'),
                                                   ('pub.station_mean', 'UPDATE'), ('metadata.build_info', 'SELECT'),
                                                   ('metadata.build_definition', 'SELECT'), ('metadata.build_definition', 'INSERT'),
                                                   ('pub.station_typical', 'SELECT'), ('pub.station_typical', 'INSERT'), ('pub.station_typical', 'UPDATE'),
                                                   ('pub.service_area', 'SELECT'), ('pub.service_area', 'INSERT'), ('pub.service_area', 'UPDATE'),
                                                   ('pub.frames', 'SELECT'), ('pub.frames', 'INSERT'), ('pub.frames', 'UPDATE'),
                                                   ('pub.station_rank', 'SELECT'), ('pub.station_rank', 'INSERT'), ('pub.station_rank', 'UPDATE'),
                                                   ('pub_internal.station_rank_strict', 'SELECT'), ('pub_internal.station_rank_strict', 'INSERT'),
                                                   ('pub_internal.station_rank_strict', 'UPDATE'),
                                                   ('pub.finding', 'SELECT'), ('pub.finding', 'INSERT'), ('pub.finding', 'UPDATE'),
                                                   ('pub_internal.finding', 'SELECT'), ('pub_internal.finding', 'INSERT'), ('pub_internal.finding', 'UPDATE'),
                                                   ('pub.lens_unit', 'SELECT'), ('pub.lens_unit', 'INSERT'), ('pub.lens_unit', 'UPDATE'),
                                                   ('pub.lens_frame', 'SELECT'), ('pub.lens_frame', 'INSERT'), ('pub.lens_frame', 'UPDATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'pub_internal', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230900: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
