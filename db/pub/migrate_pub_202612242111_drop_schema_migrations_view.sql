-- migrate_pub_202612242111: the view metadata.schema_migrations of pgdt_pub, with its INSTEAD OF DELETE trigger and function, is dropped; Flyway's
-- history, metadata.flyway_schema_history, is the one record of the migrations applied (#2011, parent #1394; decision 0064)
--
-- Why. One record per concept. migrate_pub_012 kept the old ledger's name as a union view over metadata.schema_migrations_before_flyway and
-- Flyway's history, so the readers of that day need not change. Expand and contract: the readers moved to Flyway's history in the same change as
-- this file (db/pub/archive_pub.py, make_snapshot.py, restore_check.py and restore_drill.py through apply_pub.history), and the census of #2011
-- found no other reader in this repository (no dt/, orchestration/, web/, conf/ or dbt model) and no pub migration after 012 that depends on it.
-- The view also broke the release snapshot: it takes no INSERT, so no COPY could restore it.
--
-- What it does. If the view is absent, a NOTICE and nothing else. Otherwise it asserts that the relation is a view owned by pub_owner, that it reads
-- metadata.schema_migrations_before_flyway and metadata.flyway_schema_history and nothing else, that nothing depends on it but its own trigger, that
-- no routine but its trigger function names it, and that the running role acts for pub_owner; then DROP VIEW and DROP FUNCTION, both RESTRICT,
-- and asserts that both are gone. The table metadata.schema_migrations_before_flyway stays: it is the append-only record up to the baseline (pub_011).
-- It grants and revokes nothing.
--
-- The reversal lines `DELETE FROM metadata.schema_migrations ...` in pub_002 to pub_011 are records of what ran then, never edited.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), a member of pub_owner (db/flyway/handover_pub.sql).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal: db/rollback/202612242111_drop_pub_schema_migrations_view_before.sql (the view, its function and trigger as migrate_pub_012 made them,
-- and Flyway's history row for 202612242111).

-- 0. the refusal: this is the publication database and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612242111 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the drop
DO $$
DECLARE
  v oid := to_regclass('metadata.schema_migrations');
  f oid := to_regprocedure('metadata.schema_migrations_delete()');
  kind "char";
  owner_ text;
  got text;
BEGIN
  IF v IS NULL THEN
    RAISE NOTICE 'migrate_pub_202612242111: metadata.schema_migrations is absent: nothing to drop';
    RETURN;
  END IF;
  SELECT c.relkind, c.relowner::regrole::text INTO kind, owner_ FROM pg_class c WHERE c.oid = v;
  IF kind <> 'v' OR owner_ <> 'pub_owner' THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: metadata.schema_migrations is relkind % owned by %, not a view owned by pub_owner', kind, owner_;
  END IF;
  -- named schema.relation by hand: Flyway's defaultSchema puts metadata on the search_path, where regclass::text drops the schema
  SELECT string_agg(DISTINCT n.nspname || '.' || c.relname, ', ' ORDER BY n.nspname || '.' || c.relname) INTO got
    FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
    JOIN pg_class c ON c.oid = d.refobjid JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE w.ev_class = v AND d.refobjid <> w.ev_class;
  IF got IS DISTINCT FROM 'metadata.flyway_schema_history, metadata.schema_migrations_before_flyway' THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: metadata.schema_migrations reads % (expected the history table and Flyway''s history alone)', coalesce(got, 'nothing');
  END IF;
  SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO got
    FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
   WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = v AND w.ev_class <> v;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: % depend(s) on metadata.schema_migrations', got;
  END IF;
  SELECT string_agg(t.tgname::text, ', ') INTO got FROM pg_trigger t
   WHERE t.tgrelid = v AND NOT t.tgisinternal AND (t.tgname <> 'schema_migrations_delete' OR t.tgfoid IS DISTINCT FROM f);
  IF got IS NOT NULL OR f IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: the triggers on metadata.schema_migrations are not its one INSTEAD OF DELETE trigger: %', coalesce(got, 'its function is missing');
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO got FROM pg_proc p
   WHERE p.prosrc ~* 'schema_migrations([^_a-z0-9]|$)' AND p.oid <> f;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: these routines name metadata.schema_migrations: %', got;
  END IF;
  SELECT string_agg(DISTINCT d.classid::regclass::text, ', ') INTO got FROM pg_depend d
   WHERE d.refclassid = 'pg_proc'::regclass AND d.refobjid = f AND d.classid <> 'pg_trigger'::regclass;
  IF got IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: objects of % depend on metadata.schema_migrations_delete()', got;
  END IF;
  IF (SELECT p.proowner::regrole::text FROM pg_proc p WHERE p.oid = f) <> 'pub_owner' THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: metadata.schema_migrations_delete() is not owned by pub_owner';
  END IF;
  IF NOT pg_has_role(current_user, 'pub_owner', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: % does not act for pub_owner, the owner of metadata.schema_migrations', current_user;
  END IF;

  DROP VIEW metadata.schema_migrations;
  DROP FUNCTION metadata.schema_migrations_delete();
END $$;

-- 2. the assertion
DO $$
BEGIN
  IF to_regclass('metadata.schema_migrations') IS NOT NULL OR to_regprocedure('metadata.schema_migrations_delete()') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: metadata.schema_migrations or metadata.schema_migrations_delete() still exists';
  END IF;
  IF to_regclass('metadata.schema_migrations_before_flyway') IS NULL OR to_regclass('metadata.flyway_schema_history') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242111: the history table or Flyway''s history is missing';
  END IF;
END $$;
