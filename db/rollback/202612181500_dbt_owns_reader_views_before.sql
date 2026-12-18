-- Reversal of migrate_202612181500: the fourteen views readers read pass back to pgdt_migrator, and dbt_runner loses USAGE and CREATE on canonical, grid,
-- public_data and staging, which it held directly.
--
-- Order. Revert the pull request of migrate_202612181500 first, and let the Airflow clone take the reverted dbt project: the reverted code no longer
-- builds the views, so no dbt run replaces one after this file. The views are then whatever dbt built last (or the migrations' views, if no run came
-- between), with the same names, columns and readers' grants; this file changes their owner only, and leaves every grant on them as it is.
-- One of the eight views migrate_202612181130 dropped (the list rebuilt below) is absent if no pgdt_dbt run has rebuilt it since (#1247): this file skips
-- it, and after the revert nothing builds it, since the reverted code builds no reader view. Creating it again then takes a migration in the revert's
-- pull request, from 181130's record of it in canonical.correction_log.
--
-- The Lead runs it under its own GO, as the superuser (pgdt_migrator may not act for dbt_runner's objects: it joins dbt_runner WITH INHERIT FALSE), on
-- the warehouse of record only, in one transaction, when no dbt run and no estimate is in progress:
--   DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/rollback/202612181500_dbt_owns_reader_views_before.sql
-- then deletes Flyway's history row for 202612181500.

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612181500 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DO $$
DECLARE
  views constant text[] := ARRAY['canonical.mesh_city_map', 'canonical.source_catalog', 'canonical.station_features', 'canonical.substation_mesh',
                                 'canonical.substation_pv', 'grid.crosswalk_utility_area', 'grid.pv_capacity_cell', 'grid.pv_cell_weight',
                                 'grid.pv_rollup_movement', 'grid.pv_rollup_report', 'grid.substation_pv_area_weighted', 'public_data.input_coverage',
                                 'public_data.pv_mesh_1km', 'staging.fit_pv_city_solar'];
  rebuilt constant text[] := ARRAY['canonical.substation_pv', 'grid.pv_capacity_cell', 'grid.pv_cell_weight', 'grid.pv_rollup_movement',
                                   'grid.pv_rollup_report', 'grid.substation_pv_area_weighted', 'public_data.pv_mesh_1km', 'staging.fit_pv_city_solar'];
  reader_schemas constant text[] := ARRAY['canonical', 'grid', 'public_data', 'staging'];
  i int;
  s text;
  got text;
BEGIN
  IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'the rollback of migrate_202612181500 runs as the superuser, not %', current_user;
  END IF;
  FOR i IN 1 .. array_length(views, 1) LOOP
    IF to_regclass(views[i]) IS NULL AND views[i] = ANY (rebuilt) THEN
      CONTINUE;   -- dropped by migrate_202612181130 and not rebuilt since: nothing to hand back (header)
    END IF;
    SELECT c.relowner::regrole::text INTO got FROM pg_class c WHERE c.oid = to_regclass(views[i]) AND c.relkind = 'v';
    IF got IS NULL THEN
      RAISE EXCEPTION '% is not a view: look before going on', views[i];
    END IF;
    -- a view runs with its owner's rights: pgdt_migrator reads the relation under it (handover_warehouse.sql granted it on the relations of then; a
    -- relation dbt has built again since, by a full refresh, is a new one and carries no such grant)
    IF NOT has_table_privilege('pgdt_migrator', 'dbt_prod.' || split_part(views[i], '.', 2), 'SELECT') THEN
      EXECUTE format('GRANT SELECT ON %s TO pgdt_migrator', 'dbt_prod.' || split_part(views[i], '.', 2));
    END IF;
    IF got = 'dbt_runner' THEN
      EXECUTE format('ALTER VIEW %s OWNER TO pgdt_migrator', views[i]);
    END IF;
  END LOOP;
  FOREACH s IN ARRAY reader_schemas LOOP
    EXECUTE format('REVOKE USAGE, CREATE ON SCHEMA %I FROM dbt_runner', s);
  END LOOP;

  FOR i IN 1 .. array_length(views, 1) LOOP
    IF to_regclass(views[i]) IS NOT NULL AND (SELECT c.relowner::regrole::text FROM pg_class c WHERE c.oid = to_regclass(views[i])) <> 'pgdt_migrator' THEN
      RAISE EXCEPTION '% is not owned by pgdt_migrator after the rollback', views[i];
    END IF;
  END LOOP;
  FOREACH s IN ARRAY reader_schemas LOOP
    IF has_schema_privilege('dbt_runner', s, 'CREATE') THEN
      RAISE EXCEPTION 'dbt_runner may still create in %', s;
    END IF;
  END LOOP;
END $$;
