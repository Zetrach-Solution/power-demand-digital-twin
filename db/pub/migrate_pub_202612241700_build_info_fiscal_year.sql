-- migrate_pub_202612241700: a build records its fiscal year in metadata.build_info (#1924, parent #1397)
--
-- Hand-written. The year a publication build is of was a constant of the code (dt/publish/hourly_export.py FISCAL_YEAR, and the dbt var
-- pub_target.fiscal_year); migrate_pub_202612241500 named it the build's to hold. From this version the export reads the year from its allowed runs and
-- writes it to its manifest, stg_pub__build_info reads it from there and pub_build_info writes it here; the API and the stop tests of
-- dbt/tests/pub_build/ read the served run's year from this column.
--
-- What it does: adds metadata.build_info.fiscal_year integer, sets it to 2024 on every row recorded before this version, and then makes it NOT NULL.
-- The evidence for 2024: every recorded build was exported by dt/publish/hourly_export.py, whose FISCAL_YEAR was 2024 from its first commit (d160c63e,
-- with HOURS = 8760) until #1924 removed it (`git log -S FISCAL_YEAR -- dt/publish/hourly_export.py` lists those two commits and b018beed, which kept 2024).
-- The refusal block checks it against the stored data: a recorded run whose pub.station_series holds a net series that is not 8,760 hours (2 x 8,760
-- bytes) stops the migration, naming the runs, and nothing is backfilled.
-- Grants: pub_build_w's SELECT and INSERT on metadata.build_info are table-level (migrate_pub_202612232330), so they cover the new column; the readers'
-- SELECT (grants.yml) is table-level too. No grant changes.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which alters the table as pub_owner, its owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row. It runs once: a second run finds the column and fails.
-- Reversal (before a build of another year is recorded): SET ROLE pub_owner;  ALTER TABLE metadata.build_info DROP COLUMN fiscal_year;  RESET ROLE;
--   then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the table has no year yet, and every recorded build's series is of 8,760 hours
DO $$
DECLARE
  bad text;
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612241700 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('metadata.build_info') IS NULL OR to_regclass('pub.station_series') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: metadata.build_info or pub.station_series does not exist';
  END IF;
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'metadata' AND table_name = 'build_info' AND column_name = 'fiscal_year') THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: metadata.build_info already has a fiscal_year column';
  END IF;
  SELECT string_agg(DISTINCT s.run_id, ',' ORDER BY s.run_id) INTO bad
    FROM pub.station_series s JOIN metadata.build_info b ON b.run_id = s.run_id
   WHERE length(s.net) <> 2 * 8760;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: recorded runs hold a net series that is not 8,760 hours, so the 2024 backfill would be false (%)', bad;
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. the column, the backfill of every recorded build, then NOT NULL
ALTER TABLE metadata.build_info ADD COLUMN fiscal_year integer;
UPDATE metadata.build_info SET fiscal_year = 2024;
ALTER TABLE metadata.build_info ALTER COLUMN fiscal_year SET NOT NULL;

RESET ROLE;

-- 2. closing assertions: the column is NOT NULL, every row reads 2024, and the build role may still select and insert it
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'metadata' AND table_name = 'build_info' AND column_name = 'fiscal_year'
                   AND data_type = 'integer' AND is_nullable = 'NO') THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: metadata.build_info.fiscal_year is missing, not an integer, or nullable';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.build_info WHERE fiscal_year IS DISTINCT FROM 2024) THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: a recorded build does not read 2024';
  END IF;
  IF NOT (has_column_privilege('pub_build_w', 'metadata.build_info', 'fiscal_year', 'SELECT')
          AND has_column_privilege('pub_build_w', 'metadata.build_info', 'fiscal_year', 'INSERT')) THEN
    RAISE EXCEPTION 'migrate_pub_202612241700: pub_build_w may not select or insert metadata.build_info.fiscal_year';
  END IF;
END $$;
