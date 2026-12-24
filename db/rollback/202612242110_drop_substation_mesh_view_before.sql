-- Reversal of migrate_202612242110: canonical.substation_mesh again, the view over dbt_prod.substation_mesh that the dbt model reader_substation_mesh
-- built, and its row of metadata.table_catalog.
--
-- What it does: creates the view with the definition #1998 recorded, byte for byte as pg_get_viewdef(oid, true) printed it (md5
-- b1fb9fdc6299f764b96279fe7e314995); gives it to dbt_runner, its owner since migrate_202612181610; grants SELECT to pgdt_estimation, pgdt_ingest,
-- pgdt_read, pgdt_service_ro and pgdt_transform, the model's grants; writes the comments the model's persist_docs wrote; inserts the catalogue row
-- migrate_064 wrote, with its values; and deletes Flyway's history row for 202612242110.
--
-- Order. Revert the pull request of #1998 first: it brings back the dbt model reader_substation_mesh and the source canonical_mesh too, which dbt
-- then owns again and rebuilds at the next run of the Airflow DAG pgdt_dbt, with this definition, owner, grants and these comments.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242110 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

CREATE VIEW canonical.substation_mesh AS
 SELECT utility,
    station_id,
    mesh_1km,
    mesh_500m
   FROM dbt_prod.substation_mesh;
ALTER VIEW canonical.substation_mesh OWNER TO dbt_runner;
REVOKE ALL ON canonical.substation_mesh FROM PUBLIC;
GRANT SELECT ON canonical.substation_mesh TO pgdt_estimation, pgdt_ingest, pgdt_read, pgdt_service_ro, pgdt_transform;
COMMENT ON VIEW canonical.substation_mesh IS
  'Each distribution substation''s JIS regional mesh code, 1 km and 500 m, computed from the station''s latitude and longitude, under the name its readers use: the rows of the model substation_mesh (dbt_prod.substation_mesh). Stations without coordinates have no row. Built by dbt (models/reader_views). Computed from the register alone.';
COMMENT ON COLUMN canonical.substation_mesh.utility IS 'The utility area the station belongs to, as the register names it.';
COMMENT ON COLUMN canonical.substation_mesh.station_id IS 'The station''s identifier within its utility, as the register uses it. Together with the utility it is the key.';
COMMENT ON COLUMN canonical.substation_mesh.mesh_1km IS 'The 1 km (third-order) mesh code, 8 digits: the first eight digits of the 500 m code.';
COMMENT ON COLUMN canonical.substation_mesh.mesh_500m IS 'The 500 m (quarter) mesh code, 9 digits: the 1 km code plus one digit, 1 south-west, 2 south-east, 3 north-west, 4 north-east.';
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, update_freq, owner, notes, usage) VALUES
  ('canonical', 'substation_mesh',
   'Each distribution substation''s JIS regional mesh code, 1 km and 500 m, from its coordinates in the register: a view over the dbt model substation_mesh as the prod target builds it, rebuilt by a manual Airflow run after a write to the register. No answer key',
   'migrate_064', 'public', NULL, 'pgdt', NULL, NULL);
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242110';
