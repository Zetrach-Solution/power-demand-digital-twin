-- migrate_202612242200: the two tables of MLIT's location reference information, public_data.isj_chomoku and public_data.isj_city, made by a
-- migration, with the grants public_data.fit_setsubi_pv's loader role holds on that table (#2075, epic #1397)
--
-- Why. The script that built them by hand, deleted with this change, dropped and created both tables when it was imported, so no migration made them and a target built from
-- migrations had no geocoder for dt/foundation/build_pv_com_mesh.py. dt/ingest/isj_location_reference.py now loads them in pgdt_load_fit_facilities
-- (task isj) through dlt, as the ingestion pilot (migrate_202612152330) and migrate_202612161200's loader do: each table is replaced by dlt's
-- insert-from-staging under a frozen schema contract, and each row carries the edition it was loaded from in its column `edition`.
--
-- What it does: CREATE TABLE IF NOT EXISTS for both, with the columns and keys the script created, the column `edition` and dlt's two row columns
-- `_dlt_load_id` and `_dlt_id`; on the warehouse of record they exist and keep their rows, and gain the three by ADD COLUMN IF NOT EXISTS, empty
-- until the loader's first load (so nullable: dlt fills them on every row it writes). dlt's own tables (public_data._dlt_loads, _dlt_version,
-- _dlt_pipeline_state and staging._dlt_version) came with migrate_202612152330 and are shared; this file only reads that they are there. Each gets an English
-- comment, which the loader never changes. The edition is a column, not the comment: COMMENT ON TABLE needs the table's owner, and the loader
-- holds only the grants below, so it loads whoever owns the tables (pgdt_migrator on a target built from migrations). The grants are those of
-- public_data.fit_setsubi_pv, copied and not widened:
--   pgdt_ingest   SELECT, INSERT, UPDATE, DELETE, TRUNCATE   (migrate_018 section 5 to pgdt_platform, moved to the layer role by migrate_078)
--   pgdt_read     SELECT                                     (migrate_072 to pgdt_ci_ro, moved to the layer role by migrate_082)
-- pgdt_platform, the loaders' login, uses pgdt_ingest's through its inheriting membership (migrate_078).
-- dlt's staging copies, staging.isj_chomoku and staging.isj_city: the columns dlt writes and no constraint, emptied by dlt before each load.
-- pgdt_ingest gets SELECT, INSERT and TRUNCATE on them, what dlt runs, as migrate_202612161200's staging copies have; each is catalogued with
-- usage source (dbt never reads it, so C43 leaves it out).
-- No row, other column, other table, view or role changes.
--
-- Needs 078 and 082 (the layer roles), dlt's tables (migrate_202612152330), the right to create in staging and, where the two tables exist, the handover: the running role acts for
-- their owner, else it stops at its preconditions. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612242200_isj_location_reference_before.sql.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612242200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the layer roles, and the right to alter and grant on a table that exists
DO $$
DECLARE
  t text;
  missing text;
BEGIN
  IF to_regrole('pgdt_ingest') IS NULL OR to_regrole('pgdt_read') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: the layer roles pgdt_ingest and pgdt_read must exist (migrate_078)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: dlt''s tables % are missing (migrate_202612152330)', missing;
  END IF;
  IF NOT has_schema_privilege(current_user, 'staging', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_202612242200: the running role % cannot create in staging', current_user;
  END IF;
  IF to_regclass('staging.isj_chomoku') IS NOT NULL OR to_regclass('staging.isj_city') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: a staging copy staging.isj_chomoku or staging.isj_city exists already';
  END IF;
  FOREACH t IN ARRAY ARRAY['public_data.isj_chomoku', 'public_data.isj_city'] LOOP
    IF to_regclass(t) IS NOT NULL
       AND NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = to_regclass(t)), 'USAGE') THEN
      RAISE EXCEPTION 'migrate_202612242200: the running role % does not act for the owner of %, so it cannot alter or grant on it', current_user, t;
    END IF;
  END LOOP;
END $$;

-- 2. the tables, as the script made them
CREATE TABLE IF NOT EXISTS public_data.isj_chomoku (pref text, city text, oaza text, lat double precision, lon double precision, n int, edition text, _dlt_load_id text, _dlt_id text, PRIMARY KEY (pref, city, oaza));
CREATE TABLE IF NOT EXISTS public_data.isj_city (pref text, city text, lat double precision, lon double precision, n int, edition text, _dlt_load_id text, _dlt_id text, PRIMARY KEY (pref, city));
ALTER TABLE public_data.isj_chomoku ADD COLUMN IF NOT EXISTS edition text;
ALTER TABLE public_data.isj_city ADD COLUMN IF NOT EXISTS edition text;
ALTER TABLE public_data.isj_chomoku ADD COLUMN IF NOT EXISTS _dlt_load_id text, ADD COLUMN IF NOT EXISTS _dlt_id text;
ALTER TABLE public_data.isj_city ADD COLUMN IF NOT EXISTS _dlt_load_id text, ADD COLUMN IF NOT EXISTS _dlt_id text;

