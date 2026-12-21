-- The Terraform state database (decision 0085): the database terraform_state on pgdt-db of the ESI account pgdt-svc, the warehouse of
-- record's server (never the development database pgdt-dev-db, which a refresh replaces every week), so pgBackRest's
-- point-in-time recovery covers it, and its two login roles. A host step, run once by the superuser (RUNBOOK.md, "GitHub settings as code
-- (Terraform)"), not a Flyway migration: Flyway reaches the warehouse's own database, and this file makes another database and connects to it.
-- Nothing at run time needs the superuser. It may be run again: every step is idempotent.
--
--   docker exec -i pgdt-db psql -U postgres -d postgres -v ON_ERROR_STOP=1 -f - < infra/terraform/state_database.sql
--
-- What it makes.
--   terraform_rw  LOGIN, no other attribute; CONNECT and CREATE on terraform_state, USAGE and CREATE on its schema public (the pg backend makes
--                 its sequence public.global_states_id_seq there), and owner of the two state schemas. The Lead's shell apply's identity.
--   terraform_ro  LOGIN, sessions read-only; CONNECT on terraform_state, USAGE on terraform_github and SELECT on its tables (the state table
--                 `states`, made by terraform_rw's first init, by a default privilege). The drift plan's identity: it initialises with
--                 readonly.tfbackend and plans with -lock=false. It reads nothing of terraform_healthchecks, whose state holds the ping URLs.
-- No password is set here and none is ever in the repository: the superuser sets each once, typed, with psql's \password (the RUNBOOK step).
--
-- Reversal (one-way: the state is gone; move it first with `terraform init -migrate-state`):
--   DROP DATABASE terraform_state;  DROP ROLE terraform_ro;  DROP ROLE terraform_rw;

-- 0. the refusal: only the warehouse of record's server, and only while pgBackRest archives it. The system_identifier refuses every other
--    cluster, the development database pgdt-dev-db included (a pg_restore of a dump: a cluster of its own). It does not refuse a physical
--    copy of the record, such as the restore drill's pgdt_wh_drill, which keeps the identifier; the drill runs with archive_mode off (or into
--    a throwaway stanza), and the record archives into the stanza pgdt-warehouse (db/dev_database.py, PITR_SETTINGS), so the archive
--    settings refuse it. They also refuse the record itself until its point-in-time recovery is applied, which this decision relies on.
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'state_database.sql refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
  IF current_setting('archive_mode') <> 'on'
     OR current_setting('archive_command') <> 'pgbackrest --stanza=pgdt-warehouse archive-push %p' THEN
    RAISE EXCEPTION 'state_database.sql refuses to run: this server does not archive into the stanza pgdt-warehouse (archive_mode %, archive_command %); a copy of the record, or the record before its point-in-time recovery is applied.',
      current_setting('archive_mode'), current_setting('archive_command');
  END IF;
END $$;

-- 1. the roles
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'terraform_rw') THEN
    CREATE ROLE terraform_rw LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'terraform_ro') THEN
    CREATE ROLE terraform_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
  END IF;
END $$;
ALTER ROLE terraform_ro SET default_transaction_read_only = on;
COMMENT ON ROLE terraform_rw IS 'Terraform apply: writes the state in the database terraform_state (decision 0085; infra/terraform/state_database.sql).';
COMMENT ON ROLE terraform_ro IS 'Terraform drift plan: SELECT on the state of infra/terraform/github alone (decision 0085; infra/terraform/state_database.sql).';

-- 2. the database (CREATE DATABASE runs outside a transaction, so by \gexec)
SELECT 'CREATE DATABASE terraform_state' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'terraform_state') \gexec
REVOKE ALL ON DATABASE terraform_state FROM PUBLIC;
GRANT CONNECT, CREATE ON DATABASE terraform_state TO terraform_rw;
GRANT CONNECT ON DATABASE terraform_state TO terraform_ro;

\connect terraform_state

-- 3. the schemas: public for the backend's sequence, one schema per configuration
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO terraform_rw;
CREATE SCHEMA IF NOT EXISTS terraform_github AUTHORIZATION terraform_rw;
CREATE SCHEMA IF NOT EXISTS terraform_healthchecks AUTHORIZATION terraform_rw;
REVOKE ALL ON SCHEMA terraform_github, terraform_healthchecks FROM PUBLIC;

-- 4. the reader: the GitHub configuration's state, SELECT only, the table made later by terraform_rw included
GRANT USAGE ON SCHEMA terraform_github TO terraform_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE terraform_rw IN SCHEMA terraform_github GRANT SELECT ON TABLES TO terraform_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA terraform_github TO terraform_ro;

-- 5. the assertions
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname IN ('terraform_rw', 'terraform_ro')
               AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls OR NOT rolcanlogin)) THEN
    RAISE EXCEPTION 'state_database.sql: a terraform role has an attribute beyond LOGIN';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member IN (to_regrole('terraform_rw'), to_regrole('terraform_ro'))
                                              OR m.roleid IN (to_regrole('terraform_rw'), to_regrole('terraform_ro'))) THEN
    RAISE EXCEPTION 'state_database.sql: a terraform role is a member of a role, or has members';
  END IF;
  IF has_schema_privilege('terraform_ro', 'terraform_healthchecks', 'USAGE')
     OR has_schema_privilege('terraform_ro', 'terraform_github', 'CREATE')
     OR has_schema_privilege('terraform_ro', 'public', 'CREATE')
     OR has_database_privilege('terraform_ro', 'terraform_state', 'CREATE') THEN
    RAISE EXCEPTION 'state_database.sql: terraform_ro may do more than read the state of terraform_github';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname = 'terraform_github' AND c.relkind IN ('r', 'p')
                AND has_table_privilege('terraform_ro', c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')) THEN
    RAISE EXCEPTION 'state_database.sql: terraform_ro can write a table of terraform_github';
  END IF;
END $$;
