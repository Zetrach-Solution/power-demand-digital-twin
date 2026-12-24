-- migrate_pub_202612242000: the retention task's role (issue #1974, parent #1314; the project lead's ruling of 2026-12-24 on #1314, decision 0055)
--
-- Hand-written. The DAG pgdt_record_retention runs dt/publish/retention.py daily: it anonymises a member's scenario runs once the member has sent
-- no request for the period of scenario.scenario_run, and deletes the access log's rows older than the period of metadata.access_log (both periods
-- are the tables' `retention` meta in dbt/models/published/metadata.yml). It logs in as this role, and refuses any other current_user.
--
-- What it creates:
--   * the column scenario.scenario_run.anonymised_at, nullable timestamptz: when retention anonymised the run, null for every other run. No default,
--     no backfill. Anonymising sets subject to 'anonymised', display_name and every string value of spec_json->'parameters' to null, re-keys spec_hash
--     over the redacted spec, and sets this marker (the Lead's ruling of 2026-12-24 on #1974);
--   * the login role pub_retention, LOGIN NOINHERIT and no other attribute, with CONNECT, USAGE on metadata and scenario and nothing else but:
--       metadata.access_log    SELECT (entry_id, at, subject) and DELETE. entry_id is the key a batch of at most 5,000 rows is deleted by;
--       scenario.scenario_run  SELECT (run_id, subject, created_at, spec_json, anonymised_at) and UPDATE (subject, display_name, spec_json,
--                              spec_hash, anonymised_at), through a FOR SELECT and a FOR UPDATE policy TO pub_retention USING (true): row-level
--                              security is forced on the table, and retention reads every organisation's runs.
--     No password: the deployment sets one out of band, as for every login role. It inserts nothing and deletes no run;
--   * the index metadata.access_log (subject, at), for the last-request check, under a lock timeout.
-- pub_log_w's grants and every API role's are unchanged; the closing block reads that back.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates the role (CREATEROLE) and the rest as pub_owner, which
-- needs CONNECT WITH GRANT OPTION on the database (db/flyway/handover_pub.sql gives it; this file stops, naming it, when it is missing).
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any run is anonymised): DROP POLICY scenario_run_retention_read ON scenario.scenario_run;  DROP POLICY scenario_run_retention_anonymise
--   ON scenario.scenario_run;  REVOKE ALL ON scenario.scenario_run, metadata.access_log FROM pub_retention;  REVOKE USAGE ON SCHEMA scenario, metadata
--   FROM pub_retention;  REVOKE CONNECT ON DATABASE pgdt_pub FROM pub_retention;  DROP ROLE pub_retention;  DROP INDEX metadata.access_log_subject_at;
--   ALTER TABLE scenario.scenario_run DROP COLUMN anonymised_at;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, after migrate_pub_202612231900, and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612242000 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('scenario.scenario_run') IS NULL OR to_regclass('metadata.access_log') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: scenario.scenario_run or metadata.access_log does not exist';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND column_name = 'anonymised_at') THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: scenario.scenario_run already has the column anonymised_at';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policies WHERE 'pub_retention' = ANY (roles)) THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: a policy for pub_retention already exists';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_owner cannot grant CONNECT; the database owner runs GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION first';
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
  'The DAG pgdt_record_retention (dt/publish/retention.py): deletes metadata.access_log rows past their period and anonymises scenario.scenario_run rows of a member with no request in theirs. No password in the repository. migrate_pub_202612242000.';

SET ROLE pub_owner;
SET LOCAL lock_timeout = '10s';

-- 2. the marker of an anonymised run, null until retention anonymises it
ALTER TABLE scenario.scenario_run ADD COLUMN anonymised_at timestamptz;
COMMENT ON COLUMN scenario.scenario_run.anonymised_at IS 'When dt/publish/retention.py anonymised the run (subject, display_name and the string parameters of spec_json removed, spec_hash re-keyed); null for every other run. migrate_pub_202612242000.';

-- 3. the last-request check reads the log by subject and time
CREATE INDEX access_log_subject_at ON metadata.access_log (subject, at);

-- 4. row-level security: retention reads and anonymises every organisation's runs
CREATE POLICY scenario_run_retention_read ON scenario.scenario_run FOR SELECT TO pub_retention
  USING (true);
CREATE POLICY scenario_run_retention_anonymise ON scenario.scenario_run FOR UPDATE TO pub_retention
  USING (true);

-- 5. the grants: CONNECT, USAGE, the columns the two rules read, DELETE on the log and UPDATE of the five columns anonymising writes
GRANT CONNECT ON DATABASE pgdt_pub TO pub_retention;
GRANT USAGE ON SCHEMA metadata, scenario TO pub_retention;
GRANT SELECT (entry_id, at, subject), DELETE ON metadata.access_log TO pub_retention;
GRANT SELECT (run_id, subject, created_at, spec_json, anonymised_at) ON scenario.scenario_run TO pub_retention;
GRANT UPDATE (subject, display_name, spec_json, spec_hash, anonymised_at) ON scenario.scenario_run TO pub_retention;

RESET ROLE;

-- 6. closing assertions: the column, the index, the policies and the privileges are read back
DO $$
DECLARE
  bad text;
