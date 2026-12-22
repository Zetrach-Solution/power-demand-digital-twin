-- migrate_202612221700: three empty tables for the frozen snapshot of the Tokyo circuit tables, the substation load engine's inputs rows 22 to 24 (#1434, parent #1101)
--
-- Why. The engine reads 26 inputs; 23 come from contracted dbt models over the warehouse, and the three Tokyo circuit tables
-- (tokyo_circuit_members, tokyo_circuit_grades, tokyo_circuit_connections) came from Parquet files alone. They are a reading of TEPCO Power Grid's
-- system diagrams, derived from the TEPCO 66 kV topology package frozen on 2026-10-09 and handed over from the engine's input folder (engine commit
-- 84b97bf). The reading cannot be rerun, so the warehouse holds it as reference data: a versioned, immutable snapshot, each row stamped with its
-- snapshot_version and the sha256 of the handover manifest, and the models of dbt/models/engine_inputs/substation_load/ read the latest version.
-- The diagrams' publisher forbids reproduction: no row of these tables is ever in this repository (no seed, no fixture, no CSV). The project lead
-- ruled on 2026-12-21 that the tables may feed production model runs.
--
-- Where. The issue asks for a schema of reference data; none exists on main, and pgdt_migrator cannot create a schema (no CREATE on the database,
-- db/flyway/handover_warehouse.sql; #1453, migrate_202612221200). So the three tables are in public_data, which pgdt_migrator owns, beside the other
-- TEPCO system-record tables, and dbt declares them as the source `reference` (dbt/models/sources_inputs.yml). Their catalogue rows say lab, not
-- public.
--
-- What it does:
--   public_data.tokyo_circuit_members       busbar, circuit, substation
--   public_data.tokyo_circuit_grades        busbar, circuit, kind, grade
--   public_data.tokyo_circuit_connections   busbar, circuit, direct_customers, generators
--   each the columns of its engine file as substation_load.schemas declares them (Text not null, String text, Float double precision), then
--   snapshot_version (text, not null, beginning with the ISO date of the freeze, so the greatest in byte order is the latest) and manifest_sha256
--   (text, not null, 64 lower-case hexadecimal digits). No rows: the Lead loads them after this file is applied.
--   Every grant but the owner's is stripped; pgdt_transform, dbt's layer role, gets SELECT and no one else gets anything (dbt/grants.yml,
--   select_by_migration "202612221700"). One catalogue row per table in metadata.table_catalog: lab, source, once, platform.
--
-- Needs 079 (pgdt_transform) and the handover (pgdt_migrator owns public_data and metadata). It stops at its first statements if pgdt_transform or
-- metadata.table_catalog is missing, the running role cannot create in public_data, or a table exists already. It runs on the warehouse of record
-- and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with assertions: each table's columns, types and not-null columns; no row; each
-- grant on it is pgdt_transform's SELECT; the catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: DROP TABLE public_data.tokyo_circuit_members, public_data.tokyo_circuit_grades, public_data.tokyo_circuit_connections; DELETE FROM
-- metadata.table_catalog WHERE schema_name = 'public_data' AND table_name IN ('tokyo_circuit_members', 'tokyo_circuit_grades',
-- 'tokyo_circuit_connections'); and Flyway's history row for 202612221700. Revert the three models first: they read the tables.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612221700 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions
DO $$
DECLARE
  present text;
BEGIN
  IF to_regrole('pgdt_transform') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: the role pgdt_transform does not exist (migrate_079)';
  END IF;
  IF to_regclass('metadata.table_catalog') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: metadata.table_catalog does not exist (db/init/04_metadata_catalog.sql)';
  END IF;
  IF NOT has_schema_privilege(current_user, 'public_data', 'CREATE') THEN
    RAISE EXCEPTION 'migrate_202612221700: the running role % cannot create in public_data', current_user;
  END IF;
  SELECT string_agg(t, ', ') INTO present
    FROM unnest(ARRAY['public_data.tokyo_circuit_members', 'public_data.tokyo_circuit_grades', 'public_data.tokyo_circuit_connections']) t
   WHERE to_regclass(t) IS NOT NULL;
  IF present IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: these tables exist already: %', present;
  END IF;
END $$;

-- 2. the tables
CREATE TABLE public_data.tokyo_circuit_members (
  busbar           text NOT NULL,
  circuit          text NOT NULL,
  substation       text,
  snapshot_version text NOT NULL CHECK (snapshot_version ~ '^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  manifest_sha256  text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]+$' AND length(manifest_sha256) = 64)
);
CREATE TABLE public_data.tokyo_circuit_grades (
  busbar           text NOT NULL,
  circuit          text NOT NULL,
  kind             text,
  grade            text,
  snapshot_version text NOT NULL CHECK (snapshot_version ~ '^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  manifest_sha256  text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]+$' AND length(manifest_sha256) = 64)
);
CREATE TABLE public_data.tokyo_circuit_connections (
  busbar           text NOT NULL,
  circuit          text NOT NULL,
  direct_customers double precision,
  generators       double precision,
  snapshot_version text NOT NULL CHECK (snapshot_version ~ '^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  manifest_sha256  text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]+$' AND length(manifest_sha256) = 64)
);
COMMENT ON TABLE public_data.tokyo_circuit_members IS 'The substation load engine''s input tokyo_circuit_members as a frozen snapshot (#1434): the substations each 66 kV circuit of a Tokyo busbar supplies, read off TEPCO Power Grid''s system diagrams. Reference data, loaded once per snapshot_version; never reproduced outside the warehouse. migrate_202612221700.';
COMMENT ON TABLE public_data.tokyo_circuit_grades IS 'The substation load engine''s input tokyo_circuit_grades as a frozen snapshot (#1434): the kind of each Tokyo 66 kV circuit and the grade of its reading. Reference data, loaded once per snapshot_version; never reproduced outside the warehouse. migrate_202612221700.';
COMMENT ON TABLE public_data.tokyo_circuit_connections IS 'The substation load engine''s input tokyo_circuit_connections as a frozen snapshot (#1434): the customers supplied directly and the generators connected on each Tokyo 66 kV circuit. Reference data, loaded once per snapshot_version; never reproduced outside the warehouse. migrate_202612221700.';
COMMENT ON COLUMN public_data.tokyo_circuit_members.snapshot_version IS 'The snapshot the row belongs to, beginning with the ISO date of the freeze; the greatest in byte order is the latest, which the engine input model reads.';
COMMENT ON COLUMN public_data.tokyo_circuit_grades.snapshot_version IS 'The snapshot the row belongs to, beginning with the ISO date of the freeze; the greatest in byte order is the latest, which the engine input model reads.';
COMMENT ON COLUMN public_data.tokyo_circuit_connections.snapshot_version IS 'The snapshot the row belongs to, beginning with the ISO date of the freeze; the greatest in byte order is the latest, which the engine input model reads.';
COMMENT ON COLUMN public_data.tokyo_circuit_members.manifest_sha256 IS 'The sha256 of the handover manifest that lists the snapshot''s files: the snapshot''s provenance.';
COMMENT ON COLUMN public_data.tokyo_circuit_grades.manifest_sha256 IS 'The sha256 of the handover manifest that lists the snapshot''s files: the snapshot''s provenance.';
COMMENT ON COLUMN public_data.tokyo_circuit_connections.manifest_sha256 IS 'The sha256 of the handover manifest that lists the snapshot''s files: the snapshot''s provenance.';

-- 3. the grants: every grant but the owner's stripped (public_data's default privileges hand a new table to more roles), then SELECT for dbt's layer role
DO $$
DECLARE
  t regclass;
  g regrole;
