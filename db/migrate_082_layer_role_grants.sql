-- migrate_082: the grants migrate_078 could not move pass to the layer roles, so pgdt_platform and pgdt_ci_ro hold nothing directly (#559; #479, V9)
--
-- Why. governance/check_role_grants.py --container fails on the warehouse of record: "pgdt_platform holds no direct table privilege" and the same
-- for pgdt_ci_ro. migrate_078 ran as pgdt_migrator, which moves a grant only when it acts for the grantor, and the grantor of what is left is the
-- superuser or another login role. What is left, as the migrations wrote it (the move itself reads the catalogue, as 078's does):
--   granted by the superuser, on what it still owns (validation, raw_data and release were never handed over: db/flyway/handover_warehouse.sql)
--     pgdt_platform  018 s.4  USAGE on validation, raw_data, release; SELECT on every table and sequence in them
--                    018 s.5  USAGE on every sequence in raw_data and validation; CREATE on raw_data; INSERT on validation.station_key_map;
--                             INSERT, UPDATE, DELETE, TRUNCATE on every table in raw_data
--     pgdt_ci_ro     072      USAGE on validation; SELECT on every relation in it
--   granted by pgdt_platform, on the tables it owns in public_data (072's GRANT SELECT ON ALL TABLES, run as the superuser, and its default
--   privileges FOR ROLE pgdt_platform)
--     pgdt_ci_ro     072      SELECT
--   granted by pgdt_estimation, where exp_estimation exists (the warehouse of record has none, #842)
--     pgdt_platform  018 s.2  SELECT on the tables it creates there
--   default privileges that name a login role, each a direct grant on the next table its creator makes: FOR ROLE postgres (018: SELECT to
--   pgdt_platform in eight schemas, INSERT, UPDATE, DELETE, TRUNCATE in raw_data and staging; 072: SELECT to pgdt_ci_ro in six schemas), FOR ROLE
--   pgdt_platform (072: SELECT to pgdt_ci_ro in public_data), FOR ROLE pgdt_estimation (018: SELECT to pgdt_platform in exp_estimation).
--
-- What it does: revocation and grant only. Each grant above goes to the layer role, as the same grantor, then away from the login role; each
-- default privilege the same. No role, membership, attribute, owner or policy changes, and no role but pgdt_ingest and pgdt_read gains a grant.
--
-- Who runs it. Only a grantor, or a role acting for it, revokes a grant, and only a superuser acts for the superuser. So the move is whole when the
-- superuser runs this file once, through dt/db's logged break-glass route (decision 0064), as ONE transaction:
--   DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_082_layer_role_grants.sql
-- and then it stops unless nothing is left on a login role. Flyway runs the same file as pgdt_migrator, before or after that: it moves what
-- pgdt_migrator acts for (nothing, once 078 has run), lists the rest in a notice with the step above, and does not stop, so no release waits on
-- the step. A second run moves nothing. ALTER DEFAULT PRIVILEGES FOR ROLE runs only for the running role's own entries, or as a superuser.
--
-- The proof. Before any change the file takes, for pgdt_platform, pgdt_ci_ro, pgdt_ingest and pgdt_read, has_schema_privilege over every schema,
-- has_table_privilege over every relation, has_sequence_privilege over every sequence and has_column_privilege over every column with a column
-- grant. At the end: each login role holds exactly what it held; each layer role holds nothing its login role did not; no role but its login role
-- inherits a layer role or may SET to it. Any difference stops the file, and nothing is applied.
--
-- It runs on the warehouse of record and nowhere else, takes no lock longer than 10 s (GRANT and REVOKE lock their table; apply it when no load
-- or estimate is running), and has no transaction control: Flyway's transaction, or psql -1's, holds it.
--
-- Reversal (one line, as the superuser in one transaction): grant each privilege and default privilege that pgdt_ingest or pgdt_read holds from a grantor other than pgdt_migrator back to pgdt_platform or pgdt_ci_ro; no one's access changes either way.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_082 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: one transaction, the four roles of 018, 072 and 078, and 078's inheriting memberships
DO $$
DECLARE
  missing text;
BEGIN
  IF now() = statement_timestamp() THEN
    RAISE EXCEPTION 'migrate_082: not inside a transaction block; run it with psql -1 so that a failed assertion changes nothing';
  END IF;
  SELECT string_agg(r, ', ') INTO missing
    FROM unnest(ARRAY['pgdt_platform', 'pgdt_ci_ro', 'pgdt_ingest', 'pgdt_read']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: these roles do not exist: % (migrate_018, migrate_072, migrate_078)', missing;
  END IF;
  SELECT string_agg(v.login || ' in ' || v.layer, ', ') INTO missing
    FROM unnest(ARRAY['pgdt_platform', 'pgdt_ci_ro'], ARRAY['pgdt_ingest', 'pgdt_read']) v(login, layer)
   WHERE NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole(v.layer) AND m.member = to_regrole(v.login) AND m.inherit_option);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: no inheriting membership (migrate_078): %', missing;
  END IF;
END $$;

-- 2. what each of the four roles can do now, kept for the comparison at the end (a held privilege per row)
CREATE TEMP VIEW m082_logins (login, layer) AS VALUES ('pgdt_platform'::name, 'pgdt_ingest'::name), ('pgdt_ci_ro'::name, 'pgdt_read'::name);

CREATE TEMP VIEW m082_effective AS
WITH who AS (
  SELECT login AS role, login FROM m082_logins UNION ALL SELECT layer, login FROM m082_logins
), schemas AS (
  SELECT n.oid, n.nspname FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
), rels AS (
  SELECT c.oid, c.relkind, format('%I.%I', s.nspname, c.relname) AS name
    FROM pg_class c JOIN schemas s ON s.oid = c.relnamespace WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
)
SELECT w.role, w.login, 'schema' AS kind, quote_ident(s.nspname) AS object, p.priv
  FROM who w, schemas s, unnest(ARRAY['USAGE', 'CREATE']) p(priv) WHERE has_schema_privilege(w.role, s.oid, p.priv)
UNION ALL
SELECT w.role, w.login, 'table', r.name, p.priv
  FROM who w, rels r, unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p(priv)
 WHERE r.relkind <> 'S' AND has_table_privilege(w.role, r.oid, p.priv)
UNION ALL
SELECT w.role, w.login, 'sequence', r.name, p.priv
  FROM who w, rels r, unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) p(priv)
 WHERE r.relkind = 'S' AND has_sequence_privilege(w.role, r.oid, p.priv)
UNION ALL
SELECT w.role, w.login, 'column', r.name || '.' || quote_ident(a.attname), p.priv
  FROM who w, rels r
  JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped AND a.attacl IS NOT NULL,
       unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) p(priv)
 WHERE r.relkind <> 'S' AND has_column_privilege(w.role, r.oid, a.attnum, p.priv);

CREATE TEMP TABLE m082_before_effective AS SELECT * FROM m082_effective;

-- 3. the grants each login role holds directly, from the catalogue. An owner's own entries are its rights, not grants, and are not listed.
--    movable: the grant was made by the object's owner, and the running role acts for that owner (a superuser acts for every owner).
CREATE TEMP VIEW m082_direct AS
SELECT l.login, l.layer, 'SCHEMA' AS kind, quote_ident(n.nspname) AS object, NULL::text AS columns, x.privilege_type AS privilege,
       x.is_grantable AS grantable, pg_get_userbyid(x.grantor)::text AS grantor,
       x.grantor = n.nspowner AND pg_has_role(current_user, n.nspowner, 'USAGE') AS movable
  FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) x JOIN m082_logins l ON x.grantee = to_regrole(l.login)
 WHERE x.grantee <> n.nspowner AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
