-- migrate_202612241800: commercial PV cells for every fiscal year: public_data.pv_capacity_commercial_cells, partitioned RANGE (fiscal_year), with
-- public_data.pv_com_mesh_1km attached in place as its FY2024 leaf (#1963, epic #1397)
--
-- Why. dt/foundation/build_pv_com_mesh.py rebuilt public_data.pv_com_mesh_1km by DROP and CREATE from the whole of public_data.fit_setsubi_pv,
-- which holds one partition per fiscal year since migrate_202612231400, so the engine input pv_capacity_commercial_cells could carry one year only.
-- The builder now writes the one year its Airflow Param or release event names (the task pv_com_mesh of pgdt_load_fit_facilities), into that
-- year's leaf of this table, by #1522's rule (add a missing year, leave an equal one, fail a differing one).
--
-- What it does, in one transaction:
--   * records the row count and the fingerprint of public_data.pv_com_mesh_1km (the sum of the first 64 bits of each row's md5, whatever the row
--     order, over its four columns; the fingerprint of migrate_202612181130);
--   * creates public_data.pv_capacity_commercial_cells (fiscal_year, mesh_1km, pv_com_kw, n_sites, source; primary key (fiscal_year, mesh_1km))
--     PARTITION BY RANGE (fiscal_year), with the leaf's column default of source copied from the catalogue;
--   * adds fiscal_year to public_data.pv_com_mesh_1km, 2024 on every row and NOT NULL, replaces its primary key on mesh_1km with one on
--     (fiscal_year, mesh_1km) under the same name, and ATTACHes it FOR VALUES FROM (2024) TO (2025). The table keeps its name, its rows, its grants
--     and every dependant: no view or materialized view is dropped or recreated, and each goes on reading exactly FY2024;
--   * grants SELECT on the parent to pgdt_transform, as dbt/grants.yml's select_by_migration "202612241800" says;
--   * refuses unless the leaf's row count and fingerprint are the same after as before, read from the leaf and from the parent's FY2024.
-- metadata.premake_fiscal_year_partitions() (migrate_202612241200) then makes the next empty leaves, pv_capacity_commercial_cells_fy2025 and on.
--
-- Lock. ATTACH takes SHARE UPDATE EXCLUSIVE on the parent and ACCESS EXCLUSIVE on the leaf; lock_timeout makes the file fail, not queue, while a
-- dbt refresh reads the leaf.
--
-- Needs migrate_202612231400 (fit_setsubi_pv by year), 079 (pgdt_transform) and the handover: pgdt_migrator acts for the leaf's owner. It runs on the
-- warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064).
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: ALTER TABLE public_data.pv_capacity_commercial_cells DETACH PARTITION public_data.pv_com_mesh_1km; DROP TABLE public_data.pv_capacity_commercial_cells
--           (its empty leaves go with it); ALTER TABLE public_data.pv_com_mesh_1km DROP CONSTRAINT pv_com_mesh_1km_pkey, DROP COLUMN fiscal_year,
--           ADD CONSTRAINT pv_com_mesh_1km_pkey PRIMARY KEY (mesh_1km); and Flyway's history row for 202612241800. Revert the builder, the DAG task
--           and the dbt model first, since they read or write the parent.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612241800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the leaf as the builder made it, the right to alter it, no parent yet, and the layer role
DO $$
BEGIN
  IF to_regclass('public_data.pv_com_mesh_1km') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_com_mesh_1km does not exist';
  END IF;
  IF to_regclass('public_data.pv_capacity_commercial_cells') IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_capacity_commercial_cells exists already';
  END IF;
  IF NOT pg_has_role(current_user, (SELECT c.relowner FROM pg_class c WHERE c.oid = 'public_data.pv_com_mesh_1km'::regclass), 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612241800: the running role % does not act for the owner of public_data.pv_com_mesh_1km, so it cannot attach it', current_user;
  END IF;
  IF (SELECT relkind FROM pg_class WHERE oid = 'public_data.pv_com_mesh_1km'::regclass) <> 'r' OR (SELECT relispartition FROM pg_class WHERE oid = 'public_data.pv_com_mesh_1km'::regclass) THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_com_mesh_1km is not a plain table';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'public_data.pv_com_mesh_1km'::regclass AND attname = 'fiscal_year' AND NOT attisdropped) THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_com_mesh_1km already has a fiscal_year column';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public_data.pv_com_mesh_1km'::regclass AND conname = 'pv_com_mesh_1km_pkey' AND contype = 'p'
                 AND pg_get_constraintdef(oid) = 'PRIMARY KEY (mesh_1km)') THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_com_mesh_1km has no primary key pv_com_mesh_1km_pkey on mesh_1km';
  END IF;
  IF to_regrole('pgdt_transform') IS NULL OR NOT has_schema_privilege('pgdt_transform', 'public_data', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612241800: pgdt_transform does not exist or has no USAGE on public_data (migrate_030, migrate_079)';
  END IF;
END $$;

-- 2. the record: the leaf's rows and fingerprint before
SELECT set_config('pgdt.pv_com_before',
  (SELECT count(*)::text || '/' || coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0)::text
     FROM (SELECT mesh_1km, pv_com_kw, n_sites, source FROM public_data.pv_com_mesh_1km) q), true);

