-- migrate_pub_202612231301: the publication build writes the run's served headroom, pub.station_headroom, pub.headroom_load and pub.headroom_flags
-- (issue #1671, epic #1395, decision 0081 point 7)
--
-- Hand-written. dbt's target pub reads the run's base case headroom from the Iceberg table scenario.base_case_headroom
-- (dbt/models/pub_build/stg_pub__headroom.py) and merges it into pub.station_headroom (pub_station_headroom.sql) on run_id, station_key and kind,
-- into pub.headroom_load (pub_headroom_load.sql) on run_id and station_key, and into pub.headroom_flags (pub_headroom_flags.sql) on run_id,
-- station_key and kind, updating the value columns alone, for one unsealed publication run, logging in as pub_build_w. The map's scale and
-- gridlines are build definitions, which pub_build_w inserts already. The Operator's hand-run headroom loader is retired.
--
-- What it does, extending what migrate_pub_202612212000 to 202612230900 created (no second role, no second function):
--   * SELECT and INSERT on the three tables, UPDATE of their value columns: no UPDATE of a key column and no DELETE;
--   * the triggers station_headroom_build_refuses_sealed_run, headroom_load_build_refuses_sealed_run and headroom_flags_build_refuses_sealed_run,
--     BEFORE INSERT OR UPDATE, on the existing function metadata.key_number_build_refuses_sealed_run(), which is not replaced: pub_build_w never
--     writes into a sealed run, nor inserts into a run missing from metadata.build_info. The run's removal stays with
--     db/pub/load_build_record.py --rollback, as the table owner's.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants as pub_owner, the tables' and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row. It may run twice.
-- Reversal (before any build relies on it): SET ROLE pub_owner;  DROP TRIGGER station_headroom_build_refuses_sealed_run ON pub.station_headroom;
--   DROP TRIGGER headroom_load_build_refuses_sealed_run ON pub.headroom_load;  DROP TRIGGER headroom_flags_build_refuses_sealed_run ON pub.headroom_flags;
--   REVOKE UPDATE ON pub.station_headroom, pub.headroom_load, pub.headroom_flags FROM pub_build_w;
--   REVOKE SELECT, INSERT ON pub.station_headroom, pub.headroom_load, pub.headroom_flags FROM pub_build_w;
--   RESET ROLE;  the COMMENT ON ROLE of migrate_pub_202612230900 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the tables exist, and the series' grants exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612231301 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.station_headroom') IS NULL OR to_regclass('pub.headroom_load') IS NULL OR to_regclass('pub.headroom_flags') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub.station_headroom, pub.headroom_load or pub.headroom_flags does not exist';
  END IF;
  IF NOT has_table_privilege('pub_build_w', 'pub.station_mean', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w may not insert into pub.station_mean (migrate_pub_202612230900 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT and INSERT on pub.station, pub_internal.station_internal, pub.area, pub.station_series, pub.station_mean, pub.station_typical, pub.service_area, pub.frames, pub.station_rank, pub_internal.station_rank_strict, pub.finding, pub_internal.finding, pub.lens_unit, pub.lens_frame, pub.station_headroom, pub.headroom_load and pub.headroom_flags and UPDATE of the columns the roster, area, series, typical-day, service-area, frame, rank, finding, lens and headroom builds write; SELECT and INSERT on metadata.build_definition; SELECT on metadata.build_info. No password in the repository. migrate_pub_202612212000, 202612221200, 202612221500, 202612222000, 202612222201, 202612222300, 202612230100, 202612230300, 202612230400, 202612230500, 202612230600, 202612230800, 202612230900, 202612231301.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT SELECT, INSERT ON pub.station_headroom, pub.headroom_load, pub.headroom_flags TO pub_build_w;
GRANT UPDATE (operating_capacity_mw, operating_capacity_source, reached90, exceeds_capacity, long_feeder_likely, median, hours_above, lowest_hour,
              lowest_value, duration_curve, member_reason, as_of, claim_id) ON pub.station_headroom TO pub_build_w;
GRANT UPDATE (operating_capacity_mw, operating_capacity_source, reached90, exceeds_capacity, long_feeder_likely, median, hours_above, lowest_hour,
              lowest_value, duration_curve, as_of, claim_id) ON pub.headroom_load TO pub_build_w;
GRANT UPDATE (basis, reason) ON pub.headroom_flags TO pub_build_w;

-- 2. the seal in the database, on the one function every table the build writes uses
CREATE OR REPLACE TRIGGER station_headroom_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.station_headroom
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();
CREATE OR REPLACE TRIGGER headroom_load_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.headroom_load
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();
CREATE OR REPLACE TRIGGER headroom_flags_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.headroom_flags
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and the twenty seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.station_headroom', 'pub.headroom_load', 'pub.headroom_flags',
                      'pub.station_series', 'pub.station_mean', 'pub.lens_unit', 'pub.lens_frame', 'pub.finding', 'pub_internal.finding',
                      'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.frames', 'pub.service_area', 'pub.station_typical', 'pub.area', 'pub.station', 'pub_internal.station_internal',
                      'pub.product_copy', 'pub.key_number', 'metadata.build_definition']) t,
         unnest(ARRAY['SELECT', 'INSERT']) p
   WHERE NOT has_table_privilege('pub_build_w', t, p);
  IF bad IS NOT NULL OR NOT (has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT')
          AND has_schema_privilege('pub_build_w', 'pub_internal', 'USAGE') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')) THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w lacks a privilege it should hold (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
      ('pub.station_headroom', 'operating_capacity_mw'), ('pub.station_headroom', 'operating_capacity_source'), ('pub.station_headroom', 'reached90'),
      ('pub.station_headroom', 'exceeds_capacity'), ('pub.station_headroom', 'long_feeder_likely'), ('pub.station_headroom', 'median'),
      ('pub.station_headroom', 'hours_above'), ('pub.station_headroom', 'lowest_hour'), ('pub.station_headroom', 'lowest_value'),
      ('pub.station_headroom', 'duration_curve'), ('pub.station_headroom', 'member_reason'), ('pub.station_headroom', 'as_of'), ('pub.station_headroom', 'claim_id'),
      ('pub.headroom_load', 'operating_capacity_mw'), ('pub.headroom_load', 'operating_capacity_source'), ('pub.headroom_load', 'reached90'),
      ('pub.headroom_load', 'exceeds_capacity'), ('pub.headroom_load', 'long_feeder_likely'), ('pub.headroom_load', 'median'),
      ('pub.headroom_load', 'hours_above'), ('pub.headroom_load', 'lowest_hour'), ('pub.headroom_load', 'lowest_value'),
      ('pub.headroom_load', 'duration_curve'), ('pub.headroom_load', 'as_of'), ('pub.headroom_load', 'claim_id'),
      ('pub.headroom_flags', 'basis'), ('pub.headroom_flags', 'reason'),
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
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w may not update a column the roster, area, series, typical-day, service-area, frame, rank, finding, lens or headroom build writes (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
      ('pub.station_headroom', 'run_id'), ('pub.station_headroom', 'station_key'), ('pub.station_headroom', 'kind'),
      ('pub.headroom_load', 'run_id'), ('pub.headroom_load', 'station_key'),
      ('pub.headroom_flags', 'run_id'), ('pub.headroom_flags', 'station_key'), ('pub.headroom_flags', 'kind')) AS k(t, c)
   WHERE has_column_privilege('pub_build_w', t, c, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w may update a key column of the headroom (%)', bad;
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.area', 'pub.station', 'pub_internal.station_internal', 'metadata.build_definition', 'pub.station_series', 'pub.station_mean',
                      'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.finding', 'pub_internal.finding',
                      'pub.lens_unit', 'pub.lens_frame', 'pub.station_headroom', 'pub.headroom_load', 'pub.headroom_flags']) t,
         unnest(ARRAY['UPDATE', 'DELETE']) p
   WHERE has_table_privilege('pub_build_w', t, p) OR (p = 'UPDATE' AND t = 'metadata.build_definition' AND has_any_column_privilege('pub_build_w', t, p));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w may delete from, or update, a table it merges into or reads (%)', bad;
  END IF;
  SELECT string_agg(t, ',') INTO bad
    FROM unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition',
                      'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict', 'pub.finding',
                      'pub_internal.finding', 'pub.lens_unit', 'pub.lens_frame', 'pub.station_series', 'pub.station_mean',
                      'pub.station_headroom', 'pub.headroom_load', 'pub.headroom_flags']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = t::regclass AND NOT tgisinternal AND tgname = split_part(t, '.', 2) || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: the seal trigger is missing or disabled on %', bad;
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
                                                   ('pub.lens_frame', 'SELECT'), ('pub.lens_frame', 'INSERT'), ('pub.lens_frame', 'UPDATE'),
                                                   ('pub.station_headroom', 'SELECT'), ('pub.station_headroom', 'INSERT'), ('pub.station_headroom', 'UPDATE'),
                                                   ('pub.headroom_load', 'SELECT'), ('pub.headroom_load', 'INSERT'), ('pub.headroom_load', 'UPDATE'),
                                                   ('pub.headroom_flags', 'SELECT'), ('pub.headroom_flags', 'INSERT'), ('pub.headroom_flags', 'UPDATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'pub_internal', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231301: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