BEGIN
  IF (SELECT array_agg(column_name::text || ':' || data_type || ':' || is_nullable ORDER BY ordinal_position) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND ordinal_position > 13)
       IS DISTINCT FROM ARRAY['base_build:text:YES', 'anonymised_at:timestamp with time zone:YES'] THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: scenario.scenario_run does not end in base_build and the nullable column anonymised_at';
  END IF;
  IF (SELECT pg_get_indexdef('metadata.access_log_subject_at'::regclass)) NOT LIKE '%ON metadata.access_log USING btree (subject, at)' THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: the index metadata.access_log_subject_at is not on (subject, at)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_retention' AND rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolcreatedb
                   AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_retention is not a plain LOGIN NOINHERIT role';
  END IF;
  IF NOT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = 'scenario.scenario_run'::regclass) THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: row-level security is no longer enabled and forced on scenario.scenario_run';
  END IF;
  IF (SELECT array_agg(policyname::text || ':' || cmd ORDER BY policyname) FROM pg_policies WHERE 'pub_retention' = ANY (roles))
       IS DISTINCT FROM ARRAY['scenario_run_retention_anonymise:UPDATE', 'scenario_run_retention_read:SELECT'] THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: the policies of pub_retention are not one SELECT and one UPDATE policy on scenario.scenario_run';
  END IF;
  IF NOT (has_database_privilege('pub_retention', current_database(), 'CONNECT') AND has_schema_privilege('pub_retention', 'metadata', 'USAGE')
          AND has_schema_privilege('pub_retention', 'scenario', 'USAGE') AND has_table_privilege('pub_retention', 'metadata.access_log', 'DELETE')) THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_retention cannot connect, use the two schemas or delete from the access log';
  END IF;
  -- the exact columns of each privilege
  IF (SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) FROM information_schema.columns
       WHERE table_schema = 'metadata' AND table_name = 'access_log' AND has_column_privilege('pub_retention', 'metadata.access_log', column_name::text, 'SELECT'))
       IS DISTINCT FROM 'at,entry_id,subject'
     OR (SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND has_column_privilege('pub_retention', 'scenario.scenario_run', column_name::text, 'SELECT'))
       IS DISTINCT FROM 'anonymised_at,created_at,run_id,spec_json,subject'
     OR (SELECT string_agg(column_name::text, ',' ORDER BY column_name::text) FROM information_schema.columns
       WHERE table_schema = 'scenario' AND table_name = 'scenario_run' AND has_column_privilege('pub_retention', 'scenario.scenario_run', column_name::text, 'UPDATE'))
       IS DISTINCT FROM 'anonymised_at,display_name,spec_hash,spec_json,subject' THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_retention does not read and update exactly the columns this migration grants';
  END IF;
  -- nothing else: no other table-wide privilege, no INSERT, no CREATE, no schema of the read models
  SELECT string_agg(t || ':' || p, ',') INTO bad FROM unnest(ARRAY['metadata.access_log', 'scenario.scenario_run']) t,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_retention', t, p) AND (t, p) <> ('metadata.access_log', 'DELETE');
  IF bad IS NOT NULL OR has_any_column_privilege('pub_retention', 'metadata.access_log', 'INSERT,UPDATE,REFERENCES')
     OR has_any_column_privilege('pub_retention', 'scenario.scenario_run', 'INSERT,REFERENCES')
     OR has_schema_privilege('pub_retention', 'metadata', 'CREATE') OR has_schema_privilege('pub_retention', 'scenario', 'CREATE')
     OR has_database_privilege('pub_retention', current_database(), 'CREATE,TEMPORARY') THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_retention holds more than this migration grants (%)', coalesce(bad, 'a column, schema or database privilege');
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'tenancy']) s WHERE has_schema_privilege('pub_retention', s, 'USAGE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_retention may use a schema of the read models (%)', bad;
  END IF;
  -- migrate_pub_007's: the gate's log role still inserts only, and no API role reaches the log
  IF NOT has_table_privilege('pub_log_w', 'metadata.access_log', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_log_w lost INSERT on metadata.access_log';
  END IF;
  SELECT string_agg(p, ',') INTO bad FROM unnest(ARRAY['SELECT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_log_w', 'metadata.access_log', p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: pub_log_w holds % on metadata.access_log', bad;
  END IF;
  SELECT string_agg(r || ':' || p, ',') INTO bad FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_scenario_w', 'pub_scenario_runner']) r,
         unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p
   WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) AND has_table_privilege(r, 'metadata.access_log', p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: an API role can reach metadata.access_log: %', bad;
  END IF;
  -- and no API role gains a column anonymising writes
  SELECT string_agg(r || ':' || c, ',') INTO bad FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_scenario_w', 'pub_scenario_runner']) r,
         unnest(ARRAY['subject', 'spec_json', 'spec_hash', 'anonymised_at']) c
   WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) AND has_column_privilege(r, 'scenario.scenario_run', c, 'UPDATE');
  IF bad IS NOT NULL OR has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'DELETE') OR has_table_privilege('pub_scenario_runner', 'scenario.scenario_run', 'DELETE') THEN
    RAISE EXCEPTION 'migrate_pub_202612242000: an API role may update or delete what retention writes (%)', coalesce(bad, 'DELETE');
  END IF;
END $$;