BEGIN
  FOREACH t IN ARRAY ARRAY['public_data.tokyo_circuit_members'::regclass, 'public_data.tokyo_circuit_grades'::regclass,
                           'public_data.tokyo_circuit_connections'::regclass] LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', t);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a
              WHERE c.oid = t AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', t, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT ON public_data.tokyo_circuit_members, public_data.tokyo_circuit_grades, public_data.tokyo_circuit_connections TO pgdt_transform;

-- 4. the catalogue rows
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
VALUES ('public_data', 'tokyo_circuit_members', 'once', 'source',
        'Frozen snapshot of the Tokyo 66 kV circuit members read off TEPCO Power Grid''s system diagrams: an input of the substation load engine, never reproduced',
        'migrate_202612221700', 'lab', 'platform'),
       ('public_data', 'tokyo_circuit_grades', 'once', 'source',
        'Frozen snapshot of the Tokyo 66 kV circuit kinds and reading grades from TEPCO Power Grid''s system diagrams: an input of the substation load engine, never reproduced',
        'migrate_202612221700', 'lab', 'platform'),
       ('public_data', 'tokyo_circuit_connections', 'once', 'source',
        'Frozen snapshot of the customers and generators on each Tokyo 66 kV circuit from TEPCO Power Grid''s system diagrams: an input of the substation load engine, never reproduced',
        'migrate_202612221700', 'lab', 'platform')
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 5. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the columns, their types and which are not null, in order
  SELECT string_agg(w.t || ' ' || coalesce(got.cols, 'nothing'), '; ') INTO bad
    FROM (VALUES
      ('public_data.tokyo_circuit_members',
       'busbar text!,circuit text!,substation text,snapshot_version text!,manifest_sha256 text!'),
      ('public_data.tokyo_circuit_grades',
       'busbar text!,circuit text!,kind text,grade text,snapshot_version text!,manifest_sha256 text!'),
      ('public_data.tokyo_circuit_connections',
       'busbar text!,circuit text!,direct_customers double precision,generators double precision,snapshot_version text!,manifest_sha256 text!')) w(t, cols)
    LEFT JOIN LATERAL (
      SELECT string_agg(a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN '!' ELSE '' END, ',' ORDER BY a.attnum) AS cols
        FROM pg_attribute a WHERE a.attrelid = w.t::regclass AND a.attnum > 0 AND NOT a.attisdropped) got ON true
   WHERE got.cols IS DISTINCT FROM w.cols;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: a table does not have the engine''s columns and the two of the snapshot: %', bad;
  END IF;

  -- structure only: no row
  IF EXISTS (SELECT 1 FROM public_data.tokyo_circuit_members) OR EXISTS (SELECT 1 FROM public_data.tokyo_circuit_grades)
     OR EXISTS (SELECT 1 FROM public_data.tokyo_circuit_connections) THEN
    RAISE EXCEPTION 'migrate_202612221700: a table holds a row; this migration creates structure only';
  END IF;

  -- each grant on them: pgdt_transform's SELECT, and nothing for PUBLIC or anyone else
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c, aclexplode(c.relacl) a
   WHERE c.oid IN ('public_data.tokyo_circuit_members'::regclass, 'public_data.tokyo_circuit_grades'::regclass,
                   'public_data.tokyo_circuit_connections'::regclass)
     AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: a grant on a snapshot table is not pgdt_transform''s SELECT: %', bad;
  END IF;
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['public_data.tokyo_circuit_members', 'public_data.tokyo_circuit_grades', 'public_data.tokyo_circuit_connections']) t
   WHERE NOT has_table_privilege('pgdt_transform', t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: pgdt_transform cannot read: %', bad;
  END IF;

  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['tokyo_circuit_members', 'tokyo_circuit_grades', 'tokyo_circuit_connections']) t
   WHERE NOT EXISTS (SELECT 1 FROM metadata.table_catalog k WHERE k.schema_name = 'public_data' AND k.table_name = t AND k.sensitivity = 'lab');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612221700: the lab catalogue row is missing for: %', bad;
  END IF;
END $$;
