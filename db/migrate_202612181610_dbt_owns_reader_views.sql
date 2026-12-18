-- migrate_202612181610: dbt owns the views readers read over its models; the fourteen views of migrate_062 to migrate_071 pass to dbt_runner, and
-- dbt_runner may create in the four schemas they live in (#1245)
--
-- Why. Two tools owned one chain. dbt built each model into dbt_prod, and a migration created the view readers read under the old name over it
-- (migrate_062, 063, 064, 066, 067, 069, 070 and 071). dbt-postgres replaces a relation with DROP ... CASCADE, so the models were materialized views
-- that a build only refreshes (full_refresh false), and a change of a model's SQL took a hand-written migration that dropped the view, let dbt build the
-- new definition and created the view again. From this file on, each view is a dbt model too (dbt/models/reader_views/): its schema and name, an
-- enforced contract on its columns and types, its descriptions as the view's and its columns' comments (persist_docs), and its readers as grants. A
-- change of a model ships with `dbt run --full-refresh -s <model>+`, which rebuilds the model and then the view over it, in one run of the Airflow DAG
-- pgdt_dbt (dbt/README.md, "Changing a model readers read"). No migration creates a view over a dbt_prod relation any more;
-- tests/unit/test_migrate_202612181610.py holds that, and holds each of the fourteen to its model.
--
-- What it does, in one transaction, the mainstream way to hand a relation to another tool without a gap for its readers: ownership is transferred, the
-- view is never dropped.
--   * preconditions: dbt_runner exists and the running role may SET ROLE to it (db/flyway/handover_warehouse.sql gives pgdt_migrator that); each of
--     the fourteen names is a view owned by the running role, or by dbt_runner already (a second run), that reads its dbt_prod relation alone; no view,
--     rule or materialized view depends on it (dbt replaces a view by building a new one and dropping the old one with CASCADE, which would take a
--     dependent with it); nobody holds a privilege on it but SELECT, PUBLIC nothing; and the roles that hold SELECT on it are exactly the grants of its
--     model in dbt/models/reader_views/_reader_views__models.yml, the list below. The list was read from the migrations that granted them (016, 018, 030,
--     031, 033, 034, 047, 049, 051, 057, 072, 078 to 080, 082, db/init/03_roles.sql) and has not been compared with the database by its author: if the
--     database disagrees the file stops, names the view and both lists, and changes nothing. Correct the grants in the model file and this list together,
--     in a pull request, then apply. dbt grants exactly those roles each time it builds a view, so a reader missing from the list would lose the view.
--   * the eight views migrate_202612181130 drops (canonical.substation_pv, the five grid names of the PV roll-up, public_data.pv_mesh_1km and
--     staging.fit_pv_city_solar; the list rebuilt below): this file works whether or not 181130 has been applied. Flyway applies 181130 first
--     (outOfOrder is off), so on the warehouse of record they are absent here; a copy without 181130 still has them. One of the eight that exists is
--     checked and handed over like the other six. One that is absent is skipped if canonical.correction_log holds 181130's line for it, and the next
--     pgdt_dbt run rebuilds it (#1247), as a model of models/reader_views/ owned by dbt_runner, with its contract, comments and grants. Absent without
--     that line, it stops the file. Every other precondition is as strict for them as for the six, which must exist.
--   * the hand-off: GRANT USAGE, CREATE on canonical, grid, public_data and staging to dbt_runner, the prod target's login; then ALTER VIEW ... OWNER TO
--     dbt_runner for each view (PostgreSQL asks that the new owner may create in the view's schema). The grants on each view stay as they are, the
--     grantor now dbt_runner. The rows do not move: each view still reads its dbt_prod relation, which dbt_runner owns, with its owner's rights.
--
-- Why the grant goes to dbt_runner and not to its layer role pgdt_transform (decision 0065). The dev target's login, dbt_dev_runner, is a member of
-- pgdt_transform too, and it may create nothing outside dbt_dev. So CREATE on the four schemas is the prod login's own, as its ownership of dbt_prod is:
-- governance/role_probes.py DECLARED_DIRECT names it, and dbt/grants.yml (reader_schemas_by_migration) says so for dbt. dbt places a model in one of
-- them only for the folder models/reader_views/ (dbt/macros/guards.sql, generate_schema_name, var reader_schemas).
--
-- Who reads them. Nothing changes for a reader: the same name, columns, types, rows and grants. The engine reads canonical.substation_pv, so
-- governance/migration_engine_reads.py rehearses this file before it is applied:
--     DT_DB_CONTAINER=pgdt-db python governance/migration_engine_reads.py --execute db/migrate_202612181610_dbt_owns_reader_views.sql
-- and the Lead expects SAME (exit 0): an owner change moves no row. Where migrate_202612181130 has been applied, canonical.substation_pv is absent
-- before and after this file, until the next pgdt_dbt run rebuilds it (#1247): the rehearsal then reports that it could not rehearse, never SAME, and
-- this file's own assertions are the proof.
--
-- Approval. This file widens what an agent login may do. dbt_runner gains CREATE on four production schemas and ownership of fourteen views readers
-- read, canonical.substation_pv among them, which the engine reads. With full_refresh false gone from the models, any run of the DAG pgdt_dbt with
-- --full-refresh may drop and rebuild those views (dbt-postgres drops with CASCADE). A grant under db/ stays with the project lead (standing orders,
-- SO-7 part D). Decision 0065 says where such a grant goes (the login, not its layer role), not whether to make it. Approved by the project lead on
-- 2026-12-18 (in the Lead session; recorded on #1247): dbt_runner's CREATE on the four schemas, the ownership of the fourteen views, and the end of
-- full_refresh: false. Condition: in production a --full-refresh runs only from the scheduled Airflow DAG pgdt_dbt, never by hand or from an agent
-- job.
--
-- Lock. ALTER VIEW ... OWNER takes ACCESS EXCLUSIVE on the view until the transaction ends; lock_timeout makes the file fail, not queue. Apply it when no
-- dbt run and no estimate is in progress. After it, the next run of the DAG pgdt_dbt builds the fourteen views as dbt models (a view is replaced at each
-- build); until then those that exist are the views of the migrations, owned by dbt_runner, and those migrate_202612181130 dropped are absent: the next
-- pgdt_dbt run rebuilds them (#1247).
--
-- It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: each view that exists (one of the
-- eight of migrate_202612181130 may be absent, as above) owned by dbt_runner, reading its relation alone, which dbt_runner can read, with no grant but
-- SELECT and none for PUBLIC; every other of the fourteen present; dbt_runner's USAGE and CREATE on the four schemas, and no CREATE there for
-- pgdt_transform or dbt_dev_runner.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612181610_dbt_owns_reader_views_before.sql, as the superuser, AFTER the code of this pull request is reverted (the reverted
-- code no longer builds the views, so dbt leaves them as they are), and Flyway's history row for 202612181610.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181610 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions and the hand-off
DO $$
DECLARE
  -- each view readers read, the dbt_prod relation it reads, and the roles that hold SELECT on it (comma-separated, in byte order): the schema, alias,
  -- ref and grants of its model in dbt/models/reader_views/ (tests/unit/test_migrate_202612181610.py holds the two equal)
  views constant text[] := ARRAY['canonical.mesh_city_map', 'canonical.source_catalog', 'canonical.station_features', 'canonical.substation_mesh',
                                 'canonical.substation_pv', 'grid.crosswalk_utility_area', 'grid.pv_capacity_cell', 'grid.pv_cell_weight',
                                 'grid.pv_rollup_movement', 'grid.pv_rollup_report', 'grid.substation_pv_area_weighted', 'public_data.input_coverage',
                                 'public_data.pv_mesh_1km', 'staging.fit_pv_city_solar'];
  reads constant text[] := ARRAY['dbt_prod.mesh_city_map', 'dbt_prod.source_catalog', 'dbt_prod.station_features', 'dbt_prod.substation_mesh',
                                 'dbt_prod.substation_pv', 'dbt_prod.crosswalk_utility_area', 'dbt_prod.pv_capacity_cell', 'dbt_prod.pv_cell_weight',
                                 'dbt_prod.pv_rollup_movement', 'dbt_prod.pv_rollup_report', 'dbt_prod.substation_pv_area_weighted', 'dbt_prod.input_coverage',
                                 'dbt_prod.pv_mesh_1km', 'dbt_prod.fit_pv_city_solar'];
  readers constant text[] := ARRAY[
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_service_ro,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_service_ro',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_service_ro,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_service_ro,pgdt_transform',
    'pgdt_engine,pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_service_ro,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform,pi_admin,researcher_rw,student_ro',
    'pgdt_estimation,pgdt_ingest,pgdt_read,pgdt_transform,pi_admin,researcher_rw,student_ro',
    'pgdt_ingest'];
  -- the eight views migrate_202612181130 drops: each may be absent, and then the next pgdt_dbt run rebuilds it (#1247)
  rebuilt constant text[] := ARRAY['canonical.substation_pv', 'grid.pv_capacity_cell', 'grid.pv_cell_weight', 'grid.pv_rollup_movement',
                                   'grid.pv_rollup_report', 'grid.substation_pv_area_weighted', 'public_data.pv_mesh_1km', 'staging.fit_pv_city_solar'];
  reader_schemas constant text[] := ARRAY['canonical', 'grid', 'public_data', 'staging'];
  i int;
  s text;
  kind "char";
  owner_ text;
  got text;
  bad text;
BEGIN
  IF to_regrole('dbt_runner') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612181610: the role dbt_runner does not exist (migrate_030)';
  END IF;
  IF NOT pg_has_role(current_user, 'dbt_runner', 'SET') THEN
    RAISE EXCEPTION 'migrate_202612181610: % may not SET ROLE dbt_runner, so it cannot make dbt_runner an owner (db/flyway/handover_warehouse.sql grants it)', current_user;
  END IF;
  SELECT string_agg(r, ', ') INTO bad FROM unnest(string_to_array(array_to_string(readers, ','), ',')) r WHERE to_regrole(r) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181610: these roles of the readers'' grants do not exist: %', bad;
  END IF;

  FOR i IN 1 .. array_length(views, 1) LOOP
    IF to_regclass(views[i]) IS NULL THEN
      -- absent: allowed only for a view migrate_202612181130 dropped, with its record, and then nothing here touches it
      IF views[i] = ANY (rebuilt) AND EXISTS (SELECT 1 FROM canonical.correction_log l WHERE l.actor = 'migrate_202612181130' AND l.target = views[i]) THEN
        CONTINUE;
      END IF;
      RAISE EXCEPTION 'migrate_202612181610: % does not exist, and it is not a view migrate_202612181130 dropped and recorded in canonical.correction_log', views[i];
    END IF;
    SELECT c.relkind, c.relowner::regrole::text INTO kind, owner_ FROM pg_class c WHERE c.oid = to_regclass(views[i]);
    IF kind <> 'v' THEN
      RAISE EXCEPTION 'migrate_202612181610: % is not a view (relkind %)', views[i], kind;
    END IF;
    IF owner_ NOT IN (current_user::text, 'dbt_runner') THEN
      RAISE EXCEPTION 'migrate_202612181610: % is owned by %, neither % nor dbt_runner', views[i], owner_, current_user;
    END IF;

    -- it reads its dbt_prod relation and nothing else
    SELECT string_agg(DISTINCT d.refobjid::regclass::text, ', ') INTO got
      FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
     WHERE w.ev_class = to_regclass(views[i]) AND d.refobjid <> w.ev_class;
    IF got IS DISTINCT FROM reads[i] THEN
      RAISE EXCEPTION 'migrate_202612181610: % reads % (expected % alone)', views[i], coalesce(got, 'nothing'), reads[i];
    END IF;

    -- nothing depends on it: dbt drops the old view with CASCADE when it builds the new one
    SELECT string_agg(DISTINCT w.ev_class::regclass::text, ', ') INTO bad
      FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid AND d.classid = 'pg_rewrite'::regclass
     WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid = to_regclass(views[i]) AND w.ev_class <> d.refobjid;
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181610: % depend(s) on %, and dbt''s next build of it would drop them with CASCADE', bad, views[i];
    END IF;

    -- nothing but SELECT, nothing for PUBLIC, and SELECT for exactly the readers dbt will grant again
    SELECT string_agg(DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END || ':' || a.privilege_type, ' ') INTO bad
      FROM pg_class c, aclexplode(c.relacl) a
     WHERE c.oid = to_regclass(views[i]) AND a.grantee <> c.relowner AND (a.grantee = 0 OR a.privilege_type <> 'SELECT');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181610: % grants more than SELECT, or anything to PUBLIC: %', views[i], bad;
    END IF;
    SELECT string_agg(g, ',' ORDER BY g COLLATE "C") INTO got
      FROM (SELECT DISTINCT a.grantee::regrole::text AS g
              FROM pg_class c, aclexplode(c.relacl) a
             WHERE c.oid = to_regclass(views[i]) AND a.grantee <> c.relowner AND a.grantee <> 0 AND a.privilege_type = 'SELECT') x;
    IF got IS DISTINCT FROM readers[i] THEN
      RAISE EXCEPTION 'migrate_202612181610: the roles holding SELECT on % are (%), the grants of its dbt model say (%): correct the model''s grants in dbt/models/reader_views/_reader_views__models.yml and the list of this file together, then apply',
        views[i], coalesce(got, 'none'), readers[i];
    END IF;
  END LOOP;

  -- the hand-off: the prod login may create in the four schemas, then owns each view
  FOREACH s IN ARRAY reader_schemas LOOP
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA %I TO dbt_runner', s);
  END LOOP;
  FOR i IN 1 .. array_length(views, 1) LOOP
    IF to_regclass(views[i]) IS NOT NULL AND (SELECT c.relowner::regrole::text FROM pg_class c WHERE c.oid = to_regclass(views[i])) <> 'dbt_runner' THEN
      EXECUTE format('ALTER VIEW %s OWNER TO dbt_runner', views[i]);
    END IF;
  END LOOP;
END $$;

-- 2. the assertions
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
  bad text;
BEGIN
  FOR i IN 1 .. array_length(views, 1) LOOP
    -- one of the eight migrate_202612181130 dropped, still absent (the preconditions found its record): the next pgdt_dbt run rebuilds it (#1247)
    IF to_regclass(views[i]) IS NULL AND views[i] = ANY (rebuilt) THEN
      CONTINUE;
    END IF;
    SELECT c.relowner::regrole::text INTO got FROM pg_class c WHERE c.oid = to_regclass(views[i]) AND c.relkind = 'v';
    IF got IS DISTINCT FROM 'dbt_runner' THEN
      RAISE EXCEPTION 'migrate_202612181610: % is not a view owned by dbt_runner (owner %)', views[i], coalesce(got, 'none: not a view');
    END IF;
    SELECT string_agg(DISTINCT d.refobjid::regclass::text, ', ') INTO got
      FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass
     WHERE w.ev_class = to_regclass(views[i]) AND d.refobjid <> w.ev_class;
    IF got IS DISTINCT FROM 'dbt_prod.' || split_part(views[i], '.', 2) THEN
      RAISE EXCEPTION 'migrate_202612181610: % reads %, not its dbt_prod relation alone', views[i], coalesce(got, 'nothing');
    END IF;
    IF NOT has_table_privilege('dbt_runner', 'dbt_prod.' || split_part(views[i], '.', 2), 'SELECT') THEN
      RAISE EXCEPTION 'migrate_202612181610: dbt_runner, the owner of %, cannot read the relation under it', views[i];
    END IF;
    SELECT string_agg(DISTINCT CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END || ':' || a.privilege_type, ' ') INTO bad
      FROM pg_class c, aclexplode(c.relacl) a
     WHERE c.oid = to_regclass(views[i]) AND a.grantee <> c.relowner AND (a.grantee = 0 OR a.privilege_type <> 'SELECT');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181610: % grants more than SELECT, or anything to PUBLIC: %', views[i], bad;
    END IF;
  END LOOP;

  FOREACH s IN ARRAY reader_schemas LOOP
    IF NOT (has_schema_privilege('dbt_runner', s, 'USAGE') AND has_schema_privilege('dbt_runner', s, 'CREATE')) THEN
      RAISE EXCEPTION 'migrate_202612181610: dbt_runner lacks USAGE or CREATE on %', s;
    END IF;
    SELECT string_agg(r, ', ') INTO bad FROM unnest(ARRAY['pgdt_transform', 'dbt_dev_runner']) r
     WHERE to_regrole(r) IS NOT NULL AND has_schema_privilege(r, s, 'CREATE');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181610: % may create in %: only the prod login dbt_runner may', bad, s;
    END IF;
  END LOOP;
END $$;
