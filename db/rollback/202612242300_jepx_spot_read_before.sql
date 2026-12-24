-- Reversal of migrate_202612242300: dbt's layer role pgdt_transform no longer reads public_data.jepx_spot.
--
-- What it does: revokes SELECT on public_data.jepx_spot from pgdt_transform and deletes Flyway's history row for 202612242300. pgdt_read keeps its
-- SELECT: migrate_072 gave it every relation of public_data, and the migration granted it only where the closing NOTICE said so; revoke that one by
-- hand (REVOKE SELECT ON public_data.jepx_spot FROM pgdt_read;) if the NOTICE named it.
--
-- Order. Revert the pull request of #2082 first: the source's tests and freshness and the pgdt_pub build read the table.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242300 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

REVOKE SELECT ON public_data.jepx_spot FROM pgdt_transform;
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242300';
