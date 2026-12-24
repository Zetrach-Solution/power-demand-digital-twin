-- Reversal of migrate_202612250000: the read layer pgdt_read no longer reads canonical.v_champion_run.
--
-- What it does: revokes SELECT on canonical.v_champion_run from pgdt_read and deletes Flyway's history row for 202612250000. pgdt_transform keeps
-- its SELECT (migrate_202612231600).
--
-- Order. Revert the pull request of #2101 first: db/pub/build_values.sql and db/pub/station_roster_input.sql read the view as pgdt_ops_ro.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612250000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

REVOKE SELECT ON canonical.v_champion_run FROM pgdt_read;
DELETE FROM metadata.flyway_schema_history WHERE version = '202612250000';
