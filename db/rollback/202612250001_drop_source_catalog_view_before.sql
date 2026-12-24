-- Reversal of migrate_202612250001: canonical.source_catalog again, the view over dbt_prod.source_catalog that the dbt model reader_source_catalog
-- built, and its row of metadata.table_catalog.
--
-- What it does: creates the view with the definition #2120 recorded, byte for byte as pg_get_viewdef(oid, true) printed it (md5
-- ab7cd999fe63435fd752b6a7c2a45e0c); gives it to dbt_runner, its owner since migrate_202612181610; grants SELECT to pgdt_estimation, pgdt_ingest,
-- pgdt_read and pgdt_service_ro, the model's grants; writes the comments the model's persist_docs wrote; inserts the catalogue row migrate_071 wrote,
-- with its values; and deletes Flyway's history row for 202612250001.
--
-- Order. Revert the pull request of #2120 first: it brings back the dbt model reader_source_catalog too, which dbt then owns again and rebuilds at the
-- next run of the Airflow DAG pgdt_dbt, with this definition, owner, grants and these comments.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612250001 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

CREATE VIEW canonical.source_catalog AS
 SELECT source_id,
    kind,
    title,
    publisher,
    doc_date,
    url,
    local_path,
    note
   FROM dbt_prod.source_catalog;
ALTER VIEW canonical.source_catalog OWNER TO dbt_runner;
REVOKE ALL ON canonical.source_catalog FROM PUBLIC;
GRANT SELECT ON canonical.source_catalog TO pgdt_estimation, pgdt_ingest, pgdt_read, pgdt_service_ro;
COMMENT ON VIEW canonical.source_catalog IS
  'The documents the register''s values rest on, one row per source id, under the name its readers use: the rows of the seed source_catalog (dbt_prod.source_catalog), the id each src_* column of canonical.haihen_roster holds with its kind, title, publisher, document date, page address and the path of the copy held. Built by dbt (models/reader_views).';
COMMENT ON COLUMN canonical.source_catalog.source_id IS 'The id a src_* column of the register holds.';
COMMENT ON COLUMN canonical.source_catalog.kind IS 'Where the document comes from: official (the utility''s own publication), internal, thirdparty or geocode.';
COMMENT ON COLUMN canonical.source_catalog.title IS 'The document''s name, in the publisher''s language; in English where we describe a document that has no publisher of its own.';
COMMENT ON COLUMN canonical.source_catalog.publisher IS 'Who publishes it, in the publisher''s language.';
COMMENT ON COLUMN canonical.source_catalog.doc_date IS 'The date the document states; empty where it states none.';
COMMENT ON COLUMN canonical.source_catalog.url IS 'The page it is published on; empty for a source with no public page.';
COMMENT ON COLUMN canonical.source_catalog.local_path IS 'Where the copy that was read is held, under the repository; empty where none is held.';
COMMENT ON COLUMN canonical.source_catalog.note IS 'What the register reads from it, in the roster build''s words; a source with no redistribution right opens with "Not redistributed" and the reason.';
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, update_freq, owner, notes, usage) VALUES
  ('canonical', 'source_catalog',
   'The documents the register''s values rest on, one row per src_* id: a view over the dbt seed source_catalog as the prod target loads it',
   'migrate_071', 'public', NULL, 'pgdt', NULL, NULL);
DELETE FROM metadata.flyway_schema_history WHERE version = '202612250001';
