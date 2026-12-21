-- The checks of the warehouse of record on ESI (db/dev_database.py, the profile record; RUNBOOK.md, "Warehouse of record on ESI").
-- db/dev_database.py copies this file into the new container's /docker-entrypoint-initdb.d as 50_record_check.sql, so the postgres image's
-- entrypoint runs it at the first start, after check.sql (whose checks the record needs as well: as many tables as
-- the table of contents lists, the extensions, rows in the register), with psql and ON_ERROR_STOP. A failed check ends the entrypoint: the
-- container exits, and db/dev_database.py removes the container and the volume it made, so the slot is empty again.
--
-- First dbt_runner's password: db/dev_database.py reads it from the file dbt_runner of the record's secrets folder (made once, mode 0600)
-- and hands it to the container's environment by name; psql binds it as a quoted literal (:'name') and never prints it. Then:
--   * dbt_runner able to log in to the database: LOGIN (the roles file gives it, db/dev_database.py's roles_sql, where a source frozen at
--     T0 has NOLOGIN), a SCRAM password (set above), no expiry, a connection limit other than 0, and CONNECT on the database;
--   * the 14 row-security policies the Windows warehouse has on substation_master (8) and estimation_run (6), by table and name, and no
--     other (db/init/09_rls_policies.sql, migrate_021, migrate_048 and migrate_072 make them; a test holds this list to those files), and
--     row security enabled on both tables. The tables are found by their names, whatever their schema is called, as check.sql finds the
--     register. A change of a later migration (migrate_078's policies for the layer roles, migrate_080's four for pgdt_engine,
--     migrate_081's p_sub_pgdt_transform_read in place of migrate_048's p_sub_dbt_runner_read) reaches the record through Flyway, after
--     this check has run, so the list is the restored warehouse's;
--   * pg_hba.conf as record_hba.sh wrote it, read back through pg_hba_file_rules: no line in error; over TCP only dbt_runner, then
--     pgdt_migrator, then pgdt_engine, then dbt_dev_runner, each by scram-sha-256, then terraform_rw and terraform_ro to the database
--     terraform_state alone (decision 0088), then a line rejecting every other role from every address. The CTE hba is
--     that rule whole: db/dev_database.py (hba_rule_sql) runs the same text after `record admit-tcp-roles` and in the handover rehearsal,
--     so keep it self-contained.
\getenv db PGDT_DEV_DB_NAME
\getenv runner_password PGDT_DBT_RUNNER_PASSWORD

\if :{?runner_password}
ALTER ROLE dbt_runner WITH LOGIN PASSWORD :'runner_password';
\unset runner_password
\else
\echo pgdt-db record check failed: the container's environment has no password for dbt_runner
DO $$ BEGIN RAISE EXCEPTION 'pgdt-db record check failed'; END $$;
\endif

\connect :db

