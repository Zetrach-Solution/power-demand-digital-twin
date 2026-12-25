-- migrate_pub_202612251200: a member cancels a queued or running scenario run of their own (issue #2189, epic #1123; decision 0081 points 3, 5.3 and 6)
--
-- Hand-written, additive. A run sent by mistake holds one of its organisation's open-run slots and the DAG's one active run until it ends; the cancel
-- method of a long-running operation (Google AIP-151, an AIP-136 custom method: POST /v1/scenarios/runs/{run_id}:cancel) ends it. The cancel is one
-- more transition of the run's status, never a second status path. The runner's statements (pddt_scenarios.job) change only a row still queued or
-- running, so a cancelled row is never overwritten.
--
-- What it does:
--   * the status CHECK of scenario.scenario_run admits 'cancelled' beside queued, running, succeeded and failed; no row is written;
--   * a column-level UPDATE of status and updated_at to pub_scenario_w, under the existing policy scenario_run_rename_own (migrate_pub_202612231700):
--     the transaction's organisation's rows alone, before and after. No policy changes;
--   * the BEFORE UPDATE trigger scenario_run_writer_cancels_only, for pub_scenario_w alone: a status change by it other than queued or running to
--     cancelled is refused. The runner and the owner are not affected.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change is made as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any run is cancelled): DROP TRIGGER scenario_run_writer_cancels_only ON scenario.scenario_run;  DROP FUNCTION scenario.scenario_run_writer_cancels_only();
--   REVOKE UPDATE (status, updated_at) ON scenario.scenario_run FROM pub_scenario_w;  the status CHECK of migrate_pub_202612152201 again;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612231700, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612251200 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: scenario.scenario_run does not exist (migrate_pub_202612152201 has not been applied)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'scenario' AND tablename = 'scenario_run' AND policyname = 'scenario_run_rename_own') THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: the policy scenario_run_rename_own does not exist (migrate_pub_202612231700 has not been applied)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'scenario.scenario_run'::regclass AND conname = 'scenario_run_status_check'
                   AND pg_get_constraintdef(oid) NOT LIKE '%cancelled%') THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: scenario.scenario_run has no status CHECK of migrate_pub_202612152201, or it already admits cancelled';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the status: one more value, the end of a run its member cancelled
ALTER TABLE scenario.scenario_run DROP CONSTRAINT scenario_run_status_check,
  ADD CONSTRAINT scenario_run_status_check CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled'));

-- 2. the cancel: two columns, the transaction's organisation's rows (the policy scenario_run_rename_own)
GRANT UPDATE (status, updated_at) ON scenario.scenario_run TO pub_scenario_w;

-- 3. the transition: the write role only cancels, and only a run still queued or running
CREATE FUNCTION scenario.scenario_run_writer_cancels_only() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $f$
BEGIN
  IF NEW.status IS DISTINCT FROM OLD.status AND NOT (OLD.status IN ('queued', 'running') AND NEW.status = 'cancelled') THEN
    RAISE EXCEPTION 'scenario.scenario_run: % may change a run''s status only from queued or running to cancelled, not from % to %', current_user, OLD.status, NEW.status
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$f$;
COMMENT ON FUNCTION scenario.scenario_run_writer_cancels_only() IS 'Refuses a status change by pub_scenario_w other than queued or running to cancelled (#2189). migrate_pub_202612251200.';
CREATE TRIGGER scenario_run_writer_cancels_only BEFORE UPDATE ON scenario.scenario_run
  FOR EACH ROW WHEN (current_user = 'pub_scenario_w') EXECUTE FUNCTION scenario.scenario_run_writer_cancels_only();

RESET ROLE;

-- 4. closing assertions: the CHECK, the write role's column grant and the trigger are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'scenario.scenario_run'::regclass AND conname = 'scenario_run_status_check')
       IS DISTINCT FROM 'CHECK ((status = ANY (ARRAY[''queued''::text, ''running''::text, ''succeeded''::text, ''failed''::text, ''cancelled''::text])))' THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: the status CHECK of scenario.scenario_run does not admit exactly queued, running, succeeded, failed and cancelled';
  END IF;
  -- UPDATE of display_name, status and updated_at alone: no other column, no table-level UPDATE, no DELETE
  SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) INTO bad FROM information_schema.columns
   WHERE table_schema = 'scenario' AND table_name = 'scenario_run'
     AND has_column_privilege('pub_scenario_w', 'scenario.scenario_run', column_name::text, 'UPDATE');
  IF bad IS DISTINCT FROM 'display_name,status,updated_at'
     OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE') OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE') THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: pub_scenario_w may update (%), not exactly display_name, status and updated_at', coalesce(bad, 'none');
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = 'scenario.scenario_run'::regclass AND tgname = 'scenario_run_writer_cancels_only'
                   AND tgenabled = 'O' AND NOT tgisinternal AND tgfoid = 'scenario.scenario_run_writer_cancels_only()'::regprocedure
                   AND pg_get_triggerdef(oid) LIKE '%BEFORE UPDATE ON scenario.scenario_run FOR EACH ROW WHEN (%''pub_scenario_w''%') THEN
    RAISE EXCEPTION 'migrate_pub_202612251200: the trigger scenario_run_writer_cancels_only is not a BEFORE UPDATE row trigger of pub_scenario_w, enabled';
  END IF;
END $$;