UNION ALL
SELECT l.login, l.layer, CASE WHEN c.relkind = 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, format('%I.%I', n.nspname, c.relname), NULL,
       x.privilege_type, x.is_grantable, pg_get_userbyid(x.grantor)::text,
       x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace CROSS JOIN LATERAL aclexplode(c.relacl) x
  JOIN m082_logins l ON x.grantee = to_regrole(l.login)
 WHERE x.grantee <> c.relowner AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
UNION ALL
SELECT l.login, l.layer, 'TABLE', format('%I.%I', n.nspname, c.relname), quote_ident(a.attname),
       x.privilege_type, x.is_grantable, pg_get_userbyid(x.grantor)::text,
       x.grantor = c.relowner AND pg_has_role(current_user, c.relowner, 'USAGE')
  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
  CROSS JOIN LATERAL aclexplode(a.attacl) x JOIN m082_logins l ON x.grantee = to_regrole(l.login)
 WHERE x.grantee <> c.relowner AND a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
   AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema';

-- default privileges that name a login role. movable: the running role's own, or every creator's when the running role is a superuser
CREATE TEMP VIEW m082_default_entries AS
SELECT l.login, l.layer, pg_get_userbyid(d.defaclrole)::text AS creator, n.nspname::text AS schema,
       CASE d.defaclobjtype WHEN 'r' THEN 'TABLES' WHEN 'S' THEN 'SEQUENCES' WHEN 'f' THEN 'FUNCTIONS' WHEN 'T' THEN 'TYPES' WHEN 'n' THEN 'SCHEMAS' END AS objects,
       x.privilege_type AS privilege, x.is_grantable AS grantable,
       d.defaclrole = to_regrole(current_user) OR (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS movable
  FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid = d.defaclnamespace CROSS JOIN LATERAL aclexplode(d.defaclacl) x
  JOIN m082_logins l ON x.grantee = to_regrole(l.login);

CREATE TEMP TABLE m082_grants AS SELECT * FROM m082_direct;
CREATE TEMP TABLE m082_defaults AS SELECT * FROM m082_default_entries;

-- 4. the move: every movable grant to the layer role first, then away from the login role (no CASCADE: a grant the login role passed on stops the file)
DO $$
DECLARE
  g record;
BEGIN
  FOR g IN SELECT * FROM m082_grants WHERE movable ORDER BY login, kind, object, columns, privilege LOOP
    EXECUTE format('GRANT %s%s ON %s %s TO %I%s', g.privilege, coalesce(' (' || g.columns || ')', ''), g.kind, g.object, g.layer,
                   CASE WHEN g.grantable THEN ' WITH GRANT OPTION' ELSE '' END);
  END LOOP;
  FOR g IN SELECT * FROM m082_defaults WHERE movable ORDER BY login, creator, schema, objects, privilege LOOP
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I%s GRANT %s ON %s TO %I%s', g.creator, coalesce(' IN SCHEMA ' || quote_ident(g.schema), ''),
                   g.privilege, g.objects, g.layer, CASE WHEN g.grantable THEN ' WITH GRANT OPTION' ELSE '' END);
  END LOOP;
  FOR g IN SELECT * FROM m082_grants WHERE movable ORDER BY login, kind, object, columns, privilege LOOP
    EXECUTE format('REVOKE %s%s ON %s %s FROM %I', g.privilege, coalesce(' (' || g.columns || ')', ''), g.kind, g.object, g.login);
  END LOOP;
  FOR g IN SELECT * FROM m082_defaults WHERE movable ORDER BY login, creator, schema, objects, privilege LOOP
    EXECUTE format('ALTER DEFAULT PRIVILEGES FOR ROLE %I%s REVOKE %s ON %s FROM %I', g.creator, coalesce(' IN SCHEMA ' || quote_ident(g.schema), ''),
                   g.privilege, g.objects, g.login);
  END LOOP;
  RAISE NOTICE 'migrate_082: moved % grants and % default privileges to the layer roles',
    (SELECT count(*) FROM m082_grants WHERE movable), (SELECT count(*) FROM m082_defaults WHERE movable);
