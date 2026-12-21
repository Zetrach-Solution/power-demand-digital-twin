-- migrate_pub_202612211600: the served KPIs of a scenario run (decision 0081 points 2, 5.3 and 6; issue #1400, epic #1123)
--
-- Hand-written. The DAG scenario_run writes each station's KPIs to the Iceberg table scenario.scenario_result_kpi (pddt_scenarios.lake). This table is
-- their governed projection in the publication database, the serving layer of the lakehouse: the dbt model models/scenario/scenario_result_kpi.sql, on
-- the target `lake` (dbt-duckdb, the Iceberg catalogue attached read-only and pgdt_pub as the target), appends one run's rows, logging in as
-- pub_scenario_runner. A member reads them as pub_scenario_w, the API's role, with the organisation set for the transaction.
--
-- What it creates:
--   * the table scenario.scenario_result_kpi: one row per (run, station, KPI). run_id references the run's row; scenario_version is the run's spec hash
--     (the Iceberg table's version column), never read without it;
--   * row-level security, ENABLE and FORCE, with the organisation taken from the run's row:
--       - pub_scenario_w reads the rows of a run of the transaction's organisation (pddt.organisation) that has succeeded, and nothing else
--         (decision 0081 point 5.3: a result is read when the run succeeds). A missing setting is NULL and matches no run: the read fails closed;
--       - pub_scenario_runner reads every row (dbt's incremental build checks what the run already holds) and appends rows only for a run that is
--         running and whose spec hash is the row's scenario_version: a finished run's results cannot be added to, and a row cannot name another version;
--       - FORCE applies the policies to the owner as well, which has none: pub_owner reads and writes no row;
--   * the grants: SELECT to pub_scenario_w; SELECT and INSERT to pub_scenario_runner. No UPDATE, DELETE or TRUNCATE for anyone: the table is append-only.
-- No new role. The table is classified in metadata.table_catalog as internal (lab) operational data, left out of the snapshot
-- (db/pub/make_snapshot.py EXCLUDED_DATA).
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the table, the policies and the grants are made as pub_owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any row is relied on): DROP TABLE scenario.scenario_result_kpi;
--   DELETE FROM metadata.table_catalog WHERE schema_name = 'scenario' AND table_name = 'scenario_result_kpi';  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612152230, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612211600 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: scenario.scenario_run does not exist (migrate_pub_202612152201 has not been applied)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_runner') OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_w') THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: the role pub_scenario_w or pub_scenario_runner does not exist (migrate_pub_202612152230 has not been applied)';
  END IF;
  IF to_regclass('scenario.scenario_result_kpi') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: scenario.scenario_result_kpi already exists';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the table
CREATE TABLE scenario.scenario_result_kpi (
  run_id            uuid NOT NULL REFERENCES scenario.scenario_run (run_id),          -- the run's row; its organisation decides who reads
  scenario_version  text NOT NULL CHECK (scenario_version ~ '^[0-9a-f]{64}$'),         -- the run's spec_hash: the Iceberg table's version column
  station_id        text NOT NULL CHECK (length(station_id) BETWEEN 1 AND 255),
  kpi               text NOT NULL CHECK (length(kpi) BETWEEN 1 AND 255),             -- the KPI's name, as its modification type documents it
  value             double precision NOT NULL,
  PRIMARY KEY (run_id, station_id, kpi)
);
COMMENT ON TABLE scenario.scenario_result_kpi IS 'each station''s KPIs of a scenario run, a screening delta served from the Iceberg table of the same name (dbt target lake); a member reads only its organisation''s succeeded runs (row-level security on the run''s row)';

-- 2. row-level security: the organisation comes from the run's row
ALTER TABLE scenario.scenario_result_kpi ENABLE ROW LEVEL SECURITY;
ALTER TABLE scenario.scenario_result_kpi FORCE ROW LEVEL SECURITY;
CREATE POLICY scenario_result_kpi_read_own ON scenario.scenario_result_kpi FOR SELECT TO pub_scenario_w
  USING (EXISTS (SELECT 1 FROM scenario.scenario_run r WHERE r.run_id = scenario_result_kpi.run_id
                   AND r.organisation = current_setting('pddt.organisation', true) AND r.status = 'succeeded'));
CREATE POLICY scenario_result_kpi_runner_read ON scenario.scenario_result_kpi FOR SELECT TO pub_scenario_runner
  USING (true);
CREATE POLICY scenario_result_kpi_runner_serve ON scenario.scenario_result_kpi FOR INSERT TO pub_scenario_runner
  WITH CHECK (EXISTS (SELECT 1 FROM scenario.scenario_run r WHERE r.run_id = scenario_result_kpi.run_id
                        AND r.spec_hash = scenario_result_kpi.scenario_version AND r.status = 'running'));

-- 3. the grants: SELECT to the API's role, SELECT and INSERT to the runner, nothing else
GRANT SELECT ON scenario.scenario_result_kpi TO pub_scenario_w;
GRANT SELECT, INSERT ON scenario.scenario_result_kpi TO pub_scenario_runner;

INSERT INTO metadata.table_catalog (schema_name, table_name, description, sensitivity, source)
VALUES ('scenario', 'scenario_result_kpi', 'internal operational table: each station''s KPIs of a scenario run, served from the lake by dbt (target lake); one organisation''s succeeded runs per transaction (row-level security); left out of the snapshot', 'lab', 'migrate_pub_202612211600');

RESET ROLE;

-- 4. closing assertions: the privileges are read back
DO $$
DECLARE
  bad text;
  refused boolean := false;
BEGIN
  IF (SELECT array_agg(column_name::text ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_result_kpi')
       IS DISTINCT FROM ARRAY['run_id', 'scenario_version', 'station_id', 'kpi', 'value'] THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: scenario.scenario_result_kpi does not have the columns this migration defines';
  END IF;
  IF (SELECT relowner::regrole::text FROM pg_class WHERE oid = 'scenario.scenario_result_kpi'::regclass) <> 'pub_owner' THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: the table is not owned by pub_owner';
  END IF;
  IF NOT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = 'scenario.scenario_result_kpi'::regclass) THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: row-level security is not enabled and forced on scenario.scenario_result_kpi';
  END IF;
  IF (SELECT array_agg(policyname::text || ':' || cmd || ':' || array_to_string(roles, ',') ORDER BY policyname) FROM pg_policies WHERE schemaname = 'scenario' AND tablename = 'scenario_result_kpi')
       IS DISTINCT FROM ARRAY['scenario_result_kpi_read_own:SELECT:pub_scenario_w', 'scenario_result_kpi_runner_read:SELECT:pub_scenario_runner',
                              'scenario_result_kpi_runner_serve:INSERT:pub_scenario_runner'] THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: the policies of scenario.scenario_result_kpi are not the reader''s one and the runner''s two';
  END IF;
  IF NOT (has_table_privilege('pub_scenario_w', 'scenario.scenario_result_kpi', 'SELECT') AND has_table_privilege('pub_scenario_runner', 'scenario.scenario_result_kpi', 'SELECT')
          AND has_table_privilege('pub_scenario_runner', 'scenario.scenario_result_kpi', 'INSERT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: pub_scenario_w cannot read, or pub_scenario_runner cannot read and append';
  END IF;
  -- nothing else: the reader inserts nothing, nobody updates, deletes or truncates, and no column grant hides a privilege
  SELECT string_agg(r || ':' || p, ',') INTO bad
    FROM unnest(ARRAY['pub_scenario_w', 'pub_scenario_runner']) r, unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE (has_table_privilege(r, 'scenario.scenario_result_kpi', p) AND NOT (r = 'pub_scenario_runner' AND p = 'INSERT'))
      OR (p IN ('UPDATE', 'REFERENCES') AND has_any_column_privilege(r, 'scenario.scenario_result_kpi', p))
      OR (r = 'pub_scenario_w' AND p = 'INSERT' AND has_any_column_privilege(r, 'scenario.scenario_result_kpi', p));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: a scenario role holds more than it should on scenario.scenario_result_kpi (%)', bad;
  END IF;
  SELECT string_agg(r, ',') INTO bad FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r']) r
   WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r)
     AND has_any_column_privilege(r, 'scenario.scenario_result_kpi', 'SELECT,INSERT,UPDATE,REFERENCES');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: a read or log role holds a privilege on scenario.scenario_result_kpi (%)', bad;
  END IF;
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'scenario' AND table_name = 'scenario_result_kpi' AND sensitivity = 'lab' AND source = 'migrate_pub_202612211600') <> 1 THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: the catalogue row of scenario.scenario_result_kpi is not (scenario, lab) with this source';
  END IF;
  -- FORCE holds: the owner, which has no policy, cannot append a row (the probe goes with the sub-block's rollback; only row-level security's refusal counts)
  BEGIN
    SET LOCAL ROLE pub_owner;
    INSERT INTO scenario.scenario_result_kpi (run_id, scenario_version, station_id, kpi, value)
    VALUES (gen_random_uuid(), repeat('0', 64), 'probe', 'probe', 0);
    RAISE EXCEPTION 'probe-accepted';
  EXCEPTION
    WHEN insufficient_privilege THEN refused := (SQLERRM LIKE 'new row violates row-level security policy%');
    WHEN raise_exception THEN refused := false;
  END;
  RESET ROLE;
  IF NOT refused THEN
    RAISE EXCEPTION 'migrate_pub_202612211600: the table owner appended a row: row-level security is not forced';
  END IF;
END $$;
