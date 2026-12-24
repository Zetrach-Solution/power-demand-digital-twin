-- migrate_202612242200: the two tables of MLIT's location reference information, public_data.isj_chomoku and public_data.isj_city, made by a
-- migration, with the grants public_data.fit_setsubi_pv's loader role holds on that table (#2075, epic #1397)
--
-- Why. dt/foundation/build_isj_chomoku.py dropped and created both tables when it was imported, so no migration made them and a target built from
-- migrations had no geocoder for dt/foundation/build_pv_com_mesh.py. dt/ingest/isj_location_reference.py now loads them in pgdt_load_fit_facilities
-- (task isj): it replaces both tables' rows in one transaction and sets each table's comment to name the edition it loaded.
--
-- What it does: CREATE TABLE IF NOT EXISTS for both, with the columns and keys the script created; on the warehouse of record they exist and keep
-- their rows. Each gets an English comment; the loader's next load replaces it with one that names the edition. The grants are those of
-- public_data.fit_setsubi_pv, copied and not widened:
--   pgdt_ingest   SELECT, INSERT, UPDATE, DELETE, TRUNCATE   (migrate_018 section 5 to pgdt_platform, moved to the layer role by migrate_078)
--   pgdt_read     SELECT                                     (migrate_072 to pgdt_ci_ro, moved to the layer role by migrate_082)
-- pgdt_platform, the loaders' login, uses pgdt_ingest's through its inheriting membership (migrate_078). No row, other table, view or role changes.
--
-- Needs 078 and 082 (the layer roles) and, where the tables exist, the handover: the running role acts for their owner, else it stops at its
-- preconditions. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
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

-- 1. the preconditions: the layer roles, and the right to grant on a table that exists
DO $$
DECLARE
  t text;
BEGIN
  IF to_regrole('pgdt_ingest') IS NULL OR to_regrole('pgdt_read') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612242200: the layer roles pgdt_ingest and pgdt_read must exist (migrate_078)';
  END IF;
  FOREACH t IN ARRAY ARRAY['public_data.isj_chomoku', 'public_data.isj_city'] LOOP
    IF to_regclass(t) IS NOT NULL
       AND NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = to_regclass(t)), 'USAGE') THEN
      RAISE EXCEPTION 'migrate_202612242200: the running role % does not act for the owner of %, so it cannot grant on it', current_user, t;
    END IF;
  END LOOP;
END $$;

-- 2. the tables, as the script made them
CREATE TABLE IF NOT EXISTS public_data.isj_chomoku (pref text, city text, oaza text, lat double precision, lon double precision, n int, PRIMARY KEY (pref, city, oaza));
CREATE TABLE IF NOT EXISTS public_data.isj_city (pref text, city text, lat double precision, lon double precision, n int, PRIMARY KEY (pref, city));

COMMENT ON TABLE public_data.isj_chomoku IS
 'MLIT location reference information: one representative point per chome or oaza, the mean of its block points. Made by migrate_202612242200; dt/ingest/isj_location_reference.py --load names the edition here.';
COMMENT ON TABLE public_data.isj_city IS
 'MLIT location reference information: one representative point per municipality, the mean of its block points (the geocoder''s fallback). Made by migrate_202612242200; dt/ingest/isj_location_reference.py --load names the edition here.';

-- 3. the grants of public_data.fit_setsubi_pv
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON public_data.isj_chomoku, public_data.isj_city TO pgdt_ingest;
GRANT SELECT ON public_data.isj_chomoku, public_data.isj_city TO pgdt_read;

-- 4. the assertions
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
END $$;
