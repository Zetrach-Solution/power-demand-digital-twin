-- migrate_202612181600: the canonical projection's own login, pgdt_projection, holds the projection's writes, and the ingest layer loses them (#479 slice 2; decision 0083, which adds one row to 0065's table)
--
-- Why. pgdt_pipeline's tasks sync_canonical (pipelines/sync_canonical.py) and publish_capture (dt/validate/publish_capture.py) ran as dt/db's
-- docker exec default, pgdt_platform, a member of the ingest layer role pgdt_ingest, which held the projection's writes (migrate_018 s.5, moved by
-- migrate_078). So every loader could rewrite the projection the map and the API read, and the projection could write every ingested source.
-- After this file the two tasks run as a login of their own, which reads through pgdt_read and writes exactly what their code writes, and
-- pgdt_ingest no longer holds the writes that only the projection makes.
--
-- The role. LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 2, and no password: like the roles of
-- migrate_018 it connects only through docker exec inside the container (dt/db/client.py ROLES), so it needs none. Its one membership is pgdt_read,
-- WITH INHERIT TRUE (PostgreSQL 16's per-grant option, as pgdt_ci_ro's), for its reads. Its writes are its own grants, as pgdt_engine's are
-- (decision 0065 point 4). They cannot go on pgdt_transform: its inheriting member dbt_dev_runner (migrate_081) would let the dbt dev target write
-- production tables.
--
-- What it writes, exactly the INSERT, UPDATE and DELETE targets in the code of the two modules:
--   canonical.demand            INSERT, UPDATE, DELETE   sync_canonical: DELETE FROM canonical.demand, DEMAND_SQL, T1_FILL_SQL; TIER_SQL
--   canonical.node              INSERT, UPDATE           sync_canonical: NODE_FILL_SQL; the coordinate refresh
--   canonical.correction_log    INSERT                   sync_canonical and publish_capture: LOG_SQL
--   validation.station_key_map  INSERT                   sync_canonical: KEY_MAP_SQL
--   lab_data.estimation_run     UPDATE (t2_capture_pct)  publish_capture: UPDATE_SQL
-- and USAGE on each sequence that a column of the four INSERT targets takes its default from or is the identity of, found in pg_attrdef and pg_depend.
--
-- Row-level security. lab_data.estimation_run has it: the all-rows policy p_run_pgdt_projection_update lets the role update it. Its reads come through
-- pgdt_read's p_run_pgdt_read_read, and p_sub_pgdt_read_read on lab_data.substation_master. The other four relations it writes must not have row
-- security: the preconditions stop the file if one does.
--
-- What pgdt_ingest loses: INSERT, UPDATE, DELETE on canonical.demand; INSERT, UPDATE on canonical.node; UPDATE (t2_capture_pct) on
-- lab_data.estimation_run, and the policy p_run_pgdt_ingest_update goes with it; and INSERT on validation.station_key_map. No other module writes
-- these: of the code under dt/ and pipelines/, only pipelines/sync_canonical.py inserts into, updates, deletes from, truncates or copies into
-- canonical.demand, canonical.node and validation.station_key_map, and only dt/validate/publish_capture.py sets t2_capture_pct (the test of this
-- file checks both). dt.foundation writes other canonical tables, and dt.validate.apply_h0_registry updates metrics, not t2_capture_pct; neither
-- loses a grant here. INSERT on canonical.correction_log stays: the log is append-only from anywhere (layering.yaml), and the dt/ingest and
-- dt/foundation loaders append to it. A grant is revoked as its grantor, the owner of its table, when the running role acts for that owner;
-- any other is left and listed in the closing NOTICE, as migrate_082 does. INSERT on validation.station_key_map is such a grant: the superuser
-- made it, and validation was never handed over (migrate_082's header).
--
-- Needs pgdt_migrator's right to grant INSERT on validation.station_key_map (and USAGE on a sequence of it, if it has one), which the superuser
-- alone holds. Until a superuser step that the project lead approves gives it, this file stops at its preconditions and changes nothing. The two
-- superuser steps, through the logged route (DT_DB_SUPERUSER=1), each in one transaction (RUNBOOK.md, "The pipeline"):
--   before this file:  GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION;
--   after it:          REVOKE INSERT ON validation.station_key_map FROM pgdt_ingest;
--
-- The proof, at the end: (a) the role's attributes; (b) its one membership is pgdt_read, with INHERIT, and no role inherits it or may SET to it;
-- (c) INSERT, UPDATE, DELETE and TRUNCATE on exactly the declared writes, UPDATE on no column of lab_data.estimation_run but t2_capture_pct, and
-- USAGE on exactly the sequences found and UPDATE on none; (d) CREATE on no schema, and nothing on proprietary if it exists; (e) pgdt_platform
-- no longer writes canonical.demand or canonical.node nor updates t2_capture_pct, and still appends to canonical.correction_log; (f) every
-- SELECT and schema USAGE pgdt_platform held at the start it still holds; (g) as pgdt_projection, lab_data.estimation_run and
-- lab_data.substation_master count what the running role counts. For (g) the running role takes SET on pgdt_projection and gives it back at once.
--
-- It runs on the warehouse of record and nowhere else, as pgdt_migrator (decision 0064; it holds CREATEROLE, and ADMIN on pgdt_read, which it
-- created in migrate_078), takes no lock longer than 10 s (GRANT, REVOKE and CREATE POLICY lock their table; apply it when no load, estimate or
-- pgdt_pipeline run is running), and has no transaction control: Flyway runs it in one transaction.
--
-- Reversal (as pgdt_migrator, in one transaction):
--   GRANT INSERT, UPDATE, DELETE ON canonical.demand, then INSERT, UPDATE ON canonical.node, then UPDATE (t2_capture_pct) ON lab_data.estimation_run back to pgdt_ingest;
--   CREATE POLICY p_run_pgdt_ingest_update ON lab_data.estimation_run FOR UPDATE TO pgdt_ingest USING (true) WITH CHECK (true);
--   DROP POLICY p_run_pgdt_projection_update ON lab_data.estimation_run;  DROP OWNED BY pgdt_projection;  DROP ROLE pgdt_projection;
-- and Flyway's history row for 202612181600; the superuser grants INSERT on validation.station_key_map back to pgdt_ingest. pgdt_pipeline's two
-- tasks fail until they run as pgdt_platform again (their command lines in orchestration/dags/pgdt_pipeline.py, reverted in the same change).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612181600 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. what the file declares: the projection's writes, and what pgdt_ingest gives up (col: a column grant)
CREATE TEMP VIEW m202612181600_declared_write (rel, priv) AS VALUES
  ('canonical.demand', 'INSERT'),
  ('canonical.demand', 'UPDATE'),
  ('canonical.demand', 'DELETE'),
  ('canonical.node', 'INSERT'),
  ('canonical.node', 'UPDATE'),
  ('canonical.correction_log', 'INSERT'),
  ('validation.station_key_map', 'INSERT'),
  ('lab_data.estimation_run', 'UPDATE');

CREATE TEMP VIEW m202612181600_revoked (rel, priv, col) AS VALUES
  ('canonical.demand', 'INSERT', NULL::name),
  ('canonical.demand', 'UPDATE', NULL::name),
  ('canonical.demand', 'DELETE', NULL::name),
  ('canonical.node', 'INSERT', NULL::name),
  ('canonical.node', 'UPDATE', NULL::name),
  ('lab_data.estimation_run', 'UPDATE', 't2_capture_pct'::name),
  ('validation.station_key_map', 'INSERT', NULL::name);

-- 2. the preconditions: PostgreSQL 16, the roles and relations, the right to grant each write, the run register owned by a role the running role acts
--    for (only an owner creates a policy), and no row security on the four other relations written
DO $$
DECLARE
  missing text;
BEGIN
  IF current_setting('server_version_num')::int < 160000 THEN
    RAISE EXCEPTION 'migrate_202612181600: PostgreSQL 16 or later is needed for GRANT ... WITH INHERIT and WITH SET; this server is %', current_setting('server_version');
  END IF;
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest', 'pgdt_read']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: these roles do not exist: % (migrate_018, migrate_078)', missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['canonical.demand', 'canonical.node', 'canonical.correction_log', 'validation.station_key_map', 'lab_data.estimation_run',
                      'lab_data.substation_master']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: these relations do not exist: %', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = 'lab_data.estimation_run'::regclass AND a.attname = 't2_capture_pct'
                   AND a.attnum > 0 AND NOT a.attisdropped) THEN
    RAISE EXCEPTION 'migrate_202612181600: lab_data.estimation_run has no column t2_capture_pct';
  END IF;
  SELECT string_agg(d.rel || ':' || d.priv, ', ') INTO missing
    FROM m202612181600_declared_write d JOIN pg_class c ON c.oid = to_regclass(d.rel)
   WHERE NOT pg_has_role(current_user, c.relowner, 'USAGE')
     AND NOT has_table_privilege(current_user, c.oid, d.priv || ' WITH GRANT OPTION');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: % cannot grant %; the superuser step of the header comes first: GRANT INSERT ON validation.station_key_map TO pgdt_migrator WITH GRANT OPTION', current_user, missing;
  END IF;
  IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'lab_data.estimation_run'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612181600: lab_data.estimation_run is not owned by a role % acts for, so its policies cannot be made', current_user;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['canonical.demand', 'canonical.node', 'canonical.correction_log', 'validation.station_key_map']) t
   WHERE (SELECT c.relrowsecurity FROM pg_class c WHERE c.oid = to_regclass(t));
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: row security is on for %, which pgdt_projection writes and this file gives no policy', missing;
  END IF;
