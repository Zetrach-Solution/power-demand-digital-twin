-- migrate_pub_202612231700: a member names a scenario run of their own (issue #1727, epic #1123; decision 0081 points 5.3 and 6)
--
-- Hand-written, additive. A member screens several options at one substation and tells them apart by a name they give each run: the display name
-- of a saved study (Google AIP-148 display_name), set by a partial update (AIP-134, PATCH /v1/scenarios/runs/{run_id}). The name is not part of the
-- spec, so spec_hash and the deduplication within an organisation are untouched.
--
-- What it does:
--   * the column scenario.scenario_run.display_name, nullable text of 1 to 80 characters without a control character; null is a run without a name,
--     the state of every run already stored. No default and no row written;
--   * a column-level UPDATE of display_name, and of no other column, to pub_scenario_w;
--   * the row-level security policy scenario_run_rename_own: pub_scenario_w updates only rows of the transaction's organisation (pddt.organisation,
--     set by dt/api/store.py), before and after the update. A missing setting is NULL and matches no row: the rename fails closed, as the insert does.
--     The API narrows it further to the member's own runs (WHERE subject = the token's sub).
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub); the change is made as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any name is relied on): DROP POLICY scenario_run_rename_own ON scenario.scenario_run;  REVOKE UPDATE (display_name) ON scenario.scenario_run FROM pub_scenario_w;
--   ALTER TABLE scenario.scenario_run DROP COLUMN display_name;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612152201, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612231700 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612231700: scenario.scenario_run does not exist (migrate_pub_202612152201 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND column_name = 'display_name') THEN
    RAISE EXCEPTION 'migrate_pub_202612231700: scenario.scenario_run already has the column display_name';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the column: the member's name of the run, null until they give one
ALTER TABLE scenario.scenario_run ADD COLUMN display_name text
  CHECK (display_name IS NULL OR (char_length(display_name) BETWEEN 1 AND 80 AND display_name !~ '[[:cntrl:]]'));
COMMENT ON COLUMN scenario.scenario_run.display_name IS 'The member''s name of the run (AIP-148 display_name), 1 to 80 characters, no control character; null for a run without one. Not part of the spec or spec_hash. migrate_pub_202612231700.';

-- 2. the rename: one column, the transaction's organisation's rows
CREATE POLICY scenario_run_rename_own ON scenario.scenario_run FOR UPDATE TO pub_scenario_w
  USING (organisation = current_setting('pddt.organisation', true))
  WITH CHECK (organisation = current_setting('pddt.organisation', true));
GRANT UPDATE (display_name) ON scenario.scenario_run TO pub_scenario_w;

RESET ROLE;

-- 3. closing assertions: the column, the policies and the write role's privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT array_agg(column_name::text || ':' || data_type || ':' || is_nullable ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND ordinal_position > 12)
       IS DISTINCT FROM ARRAY['display_name:text:YES'] THEN
    RAISE EXCEPTION 'migrate_pub_202612231700: scenario.scenario_run does not end in the nullable text column display_name';
  END IF;
  IF (SELECT array_agg(policyname::text || ':' || cmd || ':' || array_to_string(roles, ',') ORDER BY policyname) FROM pg_policies
       WHERE schemaname = 'scenario' AND tablename = 'scenario_run' AND 'pub_scenario_w' = ANY (roles))
       IS DISTINCT FROM ARRAY['scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w', 'scenario_run_rename_own:UPDATE:pub_scenario_w'] THEN
    RAISE EXCEPTION 'migrate_pub_202612231700: the policies of pub_scenario_w are not exactly one SELECT, one INSERT and one UPDATE policy';
  END IF;
  -- UPDATE of display_name alone: no other column, no table-level UPDATE, no DELETE
  SELECT string_agg(column_name::text, ',') INTO bad FROM information_schema.columns
   WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND column_name <> 'display_name'
     AND has_column_privilege('pub_scenario_w', 'scenario.scenario_run', column_name::text, 'UPDATE');
  IF bad IS NOT NULL OR NOT has_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'display_name', 'UPDATE')
     OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE') OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE') THEN
    RAISE EXCEPTION 'migrate_pub_202612231700: pub_scenario_w does not update display_name alone on scenario.scenario_run (%)', coalesce(bad, 'the table');
  END IF;
END $$;
