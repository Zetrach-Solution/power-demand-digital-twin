-- migrate_202612152200: the grid feature load writes through the ingest layer: pgdt_ingest may empty and fill the five tables of migrate_032, so dt/grid/features.py --apply runs as pgdt_platform and never as the superuser (#1020, #479)
--
-- Why. Decision 0065 puts each layer's privileges on its NOLOGIN group role, and the login roles join it. The ingest layer's role is pgdt_ingest; its one
-- member is pgdt_platform (migrate_078, 082). One ingest write still bypassed it: the loader of the 500 m grid features, dt/grid/features.py --apply,
-- empties and refills grid.feature_dwelling_500m, feature_landuse_500m, feature_census_500m, feature_climate_500m and grid.feature_report in one
-- transaction. migrate_032 gave every agent role SELECT alone on them, so the load needed the superuser (DT_DB_SUPERUSER=1). The data is public
-- (e-Stat and KSJ, migrate_032's provenance); no answer-key table is touched, and who may read one does not change.
--
-- What it does: GRANT INSERT, TRUNCATE on the five tables TO pgdt_ingest. That is exactly what the load runs (TRUNCATE, then the rows in from standard
-- input, then the report rows), and nothing more: no UPDATE, no DELETE, no other relation of grid (the registry grid.cell_500m, the crosswalks and the PV
-- tables stay read-only for every agent role), no CREATE, no login role, no membership and no new role. pgdt_platform uses it through its inheriting
-- membership of pgdt_ingest; the loader's own reads (grid.cell_500m, public_data.census_mesh_1km, public_data.climate_mesh_1km and the five tables) are
-- pgdt_ingest's already (migrate_018, 026, 032, moved by 078). dt/grid/features.py refuses DT_DB_SUPERUSER=1 from this change on.
--
-- Approval. This grant widens what an agent login may do: pgdt_platform gains standing INSERT and TRUNCATE on five warehouse tables, and TRUNCATE is
-- destructive. Decision 0065 sets up the layer roles and grants no write, so this grant needs the project lead's own recorded approval. The
-- project lead approved exactly these grants on 2026-12-15:
-- https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/1020#issuecomment-7734740402
--
-- Lock. GRANT takes a lock on each of the five tables until the end of the transaction; lock_timeout makes the migration fail, not queue, while a load
-- holds them. Apply it when no loader run is in progress.
--
-- Needs 032 (the five tables), 078 (pgdt_ingest, and pgdt_platform an inheriting member of it) and the handover (db/flyway/handover_warehouse.sql:
-- pgdt_migrator owns grid and its tables, so it may grant on them). It stops at its first statements if a role, the membership, a table, the right to
-- grant, or one of the loader's reads is missing. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
-- Ends with assertions: each table's write privileges are INSERT and TRUNCATE for pgdt_ingest and nothing else for anyone but its owner (PUBLIC
-- included); pgdt_platform may insert and truncate there and read what the load reads, and may neither update nor delete; no login role holds a direct
-- grant on the five tables; no role but pgdt_platform inherits pgdt_ingest or may SET to it; pgdt_ingest writes no other relation of grid and cannot
-- create there; and none of the other agent roles can write the five tables.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE INSERT, TRUNCATE ON grid.feature_dwelling_500m, grid.feature_landuse_500m, grid.feature_census_500m, grid.feature_climate_500m, grid.feature_report FROM pgdt_ingest; and Flyway's history row for 202612152200 (the loader then needs the superuser again: revert its refusal of DT_DB_SUPERUSER in the same change).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612152200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the two roles and the membership, the five tables and the right to grant on them, and the loader's reads
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: these roles do not exist: % (migrate_018, migrate_078)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612152200: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: these relations do not exist yet: % (migrate_032)', missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) t
   WHERE NOT (has_table_privilege(current_user, t, 'INSERT WITH GRANT OPTION') AND has_table_privilege(current_user, t, 'TRUNCATE WITH GRANT OPTION'));
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: the running role % cannot grant INSERT and TRUNCATE on: %', current_user, missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['grid.cell_500m', 'public_data.census_mesh_1km', 'public_data.climate_mesh_1km', 'grid.feature_dwelling_500m',
                      'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m', 'grid.feature_report']) t
   WHERE to_regclass(t) IS NULL OR NOT has_table_privilege('pgdt_ingest', t, 'SELECT');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: pgdt_ingest cannot read what the loader reads: % (migrate_018, 026, 032, 078)', missing;
  END IF;
