-- handover_warehouse: the warehouse's application schemas pass from the superuser to pgdt_migrator, the role Flyway runs as (decision 0064, point 1;
-- issue #550, slice 3 of #478)
--
-- Run by the operator before Flyway's baseline (db/flyway/migrate.py --target warehouse baseline), and re-run, by the same route, whenever a schema
-- joins the list below or a superuser-owned object turns up in one (#1608): a re-run moves only what a superuser still owns and grants reads only for
-- the views it moves. The route is dt/db's logged superuser one (DT_DB_SUPERUSER=1, logged to logs/db_superuser.jsonl), as ONE transaction:
-- psql -1 -v ON_ERROR_STOP=1 -f db/flyway/handover_warehouse.sql (RUNBOOK.md, "Re-apply the handover"). A failed assertion then changes nothing. The file refuses to run outside a transaction block, as a role that is not a superuser, and on any server
-- but the warehouse of record (system_identifier 7715257019992313899). It is not a migration: Flyway never reads db/flyway/.
--
-- The schemas it hands over: every schema a migration from 060 on creates objects in, read from the files.
--   canonical    063, 064, 070, 071 (the views over dbt_prod), 065 (canonical.v_demand_values, canonical.v_estimation_run_published), 066 (mesh_city_map)
--   grid         067 and 069 (the views over dbt_prod)
--   the estimates schema (dt/db's ESTIMATES_SCHEMA, a retired name until stage 3: docs/architecture/model.yaml, `names`)
--                072 (the row-level security policies on its run register, estimation_run, and its station register, substation_master); and
--                065's view canonical.v_estimation_run_published reads that run register, whose row-level security has no policy for
--                pgdt_migrator: as a view owner that does not own the table, it would show no row. The file does not write the schema's name:
--                it finds it as the schema of the table that carries 072's policy p_run_pgdt_ci_ro_read, so the stage-3 rename does not break it
--   metadata     077 (the view metadata.schema_migrations, its trigger function, the renamed table); 076 writes metadata.table_catalog
--   public_data  062 (input_coverage), 066 (pv_mesh_1km), 074 (the partitions of flow_measured)
--   staging      066 (fit_pv_city_solar)
--   digital_twin  the contract steps of #1320 drop db/init/08_tables_digital_twin.sql's views v_latest_demand and v_station_summary by Flyway (#1608);
--                the file stops if the schema holds anything else. Decision 0064 listed no such schema: not applied to the record before the Lead's
--                recorded approval of the extension (RUNBOOK.md, "Re-apply the handover")
-- Never: proprietary (the paid NDA data, C12 and C13: an owner reads its tables, so the migration role owns none of them), dbt_dev and dbt_prod
-- (dbt's own, owned by dbt_runner, migrate_030 and 061), exp_estimation (the estimation scientist's, migrate_018). No migration from 060 on creates
-- objects in validation, raw_data, release or archive, so they stay as they are.
--
-- What it does, in this order:
--   1. creates pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS, with no password: the operator sets one in an
--      interactive prompt and writes it to the pgpass file, never to the repository (RUNBOOK.md, PGDT_MIGRATOR_DSN_FILE);
--   2. stops if a SECURITY DEFINER function a superuser owns is in those schemas (a new owner would change the rights it runs with: a person decides);
--   3. grants pgdt_migrator SELECT on the dbt_prod relations the views of 062 to 071 read, before the move: a view runs with its owner's rights on
--      its base relations, and those views are what every reader of public_data.input_coverage, canonical.station_features and the rest reads.
--      From the files: dbt_prod.input_coverage, station_features, substation_mesh, mesh_city_map, fit_pv_city_solar, pv_mesh_1km, pv_capacity_cell,
--      substation_pv_area_weighted, pv_rollup_report, pv_rollup_movement, crosswalk_utility_area, pv_cell_weight, substation_pv, source_catalog. The
--      grant is computed from the catalogue: every relation outside the schemas handed over that a view a superuser still owns in them reads (the
--      views about to move: a re-run grants nothing for a view already moved or owned by dbt_runner), so a view added since is
--      covered too, and so are the older views that read validation (public_data.flow_estimation_input of 028, 029 and 041 reads
--      validation.flow_truth_membership and flow_truth_year; canonical.v_station_key_master of 047 reads validation.station_key_map): today they
--      read it with the superuser's rights, so SELECT on exactly those relations is narrower, not wider. The dbt_prod models are materialized views
--      refreshed in place (full_refresh false), so the grants stay. No USAGE on any of those schemas is granted: a view's execution needs none.
--      It stops if a view in those schemas reads proprietary (never granted) or if a relation a view reads is still unreadable to pgdt_migrator;
--   4. changes the owner of the schemas, and of every table, partition, view, materialized view, sequence, foreign table, function, procedure,
--      aggregate and type in them, from the superuser to pgdt_migrator (members of an extension excepted; indexes, policies, triggers, rules and the
--      sequences of serial and identity columns follow their table);
--   5. copies every pg_default_acl entry of the superuser in those schemas to pgdt_migrator: default privileges belong to the creating role, and
--      migrate_018, 072 and db/init/03_roles.sql give them FOR ROLE postgres only, so without the copy a table pgdt_migrator creates would be invisible
--      to pgdt_estimation, pgdt_platform and pgdt_ci_ro;
--   6. grants dbt_runner to pgdt_migrator WITH INHERIT FALSE, SET TRUE (migrate_073 runs SET LOCAL ROLE dbt_runner and must not hold its rights
--      otherwise); grants pgdt_ci_ro to pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE (migrate_075 runs ALTER ROLE pgdt_ci_ro, which
--      PostgreSQL 16 allows a CREATEROLE role only on a role it holds ADMIN on); grants EXECUTE on pg_control_system() (the server checks of every
--      migration, and db/flyway/migrate.py's identity read) and CONNECT on the database, each only if the role cannot already;
--   7. asserts the result: the role's attributes and memberships; no schema, relation, routine or type in those schemas is owned by a superuser;
--      every moved view and materialized view answers SELECT * ... LIMIT 0 as pgdt_ci_ro (as pgdt_migrator where pgdt_ci_ro reads no such schema,
--      staging), and shows a row wherever it showed one before the move; every default privilege of the superuser there is pgdt_migrator's too;
--      pgdt_migrator owns nothing in proprietary, dbt_dev, dbt_prod or exp_estimation, and has no USAGE on proprietary.
--
-- Reversal (as the superuser, in one transaction, before Flyway's baseline, or after its history table is dropped):
--   REASSIGN OWNED BY pgdt_migrator TO CURRENT_USER;  DROP OWNED BY pgdt_migrator;
--   REVOKE dbt_runner, pgdt_ci_ro FROM pgdt_migrator;  DROP ROLE pgdt_migrator;
-- (DROP OWNED BY also removes its grants on dbt_prod, on pg_control_system() and on the database, and its default privileges.)

SELECT set_config('pgdt.handover_schemas', 'canonical,grid,metadata,public_data,staging,digital_twin', true);
-- the estimates schema joins the list by its role, not its name: the schema of the run register, which carries migrate_072's policy
SELECT set_config('pgdt.handover_schemas', current_setting('pgdt.handover_schemas') || coalesce(',' || (
         SELECT DISTINCT n.nspname FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid JOIN pg_namespace n ON n.oid = c.relnamespace
          WHERE p.polname = 'p_run_pgdt_ci_ro_read' AND c.relname = 'estimation_run'), ''), true);

-- 0. the refusals: one transaction, a superuser, the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  IF now() = statement_timestamp() THEN
    RAISE EXCEPTION 'handover_warehouse: not inside a transaction block; run it with psql -1 so that a failed assertion changes nothing';
  END IF;
  IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'handover_warehouse: % is not a superuser; run it through the logged superuser route', current_user;
  END IF;
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'handover_warehouse refuses to run: this server''s system_identifier is % and pgdt-db''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the schemas and the roles exist, none of the schemas is one that is never handed over
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(s, ', ') INTO missing FROM unnest(string_to_array(current_setting('pgdt.handover_schemas'), ',')) s
   WHERE NOT EXISTS (SELECT 1 FROM pg_namespace n WHERE n.nspname = s);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these schemas do not exist: %', missing;
  END IF;
  IF cardinality(string_to_array(current_setting('pgdt.handover_schemas'), ',')) <> 7 THEN
    RAISE EXCEPTION 'handover_warehouse: the estimates schema was not found (no estimation_run carries migrate_072''s policy p_run_pgdt_ci_ro_read)';
  END IF;
  IF string_to_array(current_setting('pgdt.handover_schemas'), ',') && ARRAY['proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation'] THEN
    RAISE EXCEPTION 'handover_warehouse: a schema that is never handed over is on the list';
  END IF;
  -- digital_twin is handed over for db/init's two views alone: anything else there (a table, a routine, a type) stops the file, and a person decides
  SELECT string_agg(o, ', ') INTO missing FROM (
    SELECT c.relname::text AS o FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'digital_twin' AND NOT (c.relkind = 'v' AND c.relname IN ('v_latest_demand', 'v_station_summary')) AND c.relkind <> 'i'
    UNION ALL SELECT p.proname::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'digital_twin'
    UNION ALL SELECT t.typname::text FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
     WHERE n.nspname = 'digital_twin' AND t.typrelid = 0 AND t.typelem = 0) x;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: digital_twin holds more than v_latest_demand and v_station_summary: %', missing;
  END IF;
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['dbt_runner', 'pgdt_ci_ro']) r WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these roles do not exist: %', missing;
  END IF;
END $$;

-- 2. the role: created when missing, its attributes set either way, no password
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_migrator') THEN
    CREATE ROLE pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
  END IF;
END $$;
ALTER ROLE pgdt_migrator LOGIN NOSUPERUSER CREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
COMMENT ON ROLE pgdt_migrator IS
  'The migration role: Flyway applies the merged migrations as it (decision 0064). Owns canonical, grid, the estimates schema, metadata, public_data, staging and digital_twin; never proprietary, dbt_dev, dbt_prod or exp_estimation. No password in the repository. db/flyway/handover_warehouse.sql.';

-- 3. a SECURITY DEFINER function would change the rights it runs with: a person decides, so the handover stops
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO bad
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles o ON o.oid = p.proowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND p.prosecdef AND o.rolsuper;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these SECURITY DEFINER functions run as a superuser and would run as pgdt_migrator: %', bad;
  END IF;
END $$;

-- 4. before the move: what each view shows now, and the dbt_prod relations the views read
-- (had_row is read only for a view over a table with row-level security, the one way a new owner changes the rows a view shows; elsewhere it is null)
CREATE TEMP TABLE handover_view_rows (rel regclass PRIMARY KEY, had_row boolean) ON COMMIT DROP;
DO $$
DECLARE
  v record;
  seen boolean;
BEGIN
  FOR v IN SELECT c.oid::regclass AS rel,
                  EXISTS (SELECT 1 FROM pg_rewrite w JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = w.oid AND d.refclassid = 'pg_class'::regclass
                            JOIN pg_class t ON t.oid = d.refobjid
                           WHERE w.ev_class = c.oid AND t.relrowsecurity) AS over_rls
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles o ON o.oid = c.relowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND c.relkind IN ('v', 'm') AND o.rolsuper
              AND (c.relkind <> 'm' OR c.relispopulated)
  LOOP
    seen := NULL;
    IF v.over_rls THEN
      EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', v.rel) INTO seen;
    END IF;
    INSERT INTO handover_view_rows VALUES (v.rel, seen);
  END LOOP;
END $$;

DO $$
DECLARE
  r regclass;
  bad text;
BEGIN
  -- a view that reads proprietary cannot be handed over: the migration role never reads it
  SELECT string_agg(DISTINCT vn.nspname || '.' || v.relname, ', ') INTO bad
    FROM pg_rewrite w
    JOIN pg_class v ON v.oid = w.ev_class
    JOIN pg_namespace vn ON vn.oid = v.relnamespace
    JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = w.oid AND d.refclassid = 'pg_class'::regclass
    JOIN pg_class t ON t.oid = d.refobjid
    JOIN pg_namespace tn ON tn.oid = t.relnamespace
   WHERE vn.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND v.relkind IN ('v', 'm') AND tn.nspname = 'proprietary';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these views read proprietary and cannot pass to pgdt_migrator: %', bad;
  END IF;
  -- SELECT on exactly the relations outside the schemas handed over that the views about to move read (dbt_prod; validation for 028/029/041 and 047)
  FOR r IN SELECT DISTINCT d.refobjid::regclass
             FROM pg_rewrite w
             JOIN pg_class v ON v.oid = w.ev_class
             JOIN pg_roles vo ON vo.oid = v.relowner AND vo.rolsuper
             JOIN pg_namespace vn ON vn.oid = v.relnamespace
             JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = w.oid AND d.refclassid = 'pg_class'::regclass
             JOIN pg_class t ON t.oid = d.refobjid
             JOIN pg_namespace tn ON tn.oid = t.relnamespace
            WHERE vn.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND v.relkind IN ('v', 'm')
              AND tn.nspname <> ALL (string_to_array(current_setting('pgdt.handover_schemas'), ','))
              AND tn.nspname NOT IN ('pg_catalog', 'information_schema', 'proprietary')
              AND t.relkind IN ('r', 'p', 'v', 'm', 'f') AND t.oid <> v.oid
              AND NOT has_table_privilege('pgdt_migrator', t.oid, 'SELECT')
  LOOP
    EXECUTE format('GRANT SELECT ON %s TO pgdt_migrator', r);
  END LOOP;
  -- and the new owner reads every one of them now
  SELECT string_agg(DISTINCT tn.nspname || '.' || t.relname || ' (read by ' || vn.nspname || '.' || v.relname || ')', ', ') INTO bad
    FROM pg_rewrite w
    JOIN pg_class v ON v.oid = w.ev_class
    JOIN pg_roles vo ON vo.oid = v.relowner AND vo.rolsuper
    JOIN pg_namespace vn ON vn.oid = v.relnamespace
    JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = w.oid AND d.refclassid = 'pg_class'::regclass
    JOIN pg_class t ON t.oid = d.refobjid
    JOIN pg_namespace tn ON tn.oid = t.relnamespace
   WHERE vn.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND v.relkind IN ('v', 'm')
     AND tn.nspname <> ALL (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND tn.nspname NOT IN ('pg_catalog', 'information_schema')
     AND t.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND NOT has_table_privilege('pgdt_migrator', t.oid, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: the views would lose these relations under their new owner: %', bad;
  END IF;
END $$;

-- 5. the move: the schemas, then what is in them
DO $$
DECLARE
  o record;
BEGIN
  FOR o IN SELECT n.nspname FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
  LOOP
    EXECUTE format('ALTER SCHEMA %I OWNER TO pgdt_migrator', o.nspname);
  END LOOP;

  -- relations; a sequence owned by a column follows its table, an extension's member stays
  FOR o IN SELECT c.oid::regclass AS rel, c.relkind
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND c.relkind IN ('r', 'p', 'v', 'm', 'S', 'f')
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
              AND NOT (c.relkind = 'S' AND EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                                                      AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')))
            ORDER BY c.relkind = 'S', c.oid
  LOOP
    EXECUTE format('ALTER %s %s OWNER TO pgdt_migrator',
                   CASE o.relkind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW' WHEN 'S' THEN 'SEQUENCE' WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END,
                   o.rel);
  END LOOP;
  -- a sequence that still belongs to a superuser after its table moved (owned by a column of a table elsewhere) is moved on its own
  FOR o IN SELECT c.oid::regclass AS rel
             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper AND c.relkind = 'S'
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
  LOOP
    RAISE EXCEPTION 'handover_warehouse: the sequence % belongs to a column of a table outside the schemas handed over', o.rel;
  END LOOP;

  -- functions, procedures and aggregates
  FOR o IN SELECT p.oid::regprocedure AS fn, p.prokind
             FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e')
  LOOP
    EXECUTE format('ALTER %s %s OWNER TO pgdt_migrator',
                   CASE o.prokind WHEN 'a' THEN 'AGGREGATE' WHEN 'p' THEN 'PROCEDURE' ELSE 'FUNCTION' END, o.fn);
  END LOOP;

  -- types of their own (enums, domains, ranges, standalone composites); a table's row type and an array type follow their owner
  FOR o IN SELECT t.oid::regtype AS typ
             FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_roles r ON r.oid = t.typowner
            WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
              AND (t.typtype IN ('e', 'd', 'r') OR (t.typtype = 'c' AND (SELECT relkind FROM pg_class WHERE oid = t.typrelid) = 'c'))
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e')
  LOOP
    EXECUTE format('ALTER TYPE %s OWNER TO pgdt_migrator', o.typ);
  END LOOP;
END $$;

-- 6. the superuser's default privileges in those schemas become pgdt_migrator's too
DO $$
DECLARE
  a record;
BEGIN
  FOR a IN SELECT n.nspname, d.defaclobjtype, x.grantee, x.privilege_type, x.is_grantable
             FROM pg_default_acl d
             JOIN pg_namespace n ON n.oid = d.defaclnamespace
             JOIN pg_roles r ON r.oid = d.defaclrole
             CROSS JOIN LATERAL aclexplode(d.defaclacl) x
            WHERE r.rolsuper AND n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ','))
              AND x.grantee <> d.defaclrole AND x.grantee <> 'pgdt_migrator'::regrole
  LOOP
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE pgdt_migrator IN SCHEMA %I GRANT %s ON %s TO %s%s',
                   a.nspname, a.privilege_type,
                   CASE a.defaclobjtype WHEN 'r' THEN 'TABLES' WHEN 'S' THEN 'SEQUENCES' WHEN 'f' THEN 'FUNCTIONS' WHEN 'T' THEN 'TYPES' END,
                   CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(a.grantee::regrole::text) END,
                   CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END);
  END LOOP;
END $$;

-- 7. what the migrations above the baseline need besides ownership
GRANT dbt_runner TO pgdt_migrator WITH INHERIT FALSE, SET TRUE;
GRANT pgdt_ci_ro TO pgdt_migrator WITH ADMIN TRUE, INHERIT FALSE, SET FALSE;
DO $$
BEGIN
  IF NOT has_function_privilege('pgdt_migrator', 'pg_control_system()', 'EXECUTE') THEN
    GRANT EXECUTE ON FUNCTION pg_control_system() TO pgdt_migrator;
  END IF;
  IF NOT has_database_privilege('pgdt_migrator', current_database(), 'CONNECT') THEN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO pgdt_migrator', current_database());
  END IF;
END $$;

-- 8. the assertions
DO $$
DECLARE
  bad text;
  v record;
  seen boolean;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_migrator' AND rolcanlogin AND NOT rolsuper AND rolcreaterole AND NOT rolcreatedb
                 AND NOT rolreplication AND NOT rolbypassrls) THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator has the wrong attributes';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = 'pgdt_migrator'::regrole AND m.roleid = 'dbt_runner'::regrole
                 AND NOT m.inherit_option AND m.set_option) THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator is not a member of dbt_runner WITH INHERIT FALSE, SET TRUE';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = 'pgdt_migrator'::regrole AND m.roleid = 'pgdt_ci_ro'::regrole
                 AND m.admin_option AND NOT m.inherit_option AND NOT m.set_option) THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator does not hold ADMIN on pgdt_ci_ro, or holds more than ADMIN';
  END IF;
  -- but the ADMIN-only row PostgreSQL 16 gives a CREATEROLE role, granted by the bootstrap superuser (oid 10), on each role it creates: only on the
  -- roles the migrations above the baseline create as pgdt_migrator (078, 079, 080, 081, 202612181600, 202612181620, 202612241900), never on any other role
  SELECT string_agg(m.roleid::regrole::text, ', ') INTO bad FROM pg_auth_members m
   WHERE m.member = 'pgdt_migrator'::regrole AND m.roleid NOT IN ('dbt_runner'::regrole, 'pgdt_ci_ro'::regrole)
     AND NOT (pg_get_userbyid(m.roleid) IN ('pgdt_ingest', 'pgdt_read', 'pgdt_transform', 'pgdt_engine', 'dbt_dev_runner', 'pgdt_projection', 'pgdt_ops_ro',
                                              'pgdt_verify_ro')
              AND m.grantor = 10 AND m.admin_option AND NOT m.inherit_option AND NOT m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator is a member of other roles: %', bad;
  END IF;
  IF NOT has_function_privilege('pgdt_migrator', 'pg_control_system()', 'EXECUTE') THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator cannot call pg_control_system(), so every server check of the migrations would fail';
  END IF;

  -- nothing in the listed schemas is owned by a superuser
  SELECT string_agg(n.nspname, ', ') INTO bad FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these schemas are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these relations are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(p.oid::regprocedure::text, ', ') INTO bad
    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace JOIN pg_roles r ON r.oid = p.proowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these routines are still a superuser''s: %', bad;
  END IF;
  SELECT string_agg(t.oid::regtype::text, ', ') INTO bad
    FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace JOIN pg_roles r ON r.oid = t.typowner
   WHERE n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ',')) AND r.rolsuper
     AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: these types are still a superuser''s: %', bad;
  END IF;

  -- each moved view answers, as pgdt_ci_ro where it reads the schema (as pgdt_migrator elsewhere), and shows a row wherever it showed one before
  FOR v IN SELECT h.rel, h.had_row, has_schema_privilege('pgdt_ci_ro', c.relnamespace, 'USAGE') AND has_table_privilege('pgdt_ci_ro', c.oid, 'SELECT') AS ci_reads
             FROM handover_view_rows h JOIN pg_class c ON c.oid = h.rel
  LOOP
    IF v.ci_reads THEN
      SET LOCAL ROLE pgdt_ci_ro;
    ELSE
      SET LOCAL ROLE pgdt_migrator;
    END IF;
    seen := NULL;
    BEGIN
      EXECUTE format('SELECT * FROM %s LIMIT 0', v.rel);
      IF v.had_row IS NOT NULL THEN
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM %s)', v.rel) INTO seen;
      END IF;
    EXCEPTION WHEN insufficient_privilege THEN
      RESET ROLE;
      RAISE EXCEPTION 'handover_warehouse: the view % no longer answers as % after the move: %', v.rel, CASE WHEN v.ci_reads THEN 'pgdt_ci_ro' ELSE 'pgdt_migrator' END, SQLERRM;
    END;
    RESET ROLE;
    IF v.had_row AND NOT seen THEN
      RAISE EXCEPTION 'handover_warehouse: the view % showed rows before the move and shows none now (row-level security on a table its new owner does not own)', v.rel;
    END IF;
  END LOOP;

  -- every default privilege of the superuser in those schemas is pgdt_migrator's too
  SELECT string_agg(DISTINCT n.nspname || ':' || d.defaclobjtype::text || ':' || x.privilege_type || ':' || CASE WHEN x.grantee = 0 THEN 'PUBLIC' ELSE x.grantee::regrole::text END, ', ') INTO bad
    FROM pg_default_acl d
    JOIN pg_namespace n ON n.oid = d.defaclnamespace
    JOIN pg_roles r ON r.oid = d.defaclrole
    CROSS JOIN LATERAL aclexplode(d.defaclacl) x
   WHERE r.rolsuper AND n.nspname = ANY (string_to_array(current_setting('pgdt.handover_schemas'), ','))
     AND x.grantee <> d.defaclrole AND x.grantee <> 'pgdt_migrator'::regrole
     AND NOT EXISTS (SELECT 1 FROM pg_default_acl m CROSS JOIN LATERAL aclexplode(m.defaclacl) y
                      WHERE m.defaclrole = 'pgdt_migrator'::regrole AND m.defaclnamespace = d.defaclnamespace AND m.defaclobjtype = d.defaclobjtype
                        AND y.grantee = x.grantee AND y.privilege_type = x.privilege_type);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'handover_warehouse: default privileges of the superuser that pgdt_migrator does not have: %', bad;
  END IF;

  -- never proprietary, never dbt's schemas, never the experiment schema
  SELECT string_agg(n.nspname || '.' || c.relname, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname IN ('proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation') AND c.relowner = 'pgdt_migrator'::regrole;
  IF bad IS NOT NULL OR EXISTS (SELECT 1 FROM pg_namespace WHERE nspname IN ('proprietary', 'dbt_dev', 'dbt_prod', 'exp_estimation')
                                                             AND nspowner = 'pgdt_migrator'::regrole) THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator owns something in proprietary, dbt_dev, dbt_prod or exp_estimation: %', coalesce(bad, 'a schema');
  END IF;
  IF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'proprietary') AND has_schema_privilege('pgdt_migrator', 'proprietary', 'USAGE') THEN
    RAISE EXCEPTION 'handover_warehouse: pgdt_migrator has USAGE on proprietary';
  END IF;
END $$;
