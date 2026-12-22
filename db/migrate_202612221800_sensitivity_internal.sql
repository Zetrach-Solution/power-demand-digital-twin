-- migrate_202612221800: the catalogue's sensitivity class for the platform's own tables is called internal (#1502, epic #1320)
--
-- Why. The naming registry (docs/architecture/model.yaml, names, retired) retires the stored value of metadata.table_catalog.sensitivity that
-- named the class "the platform and its services only"; its target is internal. The rename is expand and contract: this file is the expand step.
-- The dbt declarations (dbt/models/sources.yml, sources_inputs.yml) say internal from the same change, so the generated catalogue and this table
-- agree once it is applied. migrate_pub_202612221801 does the same on pgdt_pub.
--
-- What it does, on metadata.table_catalog alone and its one row of metadata.column_catalog:
--   1. replaces the CHECK table_catalog_sensitivity_check (PostgreSQL's name for the column's CHECK of db/init/04_metadata_catalog.sql) with one
--      that accepts internal beside the three values it accepted: the retired value stays accepted for one release, since an older loader may
--      still write it. db/init/04_metadata_catalog.sql keeps the three values: init builds only an empty volume, and this file never runs there;
--   2. rewrites every row that holds the retired value to internal. Every internal row was a row of the retired value, since no row held internal
--      before this file, so the reverse UPDATE is exact;
--   3. rewrites, in English, the column_catalog row (metadata, column_catalog, sensitivity) that lists the classes, where that row exists.
-- No table, view, grant or role changes. The contract step, one release later, drops the retired value from this CHECK and from pgdt_pub's, and
-- deletes the registry row.
--
-- Needs 028 (metadata.table_catalog as the catalogue) and the handover (pgdt_migrator owns metadata and its tables). It stops at its first statements
-- if the CHECK is not there under its name, or already accepts internal. It runs on the warehouse of record and nowhere else, as Flyway's
-- pgdt_migrator (decision 0064). Ends with assertions: no row holds the retired value, and the CHECK accepts internal.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612221800_sensitivity_internal_before.sql (the rows back, the old CHECK, and Flyway's history row for 202612221800).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612221800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the CHECK is there under its name, and does not accept internal yet
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check' AND contype = 'c') THEN
    RAISE EXCEPTION 'migrate_202612221800: metadata.table_catalog has no CHECK named table_catalog_sensitivity_check';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check'
              AND pg_get_constraintdef(oid) LIKE '%''internal''%') THEN
    RAISE EXCEPTION 'migrate_202612221800: the sensitivity CHECK of metadata.table_catalog already accepts internal';
  END IF;
END $$;

-- 2. expand: the CHECK accepts internal beside the values it accepted
ALTER TABLE metadata.table_catalog
  DROP CONSTRAINT table_catalog_sensitivity_check,
  ADD CONSTRAINT table_catalog_sensitivity_check CHECK (sensitivity IN ('public','internal','lab','proprietary'));

-- 3. the rows
UPDATE metadata.table_catalog SET sensitivity = 'internal', updated_at = now() WHERE sensitivity = 'lab';

UPDATE metadata.column_catalog
   SET description = 'The data classification of the relation: who may see it.',
       notes = 'One of public (served to members), internal (the platform and its services only) or proprietary (kept in the vocabulary, though no schema holds it since #728).',
       updated_at = now()
 WHERE schema_name = 'metadata' AND table_name = 'column_catalog' AND column_name = 'sensitivity';

-- 4. the assertions
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE sensitivity = 'lab') THEN
    RAISE EXCEPTION 'migrate_202612221800: a row of metadata.table_catalog still holds the retired sensitivity value';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check'
                  AND pg_get_constraintdef(oid) LIKE '%''internal''%') THEN
    RAISE EXCEPTION 'migrate_202612221800: the sensitivity CHECK of metadata.table_catalog does not accept internal';
  END IF;
END $$;
