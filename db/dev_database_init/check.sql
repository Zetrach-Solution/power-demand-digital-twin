-- The checks of the development database on ESI (db/dev_database.py; RUNBOOK.md, "Development database on ESI"). db/dev_database.py
-- copies this file into a new container's /docker-entrypoint-initdb.d, so the postgres image's entrypoint runs it at the first start, after
-- restore.sh, with psql and ON_ERROR_STOP. A failed check ends the entrypoint: the container exits and never replaces the live copy.
-- The container's environment gives the database's name, the number of TABLE entries in the dump's table of contents, and the CI role's
-- password, which psql binds as a quoted literal (:'name') and never prints. The warehouse of record (the profile record) runs this file
-- too, between record_hba.sh and record_check.sql, and passes no CI role's password: over TCP it admits dbt_runner, pgdt_migrator,
-- pgdt_engine, dbt_dev_runner and pgdt_verify_ro alone (record_hba.sh), so the CI role is left without one there, and its database without the copy's marks below: the record is a warehouse, not the development copy.
-- devdb's copy also gets the time it is as of (PGDT_COPY_AS_OF, from the restore drill's manifest: the copy's last replayed transaction, UTC);
-- without it, devdb's check fails.
\getenv db PGDT_DEV_DB_NAME
\getenv toc_tables PGDT_TOC_TABLES
\getenv ci_password PGDT_CI_RO_PASSWORD
\getenv copy_as_of PGDT_COPY_AS_OF

\if :{?ci_password}
ALTER ROLE pgdt_ci_ro WITH LOGIN PASSWORD :'ci_password';
\unset ci_password
-- The CI role's own work_mem, above the server's 64MB (TUNING): on ESI, contract C2's count(DISTINCT) spilled 118 GB of temporary files to a
-- rotational disk at 64MB (2026-12-03). A role setting holds for that role's new sessions alone, and every restore carries it.
ALTER ROLE pgdt_ci_ro SET work_mem = '512MB';
\if :{?copy_as_of}
\set marks_copy true
\else
\echo pgdt-dev-db check failed: PGDT_COPY_AS_OF is not set, so the copy cannot say how old it is
DO $$ BEGIN RAISE EXCEPTION 'pgdt-dev-db check failed'; END $$;
\endif
\else
\set marks_copy false
\endif

\connect :db

-- The tables restored: ordinary and partitioned tables outside the server's own schemas and not an extension's own (pg_dump lists neither
-- as a TABLE entry). The register is found by its table name, the one table of that name, whatever its schema is called.
-- The copy is written to: the E13 freeze's default_transaction_read_only (db/e13_freeze.py) is the Windows warehouse's alone. A dump of
-- named schemas carries no database-level setting, and restore.sh makes the database itself; the setting on the restored database all
-- the same, or a new session on it (this one, made by the connect above) that starts read-only, fails the check.
WITH restored AS (
    SELECT count(*) AS n
    FROM pg_class c JOIN pg_namespace s ON s.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p') AND s.nspname NOT IN ('pg_catalog', 'information_schema') AND s.nspname NOT LIKE 'pg_toast%'
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
), register AS (
    SELECT count(*) AS tables, min(c.oid::regclass::text) AS name
    FROM pg_class c WHERE c.relname = 'substation_master' AND c.relkind IN ('r', 'p')
), missing AS (
    SELECT string_agg(e, ', ' ORDER BY e) AS names
    FROM unnest(ARRAY['postgis', 'postgis_raster', 'h3', 'h3_postgis', 'pgcrypto', 'pg_trgm']) AS e
    WHERE e NOT IN (SELECT extname FROM pg_extension)
), frozen AS (
    SELECT EXISTS (SELECT 1 FROM pg_db_role_setting s, unnest(s.setconfig) AS c
                   WHERE s.setdatabase = d.oid AND s.setrole = 0 AND split_part(c, '=', 1) = 'default_transaction_read_only') AS setting,
           current_setting('default_transaction_read_only') AS session
    FROM pg_database d WHERE d.datname = current_database()
)
SELECT restored.n AS tables, register.name AS register,
       CASE WHEN register.tables = 1
            THEN (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %s', register.name), false, true, '')))[1]::text::bigint
            ELSE 0 END AS register_rows,
       concat_ws('; ',
           CASE WHEN restored.n = 0 OR restored.n <> :toc_tables
                THEN format('%s tables were restored, and the table of contents has %s', restored.n, :toc_tables) END,
           CASE WHEN missing.names IS NOT NULL THEN format('the extensions %s are missing', missing.names) END,
           CASE WHEN register.tables <> 1 THEN format('%s tables are named substation_master, not one', register.tables) END,
           CASE WHEN frozen.setting THEN 'the database sets default_transaction_read_only (the E13 freeze''s setting)' END,
           CASE WHEN frozen.session <> 'off' THEN format('a new session on the database starts with default_transaction_read_only %s', frozen.session) END
       ) AS problems
FROM restored, register, missing, frozen
\gset

SELECT :'problems' = '' AND :register_rows > 0 AS passed,
       CASE WHEN :register_rows = 0 THEN 'the register has no row' ELSE '' END AS empty
\gset
\if :passed
-- The copy's own marks, set only here and only on devdb's copy (marks_copy, above): a session on this database reads
-- current_setting('pgdt.copy', true) = 'development' (db/dev_database.py, COPY_SETTING). C43's dbt test sets aside its baseline lines of a
-- withheld schema only on a server that carries it; the warehouse never does, on Windows or as the record on ESI.
-- current_setting('pgdt.copy_as_of') is the time the copy is as of, so an agent knows how old it is.
\if :marks_copy
ALTER DATABASE :"db" SET pgdt.copy TO 'development';
ALTER DATABASE :"db" SET pgdt.copy_as_of TO :'copy_as_of';
\endif
\echo pgdt-dev-db check passed: :tables tables, as the table of contents lists; the extensions; :register_rows rows in :register
\else
\echo pgdt-dev-db check failed: :problems :empty
DO $$ BEGIN RAISE EXCEPTION 'pgdt-dev-db check failed'; END $$;
\endif