-- 3. the parent, its default and its grant
CREATE TABLE public_data.pv_capacity_commercial_cells (
  fiscal_year int NOT NULL,
  mesh_1km text NOT NULL,
  pv_com_kw numeric,
  n_sites int,
  source text,
  PRIMARY KEY (fiscal_year, mesh_1km)
) PARTITION BY RANGE (fiscal_year);

DO $$
DECLARE
  dflt text;
BEGIN
  SELECT pg_get_expr(d.adbin, d.adrelid) INTO dflt
    FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
   WHERE d.adrelid = 'public_data.pv_com_mesh_1km'::regclass AND a.attname = 'source';
  IF dflt IS NOT NULL THEN
    EXECUTE format('ALTER TABLE public_data.pv_capacity_commercial_cells ALTER COLUMN source SET DEFAULT %s', dflt);
  END IF;
END $$;

COMMENT ON TABLE public_data.pv_capacity_commercial_cells IS
 'Certified commercial PV (FIT per-facility records, 10 kW and above) per 1 km mesh, one partition per fiscal year: fiscal_year N is geocoded from public_data.fit_setsubi_pv''s fiscal year N. FY2024''s leaf is public_data.pv_com_mesh_1km. Written by dt/foundation/build_pv_com_mesh.py --fiscal-year N (pgdt_load_fit_facilities, task pv_com_mesh)';

GRANT SELECT ON public_data.pv_capacity_commercial_cells TO pgdt_transform;

-- 4. the leaf: its year, its key, and the attach
ALTER TABLE public_data.pv_com_mesh_1km
  ADD COLUMN fiscal_year int NOT NULL DEFAULT 2024,
  DROP CONSTRAINT pv_com_mesh_1km_pkey,
  ADD CONSTRAINT pv_com_mesh_1km_pkey PRIMARY KEY (fiscal_year, mesh_1km);
ALTER TABLE public_data.pv_com_mesh_1km ALTER COLUMN fiscal_year DROP DEFAULT;

ALTER TABLE public_data.pv_capacity_commercial_cells ATTACH PARTITION public_data.pv_com_mesh_1km FOR VALUES FROM (2024) TO (2025);

-- 5. the assertions
DO $$
DECLARE
  after_leaf text;
  after_parent text;
  bad text;
BEGIN
  SELECT count(*)::text || '/' || coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0)::text INTO after_leaf
    FROM (SELECT mesh_1km, pv_com_kw, n_sites, source FROM public_data.pv_com_mesh_1km) q;
  SELECT count(*)::text || '/' || coalesce(sum(('x' || substr(md5(q::text), 1, 16))::bit(64)::bigint), 0)::text INTO after_parent
    FROM (SELECT mesh_1km, pv_com_kw, n_sites, source FROM public_data.pv_capacity_commercial_cells WHERE fiscal_year = 2024) q;
  IF after_leaf IS DISTINCT FROM current_setting('pgdt.pv_com_before') OR after_parent IS DISTINCT FROM current_setting('pgdt.pv_com_before') THEN
    RAISE EXCEPTION 'migrate_202612241800: the rows or the fingerprint of public_data.pv_com_mesh_1km moved (before %, leaf after %, parent FY2024 after %)',
      current_setting('pgdt.pv_com_before'), after_leaf, after_parent;
  END IF;
  IF (SELECT pg_get_expr(c.relpartbound, c.oid) FROM pg_class c JOIN pg_inherits i ON i.inhrelid = c.oid
       WHERE c.oid = 'public_data.pv_com_mesh_1km'::regclass AND i.inhparent = 'public_data.pv_capacity_commercial_cells'::regclass)
     IS DISTINCT FROM 'FOR VALUES FROM (2024) TO (2025)' THEN
    RAISE EXCEPTION 'migrate_202612241800: public_data.pv_com_mesh_1km is not the FY2024 leaf of public_data.pv_capacity_commercial_cells';
  END IF;
  SELECT string_agg(a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid = 'public_data.pv_capacity_commercial_cells'::regclass AND a.grantee = to_regrole('pgdt_transform') AND a.privilege_type <> 'SELECT';
  IF bad IS NOT NULL OR NOT has_table_privilege('pgdt_transform', 'public_data.pv_capacity_commercial_cells', 'SELECT') THEN
    RAISE EXCEPTION 'migrate_202612241800: pgdt_transform does not hold SELECT alone on public_data.pv_capacity_commercial_cells (%)', coalesce(bad, 'no SELECT');
  END IF;
END $$;
