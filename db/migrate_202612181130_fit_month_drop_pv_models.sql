-- migrate_202612181130: the residential PV models in dbt_prod are dropped with the eight views in front of them, so that the next manual run of the Airflow DAG
-- pgdt_dbt builds them again from the dbt project, where fit_pv_city_solar reads the pinned feed-in-tariff month (#376, #1004); migrate_202612181140 then creates
-- the eight views again, with the grants and comments this file records
--
-- Why. dbt_prod.fit_pv_city_solar is a materialized view that dbt refreshes in place and never replaces (materialized_view with full_refresh false,
-- dbt/models/schema.yml): a refresh runs the definition stored when the relation was created, so the model's new SQL (the project variable fit_data_month
-- in place of max(data_month), #1004) never reaches production by a build. dbt/README.md says what such a change takes: drop the view, let dbt build the
-- new definition, create the view again. As materialized views the seven models that read the city totals by ref depend on it, so they go with it, and
-- each of the eight has a view in front of it that readers know by name:
--     staging.fit_pv_city_solar          over dbt_prod.fit_pv_city_solar            (migrate_066)
--     public_data.pv_mesh_1km            over dbt_prod.pv_mesh_1km                  (migrate_066)
--     grid.pv_capacity_cell              over dbt_prod.pv_capacity_cell             (migrate_067)
--     canonical.substation_pv            over dbt_prod.substation_pv                (migrate_070; the engine's PV input)
--     grid.pv_rollup_movement            over dbt_prod.pv_rollup_movement           (migrate_067)
--     grid.substation_pv_area_weighted   over dbt_prod.substation_pv_area_weighted  (migrate_067)
--     grid.pv_cell_weight                over dbt_prod.pv_cell_weight               (migrate_069)
--     grid.pv_rollup_report              over dbt_prod.pv_rollup_report             (migrate_067)
-- dbt_prod.mesh_city_map, the other input of pv_mesh_1km, does not read the city totals and stays, with canonical.mesh_city_map over it.
--
-- What it does, in one transaction:
--   * preconditions (the models found through the catalogue: a name in dbt_prod resolves only with USAGE on it, which pgdt_migrator does not hold):
--     the running role is the session's own login (the RESET ROLE below returns to it) and may SET ROLE dbt_runner (handover_warehouse.sql);
--     dbt_prod is owned by dbt_runner; each view exists, is owned by the running role, reads its model and nothing else and has the columns pinned below,
--     in order, with their types; each model is a populated materialized view owned by dbt_runner with the same columns; every grant on a view was made by
--     the view's owner and every grant on a model by dbt_runner, so migrate_202612181140 can make each again with the same grantor; nothing outside the sixteen
--     depends on one of them (a view, a materialized view or a routine: DROP would stop on it); and canonical.correction_log holds no line of this file.
--     A failed precondition stops the file and changes nothing.
--   * the record: one canonical.correction_log line per view, written before anything is dropped. It holds the model, the view's owner, its row count, the
--     fingerprint of its rows (the sum of the first 64 bits of each row's md5, whatever the row order: governance/migration_engine_reads.py's fingerprint)
--     over its exact columns (every column but a floating-point one, whose last bits a rebuild may sum in another order), the view's and the model's ACL
--     as aclitem[] text, grantors included, and the view's comment. migrate_202612181140 reads these lines back: it grants each privilege again, restores each
--     comment, and refuses unless each view holds the same number of rows with the same fingerprint. The month is the one loaded today (202509), so no
--     row may move; a difference stops migrate_202612181140, not this file.
--   * the drop, in the reverse of the dependency order: DROP VIEW of the eight views, as the running role, their owner; then, as dbt_runner, the models'
--     owner, DROP MATERIALIZED VIEW of the eight models. RESTRICT throughout: an unforeseen dependent stops the file.
--
-- Lock. Each view, and through it its model, is read for the record before the drop, so this transaction holds ACCESS SHARE on all sixteen from then on and
-- no dbt refresh can interleave; each DROP then holds ACCESS EXCLUSIVE until the end. lock_timeout makes the file fail, not queue, if one is busy. Apply it
-- when no dbt run and no estimate is in progress.
--
-- The gap. From this apply until migrate_202612181140's, the eight names do not exist: an engine run fails on canonical.substation_pv instead of reading stale PV,
-- the map's PV layers and the grid page's roll-up are empty, and contracts that read them (C14, C28, C35) fail. A load of a dbt source that triggers a
-- scheduled build (pgdt_loaders.DBT_FEEDS: the census mesh tables feed pv_mesh_1km) goes red until the manual run. Keep the gap short and start no
-- estimate in it. governance/migration_engine_reads.py does not apply to this file: by design the engine's PV input is absent after it.
--
-- The host sequence:
--   1. deploy the release that carries this file; Flyway applies it as pgdt_migrator (decision 0064) after the Lead's rehearsal (below);
--   2. trigger the DAG pgdt_dbt by hand (a manual run builds the whole project): dbt finds none of the eight models, creates each as a materialized view
--      from the merged project, in dependency order, owned by dbt_runner, and runs their tests (fit_b_city_has_the_pinned_month among them);
--   3. verify read only: the eight models exist and are populated, and dbt_prod.fit_pv_city_solar's stored definition reads data_month = '202509';
--   4. deploy the release that carries migrate_202612181140; Flyway applies it: the views again, the recorded grants and comments, the rows unchanged;
--   5. governance/verify.py.
-- The rehearsal of this file: on the warehouse of record, as pgdt_migrator, under Flyway's search_path (metadata), inside BEGIN ... ROLLBACK.
--
-- Needs 061 (dbt_prod), 066, 067, 069 and 070 (the eight views), and db/flyway/handover_warehouse.sql (pgdt_migrator owns the views, holds SELECT on the
-- models and may SET ROLE dbt_runner). It runs on the warehouse of record and nowhere else.
-- Ends with assertions: none of the sixteen relations exists; one record per view, each readable as JSON with every key migrate_202612181140 reads; the running role is
-- the session's login again; dbt_prod is still dbt_runner's, and dbt_prod.mesh_city_map and canonical.mesh_city_map are still there.
--
-- No transaction control in this file, so it can be rehearsed inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: forward only. A manual run of pgdt_dbt rebuilds the eight models and migrate_202612181140 recreates the eight views from this file's record. The
--           dropped definitions are not kept: returning to max(data_month) is a revert of #1004's model change before that run, and then migrate_202612181140's month
--           assertion must be edited before it is applied.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181130 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions, then the record: one canonical.correction_log line per view, before anything is dropped
DO $$
DECLARE
  -- the readers' names, their models, their columns in order with their types (format_type()), and the exact columns the fingerprint covers. In
  -- dependency order: a model comes after every model it reads.
  stored constant text[] := ARRAY['staging.fit_pv_city_solar', 'public_data.pv_mesh_1km', 'grid.pv_capacity_cell', 'canonical.substation_pv',
                                  'grid.pv_rollup_movement', 'grid.substation_pv_area_weighted', 'grid.pv_cell_weight', 'grid.pv_rollup_report'];
  model constant text[] := ARRAY['dbt_prod.fit_pv_city_solar', 'dbt_prod.pv_mesh_1km', 'dbt_prod.pv_capacity_cell', 'dbt_prod.substation_pv',
                                 'dbt_prod.pv_rollup_movement', 'dbt_prod.substation_pv_area_weighted', 'dbt_prod.pv_cell_weight', 'dbt_prod.pv_rollup_report'];
  typed constant text[] := ARRAY['city_key text, res_kw numeric, com_kw numeric, res_cnt numeric, com_cnt numeric',
                                 'mesh_1km text, pv_res_kw numeric, city_key text, method text',
                                 'mesh_code text, pv_res_kw double precision, pv_com_kw double precision',
                                 'utility text, station_id text, pv_res_kw numeric, pv_com_kw numeric, pv_total_kw numeric, n_com_mesh bigint',
                                 'class text, meshes bigint, pv_res_kw double precision, pv_res_moved double precision, pv_com_kw double precision, pv_com_moved double precision',
                                 'utility text, station_id text, station_key text, pv_res_kw double precision, pv_com_kw double precision, pv_total_kw double precision',
                                 'utility_area text, mesh_code text, cap_kw double precision, w_cell double precision, native_resolution text, derivation text, basis_source text',
                                 'item text, pv_res_kw double precision, pv_com_kw double precision, note text'];
  exact constant text[] := ARRAY['city_key, res_kw, com_kw, res_cnt, com_cnt',
                                 'mesh_1km, pv_res_kw, city_key, method',
                                 'mesh_code',
                                 'utility, station_id, pv_res_kw, pv_com_kw, pv_total_kw, n_com_mesh',
                                 'class, meshes',
                                 'utility, station_id, station_key',
                                 'utility_area, mesh_code, native_resolution, derivation, basis_source',
                                 'item, note'];
  i int;
  v record;
  m record;
  reads oid[];
  got text;
  bad text;
  everything oid[] := ARRAY[]::oid[];
  n_rows bigint;
  fp numeric;
BEGIN
  IF current_user IS DISTINCT FROM session_user THEN
    RAISE EXCEPTION 'migrate_202612181130: the running role % is not the session''s login %: RESET ROLE would return to %; run it as the migration role''s own login', current_user, session_user, session_user;
  END IF;
  IF NOT pg_has_role(current_user, 'dbt_runner', 'SET') THEN
    RAISE EXCEPTION 'migrate_202612181130: % cannot SET ROLE dbt_runner, which owns the models (db/flyway/handover_warehouse.sql)', current_user;
  END IF;
  IF (SELECT ro.rolname FROM pg_namespace n JOIN pg_roles ro ON ro.oid = n.nspowner WHERE n.nspname = 'dbt_prod') IS DISTINCT FROM 'dbt_runner' THEN
    RAISE EXCEPTION 'migrate_202612181130: dbt_prod does not exist or is not owned by dbt_runner (migrate_061)';
  END IF;
  IF EXISTS (SELECT 1 FROM canonical.correction_log WHERE actor = 'migrate_202612181130') THEN
    RAISE EXCEPTION 'migrate_202612181130: canonical.correction_log already holds a line of migrate_202612181130: a record migrate_202612181140 would read twice; look before going on';
  END IF;

  FOR i IN 1 .. 8 LOOP
    -- the view: this role's, over its model alone, with the pinned columns
    SELECT c.oid, c.relkind, c.relowner, c.relacl INTO v FROM pg_class c WHERE c.oid = to_regclass(stored[i]);
    IF v.oid IS NULL OR v.relkind <> 'v' THEN
      RAISE EXCEPTION 'migrate_202612181130: % is not a view (relkind %): migrate_066, 067, 069 and 070 left one', stored[i], coalesce(v.relkind::text, 'none: it does not exist');
    END IF;
    IF v.relowner <> current_user::regrole THEN
      RAISE EXCEPTION 'migrate_202612181130: % is owned by %, not by the running role %, which must drop it and create it again as its owner', stored[i], v.relowner::regrole, current_user;
    END IF;
    -- found through the catalogue: to_regclass() and ::regclass check USAGE on dbt_prod, which the running role does not hold (handover_warehouse.sql)
    SELECT c.oid, c.relkind, c.relowner, c.relacl, c.relispopulated INTO m
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2);
    IF m.oid IS NULL OR m.relkind <> 'm' THEN
      RAISE EXCEPTION 'migrate_202612181130: % is not a materialized view (relkind %)', model[i], coalesce(m.relkind::text, 'none: it does not exist');
    END IF;
    IF m.relowner <> 'dbt_runner'::regrole THEN
      RAISE EXCEPTION 'migrate_202612181130: % is owned by %, not by dbt_runner', model[i], m.relowner::regrole;
    END IF;
    IF NOT m.relispopulated THEN
      RAISE EXCEPTION 'migrate_202612181130: % is not populated', model[i];
    END IF;
    SELECT array_agg(DISTINCT d.refobjid) INTO reads
      FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
     WHERE w.ev_class = v.oid AND d.refobjid <> w.ev_class;
    IF reads IS DISTINCT FROM ARRAY[m.oid] THEN
      RAISE EXCEPTION 'migrate_202612181130: % does not read % alone', stored[i], model[i];
    END IF;
    SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod), ', ' ORDER BY a.attnum) INTO got
      FROM pg_attribute a WHERE a.attrelid = v.oid AND a.attnum > 0 AND NOT a.attisdropped;
    IF got IS DISTINCT FROM typed[i] THEN
      RAISE EXCEPTION 'migrate_202612181130: % has the columns (%), expected (%)', stored[i], got, typed[i];
    END IF;
    SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod), ', ' ORDER BY a.attnum) INTO got
      FROM pg_attribute a WHERE a.attrelid = m.oid AND a.attnum > 0 AND NOT a.attisdropped;
    IF got IS DISTINCT FROM typed[i] THEN
      RAISE EXCEPTION 'migrate_202612181130: % has the columns (%), expected (%)', model[i], got, typed[i];
    END IF;

    -- every grant can be made again with the same grantor: the view's by its owner (the running role), the model's by dbt_runner
    SELECT string_agg(DISTINCT format('%s on %s by %s', CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END, stored[i], a.grantor::regrole), ', ') INTO bad
      FROM aclexplode(coalesce(v.relacl, acldefault('r', v.relowner))) a WHERE a.grantor <> v.relowner;
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181130: a grant made by a role other than the view''s owner, which migrate_202612181140 could not make again: %', bad;
    END IF;
    SELECT string_agg(DISTINCT format('%s on %s by %s', CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END, model[i], a.grantor::regrole), ', ') INTO bad
      FROM aclexplode(coalesce(m.relacl, acldefault('r', m.relowner))) a WHERE a.grantor <> m.relowner;
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181130: a grant made by a role other than dbt_runner, which migrate_202612181140 could not make again: %', bad;
    END IF;
    everything := everything || v.oid || m.oid;
  END LOOP;

  -- nothing outside the sixteen depends on one of them: a view, a materialized view or a routine body would stop a DROP
  SELECT string_agg(DISTINCT pg_describe_object(d.classid, d.objid, d.objsubid) || ' on ' || d.refobjid::regclass::text, '; ') INTO bad
    FROM pg_depend d
   WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = ANY (everything) AND d.deptype = 'n'
     AND NOT (d.classid = 'pg_rewrite'::regclass AND (SELECT w.ev_class FROM pg_rewrite w WHERE w.oid = d.objid) = ANY (everything));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181130: these depend on a relation this file drops, and DROP would stop on them: %', bad;
  END IF;

  -- the record, read through each view as its readers read it (this holds ACCESS SHARE on the view and its model to the end)
  FOR i IN 1 .. 8 LOOP
    EXECUTE format('SELECT count(*), coalesce(sum((''x'' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) FROM (SELECT %s FROM %s) q', exact[i], stored[i])
       INTO n_rows, fp;
    IF n_rows = 0 THEN
      RAISE EXCEPTION 'migrate_202612181130: % holds no row: a rebuild could not be compared with it', stored[i];
    END IF;
    SELECT c.relowner, c.relacl INTO v FROM pg_class c WHERE c.oid = to_regclass(stored[i]);
    SELECT c.relowner, c.relacl INTO m
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2);
    INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
      ('migrate_202612181130', stored[i],
       format('dropped the view and its model %s for a rebuild by the DAG pgdt_dbt; migrate_202612181140 creates the view again from this record; record %s', model[i],
              jsonb_build_object('model', model[i], 'owner', v.relowner::regrole::text, 'rows', n_rows, 'fingerprint', fp::text, 'exact', exact[i],
                                 'view_acl', coalesce(v.relacl, acldefault('r', v.relowner))::text,
                                 'model_acl', coalesce(m.relacl, acldefault('r', m.relowner))::text,
                                 'comment', obj_description(to_regclass(stored[i]), 'pg_class'))::text),
       'a materialized view is refreshed with its stored definition, so the pinned feed-in-tariff month of fit_pv_city_solar (#376, #1004) reaches dbt_prod only by a rebuild; the models that read it by ref are rebuilt with it');
  END LOOP;