END $$;

-- 5. the assertions
DO $$
DECLARE
  bad text;
  as_superuser boolean := (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user);
BEGIN
  -- the move changed no login role's access: every privilege it held, it holds, and nothing more
  SELECT string_agg(format('%s %s %s %s on %s', d.side, d.role, d.priv, d.kind, d.object), '; ') INTO bad
    FROM (SELECT 'before, not after:' AS side, * FROM (SELECT * FROM m082_before_effective WHERE role = login
                                                       EXCEPT SELECT * FROM m082_effective WHERE role = login) b
          UNION ALL
          SELECT 'after, not before:', * FROM (SELECT * FROM m082_effective WHERE role = login
                                               EXCEPT SELECT * FROM m082_before_effective WHERE role = login) a
          LIMIT 20) d;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: a login role''s effective privileges changed: %', bad;
  END IF;

  -- each layer role holds nothing its login role did not hold before
  SELECT string_agg(format('%s %s %s on %s', l.layer, x.priv, x.kind, x.object), '; ') INTO bad
    FROM (SELECT login, kind, object, priv FROM m082_effective WHERE role <> login
          EXCEPT SELECT login, kind, object, priv FROM m082_before_effective WHERE role = login) x
    JOIN m082_logins l ON l.login = x.login;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: a layer role holds more than its login role held: %', bad;
  END IF;

  -- no role but its login role uses a layer role's privileges (the creating role's own ADMIN membership neither inherits nor sets)
  SELECT string_agg(m.member::regrole::text || ' in ' || l.layer, ', ') INTO bad
    FROM m082_logins l JOIN pg_auth_members m ON m.roleid = to_regrole(l.layer)
   WHERE m.member <> to_regrole(l.login) AND (m.inherit_option OR m.set_option);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: a role other than the login role inherits or may SET to a layer role: %', bad;
  END IF;

  -- nothing the running role could move is left; as a superuser, nothing at all
  SELECT string_agg(format('%s %s on %s %s%s (granted by %s)', g.login, g.privilege, g.kind, g.object, coalesce(' (' || g.columns || ')', ''),
                           g.grantor), '; ') INTO bad
    FROM m082_direct g WHERE g.movable OR as_superuser;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: a login role still holds directly: %', bad;
  END IF;
  SELECT string_agg(format('%s %s on %s in %s for %s', g.login, g.privilege, g.objects, coalesce(g.schema, 'every schema'), g.creator), '; ') INTO bad
    FROM m082_default_entries g WHERE g.movable OR as_superuser;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_082: a default privilege still names a login role: %', bad;
  END IF;
