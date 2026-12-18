-- migrate_pub_202612181611: the scenario runner reads its base case (decision 0081 points 1 and 4; issue #1269)
--
-- Hand-written. A scenario run's base case is the published build of the model version its plan step resolved:
-- pddt_scenarios.pub_source.PubBaseCaseSource finds the build in metadata.build_info (estimate_version = <model_name>.<version>) and reads the
-- station's hourly series from pub.station_series and its operating capacity from pub.station, as pub_scenario_runner, the role the run's
-- other steps already log in as (migrate_pub_202612152230).
--
-- What it grants: USAGE on the schemas pub and metadata, and SELECT on pub.station, pub.station_series and metadata.build_info. Nothing else:
-- no other table of either schema, nothing in pub_internal or tenancy, and no change to the runner's rights on scenario.scenario_run.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the grants are made as pub_owner, the tables' owner.
--
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any run relies on it): REVOKE SELECT ON pub.station, pub.station_series, metadata.build_info FROM pub_scenario_runner;
--   REVOKE USAGE ON SCHEMA pub, metadata FROM pub_scenario_runner;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612152230, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612181611 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_runner') THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: the role pub_scenario_runner does not exist (migrate_pub_202612152230 has not been applied)';
  END IF;
  IF to_regclass('pub.station') IS NULL OR to_regclass('pub.station_series') IS NULL OR to_regclass('metadata.build_info') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: pub.station, pub.station_series or metadata.build_info does not exist';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the grants: USAGE on the two schemas and SELECT on the three tables of a base case, nothing else
GRANT USAGE ON SCHEMA pub TO pub_scenario_runner;
GRANT USAGE ON SCHEMA metadata TO pub_scenario_runner;
GRANT SELECT ON pub.station TO pub_scenario_runner;
GRANT SELECT ON pub.station_series TO pub_scenario_runner;
GRANT SELECT ON metadata.build_info TO pub_scenario_runner;

RESET ROLE;

-- 2. closing assertions: the privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT (has_schema_privilege('pub_scenario_runner', 'pub', 'USAGE') AND has_schema_privilege('pub_scenario_runner', 'metadata', 'USAGE')
          AND has_table_privilege('pub_scenario_runner', 'pub.station', 'SELECT') AND has_table_privilege('pub_scenario_runner', 'pub.station_series', 'SELECT')
          AND has_table_privilege('pub_scenario_runner', 'metadata.build_info', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: pub_scenario_runner cannot read pub.station, pub.station_series or metadata.build_info';
  END IF;
  -- exactly those three tables of pub and metadata, and only SELECT on them
  SELECT string_agg(n.nspname || '.' || c.relname, ',' ORDER BY n.nspname, c.relname) INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname IN ('pub', 'metadata') AND c.relkind IN ('r', 'v', 'm', 'p')
     AND (has_table_privilege('pub_scenario_runner', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
          OR has_any_column_privilege('pub_scenario_runner', c.oid, 'SELECT,INSERT,UPDATE,REFERENCES'));
  IF bad IS DISTINCT FROM 'metadata.build_info,pub.station,pub.station_series' THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: pub_scenario_runner may reach (%), not exactly the three tables of a base case', coalesce(bad, 'none');
  END IF;
  SELECT string_agg(t || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub.station', 'pub.station_series', 'metadata.build_info']) t, unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_scenario_runner', t, p) OR (p IN ('INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('pub_scenario_runner', t, p));
  IF bad IS NOT NULL OR has_schema_privilege('pub_scenario_runner', 'pub', 'CREATE') OR has_schema_privilege('pub_scenario_runner', 'metadata', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: pub_scenario_runner holds more than SELECT on a table of a base case (%)', coalesce(bad, 'CREATE on a schema');
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub_internal', 'tenancy']) s
   WHERE has_schema_privilege('pub_scenario_runner', s, 'USAGE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612181611: pub_scenario_runner may use a schema it does not read (%)', bad;
  END IF;
END $$;
