-- Reversal of migrate_202612242200: the grants it made on public_data.isj_chomoku and public_data.isj_city are revoked, the columns edition, _dlt_load_id
-- and _dlt_id it added to both are dropped, the two staging copies and their catalogue rows go (they hold nothing between loads), and Flyway's history row goes.
--
-- What it does: revokes from pgdt_ingest the writes the migration granted. SELECT stays with pgdt_ingest and pgdt_read: public_data's default
-- privileges gave the readers SELECT on the tables the script made, before the migration. The tables and their rows stay: on the warehouse of
-- record they were there before the migration, and dropping them would take the geocoder of dt/foundation/build_pv_com_mesh.py with them. On a
-- target the migration created them on, DROP TABLE public_data.isj_chomoku, public_data.isj_city after this file.
--
-- Order. Revert the loader's pull request first (dt/ingest/isj_location_reference.py and the tasks isj_land and isj of pgdt_load_fit_facilities).
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public_data.isj_chomoku, public_data.isj_city FROM pgdt_ingest;
ALTER TABLE public_data.isj_chomoku DROP COLUMN IF EXISTS edition, DROP COLUMN IF EXISTS _dlt_load_id, DROP COLUMN IF EXISTS _dlt_id;
ALTER TABLE public_data.isj_city DROP COLUMN IF EXISTS edition, DROP COLUMN IF EXISTS _dlt_load_id, DROP COLUMN IF EXISTS _dlt_id;
DROP TABLE staging.isj_chomoku, staging.isj_city;
DELETE FROM metadata.table_catalog
 WHERE source = 'migrate_202612242200' AND schema_name = 'staging' AND table_name IN ('isj_chomoku', 'isj_city');
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242200';
