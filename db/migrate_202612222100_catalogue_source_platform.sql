-- migrate_202612222100: the catalogue's provenance word for the platform's own bookkeeping is platform (#1542, epic #1320)
--
-- Why. The naming registry (docs/architecture/model.yaml, names, retired) retires the two stored values of metadata.table_catalog.source that
-- name the platform itself as a relation's source, lab and laboratory; its target is platform, the owner word every migration-written catalogue row
-- already uses (migrate_033, 041, 202612221500, 202612221700). The rename is expand and contract: no CHECK holds the column, so there is nothing to
-- widen, and this file is the expand step. The dbt declarations (dbt/models/sources_inputs.yml) and db/init/04_metadata_catalog.sql say platform from
-- the same change, so the generated catalogue and this table agree once it is applied. pgdt_pub is untouched: its migrations write source as their
-- own file name.
--
-- What it does, on metadata.table_catalog and metadata.column_catalog alone: rewrites every row that holds either retired value to platform. No table,
-- view, constraint, grant or role changes. The contract step, one release later, deletes the registry row and nothing else.
-- Both tables carry source and updated_at: db/init/04_metadata_catalog.sql creates them with both columns, no migration drops or renames either, and
-- the FY2024 measured-flow loader (dt/ingest/ingest_flow_measured_fy2024.py, COLUMN_CATALOG_SQL) writes column_catalog's source and updated_at on
-- this warehouse.
--
-- Needs 028 (metadata.table_catalog as the catalogue) and the handover (pgdt_migrator owns metadata and its tables). It stops at its first statements
-- unless no row of either table holds platform yet, laboratory is held only by rows of method_catalog, and no row of method_catalog holds lab: these
-- make the reversal exact. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with the assertion that
-- no row of either table holds a retired value.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612222100_catalogue_source_platform_before.sql (the rows back, and Flyway's history row for 202612222100).

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612222100 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: platform is new, and each retired value is told apart by the table it describes
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE source = 'platform')
     OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE source = 'platform') THEN
    RAISE EXCEPTION 'migrate_202612222100: a row of the catalogue already holds source platform';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE source = 'laboratory' AND table_name <> 'method_catalog')
     OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE source = 'laboratory' AND table_name <> 'method_catalog') THEN
    RAISE EXCEPTION 'migrate_202612222100: source laboratory is held by a row of a table other than method_catalog';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE source = 'lab' AND table_name = 'method_catalog')
     OR EXISTS (SELECT 1 FROM metadata.column_catalog WHERE source = 'lab' AND table_name = 'method_catalog') THEN
    RAISE EXCEPTION 'migrate_202612222100: a row of method_catalog holds source lab';
  END IF;
END $$;

-- 2. the rows
UPDATE metadata.table_catalog SET source = 'platform', updated_at = now() WHERE source IN ('lab', 'laboratory');

UPDATE metadata.column_catalog SET source = 'platform', updated_at = now() WHERE source IN ('lab', 'laboratory');

-- 3. the assertions
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE source IN ('lab', 'laboratory')) THEN
    RAISE EXCEPTION 'migrate_202612222100: a row of metadata.table_catalog still holds a retired source value';
  END IF;
  IF EXISTS (SELECT 1 FROM metadata.column_catalog WHERE source IN ('lab', 'laboratory')) THEN
    RAISE EXCEPTION 'migrate_202612222100: a row of metadata.column_catalog still holds a retired source value';
  END IF;
END $$;
