-- migrate_pub_202612231800: a scenario run records the build its base case was read from (issue #1742, epic #1123; decision 0081 points 2, 5.3 and 6)
--
-- Hand-written, additive. A run is pinned to the input it read: the run DAG's plan step (pddt_scenarios.job.plan) records the
-- metadata.build_info.run_id of the published build its base case is read from. The API compares it with the newest sealed build, so a run
-- screened on an earlier build says so, its hours are not added to the new year, and a run of the same spec on the new build is not reused.
-- The build is not part of the spec, so spec_hash is untouched. The column is never served.
--
-- What it does:
--   * the column scenario.scenario_run.base_build, nullable text; null until plan records it, the state of every run already stored. No default,
--     no backfill and no row written;
--   * a column-level UPDATE of base_build to pub_scenario_runner. Its UPDATE policy scenario_run_runner_finish (migrate_pub_202612152230,
--     USING (true) WITH CHECK (true)) admits it; no policy changes.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change is made as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any build is relied on): REVOKE UPDATE (base_build) ON scenario.scenario_run FROM pub_scenario_runner;
--   ALTER TABLE scenario.scenario_run DROP COLUMN base_build;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612231700, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612231800 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231800: scenario.scenario_run does not exist (migrate_pub_202612152201 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND column_name = 'base_build') THEN
    RAISE EXCEPTION 'migrate_pub_202612231800: scenario.scenario_run already has the column base_build';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the column: the build the run's base case was read from, null until plan records it
ALTER TABLE scenario.scenario_run ADD COLUMN base_build text;
COMMENT ON COLUMN scenario.scenario_run.base_build IS 'The metadata.build_info.run_id the run''s base case was read from, recorded by the run DAG''s plan step; null before it, and for every run stored before this column. Never served. migrate_pub_202612231800.';

-- 2. the runner records it: one more column of its UPDATE
GRANT UPDATE (base_build) ON scenario.scenario_run TO pub_scenario_runner;

RESET ROLE;

-- 3. closing assertions: the column and the runner's privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT array_agg(column_name::text || ':' || data_type || ':' || is_nullable ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND ordinal_position > 12)
       IS DISTINCT FROM ARRAY['display_name:text:YES', 'base_build:text:YES'] THEN
    RAISE EXCEPTION 'migrate_pub_202612231800: scenario.scenario_run does not end in display_name and the nullable text column base_build';
  END IF;
  -- UPDATE of exactly the five columns of a run's progress and its build, no table-level UPDATE, no DELETE
  SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) INTO bad FROM information_schema.columns
   WHERE table_schema = 'scenario' AND table_name = 'scenario_run'
     AND has_column_privilege('pub_scenario_runner', 'scenario.scenario_run', column_name::text, 'UPDATE');
  IF bad IS DISTINCT FROM 'base_build,dag_run_id,error,status,updated_at'
     OR has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'UPDATE') OR has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'DELETE') THEN
    RAISE EXCEPTION 'migrate_pub_202612231800: pub_scenario_runner may update (%), not exactly base_build, dag_run_id, error, status and updated_at', coalesce(bad, 'none');
  END IF;
  -- and the API's write role still updates display_name alone
  IF has_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'base_build', 'UPDATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612231800: pub_scenario_w may update base_build';
  END IF;
END $$;
