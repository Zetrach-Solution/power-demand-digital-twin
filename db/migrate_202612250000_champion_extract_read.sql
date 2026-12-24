-- migrate_202612250000: the read layer pgdt_read may read each area's champion run through canonical.v_champion_run, so the publication extracts
-- build_values and station_roster_input select their runs by champion as pgdt_ops_ro, never by a literal run-name rule (#2101, #1101)
--
-- Why. migrate_202612231600 (#1715) made canonical.v_champion_run, the rows of lab_data.champion with no retired_at, the warehouse's one champion
-- reader, and granted it to dbt's layer role pgdt_transform alone. Two publication extracts still chose their runs by a literal name prefix:
-- db/pub/build_values.sql (the capacity readings) and db/pub/station_roster_input.sql (the layer, negative demand and the series fallback). After
-- `dt promote` moved an area's champion, the next published build would still read the old run, and nothing would say so. Both extracts run as the
-- read layer's login pgdt_ops_ro (migrate_202612181620), which reads through pgdt_read; this file gives pgdt_read the view, and the extracts join it.
--
-- What it does: GRANT SELECT ON canonical.v_champion_run TO pgdt_read, and to no other role. The relation the two extracts now read is declared in
-- m202612250000_extract_read below, beside migrate_202612181620's and migrate_202612242300's. Nothing on lab_data.champion, no login role is granted a
-- privilege, no membership changes, no table, row or catalogue row is written.
--
-- Needs 072 (pgdt_read), 202612181620 (pgdt_ops_ro), 202612231600 (the view) and the handover (pgdt_migrator owns canonical and the view,
-- db/flyway/handover_warehouse.sql). It stops at its first statements if a role or the view is missing, pgdt_read has no USAGE on canonical, the
-- running role cannot grant SELECT on the view, or pgdt_read reads it already. It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064). Ends with assertions: the view's grants are exactly its owner's, pgdt_transform's SELECT and pgdt_read's SELECT;
-- pgdt_ops_ro reads it through pgdt_read; it holds one row per utility; and its champion runs are exactly the published stage 2 runs of FY2024, the
-- rule the extracts carried until this change, so the switch changes no output on the day it lands. This frozen file is that rule's last home in db/.
--
-- Lock. The assertions read lab_data.champion and lab_data.estimation_run, so this transaction holds ACCESS SHARE on them to the end; lock_timeout
-- makes the migration fail, not queue, if a writer holds one exclusively. Apply it when no promotion runs.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON canonical.v_champion_run FROM pgdt_read; and Flyway's history row for 202612250000
-- (db/rollback/202612250000_champion_extract_read_before.sql). Revert the two extracts first, since they read the view.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612250000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. what the file declares: the relation the two extracts now read, with the extracts that read it
CREATE TEMP VIEW m202612250000_extract_read (rel, extracts) AS VALUES
  ('canonical.v_champion_run', 'build_values, station_roster_input');

-- 2. the preconditions
DO $$
BEGIN
  IF to_regrole('pgdt_read') IS NULL OR to_regrole('pgdt_transform') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: the role pgdt_read (migrate_072) or pgdt_transform (migrate_079) does not exist';
  END IF;
  IF to_regclass('canonical.v_champion_run') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: canonical.v_champion_run does not exist (migrate_202612231600)';
  END IF;
  IF NOT has_schema_privilege('pgdt_read', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612250000: pgdt_read has no USAGE on canonical (migrate_072)';
  END IF;
  IF NOT has_table_privilege(current_user, 'canonical.v_champion_run', 'SELECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_202612250000: the running role % cannot grant SELECT on canonical.v_champion_run', current_user;
  END IF;
  IF has_table_privilege('pgdt_read', 'canonical.v_champion_run', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612250000: pgdt_read reads canonical.v_champion_run already';
  END IF;
END $$;

-- 3. the grant: the read layer, for the extracts' login
GRANT SELECT ON canonical.v_champion_run TO pgdt_read;

-- 4. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ' ' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_champion_run'::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee IN ('pgdt_transform'::regrole, 'pgdt_read'::regrole) AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: the view must grant SELECT alone, to pgdt_transform and pgdt_read alone; found: %', bad;
  END IF;

  SELECT string_agg(rel, ', ') INTO bad FROM m202612250000_extract_read WHERE NOT has_table_privilege('pgdt_read', to_regclass(rel), 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: pgdt_read cannot read what the extracts read: %', bad;
  END IF;
  IF to_regrole('pgdt_ops_ro') IS NULL OR EXISTS (SELECT 1 FROM m202612250000_extract_read WHERE NOT has_table_privilege('pgdt_ops_ro', to_regclass(rel), 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_202612250000: pgdt_ops_ro does not exist or cannot read what the extracts read through pgdt_read (migrate_202612181620)';
  END IF;

  SELECT string_agg(utility, ', ' ORDER BY utility) INTO bad
    FROM (SELECT utility FROM canonical.v_champion_run GROUP BY utility HAVING count(*) <> 1) u;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: canonical.v_champion_run does not hold one row per utility: %', bad;
  END IF;

  -- the day it lands, the champion is the literal rule the extracts carried: the published stage 2 runs of FY2024
  SELECT string_agg(x.side || ' ' || x.run_id, ', ' ORDER BY x.run_id) INTO bad
    FROM ((SELECT 'champion, not published stage 2:' AS side, run_id FROM canonical.v_champion_run
           EXCEPT SELECT 'champion, not published stage 2:', run_id FROM lab_data.estimation_run WHERE run_id LIKE 'stage2_pvaware_fy2024_%' AND is_published)
          UNION ALL
          (SELECT 'published stage 2, not champion:', run_id FROM lab_data.estimation_run WHERE run_id LIKE 'stage2_pvaware_fy2024_%' AND is_published
           EXCEPT SELECT 'published stage 2, not champion:', run_id FROM canonical.v_champion_run)) x;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612250000: the champion runs are not the published stage 2 runs, so the extracts would change output: %', bad;
  END IF;
END $$;

DROP VIEW m202612250000_extract_read;
