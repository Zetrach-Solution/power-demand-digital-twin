-- migrate_202612242300: the layer role pgdt_transform may read public_data.jepx_spot, JEPX's day-ahead spot prices, so dbt tests the source and
-- watches its freshness, and the publication extract area_price_input reads it as pgdt_ops_ro (#2082)
--
-- Written from dbt/grants.yml (the key select_by_migration, "202612242300"); tests/unit/test_migrate_202612242300.py fails if the two disagree.
--
-- Why. pgdt_load_jepx loads each fiscal year's spot summary into public_data.jepx_spot (migrate_076), and dbt declared the table for the catalogue
-- alone, holding no grant on it. pgdt_pub's pub.area_price serves the prices of the build's fiscal year (db/pub/migrate_pub_202612242301): its
-- extract, db/pub/area_price_input.sql, runs as the read layer's login pgdt_ops_ro, and the source's tests and freshness run as dbt's role.
--
-- What it does: GRANT SELECT ON public_data.jepx_spot TO pgdt_transform, the layer role both dbt logins join (decision 0065, migrate_079), and no
-- other role. pgdt_read holds SELECT on every relation of public_data (migrate_072); where it lacks this one, the file grants it, as
-- migrate_202612181620 did for the other extracts. The relation the new extract reads is declared in m202612242300_extract_read below, beside
-- migrate_202612181620's m202612181620_extract_read. No login role is granted a privilege, no membership changes, no table, row or catalogue row is
-- written.
--
-- Needs 076 (the table), 079 (pgdt_transform), 030 (USAGE on public_data for dbt's role), 072 (pgdt_read) and the handover (pgdt_migrator owns
-- public_data and its tables, db/flyway/handover_warehouse.sql). It stops at its first statements if a role or the table is missing, a layer role has
-- no USAGE on public_data, the running role cannot grant SELECT on the table, or pgdt_transform already reads it. It runs on the warehouse of record
-- and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: pgdt_transform's one privilege on the table is SELECT, neither
-- dbt login holds a privilege of its own on it, both read it through the layer role, and pgdt_ops_ro reads it through pgdt_read.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: REVOKE SELECT ON public_data.jepx_spot FROM pgdt_transform; the grant to pgdt_read if the closing NOTICE named one, and Flyway's history
-- row for 202612242300 (db/rollback/202612242300_jepx_spot_read_before.sql). Revert the source's tests and freshness and the pgdt_pub build first.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242300 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. what the file declares: the relation the new extract reads, with the extract that reads it
CREATE TEMP VIEW m202612242300_extract_read (rel, extracts) AS VALUES
  ('public_data.jepx_spot', 'area_price_input');

-- 2. the preconditions
DO $$
BEGIN
  IF to_regrole('pgdt_transform') IS NULL OR to_regrole('pgdt_read') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: the role pgdt_transform (migrate_079) or pgdt_read (migrate_072) does not exist';
  END IF;
  IF to_regclass('public_data.jepx_spot') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: public_data.jepx_spot does not exist (migrate_076)';
  END IF;
  IF NOT has_schema_privilege('pgdt_transform', 'public_data', 'USAGE') OR NOT has_schema_privilege('pgdt_read', 'public_data', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_transform or pgdt_read has no USAGE on public_data (migrate_030, migrate_072)';
  END IF;
  IF NOT has_table_privilege(current_user, 'public_data.jepx_spot', 'SELECT WITH GRANT OPTION') THEN
    RAISE EXCEPTION 'migrate_202612242300: the running role % cannot grant SELECT on public_data.jepx_spot', current_user;
  END IF;
  IF has_table_privilege('pgdt_transform', 'public_data.jepx_spot', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_transform reads public_data.jepx_spot already';
  END IF;
END $$;

-- the extract relation pgdt_read lacks, which this file grants it
CREATE TEMP TABLE m202612242300_missing AS
SELECT d.rel, d.extracts FROM m202612242300_extract_read d WHERE NOT has_table_privilege('pgdt_read', to_regclass(d.rel), 'SELECT');

-- 3. the grants: dbt's layer role, and pgdt_read where it lacks the extract's relation
GRANT SELECT ON public_data.jepx_spot TO pgdt_transform;

DO $$
DECLARE
  m record;
BEGIN
  FOR m IN SELECT rel FROM m202612242300_missing ORDER BY rel LOOP
    EXECUTE format('GRANT SELECT ON TABLE %s TO pgdt_read', m.rel);
  END LOOP;
END $$;

-- 4. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'public_data.jepx_spot'::regclass AND a.grantee = to_regrole('pgdt_transform') AND a.privilege_type <> 'SELECT';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_transform holds more than SELECT on public_data.jepx_spot: %', bad;
  END IF;
  IF NOT has_table_privilege('pgdt_transform', 'public_data.jepx_spot', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_transform cannot read public_data.jepx_spot';
  END IF;

  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r
   WHERE to_regrole(r) IS NOT NULL
     AND EXISTS (SELECT 1 FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = 'public_data.jepx_spot'::regclass AND a.grantee = to_regrole(r));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: a dbt login holds a privilege of its own on public_data.jepx_spot: %', bad;
  END IF;
  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['dbt_runner', 'dbt_dev_runner']) r
   WHERE to_regrole(r) IS NOT NULL AND NOT has_table_privilege(r, 'public_data.jepx_spot', 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: a dbt login cannot read public_data.jepx_spot through pgdt_transform: %', bad;
  END IF;

  SELECT string_agg(rel, ', ') INTO bad FROM m202612242300_extract_read WHERE NOT has_table_privilege('pgdt_read', to_regclass(rel), 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_read cannot read what the extract reads: %', bad;
  END IF;
  IF to_regrole('pgdt_ops_ro') IS NOT NULL AND EXISTS (SELECT 1 FROM m202612242300_extract_read WHERE NOT has_table_privilege('pgdt_ops_ro', to_regclass(rel), 'SELECT')) THEN
    RAISE EXCEPTION 'migrate_202612242300: pgdt_ops_ro cannot read what the extract reads through pgdt_read';
  END IF;
END $$;

-- 5. the closing message, for the operator: the SELECT grant this file gave pgdt_read, if any
DO $$
DECLARE
  msg text;
BEGIN
  SELECT string_agg(format('%s (%s)', rel, extracts), '; ' ORDER BY rel) INTO msg FROM m202612242300_missing;
  RAISE NOTICE 'migrate_202612242300: SELECT granted to pgdt_read on: %', coalesce(msg, 'nothing; it read the extract relation');
END $$;

DROP TABLE m202612242300_missing;
DROP VIEW m202612242300_extract_read;
