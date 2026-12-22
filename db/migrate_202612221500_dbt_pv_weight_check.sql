-- migrate_202612221500: the layer role pgdt_transform may read the checks of the factorised PV store through one view (canonical.v_pv_weight_check), for the dbt test of contract C37, and the read layer may read that view (#1475, #492)
--
-- Written from dbt/grants.yml (the key select_by_migration, "202612221500"); tests/unit/test_migrate_202612221500.py fails if the two disagree.
--
-- Why. Contract C37 (the factorised PV store, migrate_033, decision 0013) reads grid.pv_station_weight, grid.pv_weight_report,
-- grid.v_pv_generation_station and lab_data.pv1_totalgen_regional. A check of a dataset is a dbt test (decision 0049), and dbt's role holds nothing on
-- those four relations: they carry the owner's fitted pv1 values, are catalogued evaluation_only and are declared catalogue_only in dbt. This file gives
-- it what governance/check_contracts.py computed for C37, one row per check, and none of the fitted values: share sums, counts of rows without the
-- caveat, the largest gap at the sampled area-hours and the stored all-hours gap. The CI target of dbt/profiles.yml logs in as pgdt_ci_ro, a member of
-- pgdt_read alone, which does not join pgdt_transform; the read layer pgdt_read gets SELECT on the view and on nothing else here.
--
-- What it does: canonical.v_pv_weight_check, a security_barrier view with four columns, item, utility, observed and n. Its SQL is the runner's, moved
-- as it was: share_sum_pv1 and share_sum_grid per utility (round(sum(...)::numeric, 9), null for an area with no station on that basis; n the stations
-- on that basis), weight_rows_without_caveat and view_first_hour_rows_without_caveat (the two counts, in observed), sampled_gap_mw (the largest gap at
-- the first, the last and the peak hour of each area, 1e9 when nothing is sampled; n the sampled area-hours) and stored_gap_mw (the value of
-- grid.pv_weight_report's item max_gap_mw_pv1, null when the item is missing). It is built from evaluation_only relations, so it is catalogued
-- evaluation_only itself (DATA_CONTRACT §5.2, C32). The view is owned by the role that runs this file, which owns grid and lab_data. pgdt_transform,
-- the layer role the dbt logins join (decision 0065), and pgdt_read get SELECT on it and nothing on the four relations behind it. No login role is
-- granted a privilege and no membership changes.
--
-- The assertions are this view's own. migrate_085 also asserted that dbt_runner reads only the declared relations of canonical and may not create
-- there; since migrate_202612181610 dbt_runner owns reader views in canonical and may create in it, so those two checks belong to that file, not here.
--
-- Lock. The preconditions read the four relations, so this transaction holds ACCESS SHARE on them to the end; lock_timeout makes the migration fail,
-- not queue, if a writer holds one exclusively.
--
-- Needs 079 (pgdt_transform, and dbt_runner an inheriting member of it), 078 (pgdt_read, and pgdt_ci_ro an inheriting member of it), 065 (USAGE on
-- canonical) and 033 (the PV store). It stops at its first statements if a role, a membership, the USAGE, one of the four relations or a column the
-- view reads is missing, or if the view already exists (it never replaces a view). It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064), which owns canonical, grid and lab_data (db/flyway/handover_warehouse.sql).
-- Ends with assertions: the view's column list and barrier; SELECT alone to pgdt_transform and pgdt_read and to no one else; nothing on the four
-- relations behind it for pgdt_transform, dbt_runner or dbt_dev_runner; pgdt_ci_ro a member of pgdt_read alone, reading the view; the catalogue row;
-- last, the view shows a row as dbt_runner wherever its owner sees one. That last block ends in RESET ROLE, which returns to the session user, so
-- nothing follows it.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON canonical.v_pv_weight_check FROM pgdt_read, pgdt_transform; DROP VIEW canonical.v_pv_weight_check; DELETE FROM metadata.table_catalog WHERE schema_name = 'canonical' AND table_name = 'v_pv_weight_check'; and Flyway's history row for 202612221500. Revert the dbt test first, since it reads the view.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612221500 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles and the two memberships, USAGE on canonical for both layer roles, the four relations and the columns the view is
--    written for; the view does not exist yet; then one read of each relation
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner', 'pgdt_transform', 'pgdt_ci_ro', 'pgdt_read']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: these roles do not exist: % (migrate_078, migrate_079, migrate_081)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_transform') AND m.member = to_regrole('dbt_runner') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612221500: dbt_runner is not an inheriting member of pgdt_transform (migrate_079 has not been applied)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_read') AND m.member = to_regrole('pgdt_ci_ro') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_ci_ro is not an inheriting member of pgdt_read (migrate_078 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_transform lacks USAGE on canonical (migrate_079 has not been applied)';
  END IF;
  IF NOT has_schema_privilege('pgdt_read', 'canonical', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_read lacks USAGE on canonical (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(r, ', ') INTO missing
    FROM unnest(ARRAY['grid.pv_station_weight', 'grid.pv_weight_report', 'grid.v_pv_generation_station', 'lab_data.pv1_totalgen_regional']) r
   WHERE to_regclass(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: these relations do not exist yet: % (migrate_033)', missing;
  END IF;
  SELECT string_agg(c.rel || '.' || c.col, ', ') INTO missing FROM (VALUES
      ('grid.pv_station_weight', 'utility'), ('grid.pv_station_weight', 'w_pv1'), ('grid.pv_station_weight', 'w_grid'),
      ('grid.pv_station_weight', 'shape_assumption'), ('grid.pv_station_weight', 'basis_source'), ('grid.pv_station_weight', 'provenance'),
      ('grid.pv_weight_report', 'utility'), ('grid.pv_weight_report', 'item'), ('grid.pv_weight_report', 'value'),
      ('grid.v_pv_generation_station', 'utility'), ('grid.v_pv_generation_station', 'ts'), ('grid.v_pv_generation_station', 'weight_basis'),
      ('grid.v_pv_generation_station', 'mw'), ('grid.v_pv_generation_station', 'shape_assumption'), ('grid.v_pv_generation_station', 'basis_source'),
      ('grid.v_pv_generation_station', 'provenance'),
      ('lab_data.pv1_totalgen_regional', 'utility'), ('lab_data.pv1_totalgen_regional', 'ts'), ('lab_data.pv1_totalgen_regional', 'totalgen_lowhi_mw')) c(rel, col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass(c.rel) AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: the relations do not have the columns the view canonical.v_pv_weight_check is written for: % missing', missing;
  END IF;
  IF to_regclass('canonical.v_pv_weight_check') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: canonical.v_pv_weight_check already exists; this migration never replaces a view';
  END IF;
  PERFORM 1 FROM grid.pv_station_weight LIMIT 1;
  PERFORM 1 FROM grid.pv_weight_report LIMIT 1;
  PERFORM 1 FROM lab_data.pv1_totalgen_regional LIMIT 1;
END $$;

-- 2. the view, and who may read it. Each branch is the runner's query for one check of C37 (governance/check_contracts.py before #1475), unchanged
CREATE VIEW canonical.v_pv_weight_check WITH (security_barrier = true) AS
  WITH pick AS (
    SELECT utility, unnest(ARRAY[min(ts), max(ts), (array_agg(ts ORDER BY totalgen_lowhi_mw DESC, ts))[1]]) AS ts
      FROM lab_data.pv1_totalgen_regional GROUP BY utility)
  SELECT 'share_sum_pv1'::text AS item, utility::text AS utility, round(sum(w_pv1)::numeric, 9)::double precision AS observed, count(w_pv1) AS n
    FROM grid.pv_station_weight GROUP BY utility
  UNION ALL
  SELECT 'share_sum_grid', utility, round(sum(w_grid)::numeric, 9)::double precision, count(w_grid)
    FROM grid.pv_station_weight GROUP BY utility
  UNION ALL
  SELECT 'weight_rows_without_caveat', NULL, count(*)::double precision, NULL::bigint
    FROM grid.pv_station_weight
   WHERE shape_assumption IS DISTINCT FROM 'area_uniform' OR coalesce(basis_source, '') = '' OR coalesce(provenance, '') = ''
  UNION ALL
  SELECT 'view_first_hour_rows_without_caveat', NULL, count(*)::double precision, NULL::bigint
    FROM grid.v_pv_generation_station
   WHERE ts = (SELECT min(ts) FROM lab_data.pv1_totalgen_regional)
     AND (shape_assumption IS DISTINCT FROM 'area_uniform' OR coalesce(basis_source, '') = '' OR coalesce(provenance, '') = '')
  UNION ALL
  SELECT 'sampled_gap_mw', NULL, coalesce(max(abs(s.totalgen_lowhi_mw - v.m)), 1e9)::double precision, count(*)
    FROM pick p JOIN lab_data.pv1_totalgen_regional s USING (utility, ts)
    JOIN LATERAL (SELECT sum(mw) AS m FROM grid.v_pv_generation_station w
                   WHERE w.utility = p.utility AND w.ts = p.ts AND w.weight_basis = 'pv1') v ON true
  UNION ALL
  SELECT 'stored_gap_mw', 'ALL', (SELECT value FROM grid.pv_weight_report WHERE utility = 'ALL' AND item = 'max_gap_mw_pv1')::double precision, NULL::bigint;

COMMENT ON VIEW canonical.v_pv_weight_check IS
  'The checks of contract C37 on the factorised PV store (migrate_033), one row per check: item, utility, observed, n. Share sums, caveat counts and gaps only, none of the fitted values. Evaluation-only. What the dbt test of C37 reads (pgdt_transform, and pgdt_read for the ci target), in place of the four relations behind it, which it cannot reach. Pinned by migrate_202612221500 and tests/unit/test_migrate_202612221500.py.';

GRANT SELECT ON canonical.v_pv_weight_check TO pgdt_transform;

-- canonical's default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) hand every new relation to more roles than this
-- view may reach (migrate_083's rehearsal found pgdt_estimation, pgdt_service_ro, pgdt_ingest and pgdt_read). Strip every grant on the view but its
-- owner's and the layer role's; pgdt_read's is granted afresh below, SELECT alone, and the assertions then find the two grants they expect.
DO $$
DECLARE g regrole;
BEGIN
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'canonical.v_pv_weight_check'::regclass AND a.grantee NOT IN (0, c.relowner, 'pgdt_transform'::regrole)
  LOOP
    EXECUTE format('REVOKE ALL ON canonical.v_pv_weight_check FROM %s', g);
  END LOOP;
END $$;

-- the read layer reads the view, so `dbt test --target ci` (pgdt_ci_ro, dbt/profiles.yml) reads what the contract test reads, and nothing more.
-- The CI login joins no other role.
GRANT SELECT ON canonical.v_pv_weight_check TO pgdt_read;

-- the catalogue row: built from evaluation_only relations, so evaluation_only itself (C32)
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, owner, usage)
VALUES ('canonical', 'v_pv_weight_check',
        'The checks of contract C37 on the factorised PV store, one row per check: share sums, caveat counts and gaps, none of the fitted values. Read by the dbt test of C37.',
        'migrate_202612221500', 'lab', 'platform', 'evaluation_only')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 3. the assertions
DO $$
DECLARE
  bad text;
  owner_seen boolean;
  seen boolean;
BEGIN
  IF NOT has_table_privilege('dbt_runner', 'canonical.v_pv_weight_check', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612221500: dbt_runner cannot read canonical.v_pv_weight_check';
  END IF;

  -- canonical.v_pv_weight_check: its columns and its barrier; then its two grants
  SELECT string_agg(a.attname, ',' ORDER BY a.attnum) INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'canonical.v_pv_weight_check'::regclass AND a.attnum > 0 AND NOT a.attisdropped;
  IF bad IS DISTINCT FROM 'item,utility,observed,n' THEN
    RAISE EXCEPTION 'migrate_202612221500: canonical.v_pv_weight_check has the columns %, not item,utility,observed,n', bad;
  END IF;
  IF NOT coalesce((SELECT 'security_barrier=true' = ANY (c.reloptions) FROM pg_class c WHERE c.oid = 'canonical.v_pv_weight_check'::regclass), false) THEN
    RAISE EXCEPTION 'migrate_202612221500: canonical.v_pv_weight_check is not a security_barrier view';
  END IF;
  SELECT string_agg(g.r || ' ' || coalesce(p.privs, 'nothing'), ', ') INTO bad
    FROM (VALUES ('pgdt_transform'), ('pgdt_read')) g(r)
    LEFT JOIN LATERAL (SELECT string_agg(a.privilege_type, ',' ORDER BY a.privilege_type) AS privs
                         FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = 'canonical.v_pv_weight_check'::regclass AND a.grantee = g.r::regrole) p ON true
   WHERE p.privs IS DISTINCT FROM 'SELECT';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: the view must grant SELECT alone to pgdt_transform and to pgdt_read; found: %', bad;
  END IF;
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC'), ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'canonical.v_pv_weight_check'::regclass AND a.grantee <> c.relowner AND a.grantee NOT IN ('pgdt_transform'::regrole, 'pgdt_read'::regrole);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: the view is granted to more than pgdt_transform and pgdt_read: %', bad;
  END IF;

  -- the relations behind the view stay closed: the view is the only way in
  SELECT string_agg(v.r || ' ' || t.rel, ', ') INTO bad
    FROM (VALUES ('dbt_runner'), ('dbt_dev_runner'), ('pgdt_transform')) v(r),
         (VALUES ('grid.pv_station_weight'), ('grid.pv_weight_report'), ('grid.v_pv_generation_station'), ('lab_data.pv1_totalgen_regional')) t(rel)
   WHERE has_table_privilege(v.r, t.rel, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
      OR has_any_column_privilege(v.r, t.rel, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: these roles hold a privilege on a relation behind the view: %', bad;
  END IF;

  -- the CI target's login: a member of pgdt_read and of no other role (never of pgdt_transform), that reads the view the contract test reads
  SELECT string_agg(m.roleid::regrole::text, ', ') INTO bad FROM pg_auth_members m
   WHERE m.member = to_regrole('pgdt_ci_ro') AND m.roleid <> to_regrole('pgdt_read');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_ci_ro is a member of more than pgdt_read: %', bad;
  END IF;
  IF pg_has_role('pgdt_ci_ro', 'pgdt_transform', 'USAGE') OR pg_has_role('pgdt_ci_ro', 'pgdt_transform', 'MEMBER') THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_ci_ro reaches pgdt_transform''s privileges';
  END IF;
  IF NOT has_table_privilege('pgdt_ci_ro', 'canonical.v_pv_weight_check', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612221500: pgdt_ci_ro cannot read canonical.v_pv_weight_check';
  END IF;

  -- the catalogue row
  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'canonical' AND table_name = 'v_pv_weight_check' AND usage = 'evaluation_only') THEN
    RAISE EXCEPTION 'migrate_202612221500: canonical.v_pv_weight_check has no catalogue row with usage evaluation_only';
  END IF;

  -- last, readable, not only granted: as dbt_runner the view shows a row wherever its owner sees one. RESET ROLE returns to the session user, not to
  -- the role that ran this file, so nothing comes after it
  SELECT EXISTS (SELECT 1 FROM canonical.v_pv_weight_check) INTO owner_seen;
  SET LOCAL ROLE dbt_runner;
  SELECT EXISTS (SELECT 1 FROM canonical.v_pv_weight_check) INTO seen;
  RESET ROLE;
  IF owner_seen AND NOT seen THEN
    RAISE EXCEPTION 'migrate_202612221500: dbt_runner is granted canonical.v_pv_weight_check but reads no row of it';
  END IF;
END $$;
