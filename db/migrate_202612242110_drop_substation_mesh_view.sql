-- migrate_202612242110: the reader view canonical.substation_mesh, which nothing reads, is dropped; the station mesh codes are read under one name,
-- dbt_prod.substation_mesh (#1998, epic #1320)
--
-- Why. One name per concept. The station mesh codes are built once, by the dbt model substation_mesh in dbt_prod, and were repeated under the retired
-- builder's name by the reader view of the model reader_substation_mesh (canonical, SELECT to pgdt_estimation, pgdt_ingest, pgdt_read, pgdt_service_ro
-- and pgdt_transform; migrate_064 created it, migrate_202612181610 handed it to dbt_runner). Expand and contract: the new name has served every reader
-- since migrate_064, and the census of #1998 found no reader of the old one (no Python, no dbt model, test or source() call, no db/pub SQL, web, conf
-- or catalogue entry), no dependant, no routine and no policy. The same change deletes the dbt model and the dbt source canonical_mesh, so no dbt run
-- builds the view again.
--
-- What it does. If the view is absent, a NOTICE and no drop. Otherwise it asserts that the view is a view, that its definition is the one #1998
-- recorded (md5 of pg_get_viewdef(oid, true)), that it reads dbt_prod.substation_mesh alone, that nothing depends on it, that no routine names it (a
-- routine naming dbt_prod.substation_mesh, which stays, is no reason to refuse), and that the running role owns canonical or acts for the view's
-- owner; then DROP VIEW (RESTRICT). Either way it deletes the name's one row of metadata.table_catalog (migrate_064's; the census found no row of
-- metadata.column_catalog), and asserts that the view and the row are gone. No grant, role or other relation changes.
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612242110_drop_substation_mesh_view_before.sql (the view as dbt built it, its catalogue row, and Flyway's history row for 202612242110).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242110 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the drop
DO $$
DECLARE
  v oid := to_regclass('canonical.substation_mesh');
  kind "char";
  owner_ oid;
  got text;
BEGIN
  IF v IS NULL THEN
    RAISE NOTICE 'migrate_202612242110: canonical.substation_mesh is absent: nothing to drop';
    RETURN;
  END IF;
  SELECT c.relkind, c.relowner INTO kind, owner_ FROM pg_class c WHERE c.oid = v;
  IF kind <> 'v' THEN
    RAISE EXCEPTION 'migrate_202612242110: canonical.substation_mesh is not a view (relkind %)', kind;
  END IF;
  IF md5(pg_get_viewdef(v, true)) <> 'b1fb9fdc6299f764b96279fe7e314995' THEN
    RAISE EXCEPTION 'migrate_202612242110: the definition of canonical.substation_mesh is not the one #1998 recorded: %', pg_get_viewdef(v, true);
  END IF;
  SELECT string_agg(DISTINCT d.refobjid::regclass::text, ', ') INTO got
    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
   WHERE w.ev_class = v AND d.refobjid <> w.ev_class;
  IF got IS DISTINCT FROM 'dbt_prod.substation_mesh' THEN
    RAISE EXCEPTION 'migrate_202612242110: canonical.substation_mesh reads % (expected dbt_prod.substation_mesh alone)', coalesce(got, 'nothing');
  END IF;
  SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO got
    FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
   WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v AND w.ev_class <> v;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242110: % depend(s) on canonical.substation_mesh', got;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO got FROM pg_proc p WHERE p.prosrc ~* 'canonical\.substation_mesh';
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242110: these routines name canonical.substation_mesh: %', got;
  END IF;
  IF NOT (pg_has_role(current_user, (SELECT n.nspowner FROM pg_namespace n WHERE n.nspname = 'canonical'), 'USAGE') OR pg_has_role(current_user, owner_, 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612242110: % neither owns canonical nor acts for %, the owner of canonical.substation_mesh', current_user, owner_::regrole;
  END IF;

  DROP VIEW canonical.substation_mesh;
END $$;

-- 2. the catalogue row of a relation that no longer exists, whichever branch ran
DELETE FROM metadata.table_catalog WHERE schema_name = 'canonical' AND table_name = 'substation_mesh';

-- 3. the assertion
DO $$
BEGIN
  IF to_regclass('canonical.substation_mesh') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242110: canonical.substation_mesh still exists';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'canonical' AND table_name = 'substation_mesh') THEN
    RAISE EXCEPTION 'migrate_202612242110: metadata.table_catalog still has a row for canonical.substation_mesh';
  END IF;
END $$;
