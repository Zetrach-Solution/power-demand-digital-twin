-- migrate_pub_202612230500: the publication build writes the run's hourly ranks, pub.station_rank and pub_internal.station_rank_strict (issue #1598, epic #1395)
--
-- Hand-written. dbt's target pub builds the ranks of both sets from the run's served roster and series (dbt/models/pub_build/stg_pub__station_rank.py) and
-- merges them into pub.station_rank (pub_station_rank.sql) and pub_internal.station_rank_strict (pub_station_rank_strict.sql), on run_id and station_key,
-- updating rank, for one unsealed publication run, logging in as pub_build_w. The Operator's hand-run rank loader is retired.
--
-- What it does, extending what migrate_pub_202612212000 to 202612230400 created (no second role, no second function):
--   * SELECT and INSERT on both tables, and UPDATE of rank: no UPDATE of a key column and no DELETE;
--   * the triggers station_rank_build_refuses_sealed_run and station_rank_strict_build_refuses_sealed_run, BEFORE INSERT OR UPDATE, on the existing
--     function metadata.key_number_build_refuses_sealed_run(), which is not replaced: pub_build_w never writes into a sealed run, nor inserts into a run
--     missing from metadata.build_info. The run's removal stays with db/pub/load_station_series.py --rollback, as the table owner's.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which grants as pub_owner, the tables' and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row. It may run twice.
-- Reversal (before any build relies on it): SET ROLE pub_owner;  DROP TRIGGER station_rank_build_refuses_sealed_run ON pub.station_rank;
--   DROP TRIGGER station_rank_strict_build_refuses_sealed_run ON pub_internal.station_rank_strict;
--   REVOKE UPDATE (rank) ON pub.station_rank, pub_internal.station_rank_strict FROM pub_build_w;
--   REVOKE SELECT, INSERT ON pub.station_rank, pub_internal.station_rank_strict FROM pub_build_w;
--   RESET ROLE;  the COMMENT ON ROLE of migrate_pub_202612230400 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the tables exist, and the frames' grants exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612230500 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.station_rank') IS NULL OR to_regclass('pub_internal.station_rank_strict') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub.station_rank or pub_internal.station_rank_strict does not exist';
  END IF;
  IF NOT has_table_privilege('pub_build_w', 'pub.frames', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w may not insert into pub.frames (migrate_pub_202612230400 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number and pub.product_copy; SELECT and INSERT on pub.station, pub_internal.station_internal, pub.area, pub.station_typical, pub.service_area, pub.frames, pub.station_rank and pub_internal.station_rank_strict and UPDATE of the columns the roster, area, typical-day, service-area, frame and rank builds write; SELECT and INSERT on metadata.build_definition; SELECT on metadata.build_info and pub.station_series. No password in the repository. migrate_pub_202612212000, 202612221200, 202612221500, 202612222000, 202612222201, 202612222300, 202612230100, 202612230300, 202612230400, 202612230500.';

SET ROLE pub_owner;

-- 1. the grants, nothing else
GRANT SELECT, INSERT ON pub.station_rank, pub_internal.station_rank_strict TO pub_build_w;
GRANT UPDATE (rank) ON pub.station_rank, pub_internal.station_rank_strict TO pub_build_w;

-- 2. the seal in the database, on the one function every table the build writes uses
CREATE OR REPLACE TRIGGER station_rank_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub.station_rank
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();
CREATE OR REPLACE TRIGGER station_rank_strict_build_refuses_sealed_run BEFORE INSERT OR UPDATE ON pub_internal.station_rank_strict
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

-- 3. closing assertions: the role's exact holdings are read back, and the eleven seal triggers are in place and enabled
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.station_rank', 'pub_internal.station_rank_strict', 'pub.frames', 'pub.service_area', 'pub.station_typical', 'pub.area', 'pub.station',
                      'pub_internal.station_internal', 'pub.product_copy', 'pub.key_number', 'metadata.build_definition']) t,
         unnest(ARRAY['SELECT', 'INSERT']) p
   WHERE NOT has_table_privilege('pub_build_w', t, p);
  IF bad IS NOT NULL OR NOT (has_table_privilege('pub_build_w', 'pub.station_series', 'SELECT') AND has_table_privilege('pub_build_w', 'metadata.build_info', 'SELECT')
          AND has_schema_privilege('pub_build_w', 'pub_internal', 'USAGE') AND has_table_privilege('pub_build_w', 'pub.product_copy', 'DELETE')
          AND has_table_privilege('pub_build_w', 'pub.key_number', 'DELETE')) THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w lacks a privilege it should hold (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM (VALUES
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
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w may not update a column the roster, area, typical-day, service-area, frame or rank build writes (%)', bad;
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad FROM unnest(ARRAY['pub.station_rank', 'pub_internal.station_rank_strict']) t, unnest(ARRAY['run_id', 'station_key']) c
   WHERE has_column_privilege('pub_build_w', t, c, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w may update a key column of the ranks (%)', bad;
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.area', 'pub.station', 'pub_internal.station_internal', 'metadata.build_definition', 'pub.station_series', 'pub.station_typical',
                      'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict']) t,
         unnest(ARRAY['UPDATE', 'DELETE']) p
   WHERE has_table_privilege('pub_build_w', t, p) OR (p = 'UPDATE' AND t IN ('metadata.build_definition', 'pub.station_series') AND has_any_column_privilege('pub_build_w', t, p));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w may delete from, or update, a table it merges into or reads (%)', bad;
  END IF;
  SELECT string_agg(t, ',') INTO bad
    FROM unnest(ARRAY['pub.key_number', 'pub.product_copy', 'pub.station', 'pub_internal.station_internal', 'pub.area', 'metadata.build_definition',
                      'pub.station_typical', 'pub.service_area', 'pub.frames', 'pub.station_rank', 'pub_internal.station_rank_strict']) t
   WHERE NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = t::regclass AND NOT tgisinternal AND tgname = split_part(t, '.', 2) || '_build_refuses_sealed_run'
                     AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: the seal trigger is missing or disabled on %', bad;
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
                                                   ('pub.area', 'UPDATE'), ('pub.station_series', 'SELECT'), ('metadata.build_info', 'SELECT'),
                                                   ('metadata.build_definition', 'SELECT'), ('metadata.build_definition', 'INSERT'),
                                                   ('pub.station_typical', 'SELECT'), ('pub.station_typical', 'INSERT'), ('pub.station_typical', 'UPDATE'),
                                                   ('pub.service_area', 'SELECT'), ('pub.service_area', 'INSERT'), ('pub.service_area', 'UPDATE'),
                                                   ('pub.frames', 'SELECT'), ('pub.frames', 'INSERT'), ('pub.frames', 'UPDATE'),
                                                   ('pub.station_rank', 'SELECT'), ('pub.station_rank', 'INSERT'), ('pub.station_rank', 'UPDATE'),
                                                   ('pub_internal.station_rank_strict', 'SELECT'), ('pub_internal.station_rank_strict', 'INSERT'),
                                                   ('pub_internal.station_rank_strict', 'UPDATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w holds more than it should (%)', bad;
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy', 'scenario', 'public']) s
   WHERE has_schema_privilege('pub_build_w', s, 'CREATE') OR (s NOT IN ('pub', 'pub_internal', 'metadata') AND has_schema_privilege('pub_build_w', s, 'USAGE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612230500: pub_build_w may create in, or use, a schema it should not (%)', bad;
  END IF;
END $$;