COMMENT ON TABLE public_data.isj_chomoku IS
 'MLIT location reference information: one representative point per chome or oaza, the mean of its block points. Made by migrate_202612242200; loaded by dt/ingest/isj_location_reference.py --load.';
COMMENT ON TABLE public_data.isj_city IS
 'MLIT location reference information: one representative point per municipality, the mean of its block points (the geocoder''s fallback). Made by migrate_202612242200; loaded by dt/ingest/isj_location_reference.py --load.';
COMMENT ON COLUMN public_data.isj_chomoku.edition IS 'The location reference edition the row was loaded from (<yy>.0a); empty for a row loaded before migrate_202612242200.';
COMMENT ON COLUMN public_data.isj_city.edition IS 'The location reference edition the row was loaded from (<yy>.0a); empty for a row loaded before migrate_202612242200.';

COMMENT ON COLUMN public_data.isj_chomoku._dlt_load_id IS 'The dlt load that wrote the row (public_data._dlt_loads.load_id).';
COMMENT ON COLUMN public_data.isj_city._dlt_load_id IS 'The dlt load that wrote the row (public_data._dlt_loads.load_id).';
COMMENT ON COLUMN public_data.isj_chomoku._dlt_id IS 'dlt''s id of the row.';
COMMENT ON COLUMN public_data.isj_city._dlt_id IS 'dlt''s id of the row.';

-- dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.isj_chomoku (pref text, city text, oaza text, lat double precision, lon double precision, n int, edition text, _dlt_load_id text, _dlt_id text);
CREATE TABLE staging.isj_city (pref text, city text, lat double precision, lon double precision, n int, edition text, _dlt_load_id text, _dlt_id text);
COMMENT ON TABLE staging.isj_chomoku IS 'dlt''s staging copy of public_data.isj_chomoku (insert-from-staging, dt/ingest/isj_location_reference.py). dbt never reads it.';
COMMENT ON TABLE staging.isj_city IS 'dlt''s staging copy of public_data.isj_city (insert-from-staging, dt/ingest/isj_location_reference.py). dbt never reads it.';

-- 3. the grants of public_data.fit_setsubi_pv, and on the staging copies what the loader runs (every other grant stripped first)
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON public_data.isj_chomoku, public_data.isj_city TO pgdt_ingest;
GRANT SELECT ON public_data.isj_chomoku, public_data.isj_city TO pgdt_read;
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOR v IN SELECT unnest(ARRAY['staging.isj_chomoku', 'staging.isj_city'])::regclass LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner) LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON staging.isj_chomoku, staging.isj_city TO pgdt_ingest;

-- 4. the staging copies' catalogue rows
INSERT INTO metadata.table_catalog (schema_name, table_name, usage, description, source, sensitivity, owner)
VALUES ('staging', 'isj_chomoku', 'source', 'The staging copy of public_data.isj_chomoku. dbt never reads it.', 'migrate_202612242200', 'public', 'platform'),
       ('staging', 'isj_city', 'source', 'The staging copy of public_data.isj_city. dbt never reads it.', 'migrate_202612242200', 'public', 'platform')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(t || ' ' || r || ':' || p, ', ') INTO bad
    FROM unnest(ARRAY['public_data.isj_chomoku', 'public_data.isj_city']) t,
         (VALUES ('pgdt_ingest', 'SELECT'), ('pgdt_ingest', 'INSERT'), ('pgdt_ingest', 'UPDATE'), ('pgdt_ingest', 'DELETE'),
                 ('pgdt_ingest', 'TRUNCATE'), ('pgdt_read', 'SELECT')) g(r, p)
   WHERE NOT has_table_privilege(r, t, p);
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: a grant is missing: %', bad;
  END IF;
  -- dlt adds no column under its frozen contract, so both tables and both staging copies hold the text columns it writes
  SELECT string_agg(s || '.' || t || '.' || col, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s, unnest(ARRAY['isj_chomoku', 'isj_city']) t, unnest(ARRAY['edition', '_dlt_load_id', '_dlt_id']) col
   WHERE NOT EXISTS (SELECT 1 FROM information_schema.columns c
                      WHERE c.table_schema = s AND c.table_name = t AND c.column_name = col AND c.data_type = 'text');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: no text column %', bad;
  END IF;
  -- each staging copy: exactly pgdt_ingest's SELECT, INSERT and TRUNCATE beside its owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid IN ('staging.isj_chomoku'::regclass, 'staging.isj_city'::regclass) AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: a grant on a staging copy is not one this migration makes: %', bad;
  END IF;
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name = 'staging' AND table_name IN ('isj_chomoku', 'isj_city') AND usage = 'source') <> 2 THEN
    RAISE EXCEPTION 'migrate_202612242200: the staging copies are not both catalogued with usage source';
  END IF;
END $$;
