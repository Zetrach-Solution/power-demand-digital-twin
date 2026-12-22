-- migrate_202612222200: the layer role pgdt_transform may read public_data.fit_area_pv, ANRE's FIT/FIP area tables, so dbt derives the installed PV
-- capacity of every fiscal year from them (#1548, epic #1397)
--
-- Written from dbt/grants.yml (the key select_by_migration, "202612222200"); tests/unit/test_migrate_202612222200.py fails if the two disagree.
--
-- Why. pgdt_load_fit_area loads every quarter's Tables A and B into public_data.fit_area_pv (migrate_043), and dbt declared the table for the catalogue
-- alone, holding no grant on it. The estimator's FIT capacity inputs are one hand-built edition, the quarter ending 2024-09-30. The model
-- fit_pv_installed_capacity (dbt/models/) derives the capacity of each fiscal year from the loaded Table B, and its source has a freshness block; both
-- read the table as dbt's role.
--
-- What it does: GRANT SELECT ON public_data.fit_area_pv TO pgdt_transform, the layer role both dbt logins join (decision 0065, migrate_079), and
-- nothing else. No login role is granted a privilege, no membership changes, no table, row or catalogue row is written.
--
-- Needs 043 (the table), 079 (pgdt_transform) and 030 (USAGE on public_data for dbt's role), and the handover (pgdt_migrator owns public_data and its
-- tables, db/flyway/handover_warehouse.sql). It stops at its first statements if the role or the table is missing, the layer role has no USAGE on
-- public_data, the running role cannot grant SELECT on the table, or the layer role already reads it. It runs on the warehouse of record and nowhere
-- else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: pgdt_transform's one privilege on the table is SELECT, neither dbt login
-- holds a privilege of its own on it, and both read it through the layer role.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON public_data.fit_area_pv FROM pgdt_transform; and Flyway's history row for 202612222200. Revert the model
-- fit_pv_installed_capacity, its tests and the source's freshness block first, since they read the table.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612222200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions
DO $$
BEGIN
  IF to_regrole('pgdt_transform') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612222200: the role pgdt_transform does not exist (migrate_079)';
  END IF;
  IF to_regclass('public_data.fit_area_pv') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612222200: public_data.fit_area_pv does not exist (migrate_043)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'public_data', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612222200: pgdt_transform has no USAGE on public_data (migrate_030)';
  END IF;
  IF NOT has_table_privilege(current_user, 'public_data.fit_area_pv', 'SELECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_202612222200: the running role % cannot grant SELECT on public_data.fit_area_pv', current_user;
  END IF;
  IF has_table_privilege('pgdt_transform', 'public_data.fit_area_pv', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612222200: pgdt_transform reads public_data.fit_area_pv already';
  END IF;
END $$;

-- 2. the grant
GRANT SELECT ON public_data.fit_area_pv TO pgdt_transform;

-- 3. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'public_data.fit_area_pv'::regclass AND a.grantee = to_regrole('pgdt_transform') AND a.privilege_type <> 'SELECT';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612222200: pgdt_transform holds more than SELECT on public_data.fit_area_pv: %', bad;
  END IF;
  IF NOT has_table_privilege('pgdt_transform', 'public_data.fit_area_pv', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612222200: pgdt_transform cannot read public_data.fit_area_pv';
  END IF;

  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r
   WHERE to_regrole(r) IS NOT NULL
     AND EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = 'public_data.fit_area_pv'::regclass AND a.grantee = to_regrole(r));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612222200: a dbt login holds a privilege of its own on public_data.fit_area_pv: %', bad;
  END IF;
  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r
   WHERE to_regrole(r) IS NOT NULL AND NOT has_table_privilege(r, 'public_data.fit_area_pv', 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612222200: a dbt login cannot read public_data.fit_area_pv through pgdt_transform: %', bad;
  END IF;
END $$;
