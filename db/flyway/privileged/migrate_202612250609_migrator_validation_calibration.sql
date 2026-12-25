-- privileged 202612250609: pgdt_migrator may create in validation, grant USAGE on it and grant SELECT on TEPCO's measured banks, so that the warehouse's
-- migrate_202612181410 (the calibration step's reads as pgdt_engine) runs as Flyway's role (#2192, #479)
--
-- The privileged migration lane (RUNBOOK.md, "Migrations through Flyway", the privileged lane): db/flyway/privileged.toml, its own history
-- metadata.flyway_schema_history_privileged, applied by the release's deploy job as the administrative login of the secret PGDT_DB_ADMIN_DSN, before
-- the warehouse's own files. validation was never handed over to pgdt_migrator (db/flyway/handover_warehouse.sql; migrate_082's header): the
-- superuser still owns it, so only an administrative login can give these rights. The project lead's approval of the pull request that adds this
-- file is the consent to each grant below.
--
-- What it grants, to pgdt_migrator and to no one else (migrate_202612181410's preconditions, its header's Needs):
--   CREATE on the schema validation                                 the view validation.v_tepco_truth_key
--   USAGE on the schema validation, WITH GRANT OPTION               pgdt_engine's USAGE on validation
--   SELECT on validation.tepco_bank_fy2024_full, WITH GRANT OPTION  pgdt_engine's read of TEPCO's measured banks
-- pgdt_migrator already reads validation.station_key_map, through the handover's grant for canonical.v_station_key_master (migrate_202612181410's header).
--
-- Idempotent: a GRANT that is already held changes nothing, so a second run is harmless, and the closing block asserts the result either way. It runs
-- on the warehouse of record and nowhere else. No transaction control: Flyway runs it in one transaction.
-- Reversal (as the administrative login, in one transaction, only while no migration that relies on these rights is pending):
--   REVOKE SELECT ON validation.tepco_bank_fy2024_full FROM pgdt_migrator CASCADE; REVOKE USAGE, CREATE ON SCHEMA validation FROM pgdt_migrator CASCADE;
--   and the history row of 202612250609 in metadata.flyway_schema_history_privileged.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'privileged 202612250609 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the role, the schema and the relation
DO $$
BEGIN
  IF to_regrole('pgdt_migrator') IS NULL THEN
    RAISE EXCEPTION 'privileged 202612250609: the role pgdt_migrator does not exist (decision 0064)';
  END IF;
  IF to_regnamespace('validation') IS NULL OR to_regclass('validation.tepco_bank_fy2024_full') IS NULL THEN
    RAISE EXCEPTION 'privileged 202612250609: the schema validation or the relation validation.tepco_bank_fy2024_full does not exist';
  END IF;
END $$;

-- 2. the grants
GRANT CREATE ON SCHEMA validation TO pgdt_migrator;
GRANT USAGE ON SCHEMA validation TO pgdt_migrator WITH GRANT OPTION;
GRANT SELECT ON validation.tepco_bank_fy2024_full TO pgdt_migrator WITH GRANT OPTION;

-- 3. the proof: pgdt_migrator holds exactly what migrate_202612181410's preconditions ask of it here
DO $$
BEGIN
  IF NOT has_schema_privilege('pgdt_migrator', 'validation', 'CREATE') THEN
    RAISE EXCEPTION 'privileged 202612250609: pgdt_migrator cannot create in validation after the grant';
  END IF;
  IF NOT has_schema_privilege('pgdt_migrator', 'validation', 'USAGE WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'privileged 202612250609: pgdt_migrator cannot grant USAGE on validation after the grant';
  END IF;
  IF NOT has_table_privilege('pgdt_migrator', 'validation.tepco_bank_fy2024_full', 'SELECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'privileged 202612250609: pgdt_migrator cannot grant SELECT on validation.tepco_bank_fy2024_full after the grant';
  END IF;
  RAISE NOTICE 'privileged 202612250609: pgdt_migrator creates in validation, and grants USAGE on it and SELECT on validation.tepco_bank_fy2024_full';
END $$;