END $$;

-- the sequences the INSERT targets use: a column default that calls one (pg_attrdef, through pg_depend), or an identity column's own
CREATE TEMP TABLE m202612181600_sequences AS
SELECT s.oid::regclass::text AS seq, s.oid, s.relowner
  FROM pg_class s
  JOIN pg_depend d ON d.refclassid = 'pg_class'::regclass AND d.refobjid = s.oid AND d.classid = 'pg_attrdef'::regclass
  JOIN pg_attrdef ad ON ad.oid = d.objid
 WHERE s.relkind = 'S' AND ad.adrelid IN (SELECT to_regclass(rel) FROM m202612181600_declared_write WHERE priv = 'INSERT')
UNION
SELECT s.oid::regclass::text, s.oid, s.relowner
  FROM pg_class s
  JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid AND d.refclassid = 'pg_class'::regclass AND d.deptype = 'i'
 WHERE s.relkind = 'S' AND d.refobjid IN (SELECT to_regclass(rel) FROM m202612181600_declared_write WHERE priv = 'INSERT');

DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(seq, ', ') INTO missing FROM m202612181600_sequences
   WHERE NOT pg_has_role(current_user, relowner, 'USAGE') AND NOT has_sequence_privilege(current_user, oid, 'USAGE WITH GRANT OPTION');
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: % cannot grant USAGE on the sequences %; the superuser grants it that WITH GRANT OPTION first', current_user, missing;
  END IF;
