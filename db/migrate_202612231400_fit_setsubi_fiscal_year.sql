-- migrate_202612231400: public_data.fit_setsubi_pv gets its fiscal year and its edition, one partition per year (#1684, epic #1397)
--
-- Why. ANRE's FIT per-facility certification list is revised in place and carries no year, and the table kept one row per facility with no
-- edition, so no year could be named for the commercial PV it feeds. dt/ingest/ingest_fit_setsubi_national.py now loads one fiscal year per run
-- from the held year-end edition (the first complete edition saved after the year closes), replacing that year's rows in one transaction: a
-- periodic snapshot of a slowly changing reference list.
--
-- What it does, on public_data.fit_setsubi_pv alone: adds fiscal_year int and edition date, both nullable (the rows stored today stay NULL until
-- the first load takes them over, which deletes fiscal_year IS NULL with its year); replaces the primary key on setsubi_id with
-- UNIQUE NULLS NOT DISTINCT (fiscal_year, setsubi_id), keeping setsubi_id NOT NULL; states the grain in the table comment. No row, other table,
-- view, grant or role changes.
--
-- Needs the table as the loader made it (setsubi_id its primary key, no fiscal_year or edition column) and the handover: pgdt_migrator acts for the
-- table's owner, else it stops at its preconditions and a person settles the owner first. It runs on the warehouse of record and nowhere else,
-- as Flyway's pgdt_migrator (decision 0064). Ends with the assertions that the row count is unchanged and the constraint exists.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: DELETE the rows of every year but one, then ALTER TABLE public_data.fit_setsubi_pv DROP CONSTRAINT fit_setsubi_pv_fiscal_year_setsubi_id_key, ADD PRIMARY KEY (setsubi_id), DROP COLUMN fiscal_year, DROP COLUMN edition; and Flyway's history row for 202612231400.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612231400 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the table as the loader made it, and the right to alter it
DO $$
BEGIN
  IF to_regclass('public_data.fit_setsubi_pv') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612231400: public_data.fit_setsubi_pv does not exist';
  END IF;
  IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'public_data.fit_setsubi_pv'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612231400: the running role % does not act for the owner of public_data.fit_setsubi_pv, so it cannot alter it', current_user;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public_data.fit_setsubi_pv'::regclass AND conname = 'fit_setsubi_pv_pkey' AND contype = 'p'
                 AND conkey = ARRAY[(SELECT attnum FROM pg_attribute WHERE attrelid = 'public_data.fit_setsubi_pv'::regclass AND attname = 'setsubi_id')]) THEN
    RAISE EXCEPTION 'migrate_202612231400: public_data.fit_setsubi_pv has no primary key fit_setsubi_pv_pkey on setsubi_id';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public_data.fit_setsubi_pv'::regclass AND attname IN ('fiscal_year', 'edition') AND NOT attisdropped) THEN
    RAISE EXCEPTION 'migrate_202612231400: public_data.fit_setsubi_pv already has a fiscal_year or an edition column';
  END IF;
END $$;

SELECT set_config('pgdt.fit_setsubi_rows', (SELECT count(*) FROM public_data.fit_setsubi_pv)::text, true);

-- 2. the columns, the key and the grain
ALTER TABLE public_data.fit_setsubi_pv
  ADD COLUMN fiscal_year int,
  ADD COLUMN edition date,
  DROP CONSTRAINT fit_setsubi_pv_pkey,
  ALTER COLUMN setsubi_id SET NOT NULL,
  ADD CONSTRAINT fit_setsubi_pv_fiscal_year_setsubi_id_key UNIQUE NULLS NOT DISTINCT (fiscal_year, setsubi_id);

COMMENT ON TABLE public_data.fit_setsubi_pv IS
 'FIT business-plan certifications (solar), one row per fiscal year and facility: fiscal_year N holds the year-end edition of the list (the first complete edition saved in FY N+1), its date in edition; NULL is the rows stored before the table had a year. Loaded by dt/ingest/ingest_fit_setsubi_national.py';

-- 3. the assertions
DO $$
BEGIN
  IF (SELECT count(*) FROM public_data.fit_setsubi_pv)::text IS DISTINCT FROM current_setting('pgdt.fit_setsubi_rows') THEN
    RAISE EXCEPTION 'migrate_202612231400: the row count of public_data.fit_setsubi_pv changed';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public_data.fit_setsubi_pv'::regclass AND conname = 'fit_setsubi_pv_fiscal_year_setsubi_id_key'
                 AND contype = 'u' AND pg_get_constraintdef(oid) = 'UNIQUE NULLS NOT DISTINCT (fiscal_year, setsubi_id)') THEN
    RAISE EXCEPTION 'migrate_202612231400: public_data.fit_setsubi_pv has no UNIQUE NULLS NOT DISTINCT (fiscal_year, setsubi_id)';
  END IF;
END $$;
