-- migrate_202612221200: public_data.flow_measured_audit, the staging relation of the flow family's Write-Audit-Publish (#1460, epic #1397)
--
-- Why. The flow loaders wrote a released year straight into public_data.flow_measured, and that table's asset event started pgdt_dbt before any
-- check had looked at the year. Now a scheduled load stages the year here (dt/ingest/flow_reload.py, stage_script), dbt's tests audit it
-- (dbt/models/sources_inputs.yml, source public_data_audit; dbt/tests/audit/), and only a green audit lets dt/ingest/flow_publish.py reload it into
-- flow_measured through flow_reload.run_reload, deleting the staged rows in the same transaction. The table is in public_data because pgdt_migrator
-- cannot create a schema (#1453).
--
-- What it does:
--   public_data.flow_measured_audit   flow_measured's columns (LIKE, with their defaults and not-null constraints, no key: a repeated key is what
--                                     the audit's uniqueness test finds), then declared_fiscal_year (the one year the load replaces) and staged_at.
--                                     Unpartitioned; an index on (utility, declared_fiscal_year), the stage's and the publish's one filter.
--   Every grant but the owner's is stripped. The roles that write flow_measured (each holder of INSERT on it, read from pg_class, never typed)
--   get on the new table exactly the privileges each holds on flow_measured; pgdt_transform, dbt's layer role, gets SELECT (dbt/grants.yml,
--   select_by_migration "202612221200"). The table is catalogued in metadata.table_catalog, usage source like flow_measured.
--
-- Needs migrate_002 (flow_measured), 079 (pgdt_transform) and the handover (pgdt_migrator owns public_data and metadata). It stops at its first
-- statements if flow_measured or pgdt_transform is missing, no role holds INSERT on flow_measured, the running role cannot create in public_data,
-- or the table exists already. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with
-- assertions: the table is there with flow_measured's columns first and its two own; each grant on it is one this migration makes; each writer
-- holds what it holds on flow_measured; the catalogue row is there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: DROP TABLE public_data.flow_measured_audit; DELETE FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name =
-- 'flow_measured_audit'; and Flyway's history row for 202612221200. Revert the loaders' pull request first: a staging load stops without the table.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612221200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions
DO $$
BEGIN
  IF to_regclass('public_data.flow_measured') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612221200: public_data.flow_measured does not exist (migrate_002)';
  END IF;
  IF to_regrole('pgdt_transform') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612221200: the role pgdt_transform does not exist (migrate_079)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a
                  WHERE c.oid = 'public_data.flow_measured'::regclass AND a.grantee NOT IN (0, c.relowner) AND a.privilege_type = 'INSERT') THEN
    RAISE EXCEPTION 'migrate_202612221200: no role but the owner holds INSERT on public_data.flow_measured, so there is no loader role to grant to';
  END IF;
  IF NOT has_schema_privilege(current_user, 'public_data', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_202612221200: the running role % cannot create in public_data', current_user;
  END IF;
  IF to_regclass('public_data.flow_measured_audit') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221200: public_data.flow_measured_audit exists already';
  END IF;
END $$;

-- 2. the table
CREATE TABLE public_data.flow_measured_audit (
  LIKE public_data.flow_measured INCLUDING DEFAULTS,
  declared_fiscal_year int         NOT NULL,
  staged_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX flow_measured_audit_utility_year ON public_data.flow_measured_audit (utility, declared_fiscal_year);
COMMENT ON TABLE public_data.flow_measured_audit IS 'The flow family''s staged, unpublished years (Write-Audit-Publish, #1460): a load with --stage writes a (utility, declared_fiscal_year) here, dbt''s tests audit it, and dt/ingest/flow_publish.py reloads it into public_data.flow_measured and deletes it. No model reads it. migrate_202612221200.';
COMMENT ON COLUMN public_data.flow_measured_audit.declared_fiscal_year IS 'The one fiscal year the staged load replaces; fiscal_year may be the year before or after it (a spill).';
COMMENT ON COLUMN public_data.flow_measured_audit.staged_at IS 'When the stage wrote the row.';

-- 3. the grants: every grant but the owner's stripped, then each writer of flow_measured's own privileges, read from the catalogue, and SELECT for dbt
DO $$
DECLARE
  g regrole;
  p text;
BEGIN
  EXECUTE 'REVOKE ALL ON public_data.flow_measured_audit FROM PUBLIC';
  FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
            WHERE c.oid = 'public_data.flow_measured_audit'::regclass AND a.grantee NOT IN (0, c.relowner)
  LOOP
    EXECUTE format('REVOKE ALL ON public_data.flow_measured_audit FROM %s', g);
  END LOOP;
  FOR g, p IN SELECT DISTINCT a.grantee::regrole, a.privilege_type FROM pg_class c, aclexplode(c.relacl) a
               WHERE c.oid = 'public_data.flow_measured'::regclass AND a.grantee NOT IN (0, c.relowner)
                 AND a.grantee IN (SELECT w.grantee FROM aclexplode((SELECT relacl FROM pg_class WHERE oid = 'public_data.flow_measured'::regclass)) w
                                    WHERE w.privilege_type = 'INSERT')
  LOOP
    EXECUTE format('GRANT %s ON public_data.flow_measured_audit TO %s', p, g);
  END LOOP;
END $$;
GRANT SELECT ON public_data.flow_measured_audit TO pgdt_transform;

-- 4. the catalogue row
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
VALUES ('public_data', 'flow_measured_audit', NULL, 'source',
        'The flow family''s staged, unpublished years: written by a load with --stage, audited by dbt, published into flow_measured by dt/ingest/flow_publish.py',
        'migrate_202612221200', 'public', 'platform')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- flow_measured's columns, in its order, then the two of the audit
  IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid = 'public_data.flow_measured_audit'::regclass AND attnum > 0 AND NOT attisdropped)
     IS DISTINCT FROM
     (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid = 'public_data.flow_measured'::regclass AND attnum > 0 AND NOT attisdropped)
       || ARRAY['declared_fiscal_year', 'staged_at'] THEN
    RAISE EXCEPTION 'migrate_202612221200: the audit table''s columns are not flow_measured''s followed by declared_fiscal_year and staged_at';
  END IF;

  -- each grant on it: a writer's privilege it holds on flow_measured, or pgdt_transform's SELECT; nothing for PUBLIC or anyone else
  SELECT string_agg(coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'public_data.flow_measured_audit'::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND a.privilege_type = 'SELECT')
     AND NOT EXISTS (SELECT 1 FROM pg_class m, aclexplode(m.relacl) f
                      WHERE m.oid = 'public_data.flow_measured'::regclass AND f.grantee = a.grantee AND f.privilege_type = a.privilege_type
                        AND a.grantee IN (SELECT w.grantee FROM aclexplode(m.relacl) w WHERE w.privilege_type = 'INSERT'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221200: a grant on the audit table is not one this migration makes: %', bad;
  END IF;

  -- each writer of flow_measured holds on the audit table every privilege it holds there
  SELECT string_agg(f.grantee::regrole::text || ':' || f.privilege_type, ', ') INTO bad
    FROM pg_class m, aclexplode(m.relacl) f
   WHERE m.oid = 'public_data.flow_measured'::regclass AND f.grantee NOT IN (0, m.relowner)
     AND f.grantee IN (SELECT w.grantee FROM aclexplode(m.relacl) w WHERE w.privilege_type = 'INSERT')
     AND NOT EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a
                      WHERE c.oid = 'public_data.flow_measured_audit'::regclass AND a.grantee = f.grantee AND a.privilege_type = f.privilege_type);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221200: a writer of flow_measured lacks on the audit table: %', bad;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM metadata.table_catalog WHERE schema_name = 'public_data' AND table_name = 'flow_measured_audit') THEN
    RAISE EXCEPTION 'migrate_202612221200: the catalogue row of public_data.flow_measured_audit is missing';
  END IF;
END $$;
