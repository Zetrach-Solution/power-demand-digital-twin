-- Reversal of migrate_066: canonical.mesh_city_map, staging.fit_pv_city_solar and public_data.pv_mesh_1km stored again as the tables
-- dt/foundation/build_pv_mesh_dasymetric.py created (their columns and types, and the keys of the city map and the residential PV), filled from the dbt models
-- in dbt_prod, with the readers' grants by role; canonical.v_fit_pv_city_solar again as migrate_052 created it, with its comment and dbt_runner's SELECT; a
-- canonical.correction_log line per relation, the catalogue rows and the ledger row. The view gets no catalogue row: migrate_052 wrote none, and migrate_066
-- deleted one only if something else had.
--
-- The rows are the models', which migrate_066 found equal to the hand-built tables', row for row, before the swap. The table comments are written in English
-- here; the builder's own comments come back when it rebuilds the tables.
--
-- Order. Run this BEFORE the code of migrate_066's pull request is reverted. The reverted code builds the three models as tables, and dbt replaces a
-- materialized view by a table with DROP ... CASCADE, which would drop the views this file removes; once this file has run nothing outside dbt_prod depends on
-- the three models any more. After it, revert the pull request, so the hand-run builder and the strangler proofs come back.
--
-- A database write: the Lead runs it under its own GO, on pgdt-db only, as a superuser, in one transaction:
--   (on ESI, as pgdt-svc, with that account's DOCKER_HOST) docker exec -i pgdt-db psql -X -U postgres -d lab_database -1 -v ON_ERROR_STOP=1 < db/rollback/066_pv_mesh_from_dbt_prod_before.sql
-- Each table is created and filled from its materialized view (one read of it). No dbt run meanwhile.

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  -- The migration ran on the Windows warehouse; its result reached the record with the dump of T0 (2026-12-04T01:24:11Z).
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_066 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DO $$
DECLARE
  stored constant text[] := ARRAY['canonical.mesh_city_map', 'staging.fit_pv_city_solar', 'public_data.pv_mesh_1km'];
  model constant text[] := ARRAY['dbt_prod.mesh_city_map', 'dbt_prod.fit_pv_city_solar', 'dbt_prod.pv_mesh_1km'];
  i int;
  kind "char";
  owners text[] := ARRAY[]::text[];
  reads oid[];
  readers jsonb := '{}'::jsonb;
  r text;
  n bigint;
  n_model bigint;
BEGIN
  FOR i IN 1 .. 3 LOOP
    SELECT c.relkind INTO kind FROM pg_class c WHERE c.oid = to_regclass(stored[i]);
    IF kind IS DISTINCT FROM 'v' THEN
      RAISE EXCEPTION '% is not a view (relkind %): nothing of migrate_066 to roll back', stored[i], kind;
    END IF;
    SELECT array_agg(DISTINCT d.refobjid) INTO reads
      FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
     WHERE w.ev_class = to_regclass(stored[i]) AND d.refobjid <> w.ev_class;
    IF to_regclass(model[i]) IS NULL OR reads IS DISTINCT FROM ARRAY[to_regclass(model[i])::oid] THEN
      RAISE EXCEPTION '% does not read % alone (expected migrate_066''s view): nothing to roll back', stored[i], model[i];
    END IF;
    IF NOT (SELECT relispopulated FROM pg_class WHERE oid = to_regclass(model[i])) THEN
      RAISE EXCEPTION '% is not populated: trigger the DAG pgdt_dbt by hand, then roll back', model[i];
    END IF;
    EXECUTE format('SELECT 1 FROM %s LIMIT 1', model[i]);        -- holds ACCESS SHARE to the end: no dbt refresh can start before the copy is done
    owners := owners || (SELECT relowner::regrole::text FROM pg_class WHERE oid = to_regclass(stored[i]));
    readers := readers || jsonb_build_object(stored[i], (
      SELECT coalesce(jsonb_agg(DISTINCT a.grantee::regrole::text), '[]'::jsonb)
        FROM pg_class c, aclexplode(c.relacl) a
       WHERE c.oid = to_regclass(stored[i]) AND a.grantee <> c.relowner AND a.privilege_type = 'SELECT' AND a.grantee <> 0));
  END LOOP;
  IF to_regclass('canonical.v_fit_pv_city_solar') IS NOT NULL THEN
    RAISE EXCEPTION 'canonical.v_fit_pv_city_solar exists: migrate_066 dropped it, so this is not the state it left';
  END IF;

  -- in reverse dependency order, the residential PV first; each table is the model's rows, columns and types, as migrate_066 found them equal
  DROP VIEW public_data.pv_mesh_1km;
  CREATE TABLE public_data.pv_mesh_1km AS
  SELECT mesh_1km, pv_res_kw, city_key, method
    FROM dbt_prod.pv_mesh_1km;
  ALTER TABLE public_data.pv_mesh_1km ADD PRIMARY KEY (mesh_1km);
  COMMENT ON TABLE public_data.pv_mesh_1km IS
    'Residential PV capacity (FIT certified under 10 kW, kW) of each 1 km mesh cell, spread within each city by detached households. STORED: restored by the rollback of migrate_066 from dbt_prod.pv_mesh_1km, and rebuilt by dt/foundation/build_pv_mesh_dasymetric.py once the pull request of migrate_066 is reverted.';

  DROP VIEW staging.fit_pv_city_solar;
  CREATE TABLE staging.fit_pv_city_solar AS
  SELECT city_key, res_kw, com_kw, res_cnt, com_cnt
    FROM dbt_prod.fit_pv_city_solar;
  COMMENT ON TABLE staging.fit_pv_city_solar IS
    'The feed-in-tariff solar totals of each city for the latest data month. STORED: restored by the rollback of migrate_066 from dbt_prod.fit_pv_city_solar, and rebuilt by dt/foundation/build_pv_mesh_dasymetric.py once the pull request of migrate_066 is reverted.';

  DROP VIEW canonical.mesh_city_map;
  CREATE TABLE canonical.mesh_city_map (
    mesh_1km  text PRIMARY KEY,
    city_code text,
    city_key  text,
    method    text
  );
  INSERT INTO canonical.mesh_city_map (mesh_1km, city_code, city_key, method)
  SELECT mesh_1km, city_code, city_key, method
    FROM dbt_prod.mesh_city_map;
  COMMENT ON TABLE canonical.mesh_city_map IS
    'The city each 1 km mesh cell belongs to (N03 boundaries; coastal cells take the nearest city). STORED: restored by the rollback of migrate_066 from dbt_prod.mesh_city_map, and kept by dt/foundation/build_pv_mesh_dasymetric.py once the pull request of migrate_066 is reverted.';

  FOR i IN 1 .. 3 LOOP
    EXECUTE format('SELECT count(*) FROM %s', stored[i]) INTO n;
    EXECUTE format('SELECT count(*) FROM %s', model[i]) INTO n_model;
    IF n <> n_model THEN
      RAISE EXCEPTION '% holds % rows (expected every row of %, %)', stored[i], n, model[i], n_model;
    END IF;
    EXECUTE format('ALTER TABLE %s OWNER TO %I', stored[i], owners[i]);
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', stored[i]);
    FOR r IN SELECT jsonb_array_elements_text(readers -> stored[i]) LOOP
      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
        EXECUTE format('GRANT SELECT ON %s TO %I', stored[i], r);
      END IF;
    END LOOP;
    INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
      ('rollback of migrate_066', stored[i], format('stored again as the builder''s table, filled from %s', model[i]),
       'the reversal of migrate_066; the rows are the model''s, which equalled the hand-built table''s before the swap');
  END LOOP;

  -- migrate_052's view, as it created it, with its one grant
  CREATE VIEW canonical.v_fit_pv_city_solar WITH (security_barrier = true) AS
   SELECT city_key, res_kw, com_kw, res_cnt, com_cnt
     FROM staging.fit_pv_city_solar;
  COMMENT ON VIEW canonical.v_fit_pv_city_solar IS
    'Every row of staging.fit_pv_city_solar, columns city_key, res_kw, com_kw, res_cnt, com_cnt. What dbt_runner reads in place of the staging table, which it cannot reach. Pinned by migrate_052 and tests/unit/test_migrate_052.py.';
  EXECUTE format('ALTER VIEW canonical.v_fit_pv_city_solar OWNER TO %I', owners[2]);
  REVOKE ALL ON canonical.v_fit_pv_city_solar FROM PUBLIC;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'dbt_runner') THEN
    GRANT SELECT ON canonical.v_fit_pv_city_solar TO dbt_runner;
  END IF;
  INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
    ('rollback of migrate_066', 'canonical.v_fit_pv_city_solar', 'created again as migrate_052''s view over staging.fit_pv_city_solar, with dbt_runner''s SELECT',
     'the reversal of migrate_066');

  UPDATE metadata.table_catalog
     SET description = 'The city each 1 km mesh cell belongs to (N03 boundaries; coastal cells take the nearest city), STORED: restored from the dbt model by the rollback of migrate_066. Public geography only',
         source = 'rollback of migrate_066'
   WHERE schema_name = 'canonical' AND table_name = 'mesh_city_map';
  UPDATE metadata.table_catalog
     SET description = 'The feed-in-tariff solar totals of each city for the latest data month, STORED: restored from the dbt model by the rollback of migrate_066',
         source = 'rollback of migrate_066'
   WHERE schema_name = 'staging' AND table_name = 'fit_pv_city_solar';
  UPDATE metadata.table_catalog
     SET description = 'Residential PV capacity (FIT under 10 kW) of each 1 km mesh cell, STORED: restored from the dbt model by the rollback of migrate_066',
         source = 'rollback of migrate_066'
   WHERE schema_name = 'public_data' AND table_name = 'pv_mesh_1km';
END $$;

DELETE FROM metadata.schema_migrations WHERE version = '066';