END $$;

-- what pgdt_platform reads now, kept for (f)
CREATE TEMP VIEW m202612181600_platform_reads AS
SELECT 'schema' AS kind, n.nspname::text AS object
  FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND has_schema_privilege('pgdt_platform', n.oid, 'USAGE')
UNION ALL
SELECT 'relation', c.oid::regclass::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND has_table_privilege('pgdt_platform', c.oid, 'SELECT')
UNION ALL
SELECT 'column', c.oid::regclass::text || '.' || quote_ident(a.attname)
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE a.attnum > 0 AND NOT a.attisdropped AND a.attacl IS NOT NULL AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND has_column_privilege('pgdt_platform', c.oid, a.attnum, 'SELECT');

CREATE TEMP TABLE m202612181600_platform_reads_before AS SELECT * FROM m202612181600_platform_reads;

-- 3. the role: a login of its own, no password, reading through pgdt_read
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pgdt_projection') THEN
    CREATE ROLE pgdt_projection LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2;
  END IF;
END $$;
COMMENT ON ROLE pgdt_projection IS
  'The canonical projection''s login (decision 0083): pgdt_pipeline''s sync_canonical and publish_capture run as it through docker exec. Reads through pgdt_read; writes canonical.demand, canonical.node, canonical.correction_log, validation.station_key_map and lab_data.estimation_run.t2_capture_pct; creates nothing. No password. migrate_202612181600.';

GRANT pgdt_read TO pgdt_projection WITH INHERIT TRUE;

