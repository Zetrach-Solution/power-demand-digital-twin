-- migrate_088: the eight views migrate_087 dropped are created again over the residential PV models that the DAG pgdt_dbt rebuilt with the pinned
-- feed-in-tariff month, with the grants and comments migrate_087 recorded, and the same rows (#376, #1004)
--
-- Why. The second half of dbt/README.md's recipe for a change of a materialized view's SQL: drop the view, let dbt build the new definition, create the
-- view again. migrate_087 dropped dbt_prod.fit_pv_city_solar, the seven models that read it by ref and the eight views in front of them, and wrote one
-- canonical.correction_log line per view; a manual run of pgdt_dbt then built the eight models from the project, where the city totals read the project
-- variable fit_data_month (202509) in place of max(data_month). This file puts each reader's name back:
--     staging.fit_pv_city_solar          over dbt_prod.fit_pv_city_solar            (migrate_066)
--     public_data.pv_mesh_1km            over dbt_prod.pv_mesh_1km                  (migrate_066)
--     grid.pv_capacity_cell              over dbt_prod.pv_capacity_cell             (migrate_067)
--     canonical.substation_pv            over dbt_prod.substation_pv                (migrate_070; the engine's PV input)
--     grid.pv_rollup_movement            over dbt_prod.pv_rollup_movement           (migrate_067)
--     grid.substation_pv_area_weighted   over dbt_prod.substation_pv_area_weighted  (migrate_067)
--     grid.pv_cell_weight                over dbt_prod.pv_cell_weight               (migrate_069)
--     grid.pv_rollup_report              over dbt_prod.pv_rollup_report             (migrate_067)
--
-- What it does, in one transaction:
--   * preconditions: the running role is the session's own login (the RESET ROLE below returns to it) and may SET ROLE dbt_runner; dbt_prod is owned by
--     dbt_runner; none of the eight names exists; canonical.correction_log holds exactly one line of migrate_087 per view, whose record names the model,
--     the running role as the view's owner, the exact columns pinned below, a row count, a fingerprint, both ACLs and the comment, and no line of this
--     file; each model exists as dbt builds it (found through the catalogue: the running role holds no USAGE on dbt_prod), a populated materialized
--     view owned by dbt_runner with the columns pinned below; and dbt_prod.fit_pv_city_solar's stored definition reads data_month = '202509' and no
--     max(). A failed precondition stops the file and changes nothing.
--   * the models' grants, as dbt_runner, their owner: every grant the build left (a default privilege) is revoked and every grant of the record is made
--     again, so each model's ACL is the one migrate_087 recorded, grantors included (pgdt_migrator's SELECT of handover_warehouse.sql among them: the
--     views read the models with their owner's rights). The running role gets USAGE on dbt_prod for this transaction alone, unless it held it: CREATE
--     VIEW resolves the model's name, and a view's execution needs none. It is revoked before the assertions.
--   * the views, as the running role, their owner as before: CREATE VIEW of the same columns over the same model, in dependency order (migrate_066, 067,
--     069 and 070's statements); every grant the schema's default privileges gave is revoked and every grant of the record is made again; each comment is
--     restored from the record but the city totals', which now names the pinned month; one canonical.correction_log line per view; the catalogue row of
--     staging.fit_pv_city_solar names the pinned month.
--
-- Lock. CREATE VIEW reads each model, so this transaction holds ACCESS SHARE on the eight to the end and no dbt refresh can interleave; the fingerprints read
-- every row. lock_timeout makes the file fail, not queue, if one is busy. Apply it when no dbt run is in progress.
--
-- The host sequence (migrate_087's header):
--   1. the release that carries migrate_087 is deployed and Flyway has applied it;
--   2. a manual run of the DAG pgdt_dbt has built the eight models, and their tests passed;
--   3. the Lead verifies read only that the eight models exist and are populated, and that dbt_prod.fit_pv_city_solar reads data_month = '202509';
--   4. deploy the release that carries this file; Flyway applies it as pgdt_migrator (decision 0064) after the Lead's rehearsal (below);
--   5. governance/verify.py.
-- The rehearsal of this file: on the warehouse of record, as pgdt_migrator, under Flyway's search_path (metadata), inside BEGIN ... ROLLBACK, after step 3.
-- Before step 1 it can be rehearsed only with migrate_087 and the eight models' compiled SQL in the same rolled-back transaction.
--
-- Needs migrate_087 and its record, a manual pgdt_dbt run after it, and db/flyway/handover_warehouse.sql (pgdt_migrator may SET ROLE dbt_runner). It runs on
-- the warehouse of record and nowhere else.
-- Ends with assertions, per view: a view owned by the running role, not a security_invoker view, reading its model alone, the pinned columns on the view
-- and on the model; the view's ACL and the model's ACL equal to the record, grantor by grantor; the comment the record holds (the city totals': the
-- pinned month); the same row count and the same fingerprint over the exact columns as the record; a row read as dbt_runner wherever it holds SELECT. And
-- once: the running role's USAGE on dbt_prod as it was, one line of this file per view, and the session's login as the running role again.
--
-- No transaction control in this file, so it can be rehearsed inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: DROP VIEW of the eight names in the reverse order (grid.pv_rollup_report first, staging.fit_pv_city_solar last), as pgdt_migrator: the state
--           migrate_087 and the dbt run left, which this file can then create again (delete its correction_log lines first); and Flyway's history row
--           for 088. The models and their grants stay dbt_runner's.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_088 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the record, the rebuilt models, and the pinned month in the city totals' stored definition
DO $$
DECLARE
  -- the readers' names, their models, their columns in order with their types (format_type()), and the exact columns the fingerprint covers, as in
  -- migrate_087. In dependency order.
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
  n int;
  rec jsonb;
  m record;
  got text;
  def text;
  path_before text := current_setting('search_path');
BEGIN
  IF current_user IS DISTINCT FROM session_user THEN
    RAISE EXCEPTION 'migrate_088: the running role % is not the session''s login %: RESET ROLE would return to %; run it as the migration role''s own login', current_user, session_user, session_user;
  END IF;
  IF NOT pg_has_role(current_user, 'dbt_runner', 'SET') THEN
    RAISE EXCEPTION 'migrate_088: % cannot SET ROLE dbt_runner, which owns the models (db/flyway/handover_warehouse.sql)', current_user;
  END IF;
  IF (SELECT ro.rolname FROM pg_namespace n JOIN pg_roles ro ON ro.oid = n.nspowner WHERE n.nspname = 'dbt_prod') IS DISTINCT FROM 'dbt_runner' THEN
    RAISE EXCEPTION 'migrate_088: dbt_prod does not exist or is not owned by dbt_runner (migrate_061)';
  END IF;
  IF EXISTS (SELECT 1 FROM canonical.correction_log WHERE actor = 'migrate_088') THEN
    RAISE EXCEPTION 'migrate_088: canonical.correction_log already holds a line of migrate_088; look before going on';
  END IF;

  FOR i IN 1 .. 8 LOOP
    IF to_regclass(stored[i]) IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_088: % already exists; this file creates it from migrate_087''s record and never replaces a relation', stored[i];
    END IF;

    -- the record migrate_087 wrote before it dropped the view
    SELECT count(*) INTO n FROM canonical.correction_log WHERE actor = 'migrate_087' AND target = stored[i];
    IF n <> 1 THEN
      RAISE EXCEPTION 'migrate_088: canonical.correction_log holds % lines of migrate_087 for % (expected one): apply migrate_087 first', n, stored[i];
    END IF;
    SELECT substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb INTO rec
      FROM canonical.correction_log l WHERE l.actor = 'migrate_087' AND l.target = stored[i];
    IF NOT (rec ?& ARRAY['model', 'owner', 'rows', 'fingerprint', 'exact', 'view_acl', 'model_acl', 'comment']) THEN
      RAISE EXCEPTION 'migrate_088: the record of % lacks a key: %', stored[i], rec;
    END IF;
    IF rec ->> 'model' IS DISTINCT FROM model[i] OR rec ->> 'exact' IS DISTINCT FROM exact[i] THEN
      RAISE EXCEPTION 'migrate_088: the record of % names the model % over (%), expected % over (%)', stored[i], rec ->> 'model', rec ->> 'exact', model[i], exact[i];
    END IF;
    IF rec ->> 'owner' IS DISTINCT FROM current_user::text THEN
      RAISE EXCEPTION 'migrate_088: % was owned by %, and the running role is %: the view would change owner', stored[i], rec ->> 'owner', current_user;
    END IF;

    -- the model, as the manual pgdt_dbt run built it (found through the catalogue: the running role holds no USAGE on dbt_prod)
    SELECT c.oid, c.relkind, c.relowner, c.relispopulated INTO m
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2);
    IF m.oid IS NULL THEN
      RAISE EXCEPTION 'migrate_088: % does not exist: trigger the DAG pgdt_dbt by hand once after migrate_087 was applied, then apply this file', model[i];
    END IF;
    IF m.relkind <> 'm' THEN
      RAISE EXCEPTION 'migrate_088: % is not a materialized view (relkind %)', model[i], m.relkind;
    END IF;
    IF m.relowner <> 'dbt_runner'::regrole THEN
      RAISE EXCEPTION 'migrate_088: % is owned by %, not by dbt_runner', model[i], m.relowner::regrole;
    END IF;
    IF NOT m.relispopulated THEN
      RAISE EXCEPTION 'migrate_088: % is not populated', model[i];
    END IF;
    SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod), ', ' ORDER BY a.attnum) INTO got
      FROM pg_attribute a WHERE a.attrelid = m.oid AND a.attnum > 0 AND NOT a.attisdropped;
    IF got IS DISTINCT FROM typed[i] THEN
      RAISE EXCEPTION 'migrate_088: % has the columns (%), expected (%)', model[i], got, typed[i];
    END IF;

    -- the point of the rebuild: the city totals' stored definition reads the pinned month. pg_get_viewdef leaves out the schema of a relation on the
    -- search_path, and Flyway sets the path to its defaultSchema, metadata (db/flyway/warehouse.toml): deparse with pg_catalog alone on the path, as
    -- migrate_084 does, then put the path back.
    IF i = 1 THEN
      PERFORM set_config('search_path', 'pg_catalog', true);
      def := btrim(regexp_replace(pg_get_viewdef(m.oid), '[[:space:]]+', ' ', 'g'));
      PERFORM set_config('search_path', path_before, true);
      IF def ~* 'max[(]' OR def !~ $re$data_month[)]?(::[a-z ]+)? = '202509'::[a-z ]+[)]$re$ THEN
        RAISE EXCEPTION 'migrate_088: dbt_prod.fit_pv_city_solar does not read the pinned month data_month = ''202509'' (fit_data_month, dbt/dbt_project.yml): run pgdt_dbt at the merged head; its definition is %', def;
      END IF;
    END IF;
  END LOOP;
