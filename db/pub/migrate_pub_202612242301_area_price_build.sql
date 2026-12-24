-- migrate_pub_202612242301: the publication database serves JEPX's area prices of a run's fiscal year, pub.area_price (#2082)
--
-- Hand-written. dbt's target pub reads the export of db/pub/area_price_input.sql (the warehouse's public_data.jepx_spot, read through
-- db/migrate_202612242300), keeps the run's fiscal year, maps each JEPX price area to its utility (dt/publish/price_areas.py) and replaces the run's rows
-- (pub_area_price.sql, delete+insert on run_id) for one unsealed publication run, logging in as pub_build_w.
--
-- What it does, extending what migrate_pub_202612212000 to 202612232330 created (no second role, no second function):
--   * creates pub.area_price: one row per run, utility and 30-minute slot of the build's fiscal year, the price as JEPX publishes it. Okinawa has no
--     JEPX area and the system price is no area's, so neither can be a row;
--   * SELECT, INSERT and DELETE on it for pub_build_w, and the trigger area_price_build_refuses_sealed_run, BEFORE INSERT OR DELETE, on the existing
--     function metadata.key_number_build_refuses_sealed_run(), which is not replaced: pub_build_w never writes into a sealed run, nor inserts into a run
--     missing from metadata.build_info;
--   * SELECT for pub_scenario_runner, the scenario DAG, and for the two API roles, which read every table of pub (db/pub/grants.yml, "pub.*"); no
--     other privilege for any of them;
--   * its row in pgdt_pub's catalogue, metadata.table_catalog (C28), crediting the source as JEPX's terms ask.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates and grants as pub_owner, the tables' and the function's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row.
-- Reversal (before any build relies on it): SET ROLE pub_owner;  DROP TABLE pub.area_price;  RESET ROLE;
--   DELETE FROM metadata.table_catalog WHERE schema_name = 'pub' AND table_name = 'area_price';  the COMMENT ON ROLE of migrate_pub_202612232330 again;
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the seal function exists, the table does not, and the build record's grants exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612242301 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regprocedure('metadata.key_number_build_refuses_sealed_run()') IS NULL OR to_regclass('metadata.table_catalog') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: the seal function or metadata.table_catalog does not exist';
  END IF;
  IF to_regclass('pub.area_price') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: pub.area_price already exists';
  END IF;
  IF NOT has_table_privilege('pub_build_w', 'metadata.build_info', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: pub_build_w may not insert into metadata.build_info (migrate_pub_202612232330 has not been applied)';
  END IF;
END $$;

COMMENT ON ROLE pub_build_w IS
  'dbt target pub (dbt/models/pub_build/): SELECT, INSERT and DELETE on pub.key_number, pub.product_copy and pub.area_price; SELECT and INSERT on pub.station, pub_internal.station_internal, pub.area, pub.station_series, pub.station_mean, pub.station_typical, pub.service_area, pub.frames, pub.station_rank, pub_internal.station_rank_strict, pub.finding, pub_internal.finding, pub.lens_unit, pub.lens_frame, pub.station_headroom, pub.headroom_load and pub.headroom_flags and UPDATE of the columns the roster, area, series, typical-day, service-area, frame, rank, finding, lens and headroom builds write; SELECT and INSERT on metadata.build_definition and metadata.build_info. No password in the repository. migrate_pub_202612212000, 202612221200, 202612221500, 202612222000, 202612222201, 202612222300, 202612230100, 202612230300, 202612230400, 202612230500, 202612230600, 202612230800, 202612230900, 202612231301, 202612232330, 202612242301.';

SET ROLE pub_owner;

-- 1. the table: the dbt model's contract (dbt/models/pub_build/pub_build.yml, pub_area_price) is these six columns in this order
CREATE TABLE pub.area_price (
  run_id             text          NOT NULL,
  utility            text          NOT NULL CHECK (utility <> 'OKINAWA'),        -- the utility area the JEPX price area serves (dt/publish/price_areas.py)
  price_area         text          NOT NULL CHECK (price_area <> 'system'),      -- JEPX's own name of the area, as public_data.jepx_spot holds it
  delivery_date      date          NOT NULL,
  slot               smallint      NOT NULL CHECK (slot BETWEEN 1 AND 48),      -- 30-minute slot of the delivery date in JST; slot 1 is 00:00-00:30
  price_yen_per_kwh  numeric(12,4) NOT NULL CHECK (price_yen_per_kwh > 0),      -- as JEPX publishes it; a market observation, not a grid quantity
  PRIMARY KEY (run_id, utility, delivery_date, slot)
);
COMMENT ON TABLE pub.area_price IS 'JEPX day-ahead area prices of a run''s fiscal year, per utility and 30-minute slot, as published. Source: Japan Electric Power Exchange (JEPX)';

-- 2. the grants, nothing else
GRANT SELECT, INSERT, DELETE ON pub.area_price TO pub_build_w;
GRANT SELECT ON pub.area_price TO pub_scenario_runner, pub_api_ro, pub_api_internal;

-- 3. the seal in the database, on the one function every table the build writes uses
CREATE OR REPLACE TRIGGER area_price_build_refuses_sealed_run BEFORE INSERT OR DELETE ON pub.area_price
  FOR EACH ROW WHEN (current_user = 'pub_build_w') EXECUTE FUNCTION metadata.key_number_build_refuses_sealed_run();

RESET ROLE;

INSERT INTO metadata.table_catalog (schema_name, table_name, description, sensitivity, source)
VALUES ('pub', 'area_price', 'member-safe read model: JEPX day-ahead area prices of a run''s fiscal year per utility and 30-minute slot, as published; no Okinawa row and no system price. Source: Japan Electric Power Exchange (JEPX), https://www.jepx.jp/', 'public', 'migrate_pub_202612242301');

-- 4. closing assertions: each role's exact privileges on the table are read back, the seal trigger is in place and enabled, and the row is catalogued
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(r || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r', 'pub_scenario_w', 'pub_scenario_runner', 'pub_retention', 'pub_build_w']) r,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE (has_table_privilege(r, 'pub.area_price', p) OR (p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege(r, 'pub.area_price', p)))
         IS DISTINCT FROM ((r = 'pub_build_w' AND p IN ('SELECT', 'INSERT', 'DELETE'))
                           OR (r IN ('pub_scenario_runner', 'pub_api_ro', 'pub_api_internal') AND p = 'SELECT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: a role holds a privilege on pub.area_price it should not, or lacks one it should (%)', bad;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'pub.area_price'::regclass AND NOT tgisinternal AND tgname = 'area_price_build_refuses_sealed_run'
                 AND tgenabled = 'O' AND tgfoid = 'metadata.key_number_build_refuses_sealed_run()'::regprocedure) THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: the seal trigger is missing or disabled on pub.area_price';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'pub' AND table_name = 'area_price' AND sensitivity = 'public'
                 AND description LIKE '%Source: Japan Electric Power Exchange (JEPX)%') THEN
    RAISE EXCEPTION 'migrate_pub_202612242301: pub.area_price has no catalogue row crediting JEPX';
  END IF;
END $$;
