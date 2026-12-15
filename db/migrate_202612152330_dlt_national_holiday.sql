-- migrate_202612152330: the relations dlt writes when it loads public_data.national_holiday, made here so the loader's role creates nothing (#1173, the ingestion pilot of decision 0059)
--
-- Why. dt/ingest/national_holidays.py --load now writes through dlt's postgres destination (dlt, decision 0059, concern `ingestion`): one resource,
-- write disposition replace by the strategy insert-from-staging, and a frozen schema contract. dlt writes its two row columns on every row, keeps its
-- own three tables beside the data, and lands the rows in a staging copy of the table before it empties the table and fills it from the copy. Under a
-- frozen contract dlt adds no table and no column of its own design to what it finds, but a relation that is missing it creates: so every relation the
-- load touches is created here, by the migration role, and the loader needs no CREATE anywhere. Its role keeps the CREATE on public_data that migrate_018
-- gave it (moved to pgdt_ingest by migrate_078); nothing in this load uses it.
--
-- Where the staging copy lives. dlt's staging dataset is the scratch schema `staging` (governance/policies/layering.yaml: intermediate tables, safe to
-- drop), named whole by the loader's staging_dataset_name_layout. A schema of its own is not possible here: pgdt_migrator holds no CREATE on the
-- database (db/flyway/handover_warehouse.sql), so no Flyway migration creates a schema, and staging is already handed over to it.
--
-- What it does:
--   public_data.national_holiday       two nullable text columns, _dlt_load_id (the dlt load that wrote the row) and _dlt_id (dlt's row id). The
--                                      table keeps its name, its other columns, their types, its CHECK and its grants: nothing here grants or
--                                      revokes on it.
--   public_data._dlt_loads             dlt's record of each completed load (load_id, its schema, status 0)
--   public_data._dlt_version           dlt's stored schema, one row per version
--   public_data._dlt_pipeline_state    dlt's pipeline state, which it restores from here on each run (the loader keeps no local state)
--   staging.national_holiday           the staging copy: the columns dlt writes, no constraint; emptied by dlt before each load
--   staging._dlt_version               dlt's stored schema for the staging dataset
--   Each is revoked from PUBLIC and from every role the schema's default privileges hand it to, and catalogued in metadata.table_catalog (sensitivity public). The two of staging are catalogued with usage `source`:
--   the rows as dlt lands them, which dbt never reads (dbt/grants.yml gives dbt nothing in staging, migrate_052), so the declared-table contract
--   (C43) leaves them out by its own rule. The three of public_data are declared as dbt sources instead (dbt/models/sources_inputs.yml, source
--   dlt_state), and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612152330").
--
-- Grants, to the layer roles (decision 0065), what dlt runs and nothing more:
--   pgdt_ingest     SELECT, INSERT on the three tables of public_data and on staging._dlt_version (dlt reads its state and schema back, and appends);
--                   SELECT, INSERT, TRUNCATE on staging.national_holiday (dlt empties the copy, fills it, and the copy is read into the table).
--                   No UPDATE, no DELETE. pgdt_platform, the loader's login, uses them through its inheriting membership (migrate_078).
--   pgdt_transform  SELECT on the three tables of public_data.
-- dlt's copy into public_data.national_holiday empties the table with TRUNCATE and fills it with INSERT ... SELECT, in one statement batch. This file
-- grants nothing on that table: pgdt_ingest must already hold SELECT, INSERT and TRUNCATE on it, and the file refuses to run if it does not (a grant of
-- TRUNCATE there widens the role, and needs the project lead's recorded approval in a migration of its own).
--
-- Needs 042 (the table), 078 (pgdt_ingest), 079 (pgdt_transform) and the handover (pgdt_migrator owns public_data, staging, metadata and their tables).
-- It stops at its first statements if a role, the table, the right to alter it or to create in the two schemas is missing, if pgdt_ingest lacks SELECT,
-- INSERT or TRUNCATE on the table, or if a relation it creates already exists. It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064). Ends with assertions: the five relations and the two columns are there; each of the five is granted exactly as above
-- and to no one else but its owner (PUBLIC included); the login pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login
-- role holds a direct grant on them; and pgdt_platform holds SELECT, INSERT and TRUNCATE on public_data.national_holiday.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612152330_dlt_national_holiday_before.sql (DROP TABLE of the five, the two columns dropped, the five catalogue rows deleted)
-- and Flyway's history row for 202612152330; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612152330 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles, the table and the right to alter it, the right to create in the two schemas, and none of the new relations yet
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  IF to_regclass('public_data.national_holiday') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: public_data.national_holiday does not exist (migrate_042)';
  END IF;
  IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'public_data.national_holiday'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612152330: the running role % does not act for the owner of public_data.national_holiday, so it cannot add its columns', current_user;
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612152330: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  -- dlt's copy from staging empties the table with TRUNCATE and fills it with INSERT ... SELECT; the loader then counts its rows
  SELECT string_agg(p, ', ') INTO missing FROM unnest(ARRAY['SELECT', 'INSERT', 'TRUNCATE']) p
   WHERE NOT has_table_privilege('pgdt_ingest', 'public_data.national_holiday', p);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_ingest does not hold % on public_data.national_holiday, which dlt''s copy from staging runs; this file grants nothing there (a grant needs the project lead''s approval)', missing;
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging.national_holiday',
                      'staging._dlt_version']) t
   WHERE to_regclass(t) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: these relations exist already (a load that created them itself?): %', missing;
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns
              WHERE table_schema = 'public_data' AND table_name = 'national_holiday' AND column_name IN ('_dlt_load_id', '_dlt_id')) THEN
    RAISE EXCEPTION 'migrate_202612152330: public_data.national_holiday already has a column _dlt_load_id or _dlt_id';
  END IF;
