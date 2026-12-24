-- Reversal of migrate_202612242114: pgdt_ingest holds USAGE again on the sequences its inserts do not draw from.
--
-- What it does: grants USAGE, not grantable, on each sequence of the census of #2058 that exists. The census did not find the full set of the six
-- schemas (lab_data.run_registration_reg_id_seq was never held), so it grants the census's list, not ALL SEQUENCES. The migration's first NOTICE names
-- every entry it revoked on the warehouse of record: an entry it names beyond this list is granted the same way. Writes the comment of
-- lab_data.run_registration_reg_id_seq back as the census read it (none), and deletes Flyway's history row for 202612242114.
--
-- Order. Revert the pull request of #2058 first: it removes the two probes and the gate that expect the revocation.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242114 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

DO $$
DECLARE
  s text;
BEGIN
  FOREACH s IN ARRAY ARRAY['canonical.edge_edge_id_seq', 'canonical.release_release_id_seq', 'canonical.topology_topo_id_seq',
                           'lab_data.grid_raster_id_seq', 'lab_data.grid_topology_id_seq', 'lab_data.transmission_line_id_seq',
                           'metadata.access_log_id_seq', 'public_data.fit_b_city_id_seq', 'public_data.kyuden_grid_capacity_id_seq',
                           'public_data.tepco_topo_edge_id_seq'] LOOP
    IF to_regclass(s) IS NOT NULL THEN
      EXECUTE format('GRANT USAGE ON SEQUENCE %s TO pgdt_ingest', s);
    END IF;
  END LOOP;
END $$;
COMMENT ON SEQUENCE lab_data.run_registration_reg_id_seq IS NULL;
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242114';