END $$;

-- 2. the models' grants as the record holds them, made by dbt_runner, their owner; and USAGE on dbt_prod for the running role, for CREATE VIEW alone
DO $$
DECLARE
  stored constant text[] := ARRAY['staging.fit_pv_city_solar', 'public_data.pv_mesh_1km', 'grid.pv_capacity_cell', 'canonical.substation_pv',
                                  'grid.pv_rollup_movement', 'grid.substation_pv_area_weighted', 'grid.pv_cell_weight', 'grid.pv_rollup_report'];
  model constant text[] := ARRAY['dbt_prod.fit_pv_city_solar', 'dbt_prod.pv_mesh_1km', 'dbt_prod.pv_capacity_cell', 'dbt_prod.substation_pv',
                                 'dbt_prod.pv_rollup_movement', 'dbt_prod.substation_pv_area_weighted', 'dbt_prod.pv_cell_weight', 'dbt_prod.pv_rollup_report'];
  recorded aclitem[];
  me name := current_user;
  had boolean := has_schema_privilege(current_user, 'dbt_prod', 'USAGE');
  i int;
  g oid;
  a record;
BEGIN
  PERFORM set_config('pgdt.migrate_088_had_usage', had::text, true);
  -- the records are read before SET ROLE: dbt_runner reads nothing in canonical's log
  FOR i IN 1 .. 8 LOOP
    SELECT (substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb ->> 'model_acl')::aclitem[] INTO recorded
      FROM canonical.correction_log l WHERE l.actor = 'migrate_087' AND l.target = stored[i];
    PERFORM set_config('pgdt.migrate_088_model_acl_' || i, recorded::text, true);
  END LOOP;

  SET LOCAL ROLE dbt_runner;
  FOR i IN 1 .. 8 LOOP
    recorded := current_setting('pgdt.migrate_088_model_acl_' || i)::aclitem[];
    FOR g IN SELECT DISTINCT x.grantee FROM pg_class c, aclexplode(c.relacl) x WHERE c.oid = to_regclass(model[i]) AND x.grantee <> c.relowner LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', model[i], CASE WHEN g = 0 THEN 'PUBLIC' ELSE g::regrole::text END);
    END LOOP;
    FOR a IN SELECT x.grantee, x.privilege_type, x.is_grantable FROM aclexplode(recorded) x
              WHERE x.grantee <> (SELECT c.relowner FROM pg_class c WHERE c.oid = to_regclass(model[i])) LOOP
      EXECUTE format('GRANT %s ON %s TO %s%s', a.privilege_type, model[i], CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END,
                     CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END);
    END LOOP;
  END LOOP;
  IF NOT had THEN
    EXECUTE format('GRANT USAGE ON SCHEMA dbt_prod TO %I', me);
  END IF;
  RESET ROLE;
