-- migrate_202612211200: the schemas elementary writes, dbt_dev_elementary and dbt_prod_elementary, each owned by its target's dbt login (#1315, #1115)
--
-- Why. elementary (dbt/packages.yml, decision 0059) keeps its models, its run results and its test history in a schema of its own beside the target's,
-- <target schema>_elementary: dbt/macros/guards.sql admits that one custom schema (generate_schema_name). Neither dbt login may create a schema
-- (dbt_runner and dbt_dev_runner hold no CREATE on the database, migrate_061 and 081), so the package stays off (dbt/dbt_project.yml,
-- models.elementary.+enabled) until this file has created both.
--
-- What it creates, and nothing else (dbt/grants.yml, elementary_schemas_by_migration):
--   * dbt_prod_elementary, owned by dbt_runner, the prod target's login, which owns dbt_prod (migrate_061);
--   * dbt_dev_elementary, owned by dbt_dev_runner, the dev target's login (migrate_081), so a dev run writes there and holds nothing on the prod one.
--   Each owner's rights are the only privilege on its schema: nothing for PUBLIC, for the layer role pgdt_transform or for the other login, so no
--   default privilege, membership or role changes, and governance/role_probes.py DECLARED_DIRECT needs no new entry (an owner's rights are not a
--   direct grant). dbt_ci_elementary is never created: the ci targets build nothing (dbt/profiles.yml).
-- Nothing reads either schema until the pull request that turns elementary on: expand only.
--
-- Who runs it. CREATE SCHEMA needs CREATE on the database, which pgdt_migrator does not hold (db/flyway/handover_warehouse.sql: NOCREATEDB, CONNECT
-- alone), so only the superuser creates the two, through dt/db's logged break-glass route (decision 0064), as ONE transaction:
--   DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_202612211200_elementary_schemas.sql
-- Flyway runs the same file as pgdt_migrator, before or after that: it creates nothing, checks the schemas that exist, names the step above in a
-- notice, and does not stop, so no release waits on the step (the form of migrate_202612210000). A second run is a no-op.
--
-- Preconditions: the roles dbt_runner and dbt_dev_runner exist and neither is a superuser; a schema of the two that already exists is owned by its
-- login, otherwise the file stops and changes nothing.
-- Ends with assertions: after the superuser's run both schemas exist; each that exists is owned by its login, with no privilege for any other role or
-- PUBLIC; neither login may create in the other's schema or on the database; a run by any other role changed nothing.
--
-- It runs on the warehouse of record and nowhere else, takes no lock longer than 10 s, and has no transaction control: Flyway's transaction, or
-- psql -1's, holds it.
-- Reversal: db/rollback/202612211200_elementary_schemas_before.sql, as the superuser, AFTER elementary is switched off again.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612211200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: one transaction, the two logins, and a schema that exists already owned by its login
DO $$
DECLARE
  bad text;
BEGIN
  IF now() = statement_timestamp() THEN
    RAISE EXCEPTION 'migrate_202612211200: not inside a transaction block; run it with psql -1 so that a failed assertion changes nothing';
  END IF;
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r WHERE to_regrole(r) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: the role(s) % do not exist (migrate_030, migrate_081)', bad;
  END IF;
  SELECT string_agg(rolname, ', ') INTO bad FROM pg_roles WHERE rolname IN ('dbt_runner', 'dbt_dev_runner') AND rolsuper;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: % is a superuser; migrate_030 and 081 made the dbt logins NOSUPERUSER', bad;
  END IF;
  SELECT string_agg(format('%s (owned by %s, expected %s)', n.nspname, n.nspowner::regrole, w.owner), '; ') INTO bad
    FROM (VALUES ('dbt_dev_elementary', 'dbt_dev_runner'), ('dbt_prod_elementary', 'dbt_runner')) w(schema, owner)
    JOIN pg_namespace n ON n.nspname = w.schema
   WHERE n.nspowner <> to_regrole(w.owner);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: a schema exists with the wrong owner, and nothing changed: %', bad;
  END IF;
END $$;