WITH expected(tablename, policyname) AS (
    VALUES ('estimation_run', 'p_run_student'), ('estimation_run', 'p_run_research'),
           ('estimation_run', 'p_run_pgdt_estimation_read'), ('estimation_run', 'p_run_pgdt_platform_read'),
           ('estimation_run', 'p_run_pgdt_platform_update'), ('estimation_run', 'p_run_pgdt_ci_ro_read'),
           ('substation_master', 'p_sub_student'), ('substation_master', 'p_sub_research'),
           ('substation_master', 'p_sub_pgdt_estimation_read'), ('substation_master', 'p_sub_pgdt_platform_read'),
           ('substation_master', 'p_sub_pgdt_platform_insert'), ('substation_master', 'p_sub_pgdt_platform_update'),
           ('substation_master', 'p_sub_dbt_runner_read'), ('substation_master', 'p_sub_pgdt_ci_ro_read')
), present AS (
    SELECT tablename::text AS tablename, policyname::text AS policyname
    FROM pg_policies WHERE tablename IN ('substation_master', 'estimation_run')
), missing AS (
    SELECT string_agg(format('%s on %s', policyname, tablename), ', ' ORDER BY tablename, policyname) AS names
    FROM (SELECT * FROM expected EXCEPT SELECT * FROM present) m
), extra AS (
    SELECT string_agg(format('%s on %s', policyname, tablename), ', ' ORDER BY tablename, policyname) AS names
    FROM (SELECT * FROM present EXCEPT SELECT * FROM expected) x
), secured AS (
    SELECT count(*) AS tables, count(*) FILTER (WHERE c.relrowsecurity) AS enabled
    FROM pg_class c WHERE c.relname IN ('substation_master', 'estimation_run') AND c.relkind IN ('r', 'p')
), runner AS (
    SELECT count(*) FILTER (WHERE a.rolcanlogin AND a.rolpassword LIKE 'SCRAM-SHA-256$%' AND a.rolconnlimit <> 0
                              AND (a.rolvaliduntil IS NULL OR a.rolvaliduntil > now())
                              AND has_database_privilege(a.oid, current_database(), 'CONNECT')) AS can_login
    FROM pg_authid a WHERE a.rolname = 'dbt_runner'
), hba AS (
    SELECT concat_ws('; ',
               CASE WHEN errors > 0 THEN format('pg_hba.conf has %s lines in error', errors) END,
               CASE WHEN other > 0 THEN format('pg_hba.conf admits TCP for another role or by another method in %s lines', other) END,
               CASE WHEN reject IS NULL THEN 'pg_hba.conf has no line rejecting every other TCP connection' END,
               CASE WHEN runner IS NULL OR runner > reject THEN 'pg_hba.conf has no scram-sha-256 line for dbt_runner before the reject' END,
               CASE WHEN migrator IS NULL OR migrator > reject THEN 'pg_hba.conf has no scram-sha-256 line for pgdt_migrator before the reject' END,
               CASE WHEN engine IS NULL OR engine > reject THEN 'pg_hba.conf has no scram-sha-256 line for pgdt_engine before the reject' END,
               CASE WHEN dev_runner IS NULL OR dev_runner > reject THEN 'pg_hba.conf has no scram-sha-256 line for dbt_dev_runner before the reject' END,
               CASE WHEN tf_rw IS NULL OR tf_rw > reject THEN 'pg_hba.conf has no scram-sha-256 line for terraform_rw before the reject' END,
               CASE WHEN tf_ro IS NULL OR tf_ro > reject THEN 'pg_hba.conf has no scram-sha-256 line for terraform_ro before the reject' END
           ) AS problems
    FROM (
        SELECT count(*) FILTER (WHERE error IS NOT NULL) AS errors,
               count(*) FILTER (WHERE type <> 'local'
                                  AND NOT (user_name IN (ARRAY['dbt_runner'], ARRAY['pgdt_migrator'], ARRAY['pgdt_engine'], ARRAY['dbt_dev_runner'])
                                           AND auth_method = 'scram-sha-256')
                                  AND NOT (user_name IN (ARRAY['terraform_rw'], ARRAY['terraform_ro']) AND database = ARRAY['terraform_state']
                                           AND auth_method = 'scram-sha-256')
                                  AND NOT (user_name = ARRAY['all'] AND auth_method = 'reject')) AS other,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['dbt_runner']) AS runner,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['pgdt_migrator']) AS migrator,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['pgdt_engine']) AS engine,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['dbt_dev_runner']) AS dev_runner,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['terraform_rw']) AS tf_rw,
               max(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['terraform_ro']) AS tf_ro,
               min(line_number) FILTER (WHERE type <> 'local' AND user_name = ARRAY['all'] AND auth_method = 'reject'
                                          AND database = ARRAY['all'] AND address = 'all') AS reject
        FROM pg_hba_file_rules
    ) rules
)
SELECT (SELECT count(*) FROM present) AS policies,
       concat_ws('; ',
           CASE WHEN missing.names IS NOT NULL THEN format('the row-security policies %s are missing', missing.names) END,
           CASE WHEN extra.names IS NOT NULL THEN format('the row-security policies %s are not the warehouse''s', extra.names) END,
           CASE WHEN secured.tables <> 2 OR secured.enabled <> 2
                THEN format('row security is on for %s of %s tables named substation_master or estimation_run, not 2 of 2', secured.enabled, secured.tables) END,
           CASE WHEN runner.can_login <> 1
                THEN 'dbt_runner cannot log in to the database (LOGIN, a SCRAM password, no expiry, a connection limit other than 0, CONNECT)' END,
           nullif(hba.problems, '')
       ) AS problems
FROM missing, extra, secured, runner, hba
\gset

SELECT :'problems' = '' AS passed
\gset
\if :passed
\echo pgdt-db record check passed: :policies row-security policies on substation_master and estimation_run; TCP admits dbt_runner, pgdt_migrator, pgdt_engine, dbt_dev_runner, terraform_rw and terraform_ro alone, by scram-sha-256
\else
\echo pgdt-db record check failed: :problems
DO $$ BEGIN RAISE EXCEPTION 'pgdt-db record check failed'; END $$;
\endif