END $$;

-- 2. the drop, in the reverse of the dependency order: the views as their owner, then the models as theirs
DROP VIEW grid.pv_rollup_report;
DROP VIEW grid.pv_cell_weight;
DROP VIEW grid.substation_pv_area_weighted;
DROP VIEW grid.pv_rollup_movement;
DROP VIEW canonical.substation_pv;
DROP VIEW grid.pv_capacity_cell;
DROP VIEW public_data.pv_mesh_1km;
DROP VIEW staging.fit_pv_city_solar;

SET LOCAL ROLE dbt_runner;
DROP MATERIALIZED VIEW dbt_prod.pv_rollup_report;
DROP MATERIALIZED VIEW dbt_prod.pv_cell_weight;
DROP MATERIALIZED VIEW dbt_prod.substation_pv_area_weighted;
DROP MATERIALIZED VIEW dbt_prod.pv_rollup_movement;
DROP MATERIALIZED VIEW dbt_prod.substation_pv;
DROP MATERIALIZED VIEW dbt_prod.pv_capacity_cell;
DROP MATERIALIZED VIEW dbt_prod.pv_mesh_1km;
DROP MATERIALIZED VIEW dbt_prod.fit_pv_city_solar;
RESET ROLE;

-- 3. the assertions
DO $$
DECLARE
  stored constant text[] := ARRAY['staging.fit_pv_city_solar', 'public_data.pv_mesh_1km', 'grid.pv_capacity_cell', 'canonical.substation_pv',
                                  'grid.pv_rollup_movement', 'grid.substation_pv_area_weighted', 'grid.pv_cell_weight', 'grid.pv_rollup_report'];
  model constant text[] := ARRAY['dbt_prod.fit_pv_city_solar', 'dbt_prod.pv_mesh_1km', 'dbt_prod.pv_capacity_cell', 'dbt_prod.substation_pv',
                                 'dbt_prod.pv_rollup_movement', 'dbt_prod.substation_pv_area_weighted', 'dbt_prod.pv_cell_weight', 'dbt_prod.pv_rollup_report'];
  bad text;
  rec jsonb;
  n int;
  i int;