END $$;

-- 2. the two row columns on the table, nullable: the rows loaded before dlt have neither
ALTER TABLE public_data.national_holiday ADD COLUMN _dlt_load_id text, ADD COLUMN _dlt_id text;
COMMENT ON COLUMN public_data.national_holiday._dlt_load_id IS 'The dlt load that wrote the row (public_data._dlt_loads.load_id); null on rows loaded before dlt. migrate_202612152330.';
COMMENT ON COLUMN public_data.national_holiday._dlt_id IS 'dlt''s id of the row; null on rows loaded before dlt. migrate_202612152330.';

-- 3. dlt's three tables beside the data, with the columns dlt writes
CREATE TABLE public_data._dlt_loads (
  load_id             text        NOT NULL,
  schema_name         text,
  status              bigint      NOT NULL,
  inserted_at         timestamptz NOT NULL,
  schema_version_hash text
);
CREATE TABLE public_data._dlt_version (
  version        bigint      NOT NULL,
  engine_version bigint      NOT NULL,
  inserted_at    timestamptz NOT NULL,
  schema_name    text        NOT NULL,
  version_hash   text        NOT NULL,
  schema         text        NOT NULL
);
CREATE TABLE public_data._dlt_pipeline_state (
  version        bigint      NOT NULL,
  engine_version bigint      NOT NULL,
  pipeline_name  text        NOT NULL,
  state          text        NOT NULL,
  created_at     timestamptz NOT NULL,
  version_hash   text,
  _dlt_load_id   text        NOT NULL,
  _dlt_id        text
);
COMMENT ON TABLE public_data._dlt_loads IS 'dlt''s record of each completed load into public_data (decision 0059; dt/ingest/national_holidays.py). Written by dlt only. migrate_202612152330.';
COMMENT ON TABLE public_data._dlt_version IS 'dlt''s stored schema for public_data, one row per version (decision 0059; dt/ingest/national_holidays.py). Written by dlt only. migrate_202612152330.';
COMMENT ON TABLE public_data._dlt_pipeline_state IS 'dlt''s pipeline state, restored from here on each run (decision 0059; dt/ingest/national_holidays.py). Written by dlt only. migrate_202612152330.';

-- 4. the staging copy and its stored schema, in the scratch schema
CREATE TABLE staging.national_holiday (
  holiday_date  date,
  name_ja       text,
  kind          text,
  source_id     text,
  source_sha256 text,
  load_batch_id bigint,
  _dlt_load_id  text,
  _dlt_id       text
);
CREATE TABLE staging._dlt_version (
  version        bigint      NOT NULL,
  engine_version bigint      NOT NULL,
  inserted_at    timestamptz NOT NULL,
  schema_name    text        NOT NULL,
  version_hash   text        NOT NULL,
  schema         text        NOT NULL
);
COMMENT ON TABLE staging.national_holiday IS 'dlt''s staging copy of public_data.national_holiday: the rows land here, then the table is emptied and filled from here in one batch (insert-from-staging). Emptied by dlt before each load. migrate_202612152330.';
COMMENT ON TABLE staging._dlt_version IS 'dlt''s stored schema for its staging dataset (dt/ingest/national_holidays.py). Written by dlt only. migrate_202612152330.';

-- 5. the grants: what dlt runs, to the layer roles. The schemas' default privileges (pg_default_acl, for relations pgdt_migrator or postgres create) may
--    hand a new table to more roles than these may reach: every grant but the owner's is stripped first, so the grants below are the whole list.
REVOKE ALL ON public_data._dlt_loads, public_data._dlt_version, public_data._dlt_pipeline_state, staging.national_holiday, staging._dlt_version FROM PUBLIC;
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOREACH v IN ARRAY ARRAY['public_data._dlt_loads'::regclass, 'public_data._dlt_version'::regclass, 'public_data._dlt_pipeline_state'::regclass,
                           'staging.national_holiday'::regclass, 'staging._dlt_version'::regclass] LOOP
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT ON public_data._dlt_loads, public_data._dlt_version, public_data._dlt_pipeline_state, staging._dlt_version TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.national_holiday TO pgdt_ingest;
GRANT SELECT ON public_data._dlt_loads, public_data._dlt_version, public_data._dlt_pipeline_state TO pgdt_transform;

