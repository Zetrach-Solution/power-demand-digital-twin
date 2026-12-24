-- migrate_pub_202612242100: the retention task's role (issue #1974, parent #1314; the project lead's ruling of 2026-12-24 on #1314, decision 0055)
--
-- Hand-written. The DAG pgdt_record_retention runs dt/publish/retention.py daily: it deletes the access log's rows older than the period of
-- metadata.access_log (the table's `retention` meta in dbt/models/published/metadata.yml). It logs in as this role, and refuses any other current_user.
-- A member's saved scenario runs are not this role's: the project lead's ruling of 2026-12-24 on #1988 keeps them until members exist
-- (docs/security/retention_schedule.md).
--
-- What it creates:
--   * the login role pub_retention, LOGIN NOINHERIT and no other attribute, with CONNECT, USAGE on metadata and nothing else but:
--       metadata.access_log    SELECT (entry_id, at) and DELETE. entry_id is the key a batch of at most 5,000 rows is deleted by.
--     No password: the deployment sets one out of band, as for every login role. It inserts and updates nothing;
--   * the index metadata.access_log (at), for the batched deletion, under a lock timeout.
-- pub_log_w's grants and every API role's are unchanged; the closing block reads that back.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates the role (CREATEROLE) and the rest as pub_owner, which
-- needs CONNECT WITH GRANT OPTION on the database (db/flyway/handover_pub.sql gives it; this file stops, naming it, when it is missing).
-- The version is the UTC-minute form of db/flyway/migrate.py, above every pgdt_pub version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal: REVOKE ALL ON metadata.access_log FROM pub_retention;  REVOKE USAGE ON SCHEMA metadata FROM pub_retention;
--   REVOKE CONNECT ON DATABASE pgdt_pub FROM pub_retention;  DROP ROLE pub_retention;  DROP INDEX metadata.access_log_at;
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612231900, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612242100 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('metadata.access_log') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: metadata.access_log does not exist';
  END IF;
  IF to_regclass('metadata.access_log_at') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: the index metadata.access_log_at already exists';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_owner cannot grant CONNECT; the database owner runs GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION first';
  END IF;
END $$;

-- 1. the retention role (no password: the deployment sets one). A role restored from a backup's roles.sql (db/pub/grants.yml) is kept as it is.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_retention') THEN
    CREATE ROLE pub_retention LOGIN NOINHERIT;
  END IF;
END $$;
COMMENT ON ROLE pub_retention IS
  'The DAG pgdt_record_retention (dt/publish/retention.py): deletes metadata.access_log rows past their period. No password in the repository. migrate_pub_202612242100.';

SET ROLE pub_owner;
SET LOCAL lock_timeout = '10s';

-- 2. the batched deletion reads the log by time
CREATE INDEX access_log_at ON metadata.access_log (at);

-- 3. the grants: CONNECT, USAGE, the two columns the rule reads and DELETE on the log
GRANT CONNECT ON DATABASE pgdt_pub TO pub_retention;
GRANT USAGE ON SCHEMA metadata TO pub_retention;
GRANT SELECT (entry_id, at), DELETE ON metadata.access_log TO pub_retention;

RESET ROLE;

-- 4. closing assertions: the index and the privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT pg_get_indexdef('metadata.access_log_at'::regclass)) NOT LIKE '%ON metadata.access_log USING btree (at)' THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: the index metadata.access_log_at is not on (at)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_retention' AND rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolcreatedb
                   AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_retention is not a plain LOGIN NOINHERIT role';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policies WHERE 'pub_retention' = ANY (roles)) THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: a policy names pub_retention';
  END IF;
  IF NOT (has_database_privilege('pub_retention', current_database(), 'CONNECT') AND has_schema_privilege('pub_retention', 'metadata', 'USAGE')
          AND has_table_privilege('pub_retention', 'metadata.access_log', 'DELETE')) THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_retention cannot connect, use metadata or delete from the access log';
  END IF;
  -- the exact columns it reads
  IF (SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) FROM information_schema.columns
       WHERE table_schema = 'metadata' AND table_name = 'access_log' AND has_column_privilege('pub_retention', 'metadata.access_log', column_name::text, 'SELECT'))
       IS DISTINCT FROM 'at,entry_id' THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_retention does not read exactly the columns this migration grants';
  END IF;
  -- nothing else: no other table-wide privilege, no INSERT or UPDATE, no CREATE, no other schema
  SELECT string_agg(p, ',') INTO bad FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_retention', 'metadata.access_log', p);
  IF bad IS NOT NULL OR has_any_column_privilege('pub_retention', 'metadata.access_log', 'INSERT,UPDATE,REFERENCES')
     OR has_schema_privilege('pub_retention', 'metadata', 'CREATE') OR has_database_privilege('pub_retention', current_database(), 'CREATE,TEMPORARY') THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_retention holds more than this migration grants (%)', coalesce(bad, 'a column, schema or database privilege');
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'scenario', 'tenancy']) s WHERE has_schema_privilege('pub_retention', s, 'USAGE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_retention may use another schema (%)', bad;
  END IF;
  -- migrate_pub_007's: the gate's log role still inserts only, and no API role reaches the log
  IF NOT has_table_privilege('pub_log_w', 'metadata.access_log', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_log_w lost INSERT on metadata.access_log';
  END IF;
  SELECT string_agg(p, ',') INTO bad FROM unnest(ARRAY['SELECT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_log_w', 'metadata.access_log', p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: pub_log_w holds % on metadata.access_log', bad;
  END IF;
  SELECT string_agg(r || ':' || p, ',') INTO bad FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_scenario_w', 'pub_scenario_runner']) r,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p
   WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) AND has_table_privilege(r, 'metadata.access_log', p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242100: an API role can reach metadata.access_log: %', bad;
  END IF;
END $$;
