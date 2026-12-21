-- migrate_pub_202612211300: the roster carries each station's long-feeder radius, and the scenario runner reads the headroom's inputs (issue #1372; #1305 dependency 3)
--
-- Hand-written. The headroom's long-feeder flag (radius_km >= the build definition long_feeder_radius_km) needs each register station's equivalent territory radius.
-- It reached db/pub/load_headroom.py only as a file of its own Operator read; it now comes from the roster's own read (db/pub/station_roster_input.sql), and
-- db/pub/load_station_roster.py writes it into pub_internal.station_internal.radius_km with the rest of the station's internal facts. Decision 0081 point 7
-- merges the headroom into the scenario job (pddt_scenarios, as pub_scenario_runner), so the runner gains read access to what the headroom plan reads:
-- USAGE on pub_internal, SELECT on the columns run_id, station_key, load_eligible, layer, series_basis, ineligible_reason and radius_km of
-- pub_internal.station_internal, and SELECT on metadata.build_definition (the threshold, the flagged count and the claim). Nothing else: no validation_tier
-- and no rank_eligible_strict, which tell validated stations apart and which the headroom plan does not read.
-- Rows already in the table, the sealed runs among them, keep NULL: the column has no default and nothing here writes a row. A roster loaded before this
-- migration is loaded again before its headroom. Adding a column changes the text of every row (`t::text`), so a fingerprint of the table taken before this
-- migration (db/pub/hash_fill1.py) does not match one taken after it with the same values: take the before and the after snapshot of a reopening on the
-- same side of this migration.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change and the grants are made as pub_owner, the tables' owner.
--
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any roster is loaded with the radius): REVOKE SELECT ON metadata.build_definition FROM pub_scenario_runner;
--   REVOKE SELECT (run_id, station_key, load_eligible, layer, series_basis, ineligible_reason, radius_km) ON pub_internal.station_internal FROM pub_scenario_runner;
--   REVOKE USAGE ON SCHEMA pub_internal FROM pub_scenario_runner;  ALTER TABLE pub_internal.station_internal DROP COLUMN radius_km;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612181611, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612211300 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_runner') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: the role pub_scenario_runner does not exist (migrate_pub_202612152230 has not been applied)';
  END IF;
  IF to_regclass('pub_internal.station_internal') IS NULL OR to_regclass('metadata.build_definition') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_internal.station_internal or metadata.build_definition does not exist';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'pub_internal' AND table_name = 'station_internal' AND column_name = 'radius_km') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_internal.station_internal already has a radius_km column';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the column: the equivalent territory radius in km, sqrt(inhabited 1 km meshes / pi); null for a roster loaded before this migration
ALTER TABLE pub_internal.station_internal ADD COLUMN radius_km double precision CHECK (radius_km IS NULL OR radius_km >= 0);
COMMENT ON COLUMN pub_internal.station_internal.radius_km IS 'Equivalent territory radius in km, sqrt(inhabited 1 km meshes / pi) (db/pub/station_roster_input.sql); null for a roster loaded before migrate_pub_202612211300.';

-- 2. the grants: what the headroom plan reads, nothing else
GRANT USAGE ON SCHEMA pub_internal TO pub_scenario_runner;
GRANT SELECT (run_id, station_key, load_eligible, layer, series_basis, ineligible_reason, radius_km) ON pub_internal.station_internal TO pub_scenario_runner;
GRANT SELECT ON metadata.build_definition TO pub_scenario_runner;

RESET ROLE;

-- 3. closing assertions: the privileges are read back, and nothing more
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'pub_internal' AND table_name = 'station_internal' AND column_name = 'radius_km'
                 AND data_type = 'double precision') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_internal.station_internal has no double precision radius_km';
  END IF;
  -- the tables of pub and metadata the runner may reach: the base case's three and the build definitions, and only SELECT on them
  SELECT string_agg(n.nspname || '.' || c.relname, ',' ORDER BY n.nspname, c.relname) INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname IN ('pub', 'metadata', 'pub_internal') AND c.relkind IN ('r', 'v', 'm', 'p')
     AND (has_table_privilege('pub_scenario_runner', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
          OR has_any_column_privilege('pub_scenario_runner', c.oid, 'SELECT,INSERT,UPDATE,REFERENCES'));
  IF bad IS DISTINCT FROM 'metadata.build_definition,metadata.build_info,pub.station,pub.station_series,pub_internal.station_internal' THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_scenario_runner may reach (%), not exactly the base case, the build definitions and the roster''s internal row', coalesce(bad, 'none');
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.station', 'pub.station_series', 'metadata.build_info', 'metadata.build_definition', 'pub_internal.station_internal']) t,
         unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_scenario_runner', t, p) OR (p IN ('INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_scenario_runner', t, p));
  IF bad IS NOT NULL OR has_schema_privilege('pub_scenario_runner', 'pub', 'CREATE') OR has_schema_privilege('pub_scenario_runner', 'metadata', 'CREATE')
     OR has_schema_privilege('pub_scenario_runner', 'pub_internal', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_scenario_runner holds more than SELECT on a table it reads (%)', coalesce(bad, 'CREATE on a schema');
  END IF;
  -- pub_internal.station_internal: exactly the seven columns, by column privilege, never the table; validation_tier and rank_eligible_strict are not granted
  SELECT string_agg(a.attname, ',' ORDER BY a.attname) INTO bad
    FROM pg_attribute a
   WHERE a.attrelid = 'pub_internal.station_internal'::regclass AND a.attnum > 0 AND NOT a.attisdropped
     AND has_column_privilege('pub_scenario_runner', a.attrelid, a.attnum, 'SELECT');
  IF bad IS DISTINCT FROM 'ineligible_reason,layer,load_eligible,radius_km,run_id,series_basis,station_key'
     OR has_table_privilege('pub_scenario_runner', 'pub_internal.station_internal', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_scenario_runner may read the columns (%) of pub_internal.station_internal, not exactly the headroom plan''s seven', coalesce(bad, 'none');
  END IF;
  SELECT string_agg(c, ',') INTO bad FROM unnest(ARRAY['validation_tier', 'rank_eligible_strict']) c
   WHERE has_column_privilege('pub_scenario_runner', 'pub_internal.station_internal', c, 'SELECT,INSERT,UPDATE,REFERENCES');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_scenario_runner holds a privilege on % of pub_internal.station_internal', bad;
  END IF;
  IF NOT (has_schema_privilege('pub_scenario_runner', 'pub', 'USAGE') AND has_schema_privilege('pub_scenario_runner', 'metadata', 'USAGE')
          AND has_schema_privilege('pub_scenario_runner', 'pub_internal', 'USAGE')) OR has_schema_privilege('pub_scenario_runner', 'tenancy', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_pub_202612211300: pub_scenario_runner does not use exactly the schemas pub, metadata and pub_internal of the read models';
  END IF;
END $$;
