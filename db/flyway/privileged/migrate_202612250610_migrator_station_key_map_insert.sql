-- privileged 202612250610: pgdt_migrator may grant INSERT on validation.station_key_map, and USAGE on a sequence the table takes a value from, so
-- that the warehouse's migrate_202612181600 (the projection's login, pgdt_projection) runs as Flyway's role (#2192, #479)
--
-- The privileged migration lane (RUNBOOK.md, "Migrations through Flyway", the privileged lane), as 202612250609 says. validation was never handed
-- over, so the superuser alone can give this right (migrate_202612181600's header, its Needs). The project lead's approval of the pull request that
-- adds this file is the consent to each grant below.
--
-- What it grants, to pgdt_migrator and to no one else:
--   INSERT on validation.station_key_map, WITH GRANT OPTION   pgdt_projection's INSERT: sync_canonical writes the naming bridge
--   USAGE on each sequence a column of validation.station_key_map takes its default from or is the identity of (pg_attrdef and pg_depend, as
--   migrate_202612181600 finds them), WITH GRANT OPTION, unless pgdt_migrator acts for its owner; today none is expected
-- Not here: revoking INSERT on validation.station_key_map from pgdt_ingest. It must follow migrate_202612181600, which this lane runs before.
--
-- Needs 202612250609 (USAGE on validation). Idempotent, and the closing block asserts the result. It runs on the warehouse of record and nowhere
-- else. No transaction control: Flyway runs it in one transaction.
-- Reversal (as the administrative login, in one transaction, only while migrate_202612181600 is not applied):
--   REVOKE INSERT ON validation.station_key_map FROM pgdt_migrator CASCADE; REVOKE USAGE on each sequence granted here FROM pgdt_migrator CASCADE;
--   and the history row of 202612250610 in metadata.flyway_schema_history_privileged.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'privileged 202612250610 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the role, the relation, and 202612250609's USAGE on validation
DO $$
BEGIN
  IF to_regrole('pgdt_migrator') IS NULL THEN
    RAISE EXCEPTION 'privileged 202612250610: the role pgdt_migrator does not exist (decision 0064)';
  END IF;
  IF to_regclass('validation.station_key_map') IS NULL THEN
    RAISE EXCEPTION 'privileged 202612250610: the relation validation.station_key_map does not exist';
  END IF;
  IF NOT has_schema_privilege('pgdt_migrator', 'validation', 'USAGE') THEN
    RAISE EXCEPTION 'privileged 202612250610: pgdt_migrator has no USAGE on validation (privileged 202612250609 comes first)';
  END IF;
END $$;

-- 2. the grants: the table's, then each sequence's that pgdt_migrator does not already act for
GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION;

CREATE TEMP TABLE p202612250610_sequences ON COMMIT DROP AS
SELECT s.oid, s.relowner
  FROM pg_class s
  JOIN pg_depend d ON d.refclassid = 'pg_class'::regclass AND d.refobjid = s.oid AND d.classid = 'pg_attrdef'::regclass
  JOIN pg_attrdef ad ON ad.oid = d.objid
 WHERE s.relkind = 'S' AND ad.adrelid = 'validation.station_key_map'::regclass
UNION
SELECT s.oid, s.relowner
  FROM pg_class s
  JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid AND d.refclassid = 'pg_class'::regclass AND d.deptype = 'i'
 WHERE s.relkind = 'S' AND d.refobjid = 'validation.station_key_map'::regclass;

DO $$
DECLARE
  s record;
BEGIN
  FOR s IN SELECT oid FROM p202612250610_sequences WHERE NOT pg_has_role('pgdt_migrator', relowner, 'USAGE') ORDER BY oid LOOP
    EXECUTE format('GRANT USAGE ON SEQUENCE %s TO pgdt_migrator WITH GRANT OPTION', s.oid::regclass);
  END LOOP;
END $$;

-- 3. the proof: what migrate_202612181600's preconditions ask of pgdt_migrator on the naming bridge
DO $$
DECLARE
  missing text;
BEGIN
  IF NOT has_table_privilege('pgdt_migrator', 'validation.station_key_map', 'INSERT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'privileged 202612250610: pgdt_migrator cannot grant INSERT on validation.station_key_map after the grant';
  END IF;
  SELECT string_agg(oid::regclass::text, ', ') INTO missing FROM p202612250610_sequences
   WHERE NOT pg_has_role('pgdt_migrator', relowner, 'USAGE') AND NOT has_sequence_privilege('pgdt_migrator', oid, 'USAGE WITH GRANT OPTION');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'privileged 202612250610: pgdt_migrator cannot grant USAGE on the sequences % after the grant', missing;
  END IF;
  RAISE NOTICE 'privileged 202612250610: pgdt_migrator grants INSERT on validation.station_key_map; sequences: %',
    coalesce((SELECT string_agg(oid::regclass::text, ', ') FROM p202612250610_sequences), 'none');
END $$;
