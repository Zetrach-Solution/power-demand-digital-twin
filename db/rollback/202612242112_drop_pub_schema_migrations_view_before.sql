-- Reversal of migrate_pub_202612242112: pgdt_pub's view metadata.schema_migrations again, with its INSTEAD OF DELETE trigger and function.
--
-- What it does: creates the view, its comment, the function metadata.schema_migrations_delete() and the trigger schema_migrations_delete with the
-- text of db/pub/migrate_pub_012_schema_migrations_view.sql (steps 4 and 5), as pub_owner, which owns them as migrate_pub_012 made them; then deletes
-- Flyway's history row for 202612242112. metadata.schema_migrations_before_flyway was never dropped, and pub_owner kept SELECT on Flyway's history,
-- so nothing else comes back.
--
-- Order. Revert the pull request of #2011 first: it brings back the readers of the view (db/pub/apply_pub.py's applied() and its callers).
--
-- A database write: the Lead runs it under its own GO, on pgdt_pub only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'the rollback of migrate_pub_202612242112 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

SET ROLE pub_owner;

CREATE VIEW metadata.schema_migrations AS
  SELECT b.version, b.filename, b.sha256, b.applied_at
    FROM metadata.schema_migrations_before_flyway b
  UNION ALL
  SELECT 'pub_' || CASE WHEN length(f.version) < 3 THEN lpad(f.version, 3, '0') ELSE f.version END,
         f.script::text,
         NULL::text,
         f.installed_on::timestamptz
    FROM metadata.flyway_schema_history f
   WHERE f.type = 'SQL' AND f.success AND f.version IS NOT NULL;

COMMENT ON VIEW metadata.schema_migrations IS
  'The migration ledger of pgdt_pub: the rows of metadata.schema_migrations_before_flyway (up to the baseline, pub_011), then Flyway''s successful versioned SQL migrations as pub_NNN (sha256 null). DELETE removes a row of the history table and refuses a Flyway row: a reversal is a new migration. decision 0064, migrate_pub_012.';

CREATE FUNCTION metadata.schema_migrations_delete() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $f$
BEGIN
  DELETE FROM metadata.schema_migrations_before_flyway
   WHERE version = OLD.version AND filename = OLD.filename AND applied_at = OLD.applied_at;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'metadata.schema_migrations: version % was applied by Flyway, which has no undo; a reversal is a new migration', OLD.version;
  END IF;
  RETURN OLD;
END
$f$;

CREATE TRIGGER schema_migrations_delete INSTEAD OF DELETE ON metadata.schema_migrations
  FOR EACH ROW EXECUTE FUNCTION metadata.schema_migrations_delete();

RESET ROLE;

DELETE FROM metadata.flyway_schema_history WHERE version = '202612242112';
