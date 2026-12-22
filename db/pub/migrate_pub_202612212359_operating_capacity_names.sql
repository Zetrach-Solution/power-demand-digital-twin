-- migrate_pub_202612212359: one name per concept, operating capacity: the three tables that hold it say operating_capacity_mw and operating_capacity_source (issue #1452; #1320)
--
-- Hand-written. pub.station, pub.station_headroom and pub.headroom_load held the operating capacity as capacity_mw and the register field it was read from as
-- capacity_source; dbt_prod.dim_substation names the concept operating_capacity_mw (decision 0082 point 7, the conformed name), and the published files
-- already say operating_capacity_mw. The tables' only readers (db/pub/load_station_roster.py, db/pub/load_headroom.py, dt/api/store.py and the scenario
-- runner's base case, packages/scenario-engine) move to the new names in the same change and ship in the same release bundle, so the columns are renamed in
-- one step: no expand and contract inside the database.
-- RENAME COLUMN changes the catalogue entry only: no row is rewritten. The CHECK of pub.station (capacity_mw > 0), the column grants and every dependant are
-- bound by the column's number, so they follow the rename. A sealed run's rows keep their values, and their fingerprint (db/pub/hash_fill1.py, `t::text`)
-- holds no column name, so it does not move.
-- Before anything is renamed the file asserts that no view and no routine depends on the six columns; there is none on main, so none is re-created here.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the rename is made as pub_owner, the tables' owner.
--
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (with the readers of the release before): SET ROLE pub_owner;
--   ALTER TABLE pub.station RENAME COLUMN operating_capacity_mw TO capacity_mw;  ALTER TABLE pub.station RENAME COLUMN operating_capacity_source TO capacity_source;
--   ALTER TABLE pub.station_headroom RENAME COLUMN operating_capacity_mw TO capacity_mw;  ALTER TABLE pub.station_headroom RENAME COLUMN operating_capacity_source TO capacity_source;
--   ALTER TABLE pub.headroom_load RENAME COLUMN operating_capacity_mw TO capacity_mw;  ALTER TABLE pub.headroom_load RENAME COLUMN operating_capacity_source TO capacity_source;
--   RESET ROLE;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the six columns exist under their old names, and nothing depends on them
DO $$
DECLARE
  bad text;
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612212359 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  SELECT string_agg(t || '.' || c, ',') INTO bad
    FROM unnest(ARRAY['station', 'station_headroom', 'headroom_load']) t, unnest(ARRAY['capacity_mw', 'capacity_source']) c
   WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'pub' AND table_name = t AND column_name = c);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: pub has no column % (the file has been applied, or migrate_pub_006 has not)', bad;
  END IF;
  SELECT string_agg(DISTINCT d.classid::regclass || ' ' || d.objid, ',') INTO bad
    FROM pg_depend d JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid
   WHERE d.refobjid IN ('pub.station'::regclass, 'pub.station_headroom'::regclass, 'pub.headroom_load'::regclass)
     AND a.attname IN ('capacity_mw', 'capacity_source') AND d.classid IN ('pg_rewrite'::regclass, 'pg_proc'::regclass);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: a view or routine depends on the capacity columns (%): re-create it in this file', bad;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ',') INTO bad
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
   WHERE n.nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'public') AND p.prosrc ~ '\mcapacity_(mw|source)\M';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: the routine(s) % name capacity_mw or capacity_source in their text: re-create them in this file', bad;
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the rename: the conformed name of dbt_prod.dim_substation
ALTER TABLE pub.station RENAME COLUMN capacity_mw TO operating_capacity_mw;
ALTER TABLE pub.station RENAME COLUMN capacity_source TO operating_capacity_source;
ALTER TABLE pub.station_headroom RENAME COLUMN capacity_mw TO operating_capacity_mw;
ALTER TABLE pub.station_headroom RENAME COLUMN capacity_source TO operating_capacity_source;
ALTER TABLE pub.headroom_load RENAME COLUMN capacity_mw TO operating_capacity_mw;
ALTER TABLE pub.headroom_load RENAME COLUMN capacity_source TO operating_capacity_source;

RESET ROLE;

-- 2. closing assertions: the six columns are there under the new names only, with their types, and pub.station's CHECK came with its column
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(t || '.' || c, ',') INTO bad
    FROM unnest(ARRAY['station', 'station_headroom', 'headroom_load']) t,
         unnest(ARRAY['operating_capacity_mw', 'operating_capacity_source']) c
   WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'pub' AND table_name = t AND column_name = c
                      AND data_type = CASE c WHEN 'operating_capacity_mw' THEN 'real' ELSE 'text' END);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: pub has no column % of its type after the rename', bad;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'pub' AND table_name IN ('station', 'station_headroom', 'headroom_load')
              AND column_name IN ('capacity_mw', 'capacity_source')) THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: pub still has a column capacity_mw or capacity_source';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'pub.station'::regclass AND contype = 'c'
                  AND pg_get_constraintdef(oid) LIKE '%operating_capacity_mw > %') THEN
    RAISE EXCEPTION 'migrate_pub_202612212359: the CHECK of pub.station does not name operating_capacity_mw';
  END IF;
END $$;
