-- migrate_202612231800: public_data.pv_curtailment_fy2024 loses its year and becomes public_data.pv_curtailment, one table for every fiscal year (#1529, #1522, epic #1397)
--
-- Why. The utilities' PV output curtailment was held for FY2024 alone, in a table whose name carried the year, so a second year had nowhere to go.
-- dt/ingest/ingest_area_jukyu.py now loads one fiscal year per run into this table and public_data.occto_supply_demand, replacing that year's rows
-- of one area and nothing else (decision 0026: versions and years live in data, never in names).
--
-- What it does, on public_data.pv_curtailment_fy2024 alone: renames it to public_data.pv_curtailment, renames each of its indexes (and so the
-- constraint an index backs) whose name starts with the old table name, and states the grain in the table comment. Rows, columns, grants and
-- owner stay as they are, and the view canonical.v_pv_curtailment (migrate_202612151030) follows the table, since a view holds its table by oid.
--
-- Needs the table with the columns utility, ts, pv_actual_mw and pv_curtail_mw, no relation public_data.pv_curtailment yet, and the handover:
-- pgdt_migrator acts for the table's owner, else it stops at its preconditions and a person settles the owner first. It runs on the warehouse of
-- record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with the assertions that the row count is unchanged, the old name is
-- gone, and the view reads the renamed table.
--
-- No transaction control in this file: Flyway runs it in one transaction.
-- Reversal: ALTER TABLE public_data.pv_curtailment RENAME TO pv_curtailment_fy2024; the same for each renamed index; and Flyway's history row for 202612231800.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612231800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the table under its old name with its four columns, the new name free, and the right to alter it
DO $$
DECLARE
  missing text;
BEGIN
  IF to_regclass('public_data.pv_curtailment_fy2024') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612231800: public_data.pv_curtailment_fy2024 does not exist';
  END IF;
  IF to_regclass('public_data.pv_curtailment') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231800: public_data.pv_curtailment already exists';
  END IF;
  SELECT string_agg(c.col, ', ') INTO missing FROM unnest(ARRAY['utility', 'ts', 'pv_actual_mw', 'pv_curtail_mw']) c(col)
   WHERE NOT EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = to_regclass('public_data.pv_curtailment_fy2024') AND a.attname = c.col AND a.attnum > 0 AND NOT a.attisdropped);
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231800: public_data.pv_curtailment_fy2024 lacks the columns the loader writes: % missing', missing;
  END IF;
  IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'public_data.pv_curtailment_fy2024'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612231800: the running role % does not act for the owner of public_data.pv_curtailment_fy2024, so it cannot rename it', current_user;
  END IF;
END $$;

SELECT set_config('pgdt.pv_curtailment_rows', (SELECT count(*) FROM public_data.pv_curtailment_fy2024)::text, true);

-- 2. the name, the names of its indexes and the grain
ALTER TABLE public_data.pv_curtailment_fy2024 RENAME TO pv_curtailment;

DO $$
DECLARE
  ix text;
BEGIN
  FOR ix IN SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
             WHERE i.indrelid = 'public_data.pv_curtailment'::regclass AND starts_with(c.relname, 'pv_curtailment_fy2024')
  LOOP
    EXECUTE format('ALTER INDEX public_data.%I RENAME TO %I', ix, 'pv_curtailment' || substr(ix, length('pv_curtailment_fy2024') + 1));
  END LOOP;
END $$;

COMMENT ON TABLE public_data.pv_curtailment IS
 'Each utility''s PV output curtailment and PV output, half-hourly, from its area supply-and-demand file: one row per utility and interval start (ts, Japan time), every fiscal year in one table. Loaded one fiscal year and area per run by dt/ingest/ingest_area_jukyu.py. The engine reads pv_curtail_mw alone (decision 0006).';

-- 3. the assertions
DO $$
BEGIN
  IF (SELECT count(*) FROM public_data.pv_curtailment)::text IS DISTINCT FROM current_setting('pgdt.pv_curtailment_rows') THEN
    RAISE EXCEPTION 'migrate_202612231800: the row count of public_data.pv_curtailment changed';
  END IF;
  IF to_regclass('public_data.pv_curtailment_fy2024') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612231800: public_data.pv_curtailment_fy2024 still exists';
  END IF;
  IF to_regclass('canonical.v_pv_curtailment') IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM pg_rewrite r JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = r.oid
        WHERE r.ev_class = 'canonical.v_pv_curtailment'::regclass AND d.refobjid = 'public_data.pv_curtailment'::regclass) THEN
    RAISE EXCEPTION 'migrate_202612231800: canonical.v_pv_curtailment does not read public_data.pv_curtailment';
  END IF;
END $$;