END $$;

-- 2. the grant: what the load runs, to the layer role
GRANT INSERT, TRUNCATE ON grid.feature_dwelling_500m, grid.feature_landuse_500m, grid.feature_census_500m, grid.feature_climate_500m,
                          grid.feature_report TO pgdt_ingest;

-- 3. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- each table's writes: INSERT and TRUNCATE for pgdt_ingest, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(v.t || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) v(t), pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = v.t::regclass AND a.grantee <> c.relowner AND a.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('INSERT', 'TRUNCATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: a write on a grid feature table is granted to someone other than pgdt_ingest, or other than INSERT and TRUNCATE: %', bad;
  END IF;

  -- the login role the loader runs as: it inserts and truncates, reads what the load reads, and neither updates nor deletes
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) t
   WHERE NOT (has_table_privilege('pgdt_platform', t, 'INSERT') AND has_table_privilege('pgdt_platform', t, 'TRUNCATE')
              AND has_table_privilege('pgdt_platform', t, 'SELECT'))
      OR has_table_privilege('pgdt_platform', t, 'UPDATE') OR has_table_privilege('pgdt_platform', t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: pgdt_platform does not hold exactly SELECT, INSERT and TRUNCATE (no UPDATE, no DELETE) on: %', bad;
  END IF;

  -- no login role holds a direct grant on the five tables: privileges live on the layer role
  SELECT string_agg(v.t || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) v(t), pg_class c, aclexplode(c.relacl) a, pg_roles r
   WHERE c.oid = v.t::regclass AND a.grantee <> c.relowner AND r.oid = a.grantee AND r.rolcanlogin
     AND a.privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: a login role holds a write on a grid feature table directly: %', bad;
  END IF;

  -- no role but pgdt_platform uses pgdt_ingest's privileges (the creating role's own ADMIN membership neither inherits nor sets)
  SELECT string_agg(m.member::regrole::text, ', ') INTO bad
    FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member <> to_regrole('pgdt_platform') AND (m.inherit_option OR m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: a role other than pgdt_platform inherits or may SET to pgdt_ingest: %', bad;
  END IF;

  -- pgdt_ingest writes nothing else in grid, and creates nothing there
  SELECT string_agg(c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'grid' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND c.relname NOT IN ('feature_dwelling_500m', 'feature_landuse_500m', 'feature_census_500m', 'feature_climate_500m', 'feature_report')
     AND (has_any_column_privilege('pgdt_ingest', c.oid, 'INSERT') OR has_any_column_privilege('pgdt_ingest', c.oid, 'UPDATE')
          OR has_table_privilege('pgdt_ingest', c.oid, 'DELETE') OR has_table_privilege('pgdt_ingest', c.oid, 'TRUNCATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: pgdt_ingest can write these other relations of grid: %', bad;
  END IF;
  IF has_schema_privilege('pgdt_ingest', 'grid', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_202612152200: pgdt_ingest can create objects in grid';
  END IF;

  -- and the other agent roles, the layers and the logins alike, cannot write the five tables
  SELECT string_agg(r || ' ' || t, ', ') INTO bad
    FROM unnest(ARRAY['pgdt_read', 'pgdt_ci_ro', 'pgdt_transform', 'dbt_runner', 'dbt_dev_runner', 'pgdt_service_ro', 'pgdt_estimation', 'pgdt_engine']) r,
         unnest(ARRAY['grid.feature_dwelling_500m', 'grid.feature_landuse_500m', 'grid.feature_census_500m', 'grid.feature_climate_500m',
                      'grid.feature_report']) t
   WHERE to_regrole(r) IS NOT NULL AND has_table_privilege(r, t, 'INSERT,UPDATE,DELETE,TRUNCATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152200: these roles can write a grid feature table: %', bad;
  END IF;
END $$;
