-- migrate_202612210000: the NDA tier's group role proprietary_ro retires (#728; #1122, blocker B1)
--
-- Why. The paid NDA smart-meter data left PGDT on 2026-12-10 (#728): the schema proprietary was dropped from the warehouse, the archives are
-- outside the repository, the code that read it went in #737, and the off-site copy holds none of it (checked 2026-12-15). Every grant on the
-- schema went with the schema. What is left is the group role proprietary_ro: NOLOGIN, made by the superuser outside this repository, and still a
-- role of the cluster wherever the warehouse was restored with its globals file. A buyer's acceptance review (#1122, B1) asks that no store, role or
-- path of the NDA data is left. The sensitivity value proprietary of metadata.table_catalog and column_catalog stays: it is a label (decision 0020).
--
-- What it does, only when the role exists (to_regrole is not null):
--   1. lists the role's members, its own memberships (pg_auth_members) and what depends on it (pg_shdepend), here and in any other database of
--      the cluster, into a notice;
--   2. revokes every membership in it, of it, and granted by it;
--   3. DROP OWNED BY proprietary_ro: it owns nothing and holds nothing since the schema went, and the statement proves that in this database;
--   4. DROP ROLE proprietary_ro.
-- It stops, changing nothing, when a login role is a member (whether that is a person's account is the project lead's call), when the role owns
-- an object or is named by anything but a privilege in this database, or when anything in another database of the cluster depends on it (dropping
-- it would need a change there). No other role is created, altered or dropped, and nothing is dropped with CASCADE.
--
-- Who runs it. The superuser made the role, and pgdt_migrator (CREATEROLE, decision 0064) holds no ADMIN OPTION on it, so only the superuser drops
-- it, through dt/db's logged break-glass route (decision 0064), as ONE transaction:
--   DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_202612210000_retire_proprietary_ro.sql
-- Flyway runs the same file as pgdt_migrator, before or after that: it changes nothing, lists what it found in a notice with the step above, and
-- does not stop, so no release waits on the step. A second run, or a run where the role never existed, is a no-op.
--
-- The proof. Before any change the file keeps what it found in a temporary table; at the end it asserts that the role is gone, or that this is a
-- run by a role that is no superuser, nothing changed and the notice naming the superuser's step was raised. A globals file made before this
-- migration brings the role back on restore; this file, run again as the superuser, removes it (RUNBOOK.md, "The lab_database restore drill").
--
-- It runs on the warehouse of record and nowhere else, takes no lock longer than 10 s, and has no transaction control: Flyway's transaction, or
-- psql -1's, holds it.
--
-- Reversal (one line, as the superuser): CREATE ROLE proprietary_ro NOLOGIN;  (nothing that was granted to it still exists)

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612210000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the precondition: one transaction
DO $$
BEGIN
  IF now() = statement_timestamp() THEN
    RAISE EXCEPTION 'migrate_202612210000: not inside a transaction block; run it with psql -1 so that a failed assertion changes nothing';
  END IF;
END $$;

-- 2. what the file finds before any change, one row per finding (kept for the notice and the assertions)
CREATE TEMP TABLE m202612210000_found (kind text NOT NULL, detail text NOT NULL, blocks boolean NOT NULL);

DO $$
DECLARE
  r oid := to_regrole('proprietary_ro');
BEGIN
  IF r IS NULL THEN
    RETURN;
  END IF;
  -- its members (a login member stops the superuser's run) and its own memberships, each with its grantor
  INSERT INTO m202612210000_found
  SELECT 'member', format('%s (%s; granted by %s)', m.member::regrole, CASE WHEN a.rolcanlogin THEN 'LOGIN' ELSE 'NOLOGIN' END, m.grantor::regrole),
         a.rolcanlogin
    FROM pg_auth_members m JOIN pg_roles a ON a.oid = m.member WHERE m.roleid = r;
  INSERT INTO m202612210000_found
  SELECT 'membership', format('in %s (granted by %s)', m.roleid::regrole, m.grantor::regrole), false
    FROM pg_auth_members m WHERE m.member = r;
  INSERT INTO m202612210000_found
  SELECT 'grantor', format('of %s to %s', m.roleid::regrole, m.member::regrole), false
    FROM pg_auth_members m WHERE m.grantor = r AND m.roleid <> r AND m.member <> r;
  -- what depends on it in this database: a privilege ('a', 'i') goes with DROP OWNED; an owned object or a policy stops the file
  INSERT INTO m202612210000_found
  SELECT 'here', format('%s (deptype %s)', pg_describe_object(d.classid, d.objid, d.objsubid), d.deptype), d.deptype NOT IN ('a', 'i')
    FROM pg_shdepend d
   WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = r
     AND d.dbid = (SELECT oid FROM pg_database WHERE datname = current_database());
  -- what depends on it elsewhere: another database, or a shared object (dbid 0); each stops the file
  INSERT INTO m202612210000_found
  SELECT 'elsewhere', format('%s object(s) in %s', count(*), coalesce(db.datname::text, 'the shared catalogues')), true
    FROM pg_shdepend d LEFT JOIN pg_database db ON db.oid = d.dbid
   WHERE d.refclassid = 'pg_authid'::regclass AND d.refobjid = r AND d.deptype <> 'p'
     AND d.dbid <> (SELECT oid FROM pg_database WHERE datname = current_database())
   GROUP BY db.datname;
END $$;

CREATE TEMP TABLE m202612210000_state AS
SELECT to_regrole('proprietary_ro') IS NOT NULL AS existed,
       (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) AS as_superuser,
       (SELECT string_agg(format('%s %s', kind, detail), '; ' ORDER BY kind, detail) FROM m202612210000_found) AS listing;

-- 3. the retirement: only the superuser, only when nothing blocks it. A run by any other role changes nothing and goes on to its notice.
DO $$
DECLARE
  s record;
  m record;
  bad text;
BEGIN
  SELECT * INTO s FROM m202612210000_state;
  IF NOT s.existed THEN
    RAISE NOTICE 'migrate_202612210000: proprietary_ro does not exist on this cluster; nothing to do';
    RETURN;
  END IF;
  RAISE NOTICE 'migrate_202612210000: proprietary_ro exists; found: %', coalesce(s.listing, 'no member, no membership and no dependency');
  IF NOT s.as_superuser THEN
    RETURN;
  END IF;
  SELECT string_agg(format('%s %s', kind, detail), '; ' ORDER BY kind, detail) INTO bad FROM m202612210000_found WHERE blocks;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612210000: proprietary_ro is not retired, and nothing changed: %. A login member, an owned object or policy, and a dependency in another database are the project lead''s call (#728)', bad;
  END IF;
  -- every membership in it, of it, and granted by it (no CASCADE: a membership passed on from one of these stops the file)
  FOR m IN SELECT a.roleid::regrole::text AS grp, a.member::regrole::text AS mbr, a.grantor::regrole::text AS grantor
             FROM pg_auth_members a
            WHERE a.roleid = to_regrole('proprietary_ro') OR a.member = to_regrole('proprietary_ro') OR a.grantor = to_regrole('proprietary_ro')
            ORDER BY 1, 2, 3 LOOP
    EXECUTE format('REVOKE %I FROM %I GRANTED BY %I', m.grp, m.mbr, m.grantor);
  END LOOP;
  DROP OWNED BY proprietary_ro;
  DROP ROLE proprietary_ro;
END $$;

-- 4. the assertions: the role is gone, or this run is no superuser's, the role is untouched and the closing notice below names the step
DO $$
DECLARE
  s record;
BEGIN
  SELECT * INTO s FROM m202612210000_state;
  IF s.as_superuser AND to_regrole('proprietary_ro') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612210000: the superuser''s run left proprietary_ro in place';
  END IF;
  IF NOT s.as_superuser AND s.existed IS DISTINCT FROM (to_regrole('proprietary_ro') IS NOT NULL) THEN
    RAISE EXCEPTION 'migrate_202612210000: a run by %, no superuser, changed proprietary_ro', current_user;
  END IF;
END $$;

-- 5. the closing message, for the operator: what is left, and the step that retires it
DO $$
BEGIN
  IF to_regrole('proprietary_ro') IS NOT NULL THEN
    RAISE NOTICE 'migrate_202612210000: proprietary_ro is left in place: % is no superuser and holds no ADMIN OPTION on it. The superuser retires it by running this file once: DT_DB_SUPERUSER=1, psql -1 -v ON_ERROR_STOP=1 -f db/migrate_202612210000_retire_proprietary_ro.sql', current_user;
  ELSIF (SELECT existed FROM m202612210000_state) THEN
    RAISE NOTICE 'migrate_202612210000: proprietary_ro is retired';
  END IF;
END $$;

-- 6. the temporary objects, gone with the file
DROP TABLE m202612210000_state, m202612210000_found;