-- 6. the catalogue rows
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, owner, usage) VALUES
  ('public_data', '_dlt_loads', 'dlt''s record of each completed load into public_data (decision 0059). Written by dlt only.', 'migrate_202612152330', 'public', 'platform', NULL),
  ('public_data', '_dlt_version', 'dlt''s stored schema for public_data (decision 0059). Written by dlt only.', 'migrate_202612152330', 'public', 'platform', NULL),
  ('public_data', '_dlt_pipeline_state', 'dlt''s pipeline state (decision 0059). Written by dlt only.', 'migrate_202612152330', 'public', 'platform', NULL),
  ('staging', 'national_holiday', 'dlt''s staging copy of public_data.national_holiday: the rows as dlt lands them. dbt never reads it.', 'migrate_202612152330', 'public', 'platform', 'source'),
  ('staging', '_dlt_version', 'dlt''s stored schema for its staging dataset. dbt never reads it.', 'migrate_202612152330', 'public', 'platform', 'source')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 7. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the five relations and the two columns
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging.national_holiday',
                      'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: these relations were not created: %', bad;
  END IF;
  IF (SELECT count(*) FROM information_schema.columns
       WHERE table_schema = 'public_data' AND table_name = 'national_holiday' AND column_name IN ('_dlt_load_id', '_dlt_id')
         AND data_type = 'text' AND is_nullable = 'YES') <> 2 THEN
    RAISE EXCEPTION 'migrate_202612152330: public_data.national_holiday does not have the two nullable text columns _dlt_load_id and _dlt_id';
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(v.t || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging.national_holiday',
                      'staging._dlt_version']) v(t), pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = v.t::regclass AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT'))
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND v.t = 'staging.national_holiday' AND a.privilege_type = 'TRUNCATE')
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND split_part(v.t, '.', 1) = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: a grant on a dlt relation is not one this migration makes: %', bad;
  END IF;
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE NOT (has_table_privilege('pgdt_ingest', t, 'SELECT') AND has_table_privilege('pgdt_ingest', t, 'INSERT'));
  IF bad IS NOT NULL OR NOT (has_table_privilege('pgdt_ingest', 'staging.national_holiday', 'SELECT')
                             AND has_table_privilege('pgdt_ingest', 'staging.national_holiday', 'INSERT')
                             AND has_table_privilege('pgdt_ingest', 'staging.national_holiday', 'TRUNCATE')) THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_ingest does not hold what dlt runs on: %', coalesce(bad, 'staging.national_holiday');
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete on the five
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging.national_holiday',
                      'staging._dlt_version']) t
   WHERE NOT (has_table_privilege('pgdt_platform', t, 'SELECT') AND has_table_privilege('pgdt_platform', t, 'INSERT'))
      OR has_table_privilege('pgdt_platform', t, 'UPDATE') OR has_table_privilege('pgdt_platform', t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_platform does not hold SELECT and INSERT, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- no login role holds a direct grant on the five: privileges live on the layer roles
  SELECT string_agg(v.t || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging.national_holiday',
                      'staging._dlt_version']) v(t), pg_class c, aclexplode(c.relacl) a, pg_roles r
   WHERE c.oid = v.t::regclass AND a.grantee <> c.relowner AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612152330: a login role holds a grant on a dlt relation directly: %', bad;
  END IF;

  -- the five catalogue rows
  IF (SELECT count(*) FROM metadata.table_catalog
       WHERE (schema_name, table_name) IN (('public_data', '_dlt_loads'), ('public_data', '_dlt_version'), ('public_data', '_dlt_pipeline_state'),
                                           ('staging', 'national_holiday'), ('staging', '_dlt_version'))) <> 5 THEN
    RAISE EXCEPTION 'migrate_202612152330: a catalogue row of the five relations is missing';
  END IF;

  -- the table dlt copies into: pgdt_ingest still holds what the copy runs, and the login inherits it
  IF NOT (has_table_privilege('pgdt_platform', 'public_data.national_holiday', 'SELECT')
          AND has_table_privilege('pgdt_platform', 'public_data.national_holiday', 'INSERT')
          AND has_table_privilege('pgdt_platform', 'public_data.national_holiday', 'TRUNCATE')) THEN
    RAISE EXCEPTION 'migrate_202612152330: pgdt_platform does not hold SELECT, INSERT and TRUNCATE on public_data.national_holiday';
  END IF;
END $$;
