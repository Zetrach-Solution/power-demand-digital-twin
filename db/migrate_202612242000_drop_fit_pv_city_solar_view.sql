-- migrate_202612242000: the reader view staging.fit_pv_city_solar, which nothing reads, is dropped; the city totals are read under one name,
-- dbt_prod.fit_pv_city_solar (#1965, epic #1320)
--
-- Why. One name per concept. The feed-in-tariff city totals are built once, by the dbt model fit_pv_city_solar in dbt_prod, and were repeated under the
-- retired builder's name by the reader view of the model reader_fit_pv_city_solar (staging, SELECT to pgdt_ingest alone; migrate_202612181610 handed
-- it to dbt_runner). Expand and contract: the new name has served every reader since migrate_066, and the census of #1965 found no reader of the old
-- one (no Python, no dbt source, no db/pub SQL, web, API route or dashboard), no dependant, no routine and no policy. The same change deletes the dbt
-- model, so no dbt run builds the view again.
--
-- What it does. If the view is absent, a NOTICE and nothing else: migrate_202612181130 drops it and only a dbt run rebuilds it, so when both ship in one
-- Flyway run it is already gone. Otherwise it asserts that the view is a view, that its definition is the one #1965 recorded (md5 of
-- pg_get_viewdef(oid, true)), that it reads dbt_prod.fit_pv_city_solar alone, that nothing depends on it, that no routine names it (a routine
-- naming dbt_prod.fit_pv_city_solar, which stays, is no reason to refuse), and that the running role owns staging or acts for the view's owner;
-- then DROP VIEW (RESTRICT) and the assertion that it is gone. The census found no row of metadata.table_catalog or metadata.column_catalog for
-- the view, so none is deleted. No grant, role or other relation changes.
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612242000_drop_fit_pv_city_solar_view_before.sql (the view as dbt built it, and Flyway's history row for 202612242000).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the drop
DO $$
DECLARE
  v oid := to_regclass('staging.fit_pv_city_solar');
  kind "char";
  owner_ oid;
  got text;
BEGIN
  IF v IS NULL THEN
    RAISE NOTICE 'migrate_202612242000: staging.fit_pv_city_solar is absent (migrate_202612181130 dropped it and no dbt run rebuilt it): nothing to drop';
    RETURN;
  END IF;
  SELECT c.relkind, c.relowner INTO kind, owner_ FROM pg_class c WHERE c.oid = v;
  IF kind <> 'v' THEN
    RAISE EXCEPTION 'migrate_202612242000: staging.fit_pv_city_solar is not a view (relkind %)', kind;
  END IF;
  IF md5(pg_get_viewdef(v, true)) <> '5ab0af7e3e3b33b29f3f5bdea0ccde58' THEN
    RAISE EXCEPTION 'migrate_202612242000: the definition of staging.fit_pv_city_solar is not the one #1965 recorded: %', pg_get_viewdef(v, true);
  END IF;
  SELECT string_agg(DISTINCT d.refobjid::regclass::text, ', ') INTO got
    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
   WHERE w.ev_class = v AND d.refobjid <> w.ev_class;
  IF got IS DISTINCT FROM 'dbt_prod.fit_pv_city_solar' THEN
    RAISE EXCEPTION 'migrate_202612242000: staging.fit_pv_city_solar reads % (expected dbt_prod.fit_pv_city_solar alone)', coalesce(got, 'nothing');
  END IF;
  SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO got
    FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
   WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v AND w.ev_class <> v;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242000: % depend(s) on staging.fit_pv_city_solar', got;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO got FROM pg_proc p WHERE p.prosrc ~* 'staging\.fit_pv_city_solar';
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242000: these routines name staging.fit_pv_city_solar: %', got;
  END IF;
  IF NOT (pg_has_role(current_user, (SELECT n.nspowner FROM pg_namespace n WHERE n.nspname = 'staging'), 'USAGE') OR pg_has_role(current_user, owner_, 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612242000: % neither owns staging nor acts for %, the owner of staging.fit_pv_city_solar', current_user, owner_::regrole;
  END IF;

  DROP VIEW staging.fit_pv_city_solar;
END $$;

-- 2. the assertion
DO $$
BEGIN
  IF to_regclass('staging.fit_pv_city_solar') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242000: staging.fit_pv_city_solar still exists';
  END IF;
END $$;
