-- migrate_pub_202612152201: the scenario runs of the API write path (decision 0081 points 5.3 and 6; issue #1168, slice 1 of the write path)
--
-- Hand-written. A member submits a scenario spec through the API (POST /v1/scenarios/runs); the API validates it and stores one row here, and
-- a status route reads that row back (the Async Request-Reply pattern of decision 0081 point 5.3). Nothing runs a scenario yet.
--
-- What it creates:
--   * the schema scenario, owned by pub_owner: the namespace of the Iceberg tables of pddt_scenarios.lake, and of this table;
--   * the table scenario.scenario_run: one row per submitted run. run_id is the `run` key pddt_scenarios.lake.write_result takes; spec_hash
--     is the SHA-256 of the spec's RFC 8785 canonical JSON (pddt_scenarios.spec.spec_hash) and spec_json that canonical JSON; organisation
--     is the member's organisation from the verified token (Keycloak Organizations) and subject the token's `sub`, a pseudonym. A run is
--     queued, running, succeeded or failed. organisation and subject are never empty, so a setting left empty after a transaction (a custom
--     setting reverts to '' rather than NULL) matches no row either;
--   * the login role pub_scenario_w, on the pattern of pub_log_w: CONNECT, USAGE on scenario, SELECT and INSERT on the table, nothing else.
--     No password: the deployment sets one out of band (production.sops.env), as for every login role;
--   * row-level security, ENABLE and FORCE: pub_scenario_w reads and inserts only rows whose organisation is the transaction's setting
--     pddt.organisation (dt/api/store.py sets it with set_config(..., true) in each request's one transaction). A missing setting is NULL and
--     matches no row: the write path fails closed. FORCE applies the policies to the owner as well, which has none: pub_owner sees no row.
-- The table is classified in metadata.table_catalog as internal (lab) operational data. The publication database's backups and their drills
-- hold the schema with its rows (db/pub/archive_pub.py SCHEMAS); the release snapshot holds the schema and leaves the rows out
-- (db/pub/make_snapshot.py EXCLUDED_DATA).
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which creates the role (CREATEROLE) and the rest as pub_owner.
-- Two privileges on the database are the database owner's to give, and this file stops, naming them, when they are missing. db/flyway/handover_pub.sql
-- gives them; a pgdt_pub handed over before it did needs them once from the superuser (RUNBOOK.md, "The scenario write role"):
--   GRANT CREATE ON DATABASE pgdt_pub TO pub_owner;                       -- pub_owner creates the schema scenario
--   GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION;    -- pub_owner grants CONNECT to pub_scenario_w (pub_owner cannot log in)
--
-- The version is the UTC-minute form of db/flyway/migrate.py: version_of renders it pub_202612152201, and the view metadata.schema_migrations
-- (migrate_pub_012) shows it the same, because both pad only a version shorter than three digits.
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal (before any row is relied on): DROP SCHEMA scenario CASCADE;  REVOKE CONNECT ON DATABASE pgdt_pub FROM pub_scenario_w;  DROP ROLE pub_scenario_w;
--   DELETE FROM metadata.table_catalog WHERE schema_name = 'scenario' AND table_name = 'scenario_run';  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database and nothing else
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612152201 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('metadata.table_catalog') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: metadata.table_catalog does not exist (migrate_pub_001 has not been applied)';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'scenario') THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the schema scenario already exists';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_owner') THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the role pub_owner is missing (migrate_pub_001 has not been applied)';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CREATE') THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_owner cannot create a schema; the database owner runs GRANT CREATE ON DATABASE pgdt_pub TO pub_owner first';
  END IF;
  IF NOT has_database_privilege('pub_owner', current_database(), 'CONNECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_owner cannot grant CONNECT; the database owner runs GRANT CONNECT ON DATABASE pgdt_pub TO pub_owner WITH GRANT OPTION first';
  END IF;
END $$;

-- 1. the write role (no password: the deployment sets one). A role restored from a backup's roles.sql (db/pub/grants.yml) is kept as it is.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_w') THEN
    CREATE ROLE pub_scenario_w LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
COMMENT ON ROLE pub_scenario_w IS
  'The API''s scenario write path: SELECT and INSERT on scenario.scenario_run, for the rows of the organisation the transaction sets (row-level security). No password in the repository. migrate_pub_202612152201.';

SET ROLE pub_owner;

-- 2. the schema and the table
CREATE SCHEMA scenario AUTHORIZATION pub_owner;
COMMENT ON SCHEMA scenario IS 'the scenario platform (decision 0081): the submitted runs, and the namespace of the Iceberg tables of pddt_scenarios.lake';

CREATE TABLE scenario.scenario_run (
  run_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),                       -- the `run` key of pddt_scenarios.lake.write_result
  spec_hash      text NOT NULL CHECK (spec_hash ~ '^[0-9a-f]{64}$'),                -- pddt_scenarios.spec.spec_hash: SHA-256 of the canonical JSON
  spec_json      jsonb NOT NULL CHECK (jsonb_typeof(spec_json) = 'object'),        -- the canonical JSON (RFC 8785)
  organisation   text NOT NULL CHECK (length(organisation) BETWEEN 1 AND 255),     -- the verified token's organisation (Keycloak Organizations)
  subject        text NOT NULL CHECK (length(subject) BETWEEN 1 AND 255),          -- the token's sub, a pseudonym
  status         text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
  stations       int NOT NULL CHECK (stations >= 0),                               -- the distinct stations the spec names
  modifications  int NOT NULL CHECK (modifications >= 0),                          -- the modifications the spec lists
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz,
  dag_run_id     text,                                                             -- the Airflow run, once one is triggered (a later slice)
  error          text
);
CREATE INDEX scenario_run_organisation_status ON scenario.scenario_run (organisation, status);
COMMENT ON TABLE scenario.scenario_run IS 'one row per scenario run a member submitted through the API; each organisation reads and inserts only its own rows (row-level security on pddt.organisation)';

-- 3. row-level security: the transaction's organisation, and nothing when it is not set
ALTER TABLE scenario.scenario_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE scenario.scenario_run FORCE ROW LEVEL SECURITY;
CREATE POLICY scenario_run_read_own ON scenario.scenario_run FOR SELECT TO pub_scenario_w
  USING (organisation = current_setting('pddt.organisation', true));
CREATE POLICY scenario_run_insert_own ON scenario.scenario_run FOR INSERT TO pub_scenario_w
  WITH CHECK (organisation = current_setting('pddt.organisation', true));

-- 4. the grants: CONNECT, USAGE, SELECT and INSERT, and nothing else
GRANT CONNECT ON DATABASE pgdt_pub TO pub_scenario_w;
GRANT USAGE ON SCHEMA scenario TO pub_scenario_w;
GRANT SELECT, INSERT ON scenario.scenario_run TO pub_scenario_w;

INSERT INTO metadata.table_catalog (schema_name, table_name, description, sensitivity, source)
VALUES ('scenario', 'scenario_run', 'internal operational table: the scenario runs members submitted through the API, one organisation''s rows per transaction (row-level security); left out of the snapshot', 'lab', 'migrate_pub_202612152201');

RESET ROLE;

-- 5. closing assertions: the privileges are read back
DO $$
DECLARE
  bad text;
  refused boolean := false;
BEGIN
  IF (SELECT array_agg(column_name::text ORDER BY ordinal_position) FROM information_schema.columns WHERE table_schema = 'scenario' AND table_name = 'scenario_run')
       IS DISTINCT FROM ARRAY['run_id', 'spec_hash', 'spec_json', 'organisation', 'subject', 'status', 'stations', 'modifications', 'created_at', 'updated_at', 'dag_run_id', 'error'] THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: scenario.scenario_run does not have the columns this migration defines';
  END IF;
  IF (SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname = 'scenario') <> 'pub_owner'
     OR (SELECT relowner::regrole::text FROM pg_class WHERE oid = 'scenario.scenario_run'::regclass) <> 'pub_owner' THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the schema or the table is not owned by pub_owner';
  END IF;
  IF NOT (SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid = 'scenario.scenario_run'::regclass) THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: row-level security is not enabled and forced on scenario.scenario_run';
  END IF;
  IF (SELECT array_agg(policyname::text || ':' || cmd || ':' || array_to_string(roles, ',') ORDER BY policyname) FROM pg_policies WHERE schemaname = 'scenario' AND tablename = 'scenario_run')
       IS DISTINCT FROM ARRAY['scenario_run_insert_own:INSERT:pub_scenario_w', 'scenario_run_read_own:SELECT:pub_scenario_w'] THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the row-level security policies are not exactly one SELECT and one INSERT policy for pub_scenario_w';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pub_scenario_w' AND rolcanlogin AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole
                   AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_scenario_w is not a plain login role (no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS)';
  END IF;
  IF NOT (has_database_privilege('pub_scenario_w', current_database(), 'CONNECT') AND has_schema_privilege('pub_scenario_w', 'scenario', 'USAGE')
          AND has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'SELECT') AND has_table_privilege('pub_scenario_w', 'scenario.scenario_run', 'INSERT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_scenario_w cannot connect, use the schema, read or insert';
  END IF;
  -- nothing else for the write role: no other table privilege, no column grant, no CREATE, no schema of the read models
  SELECT string_agg(p, ',') INTO bad FROM unnest(ARRAY['UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p
   WHERE has_table_privilege('pub_scenario_w', 'scenario.scenario_run', p);
  IF bad IS NOT NULL OR has_any_column_privilege('pub_scenario_w', 'scenario.scenario_run', 'UPDATE,REFERENCES')
     OR has_schema_privilege('pub_scenario_w', 'scenario', 'CREATE') OR has_database_privilege('pub_scenario_w', current_database(), 'CREATE,TEMPORARY') THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_scenario_w holds more than SELECT and INSERT on scenario.scenario_run (%)', coalesce(bad, 'a column, schema or database privilege');
  END IF;
  SELECT string_agg(s, ',') INTO bad FROM unnest(ARRAY['pub', 'pub_internal', 'metadata', 'tenancy']) s
   WHERE has_schema_privilege('pub_scenario_w', s, 'USAGE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: pub_scenario_w may use a schema of the read models (%)', bad;
  END IF;
  -- and nothing on the schema for the read and log roles
  SELECT string_agg(r, ',') INTO bad FROM unnest(ARRAY['pub_api_ro', 'pub_api_internal', 'pub_log_w', 'pub_log_r']) r
   WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r)
     AND (has_schema_privilege(r, 'scenario', 'USAGE') OR has_any_column_privilege(r, 'scenario.scenario_run', 'SELECT,INSERT,UPDATE,REFERENCES'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: a read or log role holds a privilege on the schema scenario (%)', bad;
  END IF;
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'scenario' AND table_name = 'scenario_run' AND sensitivity = 'lab' AND source = 'migrate_pub_202612152201') <> 1 THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the catalogue row of scenario.scenario_run is not (scenario, lab) with this source';
  END IF;
  -- FORCE holds: the owner, which has no policy, cannot insert a row (the probe goes with the sub-block's rollback; only row-level security's refusal counts)
  BEGIN
    SET LOCAL ROLE pub_owner;
    INSERT INTO scenario.scenario_run (spec_hash, spec_json, organisation, subject, stations, modifications)
    VALUES (repeat('0', 64), '{}', 'probe', 'probe', 0, 0);
    RAISE EXCEPTION 'probe-accepted';
  EXCEPTION
    WHEN insufficient_privilege THEN refused := (SQLERRM LIKE 'new row violates row-level security policy%');
    WHEN raise_exception THEN refused := false;
  END;
  RESET ROLE;
  IF NOT refused THEN
    RAISE EXCEPTION 'migrate_pub_202612152201: the table owner inserted a row: row-level security is not forced';
  END IF;
END $$;
