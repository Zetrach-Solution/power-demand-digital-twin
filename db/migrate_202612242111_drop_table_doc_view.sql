-- migrate_202612242111: the undeclared legacy view metadata.table_doc, which nothing reads, is dropped; a relation's documentation is read under one
-- name, the data catalogue (metadata.table_catalog, metadata.column_catalog) (#2010, epic #1320)
--
-- Why. One name per concept. A relation's and a column's documentation live in the data catalogue, metadata.table_catalog and
-- metadata.column_catalog, which every loader writes and dbt serves. metadata.table_doc repeated the comments of four schemas under an older name: a
-- view over information_schema.columns that no migration in the repository created (the C43 baseline listed it as undeclared). Expand and contract:
-- the census of #2010 found no reader (no Python, no dbt model, test or source() call, no db/pub SQL, web, conf or catalogue entry), no dependant, no
-- routine and no policy.
--
-- What it does. If the view is absent, a NOTICE and no drop. Otherwise it asserts that the view is a view, that its definition is the one #2010
-- recorded (md5 of pg_get_viewdef(oid, true)), that it reads information_schema.columns alone, that nothing depends on it, that no routine names it,
-- and that the running role owns metadata or acts for the view's owner; then DROP VIEW (RESTRICT). The census found no row of
-- metadata.table_catalog or metadata.column_catalog for it, so none is deleted; the closing assertion checks that the view is gone and that neither
-- catalogue holds a row for it. No grant, role or other relation changes.
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064), the owner of metadata since
-- db/flyway/handover_warehouse.sql step 4.
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612242111_drop_table_doc_view_before.sql (the view as the census read it, its grants and comment, and Flyway's history row for 202612242111).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242111 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the drop
DO $$
DECLARE
  v oid := to_regclass('metadata.table_doc');
  kind "char";
  owner_ oid;
  got text;
BEGIN
  IF v IS NULL THEN
    RAISE NOTICE 'migrate_202612242111: metadata.table_doc is absent: nothing to drop';
    RETURN;
  END IF;
  SELECT c.relkind, c.relowner INTO kind, owner_ FROM pg_class c WHERE c.oid = v;
  IF kind <> 'v' THEN
    RAISE EXCEPTION 'migrate_202612242111: metadata.table_doc is not a view (relkind %)', kind;
  END IF;
  IF md5(pg_get_viewdef(v, true)) <> '2e69c0f4849eb221c7ddcc6b326ac01d' THEN
    RAISE EXCEPTION 'migrate_202612242111: the definition of metadata.table_doc is not the one #2010 recorded: %', pg_get_viewdef(v, true);
  END IF;
  SELECT string_agg(DISTINCT d.refobjid::regclass::text, ', ') INTO got
    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
   WHERE w.ev_class = v AND d.refobjid <> w.ev_class;
  IF got IS DISTINCT FROM 'information_schema.columns' THEN
    RAISE EXCEPTION 'migrate_202612242111: metadata.table_doc reads % (expected information_schema.columns alone)', coalesce(got, 'nothing');
  END IF;
  SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO got
    FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
   WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v AND w.ev_class <> v;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242111: % depend(s) on metadata.table_doc', got;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO got FROM pg_proc p WHERE p.prosrc ~* 'metadata\.table_doc';
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242111: these routines name metadata.table_doc: %', got;
  END IF;
  IF NOT (pg_has_role(current_user, (SELECT n.nspowner FROM pg_namespace n WHERE n.nspname = 'metadata'), 'USAGE') OR pg_has_role(current_user, owner_, 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612242111: % neither owns metadata nor acts for %, the owner of metadata.table_doc', current_user, owner_::regrole;
  END IF;

  DROP VIEW metadata.table_doc;
END $$;

-- 2. the assertion
DO $$
BEGIN
  IF to_regclass('metadata.table_doc') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242111: metadata.table_doc still exists';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'metadata' AND table_name = 'table_doc')
     OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE schema_name = 'metadata' AND table_name = 'table_doc') THEN
    RAISE EXCEPTION 'migrate_202612242111: the data catalogue still has a row for metadata.table_doc';
  END IF;
END $$;
