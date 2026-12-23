-- migrate_pub_202612241500: the hourly series' length follows the calendar, not FY2024 (#1914, parent #1397)
--
-- Hand-written. migrate_pub_002 held every hourly series of the read models to 8,760 hours through six column CHECK constraints, so a build of a
-- fiscal year that holds 29 February (FY2027: 8,784 hours) would be refused at the load. #1905 made the hours of a fiscal year come from the calendar
-- in Python (dt/core/fiscal_calendar.py) and in dbt (the macro fiscal_year_hours); this file does the same in the publication database.
--
-- What it does: drops the six constraints PostgreSQL named for migrate_pub_002's inline checks and adds one named constraint per column in their place.
--   pub.station_series                (net, gross, pv)  station_series_net_check, _gross_check, _pv_check   ->  station_series_net_hours, _gross_hours, _pv_hours
--   pub.area_series                   (net_mw)          area_series_net_mw_check                            ->  area_series_net_mw_hours
--   pub.station_rank                  (rank)            station_rank_rank_check                             ->  station_rank_rank_hours
--   pub_internal.station_rank_strict  (rank)            station_rank_strict_rank_check                      ->  station_rank_strict_rank_hours
-- Why a set of two lengths and not the row's own year: none of the four tables carries a fiscal year, and neither does the build record its run_id keys
-- (metadata.build_info); a CHECK constraint reads its own row alone. An April-to-March year holds 365 or 366 days, so a float16 or smallint series of one
-- fiscal year is 2 bytes x 24 hours x 365 or 366 days long, and the check admits exactly those two. Which of the two a run's year has is the build's
-- to hold (the stop tests of tests/pub_build/ hold every series to 2 x fiscal_year_hours(pub_target.fiscal_year) bytes).
-- The new constraints are added valid: Flyway's one transaction holds the ACCESS EXCLUSIVE lock of ADD CONSTRAINT until the commit anyway, so NOT VALID
-- then VALIDATE CONSTRAINT would shorten no lock (db/squawk.toml excludes constraint-missing-not-valid for that reason). length() of a bytea reads the
-- stored size without un-compressing or fetching the out-of-line value, so the validation does not read the series.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which alters the tables as pub_owner, their owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version of both databases on main (outOfOrder = false).
-- No transaction control: Flyway runs it in one transaction with its history row. It runs once: a second run finds no constraint to drop and fails.
-- Reversal (before a build of a 366-day year is loaded): SET ROLE pub_owner;  for each table, DROP CONSTRAINT <table>_<column>_hours and
--   ADD CONSTRAINT <table>_<column>_check CHECK (length(<column>) = 8760 * 2);  RESET ROLE;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database and the four tables exist
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612241500 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF to_regclass('pub.station_series') IS NULL OR to_regclass('pub.area_series') IS NULL OR to_regclass('pub.station_rank') IS NULL
     OR to_regclass('pub_internal.station_rank_strict') IS NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612241500: a series table of migrate_pub_002 does not exist';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. each fixed-length check is replaced by the length of a fiscal year of 365 or 366 days
ALTER TABLE pub.station_series
  DROP CONSTRAINT station_series_net_check,
  DROP CONSTRAINT station_series_gross_check,
  DROP CONSTRAINT station_series_pv_check,
  ADD CONSTRAINT station_series_net_hours   CHECK (length(net)   IN (2 * 24 * 365, 2 * 24 * 366)),
  ADD CONSTRAINT station_series_gross_hours CHECK (length(gross) IN (2 * 24 * 365, 2 * 24 * 366)),
  ADD CONSTRAINT station_series_pv_hours    CHECK (length(pv)    IN (2 * 24 * 365, 2 * 24 * 366));

ALTER TABLE pub.area_series
  DROP CONSTRAINT area_series_net_mw_check,
  ADD CONSTRAINT area_series_net_mw_hours CHECK (length(net_mw) IN (2 * 24 * 365, 2 * 24 * 366));

ALTER TABLE pub.station_rank
  DROP CONSTRAINT station_rank_rank_check,
  ADD CONSTRAINT station_rank_rank_hours CHECK (length(rank) IN (2 * 24 * 365, 2 * 24 * 366));

ALTER TABLE pub_internal.station_rank_strict
  DROP CONSTRAINT station_rank_strict_rank_check,
  ADD CONSTRAINT station_rank_strict_rank_hours CHECK (length(rank) IN (2 * 24 * 365, 2 * 24 * 366));

RESET ROLE;

-- 2. closing assertions: the six checks are read back, valid, and no check of the four tables still names 8760
DO $$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(w.t || '.' || w.c, ',') INTO bad FROM (VALUES
      ('pub.station_series', 'station_series_net_hours'), ('pub.station_series', 'station_series_gross_hours'),
      ('pub.station_series', 'station_series_pv_hours'), ('pub.area_series', 'area_series_net_mw_hours'),
      ('pub.station_rank', 'station_rank_rank_hours'), ('pub_internal.station_rank_strict', 'station_rank_strict_rank_hours')) AS w(t, c)
   WHERE NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = w.t::regclass AND k.conname = w.c AND k.contype = 'c' AND k.convalidated
                       AND pg_get_constraintdef(k.oid) LIKE '%24%365%24%366%');   -- PostgreSQL stores the expression unfolded
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612241500: a fiscal-year length check is missing or not valid (%)', bad;
  END IF;
  SELECT string_agg(k.conrelid::regclass || '.' || k.conname, ',') INTO bad
    FROM pg_constraint k
   WHERE k.conrelid IN ('pub.station_series'::regclass, 'pub.area_series'::regclass, 'pub.station_rank'::regclass, 'pub_internal.station_rank_strict'::regclass)
     AND k.contype = 'c' AND pg_get_constraintdef(k.oid) ~ '8760';
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_pub_202612241500: a check still holds a series to 8,760 hours (%)', bad;
  END IF;
END $$;