END $$;

-- 3. the views, as the running role, in dependency order: migrate_066's, 067's, 069's and 070's statements
CREATE VIEW staging.fit_pv_city_solar AS
 SELECT city_key, res_kw, com_kw, res_cnt, com_cnt
   FROM dbt_prod.fit_pv_city_solar;
CREATE VIEW public_data.pv_mesh_1km AS
 SELECT mesh_1km, pv_res_kw, city_key, method
   FROM dbt_prod.pv_mesh_1km;
CREATE VIEW grid.pv_capacity_cell AS
 SELECT mesh_code, pv_res_kw, pv_com_kw
   FROM dbt_prod.pv_capacity_cell;
CREATE VIEW canonical.substation_pv AS
 SELECT utility, station_id, pv_res_kw, pv_com_kw, pv_total_kw, n_com_mesh
   FROM dbt_prod.substation_pv;
CREATE VIEW grid.pv_rollup_movement AS
 SELECT class, meshes, pv_res_kw, pv_res_moved, pv_com_kw, pv_com_moved
   FROM dbt_prod.pv_rollup_movement;
CREATE VIEW grid.substation_pv_area_weighted AS
 SELECT utility, station_id, station_key, pv_res_kw, pv_com_kw, pv_total_kw
   FROM dbt_prod.substation_pv_area_weighted;
