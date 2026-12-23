-- migrate_202612231600: the layer role pgdt_transform may read each area's champion run through one view (canonical.v_champion_run), so dbt's model
-- champion_run is the warehouse's one champion pointer (#1715, #1101)
--
-- Written from dbt/grants.yml (the keys select_by_migration and views_by_migration, "202612231600"); tests/unit/test_migrate_202612231600.py fails if
-- the two disagree.
--
-- Why. An area's current run is lab_data.champion's row with no retired_at (migrate_019), which dt/registry/runs.py writes and from which
-- pipelines/sync_canonical.py projects canonical.demand. dbt's role holds nothing on lab_data.champion (lab_data opens to it only for migration 047's
-- relations), so the dbt test of that projection named the champion runs by a literal rule and reported a false incident after every promotion. This
-- file gives dbt the current rows and three columns: the area, the run and when it was promoted. Not the reason, who promoted it or the decision cited.
-- The CI target's tests (path:tests/contracts) do not read the view, so the read layer pgdt_read gets nothing here.
--
-- What it does: canonical.v_champion_run, a security_barrier view of lab_data.champion WHERE retired_at IS NULL, with the columns utility, run_id and
-- promoted_at; no other filter and no join. The view is owned by the role that runs this file, which owns lab_data. pgdt_transform, the layer role the
-- dbt logins join (decision 0065), gets SELECT on it and nothing on lab_data.champion. No login role is granted a privilege, no membership changes and
-- no table is written.
--
-- Lock. The preconditions read lab_data.champion, so this transaction holds ACCESS SHARE on it to the end; lock_timeout makes the migration fail, not
-- queue, if a writer holds it exclusively. Apply it when no promotion runs.
--
-- Needs 019 (lab_data.champion) and 079 (pgdt_transform, and dbt_runner an inheriting member of it, with USAGE on canonical). It stops at its first
-- statements if a role, the membership, the USAGE, lab_data.champion or a column the view reads is missing, or if the view already exists (it never
-- replaces a view). It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), which owns canonical and lab_data
-- (db/flyway/handover_warehouse.sql).
-- Ends with assertions: the view's column list and barrier; its rows are the current champions; SELECT alone to pgdt_transform and to no one else;
-- nothing on lab_data.champion for pgdt_transform, dbt_runner or dbt_dev_runner; last, the view shows a row as dbt_runner wherever its owner sees one.
-- That last block ends in RESET ROLE, which returns to the session user, so nothing follows it.
--
-- No transaction control in this file: Flyway runs it in one transaction.
-- Reversal: REVOKE SELECT ON canonical.v_champion_run FROM pgdt_transform; DROP VIEW canonical.v_champion_run; and Flyway's history row for 202612231600. Revert the model champion_run and its tests, and the test demand_equals_the_estimate, first, since they read the view.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612231600 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles and the membership, USAGE on canonical for the layer role, lab_data.champion and the columns the view is written
--    for; the view does not exist yet; then one read of the table
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: these roles do not exist: % (migrate_079, migrate_081)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_transform') AND m.member = to_regrole('dbt_runner') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612231600: dbt_runner is not an inheriting member of pgdt_transform (migrate_079 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612231600: pgdt_transform lacks USAGE on canonical (migrate_079 has not been applied)';
  END IF;
  IF to_regclass('lab_data.champion') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: these relations do not exist yet: lab_data.champion (migrate_019)';
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'run_id', 'promoted_at', 'retired_at']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('lab_data.champion') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: lab_data.champion does not have the columns the view canonical.v_champion_run is written for: % missing', missing;
  END IF;
  IF to_regclass('canonical.v_champion_run') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: canonical.v_champion_run already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM lab_data.champion LIMIT 1;
END $$;

-- 2. the view, and who may read it
CREATE VIEW canonical.v_champion_run WITH (security_barrier = true) AS
  SELECT utility, run_id, promoted_at
    FROM lab_data.champion
   WHERE retired_at IS NULL;

COMMENT ON VIEW canonical.v_champion_run IS
  'Each area''s champion run: the rows of lab_data.champion with no retired_at, three columns (utility, run_id, promoted_at). What the dbt model champion_run reads (pgdt_transform), in place of the table, which it cannot reach. Pinned by migrate_202612231600 and tests/unit/test_migrate_202612231600.py.';

GRANT SELECT ON canonical.v_champion_run TO pgdt_transform;

-- canonical's default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) hand every new relation to more roles than this
-- view may reach. Strip every grant on the view but its owner's and the layer role's; the assertions then find the one grant they expect.
DO $$
DECLARE g regrole;
BEGIN
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'canonical.v_champion_run'::regclass AND a.grantee NOT IN (0, c.relowner, 'pgdt_transform'::regrole)
  LOOP
    EXECUTE format('REVOKE ALL ON canonical.v_champion_run FROM %s', g);
  END LOOP;
END $$;

-- 3. the assertions
DO $$
DECLARE
  bad text;
  owner_seen boolean;
  seen boolean;
BEGIN
  -- canonical.v_champion_run: its columns, its barrier and its rows; then its one grant
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_champion_run'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'utility,run_id,promoted_at' THEN
    RAISE EXCEPTION 'migrate_202612231600: canonical.v_champion_run has the columns %, not utility,run_id,promoted_at', bad;
  END IF;
  IF NOT coalesce((SELECT 'security_barrier=true' = ANY (c.reloptions) FROM pg_class c WHERE c.oid = 'canonical.v_champion_run'::regclass), false) THEN
    RAISE EXCEPTION 'migrate_202612231600: canonical.v_champion_run is not a security_barrier view';
  END IF;
  IF (SELECT count(*) FROM canonical.v_champion_run) <> (SELECT count(*) FROM lab_data.champion WHERE retired_at IS NULL) THEN
    RAISE EXCEPTION 'migrate_202612231600: canonical.v_champion_run does not hold the current champions of lab_data.champion';
  END IF;
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ' ' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_champion_run'::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee = 'pgdt_transform'::regrole AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: the view must grant SELECT alone, to pgdt_transform alone; found: %', bad;
  END IF;
  IF NOT has_table_privilege('dbt_runner', 'canonical.v_champion_run', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612231600: dbt_runner cannot read canonical.v_champion_run';
  END IF;

  -- the table behind the view stays closed: the view is the only way in
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner', 'pgdt_transform']) r
   WHERE has_table_privilege(r, 'lab_data.champion', 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(r, 'lab_data.champion', 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231600: these roles hold a privilege on the table behind the view: %', bad;
  END IF;

  -- last, readable, not only granted: as dbt_runner the view shows a row wherever its owner sees one. RESET ROLE returns to the session user, not to
  -- the role that ran this file, so nothing comes after it
  SELECT EXISTS (SELECT 1 FROM canonical.v_champion_run) INTO owner_seen;
  SET LOCAL ROLE dbt_runner;
  SELECT EXISTS (SELECT 1 FROM canonical.v_champion_run) INTO seen;
  RESET ROLE;
  IF owner_seen AND NOT seen THEN
    RAISE EXCEPTION 'migrate_202612231600: dbt_runner is granted canonical.v_champion_run but reads no row of it';
  END IF;
END $$;