-- 4. what it writes, and nothing else
GRANT INSERT, UPDATE, DELETE ON canonical.demand TO pgdt_projection;                -- sync_canonical: DELETE FROM canonical.demand, DEMAND_SQL, T1_FILL_SQL, TIER_SQL
GRANT INSERT, UPDATE ON canonical.node TO pgdt_projection;                          -- sync_canonical: NODE_FILL_SQL, the coordinate refresh (UPDATE canonical.node)
GRANT INSERT ON canonical.correction_log TO pgdt_projection;                        -- sync_canonical and publish_capture: LOG_SQL
GRANT INSERT ON validation.station_key_map TO pgdt_projection;                      -- sync_canonical: KEY_MAP_SQL
GRANT UPDATE (t2_capture_pct) ON lab_data.estimation_run TO pgdt_projection;        -- publish_capture: UPDATE_SQL

DO $$
DECLARE
  s record;
BEGIN
  FOR s IN SELECT seq FROM m202612181600_sequences ORDER BY seq LOOP
    EXECUTE format('GRANT USAGE ON SEQUENCE %s TO pgdt_projection', s.seq);
  END LOOP;
  RAISE NOTICE 'migrate_202612181600: USAGE on the sequences the INSERT targets use: %',
    coalesce((SELECT string_agg(seq, ', ' ORDER BY seq) FROM m202612181600_sequences), 'none');
END $$;

-- 5. the row-level policy: all rows, for the one column it updates
DROP POLICY IF EXISTS p_run_pgdt_projection_update ON lab_data.estimation_run;
CREATE POLICY p_run_pgdt_projection_update ON lab_data.estimation_run FOR UPDATE TO pgdt_projection USING (true) WITH CHECK (true);

-- 6. pgdt_ingest gives up the projection's writes: each grant revoked as its grantor, the table's owner, where the running role acts for it
CREATE TEMP VIEW m202612181600_ingest_grants AS
SELECT r.rel, r.priv, r.col, pg_get_userbyid(x.grantor)::text AS grantor,
       x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE') AS movable
  FROM m202612181600_revoked r JOIN pg_class c ON c.oid = to_regclass(r.rel) CROSS JOIN LATERAL aclexplode(c.relacl) x
 WHERE r.col IS NULL AND x.grantee = to_regrole('pgdt_ingest') AND x.privilege_type = r.priv
UNION ALL
SELECT r.rel, r.priv, r.col, pg_get_userbyid(x.grantor)::text, x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')
  FROM m202612181600_revoked r JOIN pg_class c ON c.oid = to_regclass(r.rel)
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = r.col CROSS JOIN LATERAL aclexplode(a.attacl) x
 WHERE r.col IS NOT NULL AND x.grantee = to_regrole('pgdt_ingest') AND x.privilege_type = r.priv;

DO $$
DECLARE
  g record;
BEGIN
  FOR g IN SELECT DISTINCT rel, priv, col FROM m202612181600_ingest_grants WHERE movable ORDER BY rel, priv LOOP
    EXECUTE format('REVOKE %s%s ON TABLE %s FROM pgdt_ingest', g.priv, coalesce(' (' || quote_ident(g.col) || ')', ''), g.rel);
  END LOOP;
END $$;
DROP POLICY IF EXISTS p_run_pgdt_ingest_update ON lab_data.estimation_run;

-- what pgdt_projection can write, on every relation outside the system schemas
CREATE TEMP VIEW m202612181600_writable (rel, priv) AS
SELECT format('%s.%s', n.nspname, c.relname), p.priv
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) p(priv)
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND (CASE WHEN p.priv IN ('INSERT', 'UPDATE') THEN has_any_column_privilege('pgdt_projection', c.oid, p.priv)
             ELSE has_table_privilege('pgdt_projection', c.oid, p.priv) END);

