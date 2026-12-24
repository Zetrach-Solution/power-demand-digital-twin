-- migrate_202612242114: pgdt_ingest keeps USAGE only on the sequences its own inserts draw from; its USAGE and UPDATE on every other sequence of
-- canonical, lab_data, public_data, metadata, raw_data and validation are revoked, lab_data.run_registration_reg_id_seq among them (#2058, #479)
--
-- Why. migrate_018 (line 138) granted USAGE on every sequence of the six schemas, and migrate_078 and migrate_082 moved that grant to pgdt_ingest. No
-- code calls nextval, setval or currval (dt, pipelines, orchestration, governance): a loader draws a sequence only through a column default or an
-- identity of a table it inserts into. Least privilege (decision 0065: each layer holds what its jobs use): the rest is revoked, and
-- governance/role_probes.py asserts it.
--
-- What it does. The keep set: the sequences some table (relkind r or p) that pgdt_ingest may insert into draws from, through a column default
-- (pg_attrdef, pg_depend) or an identity (deptype 'i'), as migrate_202612181600 derives them. The revoke set: every ACL entry of pgdt_ingest, USAGE or
-- UPDATE, on a sequence of the six schemas outside the keep set. Both come from the catalogue, never from a typed list. Each entry is revoked as its
-- grantor where the running role may act as it; any other is named in the closing NOTICE for the superuser's logged route (DT_DB_SUPERUSER=1).
-- SELECT on sequences, every table privilege and pgdt_platform's direct entries stay. The comment of lab_data.run_registration_reg_id_seq becomes the
-- marker role_probes.GATES["ingest_sequences"] reads; the census read no comment on it.
--
-- Lock. REVOKE and COMMENT take a brief lock on each catalogue row; lock_timeout makes the migration fail, not queue, while a session holds one.
--
-- Needs 078 and 082 (pgdt_ingest) and 019 (the retired sequence, owned by a role the running role acts for). It runs on the warehouse of record and
-- nowhere else, as Flyway's pgdt_migrator (decision 0064), and refuses to run as a superuser. Ends with assertions: pgdt_ingest uses or sets no
-- sequence of the six schemas outside the keep set but the noticed leftovers; it keeps USAGE on each keep set sequence it held; its SELECT on
-- sequences and its table privileges are what they were before.
--
-- No transaction control in this file; Flyway runs it in one.
-- Reversal: db/rollback/202612242114_ingest_sequence_usage_before.sql.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242114 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: not a superuser; pgdt_ingest exists; the retired sequence exists, owned by a role the running role acts for
DO $$
BEGIN
  IF (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
    RAISE EXCEPTION 'migrate_202612242114: % is a superuser; the schema changes only as Flyway''s pgdt_migrator (decision 0064)', current_user;
  END IF;
  IF to_regrole('pgdt_ingest') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612242114: the role pgdt_ingest does not exist (migrate_078)';
  END IF;
  IF to_regclass('lab_data.run_registration_reg_id_seq') IS NULL
     OR NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'lab_data.run_registration_reg_id_seq'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612242114: lab_data.run_registration_reg_id_seq does not exist or is not owned by a role % acts for (migrate_019)', current_user;
  END IF;
END $$;

-- 2. the keep set and the revoke set, from the catalogue
CREATE TEMP TABLE m202612242114_keep AS
WITH ins AS (SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE c.relkind IN ('r', 'p') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
                AND has_any_column_privilege('pgdt_ingest', c.oid, 'INSERT'))
SELECT s.oid FROM pg_class s
  JOIN pg_depend d ON d.refclassid = 'pg_class'::regclass AND d.refobjid = s.oid AND d.classid = 'pg_attrdef'::regclass
  JOIN pg_attrdef ad ON ad.oid = d.objid
 WHERE s.relkind = 'S' AND ad.adrelid IN (SELECT oid FROM ins)
UNION
SELECT s.oid FROM pg_class s
  JOIN pg_depend d ON d.classid = 'pg_class'::regclass AND d.objid = s.oid AND d.refclassid = 'pg_class'::regclass AND d.deptype = 'i'
 WHERE s.relkind = 'S' AND d.refobjid IN (SELECT oid FROM ins);

CREATE TEMP TABLE m202612242114_revoke AS
SELECT c.oid, c.oid::regclass::text AS seq, x.privilege_type AS priv, pg_get_userbyid(x.grantor)::text AS grantor,
       pg_has_role(current_user, x.grantor, 'USAGE') AND pg_has_role(current_user, x.grantor, 'SET') AS movable
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace CROSS JOIN LATERAL aclexplode(c.relacl) x
 WHERE c.relkind = 'S' AND n.nspname IN ('canonical', 'lab_data', 'public_data', 'metadata', 'raw_data', 'validation')
   AND x.grantee = to_regrole('pgdt_ingest') AND x.privilege_type IN ('USAGE', 'UPDATE')
   AND c.oid NOT IN (SELECT oid FROM m202612242114_keep);

-- what pgdt_ingest holds before: SELECT on sequences, every table privilege, and USAGE on the keep set
CREATE TEMP VIEW m202612242114_held (rel, priv) AS
SELECT c.oid::regclass::text, 'SEQUENCE SELECT' FROM pg_class c
 WHERE CASE WHEN c.relkind = 'S' THEN has_sequence_privilege('pgdt_ingest', c.oid, 'SELECT') END
UNION ALL
SELECT c.oid::regclass::text, p.priv FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace,
       unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']) p(priv)
 WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
   AND CASE WHEN p.priv IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES') THEN has_any_column_privilege('pgdt_ingest', c.oid, p.priv)
            ELSE has_table_privilege('pgdt_ingest', c.oid, p.priv) END
UNION ALL
SELECT k.oid::regclass::text, 'KEEP USAGE' FROM m202612242114_keep k WHERE has_sequence_privilege('pgdt_ingest', k.oid, 'USAGE');

CREATE TEMP TABLE m202612242114_before AS SELECT * FROM m202612242114_held;

-- 3. the revocation, each entry as its grantor
DO $$
DECLARE
  me text := current_user;
  g record;
BEGIN
  FOR g IN SELECT seq, priv, grantor FROM m202612242114_revoke WHERE movable ORDER BY seq, priv LOOP
    EXECUTE format('SET LOCAL ROLE %I', g.grantor);
    EXECUTE format('REVOKE %s ON SEQUENCE %s FROM pgdt_ingest', g.priv, g.seq);
    EXECUTE format('SET LOCAL ROLE %I', me);
  END LOOP;
END $$;

-- 4. the marker the probes' gate reads
COMMENT ON SEQUENCE lab_data.run_registration_reg_id_seq IS
  'The id of the retired run registration (decision 0082 point 2): migrate_202612242114 revoked pgdt_ingest''s USAGE on it and on every sequence its inserts do not draw from (#2058).';

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(c.oid::regclass::text, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE c.relkind = 'S' AND n.nspname IN ('canonical', 'lab_data', 'public_data', 'metadata', 'raw_data', 'validation')
     AND c.oid NOT IN (SELECT oid FROM m202612242114_keep)
     AND c.oid NOT IN (SELECT oid FROM m202612242114_revoke WHERE NOT movable)
     AND CASE WHEN c.relkind = 'S' THEN has_sequence_privilege('pgdt_ingest', c.oid, 'USAGE') OR has_sequence_privilege('pgdt_ingest', c.oid, 'UPDATE') END;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242114: pgdt_ingest can still use or set sequences none of its inserts draws from: %', bad;
  END IF;
  SELECT string_agg(b.rel || ' ' || b.priv, ', ') INTO bad
    FROM (SELECT * FROM m202612242114_before EXCEPT SELECT * FROM m202612242114_held) b;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242114: pgdt_ingest lost a privilege outside the revoke set: %', bad;
  END IF;
  SELECT string_agg(a.rel || ' ' || a.priv, ', ') INTO bad
    FROM (SELECT * FROM m202612242114_held EXCEPT SELECT * FROM m202612242114_before) a;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242114: pgdt_ingest gained a privilege: %', bad;
  END IF;
END $$;

-- 6. the closing message, for the operator: what was revoked (the reversal's list) and what is left for the superuser's logged route
DO $$
BEGIN
  RAISE NOTICE 'migrate_202612242114: revoked from pgdt_ingest: %',
    coalesce((SELECT string_agg(format('%s on %s (granted by %s)', priv, seq, grantor), '; ' ORDER BY seq, priv) FROM m202612242114_revoke WHERE movable), 'none');
  RAISE NOTICE 'migrate_202612242114: left on pgdt_ingest, granted by a role % may not act as: %. The superuser revokes each, from pgdt_ingest, through the logged route (DT_DB_SUPERUSER=1).',
    current_user, coalesce((SELECT string_agg(format('%s on %s (granted by %s)', priv, seq, grantor), '; ' ORDER BY seq, priv) FROM m202612242114_revoke WHERE NOT movable), 'none');
END $$;

-- 7. the temporary objects, gone with the file
DROP VIEW m202612242114_held;
DROP TABLE m202612242114_before, m202612242114_revoke, m202612242114_keep;