CREATE VIEW grid.pv_cell_weight AS
 SELECT utility_area, mesh_code, cap_kw, w_cell, native_resolution, derivation, basis_source
   FROM dbt_prod.pv_cell_weight;
CREATE VIEW grid.pv_rollup_report AS
 SELECT item, pv_res_kw, pv_com_kw, note
   FROM dbt_prod.pv_rollup_report;

-- 4. the views' grants and comments as the record holds them; the temporary USAGE revoked; one log line per view
DO $$
DECLARE
  stored constant text[] := ARRAY['staging.fit_pv_city_solar', 'public_data.pv_mesh_1km', 'grid.pv_capacity_cell', 'canonical.substation_pv',
                                  'grid.pv_rollup_movement', 'grid.substation_pv_area_weighted', 'grid.pv_cell_weight', 'grid.pv_rollup_report'];
  model constant text[] := ARRAY['dbt_prod.fit_pv_city_solar', 'dbt_prod.pv_mesh_1km', 'dbt_prod.pv_capacity_cell', 'dbt_prod.substation_pv',
                                 'dbt_prod.pv_rollup_movement', 'dbt_prod.substation_pv_area_weighted', 'dbt_prod.pv_cell_weight', 'dbt_prod.pv_rollup_report'];
  me name := current_user;
  rec jsonb;
  i int;
  g oid;
  a record;
BEGIN
  FOR i IN 1 .. 8 LOOP
    SELECT substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb INTO rec
      FROM canonical.correction_log l WHERE l.actor = 'migrate_087' AND l.target = stored[i];
    -- the schema's default privileges give a new view more than the record holds (migrate_083's rehearsal found four roles): revoke every grant but the
    -- owner's, then make each grant of the record again, as the owner, the grantor the record names
    FOR g IN SELECT DISTINCT x.grantee FROM pg_class c, aclexplode(c.relacl) x WHERE c.oid = to_regclass(stored[i]) AND x.grantee <> c.relowner LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', stored[i], CASE WHEN g = 0 THEN 'PUBLIC' ELSE g::regrole::text END);
    END LOOP;
    FOR a IN SELECT x.grantee, x.privilege_type, x.is_grantable FROM aclexplode((rec ->> 'view_acl')::aclitem[]) x
              WHERE x.grantee <> current_user::regrole LOOP
      EXECUTE format('GRANT %s ON %s TO %s%s', a.privilege_type, stored[i], CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END,
                     CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END);
    END LOOP;
    -- the comment as it was; the city totals' gets its new text below
    IF i > 1 AND rec ->> 'comment' IS NOT NULL THEN
      EXECUTE format('COMMENT ON VIEW %s IS %L', stored[i], rec ->> 'comment');
    END IF;
    INSERT INTO canonical.correction_log (actor, target, action, reason) VALUES
      ('migrate_088', stored[i],
       format('created the view again over %s, rebuilt by the DAG pgdt_dbt, with the grants and the comment of migrate_087''s record', model[i]),
       'the pinned feed-in-tariff month of fit_pv_city_solar (#376, #1004) reaches dbt_prod only by a rebuild; the rows are the record''s (same count, same fingerprint)');
  END LOOP;

  IF NOT current_setting('pgdt.migrate_088_had_usage')::boolean THEN
    SET LOCAL ROLE dbt_runner;
    EXECUTE format('REVOKE USAGE ON SCHEMA dbt_prod FROM %I', me);
    RESET ROLE;
  END IF;