END $$;

-- 6. the closing message, for the operator: what the running role could not move, and the step that moves it
DO $$
DECLARE
  msg text;
BEGIN
  SELECT format('%s grants (granted by %s) and %s default privileges (for %s)',
                (SELECT count(*) FROM m082_direct), coalesce((SELECT string_agg(DISTINCT grantor, ', ') FROM m082_direct), 'none'),
                (SELECT count(*) FROM m082_default_entries), coalesce((SELECT string_agg(DISTINCT creator, ', ') FROM m082_default_entries), 'none'))
    INTO msg;
  IF EXISTS (SELECT 1 FROM m082_direct) OR EXISTS (SELECT 1 FROM m082_default_entries) THEN
    RAISE NOTICE 'migrate_082: left on pgdt_platform and pgdt_ci_ro, for a grantor % does not act for: %. The superuser moves them by running this file once: DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_082_layer_role_grants.sql', current_user, msg;
  ELSE
    RAISE NOTICE 'migrate_082: pgdt_platform and pgdt_ci_ro hold no grant and no default privilege directly';
  END IF;
END $$;

-- 7. the temporary objects, gone with the file
DROP TABLE m082_before_effective, m082_grants, m082_defaults;
DROP VIEW m082_default_entries, m082_direct, m082_effective, m082_logins;
