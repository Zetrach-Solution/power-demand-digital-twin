-- migrate_202612250002: the old relation of the dbt seed source_catalog, dbt_prod.source_catalog (and dbt_dev.source_catalog where a dev build left
-- one), is dropped; the seed is register_source_document now, so source_catalog names only the ingest provenance ledger metadata.source_catalog
-- (#2138, epic #1320)
--
-- Why. One name per concept. The register's source documents were the dbt seed source_catalog, which dbt loads as <schema>.source_catalog; the
-- ingest provenance ledger, which twelve dt/ingest modules write, is metadata.source_catalog. The same change renames the seed to
-- register_source_document and moves its three ref() calls, so no dbt run builds the old relation again. Expand and contract: the release's manual
-- run of the Airflow DAG pgdt_dbt, after this migration, builds dbt_prod.register_source_document from the same CSV. The census of #2138 found
-- dbt_prod.source_catalog a table owned by dbt_runner in a schema dbt_runner owns, with no grant (no ACL entry), no dependant but
-- canonical.source_catalog (which migrate_202612250001 drops before this file runs), no routine and no policy naming it, and no row of
-- metadata.table_catalog or metadata.column_catalog; dbt_dev.source_catalog was absent.
--
-- What it does. For each of the two relations: if it is absent, a NOTICE and no drop. Otherwise it asserts that it is a table, that nothing depends
-- on it, that no routine names it (a routine naming metadata.source_catalog, which stays, is no reason to refuse), that no policy is on it, that no
-- catalogue row names it, and that the running role may act as the schema's owner (pgdt_migrator holds dbt_runner WITH SET TRUE, INHERIT FALSE:
-- db/flyway/handover_warehouse.sql, step 6); then, as that owner, DROP TABLE (RESTRICT), and back to the running role. Last it asserts that both
-- relations and every catalogue row naming them are gone. No grant, role or other relation changes; metadata.source_catalog is not touched.
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612250002_drop_source_catalog_seed_before.sql (Flyway's history row for 202612250002; the rows come back from the CSV).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612250002 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the drop, for each relation
DO $$
DECLARE
  me text := current_user;
  s text;
  v oid;
  kind "char";
  schema_owner oid;
  got text;
BEGIN
  FOREACH s IN ARRAY ARRAY['dbt_prod', 'dbt_dev'] LOOP
    v := NULL;
    SELECT c.oid, c.relkind, n.nspowner INTO v, kind, schema_owner
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = s AND c.relname = 'source_catalog';
    IF v IS NULL THEN
      RAISE NOTICE 'migrate_202612250002: %.source_catalog is absent: nothing to drop', s;
      CONTINUE;
    END IF;
    IF kind <> 'r' THEN
      RAISE EXCEPTION 'migrate_202612250002: %.source_catalog is not a table (relkind %)', s, kind;
    END IF;
    SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO got
      FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
     WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v AND w.ev_class <> v;
    IF got IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612250002: % depend(s) on %.source_catalog', got, s;
    END IF;
    SELECT string_agg(p.oid::regprocedure::text, ', ') INTO got FROM pg_proc p WHERE p.prosrc ~* (s || '\.source_catalog');
    IF got IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612250002: these routines name %.source_catalog: %', s, got;
    END IF;
    SELECT string_agg(pol.polname::text, ', ') INTO got FROM pg_policy pol WHERE pol.polrelid = v;
    IF got IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612250002: these policies are on %.source_catalog: %', s, got;
    END IF;
    IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = s AND table_name = 'source_catalog')
       OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE schema_name = s AND table_name = 'source_catalog') THEN
      RAISE EXCEPTION 'migrate_202612250002: a catalogue row names %.source_catalog, which the census of #2138 did not find', s;
    END IF;
    IF NOT pg_has_role(current_user, schema_owner, 'SET') THEN
      RAISE EXCEPTION 'migrate_202612250002: % neither owns % nor may act as its owner %', current_user, s, schema_owner::regrole;
    END IF;

    EXECUTE format('SET LOCAL ROLE %I', pg_get_userbyid(schema_owner));
    EXECUTE format('DROP TABLE %I.source_catalog', s);
    EXECUTE format('SET LOCAL ROLE %I', me);
  END LOOP;
END $$;

-- 2. the assertion
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname IN ('dbt_prod', 'dbt_dev') AND c.relname = 'source_catalog') THEN
    RAISE EXCEPTION 'migrate_202612250002: a relation source_catalog still exists in dbt_prod or dbt_dev';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name IN ('dbt_prod', 'dbt_dev') AND table_name = 'source_catalog')
     OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE schema_name IN ('dbt_prod', 'dbt_dev') AND table_name = 'source_catalog') THEN
    RAISE EXCEPTION 'migrate_202612250002: the catalogue still has a row for source_catalog in dbt_prod or dbt_dev';
  END IF;
  IF to_regclass('metadata.source_catalog') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612250002: metadata.source_catalog, the ingest provenance ledger, is gone';
  END IF;
END $$;
