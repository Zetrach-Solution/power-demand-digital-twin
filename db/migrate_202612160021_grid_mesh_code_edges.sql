-- migrate_202612160021: grid.mesh_code_sql puts a point on a cell edge in the cell to its north and east, by one floor per axis, as dt/grid/jis_mesh.py does (#1213)
--
-- Why. migrate_026 defined grid.mesh_code_sql(lat, lon) as a cascade, level by level (40 minutes, then 5, then 0.5), subtracting floats at each
-- step. The accumulated error put many points lying exactly on a cell edge into the cell to the south or west: of 1 km longitude edges built as
-- u + k * 0.0125, half came out in the cell to the west. dt/grid/jis_mesh.py had the same cascade and the same fault; both now take one rule.
--
-- What it does: redefines grid.mesh_code_sql as grid.mesh_code_from_index(floor(lat * 240 + 1e-9), floor(lon * 160 + 1e-9)). That is the integer
-- lattice migrate_026 already documents (a level-4 cell is 1/240 deg by 1/160 deg), one floor per axis and no cascade; the code comes from the two
-- integers by migrate_026's own integer arithmetic. 1e-9 of a cell absorbs the float error of an edge coordinate (about 1e-12 of a cell), so an
-- edge belongs to the cell to its north and east at every level. A point off every edge gets the code it had. Out of the mesh's two-digit domain
-- the function now raises (grid.mesh_code_from_index's own refusal), as the Python module does, where it used to return a malformed code.
--
-- Nothing stored is rebuilt: no table, view or dbt model calls grid.mesh_code_sql, and grid.cell_500m is generated from lattice integers, not from it.
--
-- Needs 026 (both functions) and the handover (pgdt_migrator owns grid and its functions, db/flyway/handover_warehouse.sql). It stops at its first
-- statements if either function is missing. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends
-- with assertions on a cell corner and on a 1 km longitude edge built by float arithmetic, which the cascade put in the cell to the west.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: rerun migrate_026's CREATE OR REPLACE FUNCTION grid.mesh_code_sql and its COMMENT ON FUNCTION, and Flyway's history row for 202612160021.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612160021 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: both functions of migrate_026
DO $$
BEGIN
  IF to_regprocedure('grid.mesh_code_sql(double precision, double precision)') IS NULL
     OR to_regprocedure('grid.mesh_code_from_index(integer, integer)') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612160021: grid.mesh_code_sql or grid.mesh_code_from_index is missing (migrate_026 has not been applied)';
  END IF;
END $$;

-- 2. the change: one floor per axis, then migrate_026's integer arithmetic
CREATE OR REPLACE FUNCTION grid.mesh_code_sql(lat double precision, lon double precision)
RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT grid.mesh_code_from_index(floor(lat * 240 + 1e-9::float8)::int, floor(lon * 160 + 1e-9::float8)::int);
$$;
COMMENT ON FUNCTION grid.mesh_code_sql(double precision, double precision) IS
  'Level-4 JIS mesh code of (lat, lon): grid.mesh_code_from_index(floor(lat*240 + 1e-9), floor(lon*160 + 1e-9)), the rule of dt/grid/jis_mesh.py mesh_code(). A point on a cell edge belongs to the cell to its north and east. Agreement with the Python module is a test (tests/unit/test_grid_mesh_sql.py).';

-- 3. the assertions
DO $$
BEGIN
  IF grid.mesh_code_sql(36.0, 139.0) IS DISTINCT FROM '543900001' THEN
    RAISE EXCEPTION 'migrate_202612160021: the corner (36, 139) is not in cell 543900001';
  END IF;
  IF grid.mesh_code_sql(36.0, 139::float8 + 3 * 0.0125::float8) IS DISTINCT FROM '543900031' THEN
    RAISE EXCEPTION 'migrate_202612160021: the 1 km edge at 139 + 3 * 0.0125 is not in the cell to its east, 543900031';
  END IF;
END $$;
