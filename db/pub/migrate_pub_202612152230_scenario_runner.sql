-- migrate_pub_202612152230: the scenario runner's role (decision 0081 point 3; issue #1176, the run DAG's first slice)
--
-- Hand-written. The Airflow DAG scenario_run runs the scenario runs members submitted (scenario.scenario_run, migrate_pub_202612152201): its
-- steps, pddt_scenarios.job, claim a queued row (status running, with the Airflow run's id), read its spec and finish it (succeeded or failed,
-- with the error). They log in as this role, through pddt_scenarios.job.PgRunStore, which refuses any other current_user.
--
-- What it creates:
--   * the login role pub_scenario_runner: CONNECT, USAGE on scenario, SELECT on scenario.scenario_run and UPDATE of four columns only:
--     status, updated_at, dag_run_id and error. It inserts and deletes nothing, and cannot change a run's spec, organisation or subject.
--     No password: the deployment sets one out of band, as for every login role;
--   * row-level security policies for it over every organisation, because it runs every member's runs: one for SELECT and one for UPDATE,
--     both USING (true), the UPDATE's WITH CHECK (true). The policies of pub_scenario_w, keyed on pddt.organisation, are left as they are.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates the role (CREATEROLE) and the rest as pub_owner.
-- pub_owner grants CONNECT to the new role, so it needs CONNECT WITH GRANT OPTION on the database, which db/flyway/handover_pub.sql gives
-- (migrate_pub_202612152201 needed it first; this file stops, naming it, when it is missing).
--
-- The version is the UTC-minute form of db/flyway/migrate.py, later than migrate_pub_202612152201's.
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any run relies on it): DROP POLICY scenario_run_runner_read ON scenario.scenario_run;  DROP POLICY scenario_run_runner_finish ON
--   scenario.scenario_run;  REVOKE ALL ON scenario.scenario_run FROM pub_scenario_runner;  REVOKE USAGE ON SCHEMA scenario FROM pub_scenario_runner;
--   REVOKE CONNECT ON DATABASE pgdt_pub FROM pub_scenario_runner;  DROP ROLE pub_scenario_runner;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612152201, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612152230 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: scenario.scenario_run does not exist (migrate_pub_202612152201 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'scenario' AND tablename = 'scenario_run' AND 'pub_scenario_runner' = ANY (roles)) THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: scenario.scenario_run already has a policy for pub_scenario_runner';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_owner cannot grant CONNECT; the database owner runs GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION first';
  END IF;
END $$;

-- 1. the runner role (no password: the deployment sets one). A role restored from a backup's roles.sql (db/pub/grants.yml) is kept as it is.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_runner') THEN
    CREATE ROLE pub_scenario_runner LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
COMMENT ON ROLE pub_scenario_runner IS
  'The DAG scenario_run (pddt_scenarios.job): SELECT on scenario.scenario_run and UPDATE of status, updated_at, dag_run_id and error, over every organisation''s runs. No password in the repository. migrate_pub_202612152230.';

SET ROLE pub_owner;

-- 2. row-level security: the runner runs every member's runs
CREATE POLICY scenario_run_runner_read ON scenario.scenario_run FOR SELECT TO pub_scenario_runner
  USING (true);
CREATE POLICY scenario_run_runner_finish ON scenario.scenario_run FOR UPDATE TO pub_scenario_runner
  USING (true) WITH CHECK (true);

-- 3. the grants: CONNECT, USAGE, SELECT, and UPDATE of the four columns of a run's progress, nothing else
GRANT CONNECT ON DATABASE pgdt_pub TO pub_scenario_runner;
GRANT USAGE ON SCHEMA scenario TO pub_scenario_runner;
GRANT SELECT ON scenario.scenario_run TO pub_scenario_runner;
GRANT UPDATE (status, updated_at, dag_run_id, error) ON scenario.scenario_run TO pub_scenario_runner;

RESET ROLE;

-- 4. closing assertions: the privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_runner' AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
                   AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_runner is not a plain login role (no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS)';
  END IF;
  IF NOT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = 'scenario.scenario_run'::regclass) THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: row-level security is no longer enabled and forced on scenario.scenario_run';
  END IF;
  IF (SELECT array_agg(policyname::text || ':' || cmd || ':' || array_to_string(roles, ',') ORDER BY policyname) FROM pg_policies WHERE schemaname = 'scenario' AND tablename = 'scenario_run')
       IS DISTINCT FROM ARRAY['scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w',
                              'scenario_run_runner_finish:UPDATE:pub_scenario_runner', 'scenario_run_runner_read:SELECT:pub_scenario_runner'] THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: the policies of scenario.scenario_run are not the writer''s two and the runner''s two';
  END IF;
  IF NOT (has_database_privilege('pub_scenario_runner', current_database(), 'CONNECT') AND has_schema_privilege('pub_scenario_runner', 'scenario', 'USAGE')
          AND has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_runner cannot connect, use the schema or read the runs';
  END IF;
  -- UPDATE of exactly the four columns of a run's progress
  SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) INTO bad FROM information_schema.columns
   WHERE table_schema = 'scenario' AND table_name = 'scenario_run'
     AND has_column_privilege('pub_scenario_runner', 'scenario.scenario_run', column_name::text, 'UPDATE');
  IF bad IS DISTINCT FROM 'dag_run_id,error,status,updated_at' THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_runner may update the columns (%), not exactly status, updated_at, dag_run_id and error', coalesce(bad, 'none');
  END IF;
  -- nothing else: no table-wide privilege but SELECT, no column grant but those, no CREATE, no schema of the read models
  SELECT string_agg(p, ',') INTO bad FROM unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', p);
  IF bad IS NOT NULL OR has_any_column_privilege('pub_scenario_runner', 'scenario.scenario_run', 'INSERT,REFERENCES')
     OR has_schema_privilege('pub_scenario_runner', 'scenario', 'CREATE') OR has_database_privilege('pub_scenario_runner', current_database(), 'CREATE,TEMPORARY') THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_runner holds more than SELECT and the column UPDATE on scenario.scenario_run (%)', coalesce(bad, 'a column, schema or database privilege');
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy']) s
   WHERE has_schema_privilege('pub_scenario_runner', s, 'USAGE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_runner may use a schema of the read models (%)', bad;
  END IF;
  -- and the API's write role is unchanged: it still neither updates nor deletes
  IF has_any_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE') OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE') THEN
    RAISE EXCEPTION 'migrate_pub_202612152230: pub_scenario_w may update or delete scenario runs';
  END IF;
END $$;