BEGIN
  IF current_user IS DISTINCT FROM session_user THEN
    RAISE EXCEPTION 'migrate_202612181130: the running role is % after RESET ROLE, not the session''s login %', current_user, session_user;
  END IF;
  SELECT string_agg(r, ', ') INTO bad FROM (
    SELECT r FROM unnest(stored) r WHERE to_regclass(r) IS NOT NULL
    UNION ALL
    SELECT 'dbt_prod.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'dbt_prod' AND c.relname IN (SELECT split_part(x, '.', 2) FROM unnest(model) x)) still;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181130: these relations still exist: %', bad;
  END IF;
  IF (SELECT ro.rolname FROM pg_namespace n JOIN pg_roles ro ON ro.oid = n.nspowner WHERE n.nspname = 'dbt_prod') IS DISTINCT FROM 'dbt_runner' THEN
    RAISE EXCEPTION 'migrate_202612181130: dbt_prod is no longer owned by dbt_runner';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'dbt_prod' AND c.relname = 'mesh_city_map')
     OR to_regclass('canonical.mesh_city_map') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612181130: dbt_prod.mesh_city_map or canonical.mesh_city_map is gone: the city map does not read the city totals and must stay';
  END IF;

  -- one record per view, readable as JSON with every key migrate_202612181140 reads
  FOR i IN 1 .. 8 LOOP
    SELECT count(*) INTO n FROM canonical.correction_log WHERE actor = 'migrate_202612181130' AND target = stored[i];
    IF n <> 1 THEN
      RAISE EXCEPTION 'migrate_202612181130: canonical.correction_log holds % lines of migrate_202612181130 for % (expected one)', n, stored[i];
    END IF;
    SELECT substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb INTO rec
      FROM canonical.correction_log l WHERE l.actor = 'migrate_202612181130' AND l.target = stored[i];
    IF NOT (rec ?& ARRAY['model', 'owner', 'rows', 'fingerprint', 'exact', 'view_acl', 'model_acl', 'comment']) OR rec ->> 'model' IS DISTINCT FROM model[i]
       OR (rec ->> 'rows')::bigint < 1 OR (rec ->> 'view_acl')::aclitem[] IS NULL OR (rec ->> 'model_acl')::aclitem[] IS NULL THEN
      RAISE EXCEPTION 'migrate_202612181130: the record of % is incomplete: %', stored[i], rec;
    END IF;
  END LOOP;
  SELECT count(*) INTO n FROM canonical.correction_log WHERE actor = 'migrate_202612181130';
  IF n <> 8 THEN
    RAISE EXCEPTION 'migrate_202612181130: canonical.correction_log holds % lines of migrate_202612181130 (expected eight)', n;
  END IF;
END $$;
