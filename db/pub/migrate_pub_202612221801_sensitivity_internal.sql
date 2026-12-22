-- migrate_pub_202612221801: the publication database's catalogue calls its internal class internal (#1502, epic #1320)
--
-- Hand-written. The naming registry (docs/architecture/model.yaml, names, retired) retires the stored value of metadata.table_catalog.sensitivity
-- that named the class "internal only (schema pub_internal and the operational tables)"; its target is internal. The rename is expand and contract:
-- this file is the expand step on pgdt_pub, as migrate_202612221800 is on the warehouse.
--
-- What it does, on metadata.table_catalog alone:
--   1. replaces the CHECK table_catalog_sensitivity_check (PostgreSQL's name for the column's CHECK of migrate_pub_001) with one that accepts
--      internal beside the two values it accepted: the retired value stays accepted for one release, since an empty database's earlier
--      migrations still write it;
--   2. rewrites every row that holds the retired value to internal. No row held internal before this file, so the reverse UPDATE is exact.
-- No table, grant or role changes. The contract step, one release later, drops the retired value from this CHECK and the warehouse's, and deletes
-- the registry row.
--
-- Why this is not publication, and needs no GO (CLAUDE.md §8; standing orders, top and SO-7 D). It is a write inside pgdt_pub, not a release out
-- of it. No reading role is granted metadata.table_catalog (db/pub/grants.yml: pub_api_ro, pub_api_internal, pub_log_w, pub_log_r,
-- pub_scenario_w, pub_scenario_runner and pub_build_w select other tables). Only pub_owner touches it here, and make_snapshot.py copies it
-- into the project's own backup. So no row reaches the API, the members' site or anyone outside the project. It deletes no data, overwrites no
-- estimate value and changes no table's class: every row that was internal stays internal, under the label's new spelling. The reversal below is exact.
--
-- Who runs it. Flyway, as pgdt_migrator (db/flyway/migrate.py --target pub), which alters and updates as pub_owner, the table's owner.
-- The version is the UTC-minute form of db/flyway/migrate.py, above every version on main (outOfOrder = false).
-- No transaction control in this file: Flyway runs it in one transaction with its history row.
-- Reversal: SET ROLE pub_owner; UPDATE metadata.table_catalog SET sensitivity = 'lab' WHERE sensitivity = 'internal';
--   ALTER TABLE metadata.table_catalog DROP CONSTRAINT table_catalog_sensitivity_check,
--     ADD CONSTRAINT table_catalog_sensitivity_check CHECK (sensitivity IN ('public','lab'));  RESET ROLE;  then Flyway's history row of this version.

-- 0. the refusal: this is the publication database, the CHECK is there under its name, and it does not accept internal yet
DO $$
BEGIN
  IF current_database() <> 'pgdt_pub' THEN
    RAISE EXCEPTION 'migrate_pub_202612221801 refuses to run in database %: it runs only in pgdt_pub', current_database();
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check' AND contype = 'c') THEN
    RAISE EXCEPTION 'migrate_pub_202612221801: metadata.table_catalog has no CHECK named table_catalog_sensitivity_check';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check'
              AND pg_get_constraintdef(oid) LIKE '%''internal''%') THEN
    RAISE EXCEPTION 'migrate_pub_202612221801: the sensitivity CHECK of metadata.table_catalog already accepts internal';
  END IF;
END $$;

SET ROLE pub_owner;

-- 1. expand: the CHECK accepts internal beside the values it accepted
ALTER TABLE metadata.table_catalog
  DROP CONSTRAINT table_catalog_sensitivity_check,
  ADD CONSTRAINT table_catalog_sensitivity_check CHECK (sensitivity IN ('public','internal','lab'));

-- 2. the rows
UPDATE metadata.table_catalog SET sensitivity = 'internal' WHERE sensitivity = 'lab';

RESET ROLE;

-- 3. closing assertions: no row holds the retired value, and the CHECK accepts internal
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM metadata.table_catalog WHERE sensitivity = 'lab') THEN
    RAISE EXCEPTION 'migrate_pub_202612221801: a row of metadata.table_catalog still holds the retired sensitivity value';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'metadata.table_catalog'::regclass AND conname = 'table_catalog_sensitivity_check'
                  AND pg_get_constraintdef(oid) LIKE '%''internal''%') THEN
    RAISE EXCEPTION 'migrate_pub_202612221801: the sensitivity CHECK of metadata.table_catalog does not accept internal';
  END IF;
END $$;
