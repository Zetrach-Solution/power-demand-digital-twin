-- Reversal of migrate_202612211200: the schemas dbt_dev_elementary and dbt_prod_elementary are dropped, with what elementary wrote in them.
--
-- Order. Switch elementary off first (dbt/dbt_project.yml, models.elementary.+enabled false) and let the Airflow clone take that project, so no dbt
-- run writes either schema after this file. What elementary wrote there (its models, run results and test history) goes with the schemas: it is
-- dbt's own record of its runs, rebuilt by the next runs once elementary is on again, and no other object reads it (the file stops if one does).
--
-- The Lead runs it under its own GO, as the superuser (pgdt_migrator owns neither schema), on the warehouse of record only, in one transaction, when
-- no dbt run is in progress:
--   DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/rollback/202612211200_elementary_schemas_before.sql
-- then deletes Flyway's history row for 202612211200.

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612211200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- the stop rule: nothing outside the two schemas depends on an object in them
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(DISTINCT pg_describe_object(d.classid, d.objid, d.objsubid), ', ') INTO bad
    FROM pg_depend d
    JOIN pg_class c ON d.refclassid = 'pg_class'::regclass AND c.oid = d.refobjid
    JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname IN ('dbt_dev_elementary', 'dbt_prod_elementary')
    JOIN pg_rewrite w ON d.classid = 'pg_rewrite'::regclass AND w.oid = d.objid
    JOIN pg_class v ON v.oid = w.ev_class
    JOIN pg_namespace vn ON vn.oid = v.relnamespace
   WHERE vn.nspname NOT IN ('dbt_dev_elementary', 'dbt_prod_elementary');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'the rollback of migrate_202612211200: % read(s) an elementary schema; nothing dropped', bad;
  END IF;
END $$;

DROP SCHEMA IF EXISTS dbt_dev_elementary CASCADE;
DROP SCHEMA IF EXISTS dbt_prod_elementary CASCADE;

DO $$
BEGIN
  IF to_regnamespace('dbt_dev_elementary') IS NOT NULL OR to_regnamespace('dbt_prod_elementary') IS NOT NULL THEN
    RAISE EXCEPTION 'the rollback of migrate_202612211200 left an elementary schema in place';
  END IF;
END $$;
