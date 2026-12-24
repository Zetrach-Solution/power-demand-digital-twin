-- Reversal of migrate_202612242111: metadata.table_doc again, the undeclared legacy view over information_schema.columns that listed the comments
-- of four schemas.
--
-- What it does: creates the view with the definition #2010 recorded, byte for byte as pg_get_viewdef(oid, true) printed it (md5
-- 2e69c0f4849eb221c7ddcc6b326ac01d); gives it to pgdt_migrator, the owner of metadata since db/flyway/handover_warehouse.sql step 4; grants what the
-- census read, less the logins migrate_078 maps onto a layer role (pgdt_platform's SELECT is pgdt_ingest's, pgdt_ci_ro's is pgdt_read's): SELECT to
-- student_ro, SELECT, INSERT, UPDATE and DELETE to researcher_rw and pi_admin (db/init/03_roles.sql), and SELECT to the undeclared role mcp_claude
-- where it still exists; writes the view's comment as the census read it (the census found no column comment); and deletes Flyway's history row for
-- 202612242111. The comment is recorded data, restored verbatim in the language it was written in; it is spelled as an E'' literal with Unicode
-- escapes (md5 of the value cea018af37df17b3ec8a025051b88286), so this file stays English-only. The census found no row of
-- metadata.table_catalog or metadata.column_catalog, so none is inserted.
--
-- Order. Revert the pull request of #2010 first: it brings back the C43 baseline line metadata: table_doc, without which C43 is red on a server that
-- holds the view.
--
-- A database write: the Lead runs it under its own GO, on the warehouse of record only, as pgdt_migrator, in one transaction (psql -1 -v ON_ERROR_STOP=1).

DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'the rollback of migrate_202612242111 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

CREATE VIEW metadata.table_doc AS
 SELECT table_schema,
    table_name,
    obj_description(((quote_ident(table_schema::text) || '.'::text) || quote_ident(table_name::text))::regclass::oid, 'pg_class'::name) AS table_description,
    ordinal_position AS col_order,
    column_name,
    data_type,
    col_description(((quote_ident(table_schema::text) || '.'::text) || quote_ident(table_name::text))::regclass::oid, ordinal_position::integer) AS column_description
   FROM information_schema.columns c
  WHERE table_schema::name = ANY (ARRAY['raw_data'::name, 'public_data'::name, 'lab_data'::name, 'digital_twin'::name])
  ORDER BY table_schema, table_name, ordinal_position;
ALTER VIEW metadata.table_doc OWNER TO pgdt_migrator;
REVOKE ALL ON metadata.table_doc FROM PUBLIC;
GRANT SELECT ON metadata.table_doc TO pgdt_ingest, pgdt_read, student_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON metadata.table_doc TO researcher_rw, pi_admin;
DO $$
BEGIN
  IF to_regrole('mcp_claude') IS NOT NULL THEN
    EXECUTE 'GRANT SELECT ON metadata.table_doc TO mcp_claude';
  END IF;
END $$;
COMMENT ON VIEW metadata.table_doc IS
  E'\u5168\u30C6\u30FC\u30D6\u30EB\u30FB\u5168\u5217\u306E\u8AAC\u660E\u3092\u4E00\u89A7\u3059\u308B\u30C7\u30FC\u30BF\u8F9E\u66F8\u30D3\u30E5\u30FC\u3002\nCOMMENT ON TABLE/COLUMN \u306E\u5185\u5BB9\u3092\u76F4\u63A5\u8868\u793A\u3059\u308B\u305F\u3081\u3001ETL \u304C\u66F4\u65B0\u3059\u308C\u3070\u81EA\u52D5\u53CD\u6620\u3055\u308C\u308B\u3002\n\n\u4F7F\u3044\u65B9:\n  SELECT * FROM metadata.table_doc WHERE table_name = ''\u30C6\u30FC\u30D6\u30EB\u540D'';\n  SELECT DISTINCT table_schema, table_name, table_description FROM metadata.table_doc;\n\n\u8A73\u7D30\u306A\u51FA\u6240\u30FB\u30E9\u30A4\u30BB\u30F3\u30B9\u60C5\u5831:\n  SELECT * FROM metadata.source_catalog WHERE source_id LIKE ''meti_%'';';
DELETE FROM metadata.flyway_schema_history WHERE version = '202612242111';