END $$;

COMMENT ON VIEW staging.fit_pv_city_solar IS
  'The feed-in-tariff solar totals of each city for the pinned data month (the dbt project variable fit_data_month): certified capacity (kW) and number of certifications, below 10 kW (res_) and from 10 kW (com_). A view over dbt_prod.fit_pv_city_solar, the dbt model fit_pv_city_solar (dbt/models/fit_pv_city_solar.sql) as the prod target builds it, which a manual run of the Airflow DAG pgdt_dbt does. Public feed-in-tariff figures only. migrate_066, migrate_088.';

UPDATE metadata.table_catalog
   SET description = 'The feed-in-tariff solar totals of each city for the pinned data month (the dbt project variable fit_data_month): a view over the dbt model fit_pv_city_solar as the prod target builds it, rebuilt by a manual Airflow run. Public feed-in-tariff figures only',
       source = 'migrate_088'
 WHERE schema_name = 'staging' AND table_name = 'fit_pv_city_solar';

-- 5. the assertions
DO $$
DECLARE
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
  i int;
  n bigint;
  rec jsonb;
  v record;
  m record;
  reads oid[];
  cols text;
  n_rows bigint;
  fp numeric;
  seen boolean;
BEGIN
  IF current_user IS DISTINCT FROM session_user THEN
    RAISE EXCEPTION 'migrate_088: the running role is % after RESET ROLE, not the session''s login %', current_user, session_user;
  END IF;
  IF has_schema_privilege(current_user, 'dbt_prod', 'USAGE') IS DISTINCT FROM current_setting('pgdt.migrate_088_had_usage')::boolean THEN
    RAISE EXCEPTION 'migrate_088: the running role''s USAGE on dbt_prod is not what it was before this file (it held it: %)', current_setting('pgdt.migrate_088_had_usage');
  END IF;

  FOR i IN 1 .. 8 LOOP
    SELECT substr(l.action, strpos(l.action, '; record ') + length('; record '))::jsonb INTO rec
      FROM canonical.correction_log l WHERE l.actor = 'migrate_087' AND l.target = stored[i];
    SELECT c.oid, c.relkind, c.relowner, c.reloptions, coalesce(c.relacl, acldefault('r', c.relowner)) AS acl INTO v FROM pg_class c WHERE c.oid = to_regclass(stored[i]);
    SELECT c.oid, c.relkind, c.relowner, coalesce(c.relacl, acldefault('r', c.relowner)) AS acl INTO m
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'dbt_prod' AND c.relname = split_part(model[i], '.', 2);

    -- the view: the running role's, over its model alone, with the pinned columns, not a security_invoker view
    IF v.oid IS NULL OR v.relkind <> 'v' THEN
      RAISE EXCEPTION 'migrate_088: % is not a view', stored[i];
    END IF;
    IF v.relowner <> current_user::regrole OR v.relowner::regrole::text IS DISTINCT FROM rec ->> 'owner' THEN
      RAISE EXCEPTION 'migrate_088: % is owned by %, the record says %', stored[i], v.relowner::regrole, rec ->> 'owner';
    END IF;
    IF v.reloptions IS NOT NULL AND EXISTS (SELECT 1 FROM unnest(v.reloptions) o WHERE o ILIKE 'security_invoker=%' AND o NOT ILIKE 'security_invoker=false') THEN
      RAISE EXCEPTION 'migrate_088: % is a security_invoker view: its readers would need a grant on dbt_prod', stored[i];
    END IF;
    SELECT array_agg(DISTINCT d.refobjid) INTO reads
      FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
     WHERE w.ev_class = v.oid AND d.refobjid <> w.ev_class;
    IF m.oid IS NULL OR m.relkind <> 'm' OR m.relowner <> 'dbt_runner'::regrole OR reads IS DISTINCT FROM ARRAY[m.oid] THEN
      RAISE EXCEPTION 'migrate_088: % does not read %, dbt_runner''s materialized view, alone', stored[i], model[i];
    END IF;
    SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod), ', ' ORDER BY a.attnum) INTO cols
      FROM pg_attribute a WHERE a.attrelid = v.oid AND a.attnum > 0 AND NOT a.attisdropped;
    IF cols IS DISTINCT FROM typed[i] THEN
      RAISE EXCEPTION 'migrate_088: % has the columns (%), expected (%)', stored[i], cols, typed[i];
    END IF;

    -- both ACLs as the record holds them, grantor by grantor
    SELECT count(*) INTO n FROM (
      (SELECT * FROM aclexplode(v.acl) EXCEPT SELECT * FROM aclexplode((rec ->> 'view_acl')::aclitem[]))
      UNION ALL
      (SELECT * FROM aclexplode((rec ->> 'view_acl')::aclitem[]) EXCEPT SELECT * FROM aclexplode(v.acl))) d;
    IF n <> 0 THEN
      RAISE EXCEPTION 'migrate_088: the grants on % are %, the record holds %', stored[i], v.acl, rec ->> 'view_acl';
    END IF;
    SELECT count(*) INTO n FROM (
      (SELECT * FROM aclexplode(m.acl) EXCEPT SELECT * FROM aclexplode((rec ->> 'model_acl')::aclitem[]))
      UNION ALL
      (SELECT * FROM aclexplode((rec ->> 'model_acl')::aclitem[]) EXCEPT SELECT * FROM aclexplode(m.acl))) d;
    IF n <> 0 THEN
      RAISE EXCEPTION 'migrate_088: the grants on % are %, the record holds %', model[i], m.acl, rec ->> 'model_acl';
    END IF;

    -- the comment: the record's, but the city totals', which names the pinned month
    IF i = 1 THEN
      IF obj_description(v.oid, 'pg_class') NOT LIKE '%for the pinned data month (the dbt project variable fit_data_month)%' THEN
        RAISE EXCEPTION 'migrate_088: the comment on % does not name the pinned month', stored[i];
      END IF;
    ELSIF obj_description(v.oid, 'pg_class') IS DISTINCT FROM rec ->> 'comment' THEN
      RAISE EXCEPTION 'migrate_088: the comment on % is not the one migrate_087 recorded', stored[i];
    END IF;

    -- the same rows: the row count and the fingerprint over the exact columns, read through the view as its readers read it
    EXECUTE format('SELECT count(*), coalesce(sum((''x'' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0) FROM (SELECT %s FROM %s) q', rec ->> 'exact', stored[i])
       INTO n_rows, fp;
    IF n_rows <> (rec ->> 'rows')::bigint OR fp::text IS DISTINCT FROM rec ->> 'fingerprint' THEN
      RAISE EXCEPTION 'migrate_088: % holds % rows with the fingerprint % over (%); before migrate_087 it held % with %: the rebuild moved rows', stored[i], n_rows, fp, rec ->> 'exact', rec ->> 'rows', rec ->> 'fingerprint';
    END IF;

    -- readable, not only granted: as dbt_runner, wherever it holds SELECT and USAGE on the schema, the view shows a row. RESET ROLE returns to the session's
    -- login, which the first assertion holds to be the running role
    IF has_table_privilege('dbt_runner', v.oid, 'SELECT') AND has_schema_privilege('dbt_runner', split_part(stored[i], '.', 1), 'USAGE') THEN
      SET LOCAL ROLE dbt_runner;
      EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', stored[i]) INTO seen;
      RESET ROLE;
      IF NOT seen THEN
        RAISE EXCEPTION 'migrate_088: dbt_runner holds SELECT on % but reads no row of it', stored[i];
      END IF;
    END IF;
  END LOOP;

  SELECT count(*) INTO n FROM canonical.correction_log WHERE actor = 'migrate_088';
  IF n <> 8 THEN
    RAISE EXCEPTION 'migrate_088: canonical.correction_log holds % lines of migrate_088 (expected eight)', n;
  END IF;
  IF current_user IS DISTINCT FROM session_user THEN
    RAISE EXCEPTION 'migrate_088: the running role is % at the end, not the session''s login %', current_user, session_user;
  END IF;
END $$;