-- 7. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- (a) the role's attributes
  IF NOT EXISTS (SELECT 1 FROM pg_roles x WHERE x.rolname = 'pgdt_projection' AND x.rolcanlogin AND NOT x.rolinherit AND NOT x.rolsuper
                   AND NOT x.rolcreatedb AND NOT x.rolcreaterole AND NOT x.rolreplication AND NOT x.rolbypassrls AND x.rolconnlimit = 2) THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection has the wrong attributes (LOGIN NOINHERIT, no superuser, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS, CONNECTION LIMIT 2)';
  END IF;

  -- (b) one membership, pgdt_read with INHERIT; no role inherits pgdt_projection or may SET to it
  SELECT string_agg(m.roleid::regrole::text || CASE WHEN m.inherit_option THEN '' ELSE ' (no INHERIT)' END, ', ') INTO bad
    FROM pg_auth_members m WHERE m.member = to_regrole('pgdt_projection');
  IF bad IS DISTINCT FROM 'pgdt_read' THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection''s memberships are %, not pgdt_read with INHERIT alone', coalesce(bad, 'none');
  END IF;
  SELECT string_agg(m.member::regrole::text, ', ') INTO bad
    FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_projection') AND (m.inherit_option OR m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: these roles inherit pgdt_projection or may SET to it: %', bad;
  END IF;

  -- (c) it writes the declared relations and nothing else; of the run register, t2_capture_pct alone; the sequences found, and no more
  SELECT string_agg(d.rel || ':' || d.priv, ', ') INTO bad
    FROM (SELECT * FROM m202612181600_declared_write EXCEPT SELECT * FROM m202612181600_writable) d;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection cannot write what the projection writes: %', bad;
  END IF;
  SELECT string_agg(w.rel || ':' || w.priv, ', ') INTO bad
    FROM (SELECT * FROM m202612181600_writable EXCEPT SELECT * FROM m202612181600_declared_write) w;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection can write more than the projection writes: %', bad;
  END IF;
  SELECT string_agg(quote_ident(a.attname), ', ') INTO bad
    FROM pg_attribute a WHERE a.attrelid = 'lab_data.estimation_run'::regclass AND a.attnum > 0 AND NOT a.attisdropped
     AND (a.attname = 't2_capture_pct') <> has_column_privilege('pgdt_projection', a.attrelid, a.attnum, 'UPDATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection''s UPDATE on lab_data.estimation_run is not t2_capture_pct alone: %', bad;
  END IF;
  SELECT string_agg(c.oid::regclass::text, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE c.relkind = 'S' AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
     AND (has_sequence_privilege('pgdt_projection', c.oid, 'UPDATE')
          OR (has_sequence_privilege('pgdt_projection', c.oid, 'USAGE')
              <> (c.oid IN (SELECT oid FROM m202612181600_sequences)
                  OR EXISTS (SELECT 1 FROM aclexplode(c.relacl) x WHERE x.grantee = 0 AND x.privilege_type = 'USAGE'))));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection''s sequence privileges are not USAGE on exactly the sequences its INSERTs use: %', bad;
  END IF;

  -- (d) it creates nothing, and holds nothing on proprietary, if that schema still exists
  SELECT string_agg(nspname, ', ') INTO bad FROM pg_namespace
   WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' AND has_schema_privilege('pgdt_projection', oid, 'CREATE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_projection can create objects in: %', bad;
  END IF;
  IF to_regnamespace('proprietary') IS NOT NULL THEN
    IF has_schema_privilege('pgdt_projection', 'proprietary', 'USAGE') THEN
      RAISE EXCEPTION 'migrate_202612181600: pgdt_projection holds a privilege on the schema proprietary';
    END IF;
    SELECT string_agg(c.relname, ', ') INTO bad FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'proprietary' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
       AND has_table_privilege('pgdt_projection', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER');
    IF bad IS NOT NULL THEN
      RAISE EXCEPTION 'migrate_202612181600: pgdt_projection holds a privilege on relations in proprietary: %', bad;
    END IF;
  END IF;

  -- the policy: all rows, for pgdt_projection alone; the ingest layer's update policy is gone
  IF NOT EXISTS (SELECT 1 FROM pg_policy p
                  WHERE p.polrelid = 'lab_data.estimation_run'::regclass AND p.polname = 'p_run_pgdt_projection_update' AND p.polcmd = 'w'
                    AND p.polpermissive AND p.polroles = ARRAY[to_regrole('pgdt_projection')]::oid[]
                    AND coalesce(pg_get_expr(p.polqual, p.polrelid), 'true') = 'true'
                    AND coalesce(pg_get_expr(p.polwithcheck, p.polrelid), 'true') = 'true') THEN
    RAISE EXCEPTION 'migrate_202612181600: the policy p_run_pgdt_projection_update is missing or not all-rows';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = 'lab_data.estimation_run'::regclass AND p.polname = 'p_run_pgdt_ingest_update') THEN
    RAISE EXCEPTION 'migrate_202612181600: the policy p_run_pgdt_ingest_update is still there';
  END IF;

  -- (e) pgdt_platform no longer writes the projection, and still appends to the audit trail
  SELECT string_agg(w.rel || ':' || w.priv, ', ') INTO bad
    FROM (VALUES ('canonical.demand', 'INSERT'), ('canonical.demand', 'UPDATE'), ('canonical.demand', 'DELETE'),
                 ('canonical.node', 'INSERT'), ('canonical.node', 'UPDATE')) w(rel, priv)
   WHERE CASE WHEN w.priv = 'DELETE' THEN has_table_privilege('pgdt_platform', w.rel, w.priv)
              ELSE has_any_column_privilege('pgdt_platform', w.rel, w.priv) END;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_platform still writes the projection: %', bad;
  END IF;
  IF has_column_privilege('pgdt_platform', 'lab_data.estimation_run', 't2_capture_pct', 'UPDATE') THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_platform can still update lab_data.estimation_run.t2_capture_pct';
  END IF;
  IF NOT has_table_privilege('pgdt_platform', 'canonical.correction_log', 'INSERT') THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_platform can no longer append to canonical.correction_log, which the loaders write';
  END IF;

  -- (f) the revocation removed writes only: every read pgdt_platform held, it holds
  SELECT string_agg(b.kind || ' ' || b.object, ', ') INTO bad
    FROM (SELECT * FROM m202612181600_platform_reads_before EXCEPT SELECT * FROM m202612181600_platform_reads LIMIT 20) b;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612181600: pgdt_platform lost reads it held: %', bad;
  END IF;
END $$;

-- (g) readable, not only granted: as pgdt_projection the two row-secured tables count what the running role counts. The running role takes SET on
--     pgdt_projection for the count alone, and gives it back.
DO $$
DECLARE
  owner_run bigint;
  owner_sub bigint;
  role_run bigint;
  role_sub bigint;
BEGIN
  EXECUTE format('GRANT pgdt_projection TO %I WITH INHERIT FALSE, SET TRUE', current_user);
  SELECT count(*) INTO owner_run FROM lab_data.estimation_run;
  SELECT count(*) INTO owner_sub FROM lab_data.substation_master;
  SET LOCAL ROLE pgdt_projection;
  SELECT count(*) INTO role_run FROM lab_data.estimation_run;
  SELECT count(*) INTO role_sub FROM lab_data.substation_master;
  RESET ROLE;
  EXECUTE format('REVOKE pgdt_projection FROM %I', current_user);
  IF role_run IS DISTINCT FROM owner_run OR owner_run = 0 THEN
    RAISE EXCEPTION 'migrate_202612181600: as pgdt_projection lab_data.estimation_run has % rows; the running role sees %', role_run, owner_run;
  END IF;
  IF role_sub IS DISTINCT FROM owner_sub OR owner_sub = 0 THEN
    RAISE EXCEPTION 'migrate_202612181600: as pgdt_projection lab_data.substation_master has % rows; the running role sees %', role_sub, owner_sub;
  END IF;
END $$;

-- 8. the closing message, for the operator: the grants of pgdt_ingest the running role could not revoke, and the step that revokes them
DO $$
DECLARE
  msg text;
BEGIN
  SELECT string_agg(format('%s%s on %s (granted by %s)', priv, coalesce(' (' || col || ')', ''), rel, grantor), '; ' ORDER BY rel, priv) INTO msg
    FROM m202612181600_ingest_grants WHERE NOT movable;
  IF msg IS NOT NULL THEN
    RAISE NOTICE 'migrate_202612181600: left on pgdt_ingest, granted by a role % does not act for: %. The superuser revokes them through the logged route (DT_DB_SUPERUSER=1), e.g. REVOKE INSERT ON validation.station_key_map FROM pgdt_ingest;', current_user, msg;
  ELSE
    RAISE NOTICE 'migrate_202612181600: pgdt_ingest holds none of the projection''s writes';
  END IF;
END $$;

-- 9. the temporary objects, gone with the file
DROP TABLE m202612181600_sequences, m202612181600_platform_reads_before;
DROP VIEW m202612181600_writable, m202612181600_ingest_grants, m202612181600_platform_reads, m202612181600_revoked, m202612181600_declared_write;