CREATE TEMP TABLE m202612211200_state AS
SELECT (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS as_superuser,
       (SELECT count(*) FROM pg_namespace WHERE nspname IN ('dbt_dev_elementary', 'dbt_prod_elementary')) AS existed;

-- 2. the schemas: only the superuser creates them. A run by any other role changes nothing and goes on to the assertions and its notice.
DO $$
BEGIN
  IF NOT (SELECT as_superuser FROM m202612211200_state) THEN
    RETURN;
  END IF;
  CREATE SCHEMA IF NOT EXISTS dbt_prod_elementary AUTHORIZATION dbt_runner;
  CREATE SCHEMA IF NOT EXISTS dbt_dev_elementary AUTHORIZATION dbt_dev_runner;
  COMMENT ON SCHEMA dbt_prod_elementary IS
    'elementary''s models, run results and test history for the dbt prod target (dbt/dbt_project.yml, models.elementary), written by the Airflow DAG pgdt_dbt as dbt_runner, which owns it. migrate_202612211200.';
  COMMENT ON SCHEMA dbt_dev_elementary IS
    'elementary''s models, run results and test history for the dbt dev target (dbt/dbt_project.yml, models.elementary), written by agents'' manual runs as dbt_dev_runner, which owns it. migrate_202612211200.';
END $$;

-- 3. the assertions
DO $$
DECLARE
  s record;
  bad text;
BEGIN
  SELECT * INTO s FROM m202612211200_state;
  IF s.as_superuser AND (SELECT count(*) FROM pg_namespace WHERE nspname IN ('dbt_dev_elementary', 'dbt_prod_elementary')) <> 2 THEN
    RAISE EXCEPTION 'migrate_202612211200: the superuser''s run did not leave both schemas in place';
  END IF;
  IF NOT s.as_superuser AND (SELECT count(*) FROM pg_namespace WHERE nspname IN ('dbt_dev_elementary', 'dbt_prod_elementary')) <> s.existed THEN
    RAISE EXCEPTION 'migrate_202612211200: a run by %, no superuser, changed the schemas', current_user;
  END IF;

  -- each that exists: owned by its login, and nothing on it for PUBLIC or any role but its owner
  SELECT string_agg(format('%s owned by %s', n.nspname, n.nspowner::regrole), '; ') INTO bad
    FROM (VALUES ('dbt_dev_elementary', 'dbt_dev_runner'), ('dbt_prod_elementary', 'dbt_runner')) w(schema, owner)
    JOIN pg_namespace n ON n.nspname = w.schema
   WHERE n.nspowner <> to_regrole(w.owner);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: %', bad;
  END IF;
  SELECT string_agg(DISTINCT n.nspname || ' ' || CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END || ':' || a.privilege_type, ' ') INTO bad
    FROM pg_namespace n, aclexplode(n.nspacl) a
   WHERE n.nspname IN ('dbt_dev_elementary', 'dbt_prod_elementary') AND a.grantee <> n.nspowner;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: a role other than the owner holds a privilege on an elementary schema: %', bad;
  END IF;

  -- neither login may create in the other's schema, and neither may create a schema
  -- (by oid from pg_namespace, so an absent schema is skipped and never named to has_schema_privilege)
  SELECT string_agg(format('%s in %s', w.other, n.nspname), ', ') INTO bad
    FROM (VALUES ('dbt_dev_elementary', 'dbt_runner'), ('dbt_prod_elementary', 'dbt_dev_runner')) w(schema, other)
    JOIN pg_namespace n ON n.nspname = w.schema
   WHERE has_schema_privilege(w.other, n.oid, 'CREATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: a login may create in the other target''s elementary schema: %', bad;
  END IF;
  SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r WHERE has_database_privilege(r, current_database(), 'CREATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612211200: % may create schemas in this database', bad;
  END IF;
END $$;

-- 4. the closing message, for the operator: what is missing, and the step that creates it
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(w, ', ') INTO missing FROM unnest(ARRAY['dbt_dev_elementary', 'dbt_prod_elementary']) w WHERE to_regnamespace(w) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE NOTICE 'migrate_202612211200: % not created: % is no superuser and holds no CREATE on the database. The superuser creates them by running this file once: DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_202612211200_elementary_schemas.sql', missing, current_user;
  ELSE
    RAISE NOTICE 'migrate_202612211200: dbt_dev_elementary and dbt_prod_elementary are in place';
  END IF;
END $$;

-- 5. the temporary objects, gone with the file
DROP TABLE m202612211200_state;
