-- migrate_202612161800: the tables dt/ingest/ksj_zoning.py loads, KSJ A55 2024 zoning through dlt with its code list and the 500 m aggregate the loader builds in PostGIS, made here so the loader's role creates nothing (#1222)
--
-- Why. The warehouse held no zoning. MLIT's National Land Numerical Information publishes the urban planning decisions of every municipality as
-- item A55 (2024 edition), zoning (use districts) among them, CC BY 4.0 under the Government of Japan Standard Terms of Use: where residential,
-- commercial and industrial load may legally grow. It is reference information, not a legal boundary. dt/ingest/ksj_zoning.py loads the zoning
-- layer as the KSJ railway slice loads its files (migrate_202612161200): one dlt resource per table, write disposition replace by the strategy
-- insert-from-staging, and a frozen schema contract; a relation the load touches and that is missing dlt would create, so every one is created
-- here. dlt's own tables (public_data._dlt_loads, _dlt_version, _dlt_pipeline_state and staging._dlt_version) came with migrate_202612152330 and
-- are shared; this file only reads that they are there. After the load, the loader rebuilds the aggregate in one statement batch (TRUNCATE, then
-- INSERT ... SELECT over grid.cell_geom), so it needs the grid functions too.
--
-- What it does:
--   public_data.ksj_zoning           one row per zoning polygon: file, layer, position, municipality, youto_code, the two ratios where published,
--                                    the municipality's reference date, and the geometry, a MultiPolygon in EPSG:4326 (with a GiST index)
--   public_data.ksj_zoning_youto     the zoning code list: each code the files use, the zone's Japanese and English name, and its group
--   public_data.ksj_zoning_mesh500   square metres of zoning per JIS half mesh and zone group; a mesh with no zoning has no row
--   staging.ksj_zoning, staging.ksj_zoning_youto
--                                    dlt's staging copy of each dlt table: the columns dlt writes, no constraint; emptied by dlt before each load
--   Each new relation is revoked from PUBLIC and from every role the schema's default privileges hand it to, and catalogued in
--   metadata.table_catalog, sensitivity public: the three of public_data with usage reference and the cadence `irregular` (a new A55 edition is
--   new files to pin, never a date; dt/ingest/cadence.py reads the word), the two of staging with usage source (dbt never reads them, so the
--   declared-table contract C43 leaves them out by its own rule). The three of public_data are declared as the dbt source ksj_zoning
--   (dbt/models/sources_inputs.yml) and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612161800").
--
-- Grants, to the layer roles (decision 0065), what the load runs and nothing more:
--   pgdt_ingest     SELECT, INSERT, TRUNCATE on the five new relations: dlt empties each staging copy and fills it, then empties the table and fills
--                   it from the copy, in one statement batch (insert-from-staging); the loader empties the aggregate and fills it the same way. No
--                   UPDATE, no DELETE. pgdt_platform, the loader's login, uses them through its inheriting membership (migrate_078). TRUNCATE is
--                   granted on tables this file creates, which no other writer has.
--   pgdt_transform  SELECT on the three of public_data.
--   The aggregate calls grid.mesh_code_from_index and grid.cell_geom (migrate_026) as pgdt_platform, which holds USAGE on the schema grid
--   since migrate_026; this file only reads that it may, and grants nothing on grid.
--
-- Needs 026 (the grid functions and pgdt_platform's USAGE on grid), 078 (pgdt_ingest), 079 (pgdt_transform), migrate_202612152330 (dlt's own
-- tables), PostGIS (the geometry and geography types) and the handover (pgdt_migrator owns public_data, staging, metadata and their tables). It
-- stops at its first statements if a role, dlt's tables, a grid function or pgdt_platform's right to call it, the right to create in the two
-- schemas or a PostGIS type is missing, or if a relation it creates already exists. It runs on the warehouse of record and nowhere else, as
-- Flyway's pgdt_migrator (decision 0064). Ends with assertions: the five relations are there; each is granted exactly as above and to no one else
-- but its owner (PUBLIC included); the login pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login role holds a
-- direct grant on them; the five catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612161800_ksj_zoning_before.sql (DROP TABLE of the five, the five catalogue rows deleted) and Flyway's history row
-- for 202612161800; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612161800 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles, dlt's own tables, the grid functions, the right to create in the two schemas, PostGIS, and none of the new relations yet
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612161800: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: dlt''s own tables are missing: % (migrate_202612152330)', missing;
  END IF;
  SELECT string_agg(f, ', ') INTO missing
    FROM unnest(ARRAY['grid.mesh_code_from_index(integer, integer)', 'grid.cell_geom(text)']) f
   WHERE to_regprocedure(f) IS NULL OR NOT has_function_privilege('pgdt_platform', f, 'EXECUTE');
  IF missing IS NOT NULL OR NOT has_schema_privilege('pgdt_platform', 'grid', 'USAGE') THEN
    RAISE EXCEPTION 'migrate_202612161800: the grid functions the aggregate calls are missing, or pgdt_platform may not call them: % (migrate_026)', coalesce(missing, 'USAGE on grid');
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612161800: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612161800: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  IF to_regtype('geometry') IS NULL OR to_regtype('geography') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: the PostGIS type geometry or geography is not on the search path';
  END IF;
  SELECT string_agg(r, ', ') INTO missing
    FROM unnest(ARRAY['public_data.ksj_zoning', 'public_data.ksj_zoning_youto', 'public_data.ksj_zoning_mesh500', 'staging.ksj_zoning',
                      'staging.ksj_zoning_youto']) r
   WHERE to_regclass(r) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: these relations exist already (a load that created them itself?): %', missing;
  END IF;
END $$;

-- 2. the tables of public_data
CREATE TABLE public_data.ksj_zoning (
  source_file           text                         NOT NULL CHECK (source_file ~ '^A55-24_[0-9]+_SHP[.]zip$'),
  layer                 text                         NOT NULL,
  feature_no            bigint                       NOT NULL CHECK (feature_no > 0),
  municipality_code     text                         NOT NULL CHECK (municipality_code ~ '^[0-9]+$' AND length(municipality_code) = 5),
  youto_code            smallint                     NOT NULL,
  building_coverage_pct double precision             CHECK (building_coverage_pct BETWEEN 10 AND 100),
  floor_area_ratio_pct  double precision             CHECK (floor_area_ratio_pct BETWEEN 10 AND 2000),
  reference_date        date,
  geometry              geometry(MultiPolygon, 4326) NOT NULL,
  source_id             text                         NOT NULL,
  source_sha256         text                         NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint                       NOT NULL,
  _dlt_load_id          text                         NOT NULL,
  _dlt_id               text                         NOT NULL,
  PRIMARY KEY (source_file, layer, feature_no)
);
CREATE INDEX ksj_zoning_geometry_idx ON public_data.ksj_zoning USING gist (geometry);
CREATE TABLE public_data.ksj_zoning_youto (
  code                  smallint                     NOT NULL PRIMARY KEY,
  name_ja               text                         NOT NULL,
  name_en               text                         NOT NULL,
  zone_group            text                         NOT NULL CHECK (zone_group IN ('residential', 'commercial', 'industrial')),
  _dlt_load_id          text                         NOT NULL,
  _dlt_id               text                         NOT NULL
);
CREATE TABLE public_data.ksj_zoning_mesh500 (
  mesh_code             text                         NOT NULL CHECK (mesh_code ~ '^[0-9]+$' AND length(mesh_code) = 9),
  zone_group            text                         NOT NULL CHECK (zone_group IN ('residential', 'commercial', 'industrial')),
  area_m2               double precision             NOT NULL CHECK (area_m2 > 0),
  polygon_count         integer                      NOT NULL CHECK (polygon_count > 0),
  zoning_load_id        text                         NOT NULL,
  PRIMARY KEY (mesh_code, zone_group)
);
COMMENT ON TABLE public_data.ksj_zoning IS 'KSJ A55 zoning (use districts), 2024 edition (MLIT National Land Numerical Information, CC BY 4.0, attribution required), one row per polygon of the zoning layer; replaced whole by dlt (dt/ingest/ksj_zoning.py). Reference information only: not for building confirmation or real-estate disclosure; boundaries approximate, and may be incomplete or out of date for a municipality. migrate_202612161800.';
COMMENT ON TABLE public_data.ksj_zoning_youto IS 'The KSJ A55 zoning code list: each code the files use, the statutory zone it names and its group (residential, commercial or industrial). Replaced whole by dlt. migrate_202612161800.';
COMMENT ON TABLE public_data.ksj_zoning_mesh500 IS 'Square metres of KSJ A55 zoning per JIS half mesh (500 m) and zone group, built by dt/ingest/ksj_zoning.py in PostGIS (grid.cell_geom) after each load. A mesh with no row has no zoning designated, which is not unknown. migrate_202612161800.';
COMMENT ON COLUMN public_data.ksj_zoning.geometry IS 'The polygon, a MultiPolygon in EPSG:4326, longitude first; JGD2011 geographic coordinates unchanged, an invalid polygon repaired.';

-- 3. dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.ksj_zoning (
  source_file           text,
  layer                 text,
  feature_no            bigint,
  municipality_code     text,
  youto_code            smallint,
  building_coverage_pct double precision,
  floor_area_ratio_pct  double precision,
  reference_date        date,
  geometry              geometry(MultiPolygon, 4326),
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_zoning_youto (
  code                  smallint,
  name_ja               text,
  name_en               text,
  zone_group            text,
  _dlt_load_id          text,
  _dlt_id               text
);

-- 4. the grants: what the load runs, to the layer roles. Every grant but the owner's is stripped first, so the grants below are the whole list.
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOR v IN SELECT r::regclass
             FROM unnest(ARRAY['public_data.ksj_zoning', 'public_data.ksj_zoning_youto', 'public_data.ksj_zoning_mesh500', 'staging.ksj_zoning',
                               'staging.ksj_zoning_youto']) r
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON public_data.ksj_zoning, public_data.ksj_zoning_youto, public_data.ksj_zoning_mesh500 TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.ksj_zoning, staging.ksj_zoning_youto TO pgdt_ingest;
GRANT SELECT ON public_data.ksj_zoning, public_data.ksj_zoning_youto, public_data.ksj_zoning_mesh500 TO pgdt_transform;

-- 5. the catalogue rows; a table of public_data carries its cadence (dt/ingest/cadence.py), a staging copy none
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
SELECT w.schema_name, w.table_name, w.cadence, w.usage, w.description, 'migrate_202612161800', 'public', 'platform'
  FROM (VALUES
    ('public_data', 'ksj_zoning',         'irregular', 'reference', 'KSJ A55 zoning (MLIT, 2024 edition, CC BY 4.0, attribution required), one row per polygon, with geometry; reference information only'),
    ('public_data', 'ksj_zoning_youto',   'irregular', 'reference', 'KSJ A55 zoning code list, with each zone''s group'),
    ('public_data', 'ksj_zoning_mesh500', 'irregular', 'reference', 'KSJ A55 zoning (CC BY 4.0, attribution required), square metres per JIS half mesh and zone group; no row means no zoning designated'),
    ('staging', 'ksj_zoning',       NULL, 'source', 'dlt''s staging copy of public_data.ksj_zoning. dbt never reads it.'),
    ('staging', 'ksj_zoning_youto', NULL, 'source', 'dlt''s staging copy of public_data.ksj_zoning_youto. dbt never reads it.')
  ) AS w(schema_name, table_name, cadence, usage, description)
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 6. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the five relations
  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['public_data.ksj_zoning', 'public_data.ksj_zoning_youto', 'public_data.ksj_zoning_mesh500', 'staging.ksj_zoning',
                      'staging.ksj_zoning_youto']) r
   WHERE to_regclass(r) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: these relations were not created: %', bad;
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'ksj\_zoning%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'))
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND n.nspname = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: a grant on a zoning relation is not one this migration makes: %', bad;
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete
  SELECT string_agg(r, ', ') INTO bad
    FROM unnest(ARRAY['public_data.ksj_zoning', 'public_data.ksj_zoning_youto', 'public_data.ksj_zoning_mesh500', 'staging.ksj_zoning',
                      'staging.ksj_zoning_youto']) r
   WHERE NOT (has_table_privilege('pgdt_platform', r, 'SELECT') AND has_table_privilege('pgdt_platform', r, 'INSERT')
              AND has_table_privilege('pgdt_platform', r, 'TRUNCATE'))
      OR has_table_privilege('pgdt_platform', r, 'UPDATE') OR has_table_privilege('pgdt_platform', r, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: pgdt_platform does not hold SELECT, INSERT and TRUNCATE, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- dbt's layer role reads the three of public_data
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['ksj_zoning', 'ksj_zoning_youto', 'ksj_zoning_mesh500']) t
   WHERE NOT has_table_privilege('pgdt_transform', 'public_data.' || t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: pgdt_transform cannot read: %', bad;
  END IF;

  -- no login role holds a direct grant on them: privileges live on the layer roles
  SELECT string_agg(c.oid::regclass::text || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a, pg_roles r
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'ksj\_zoning%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161800: a login role holds a grant on a zoning relation directly: %', bad;
  END IF;

  -- the five catalogue rows, the three of public_data with their cadence
  IF (SELECT count(*) FROM metadata.table_catalog
       WHERE schema_name IN ('public_data', 'staging') AND table_name LIKE 'ksj\_zoning%' AND source = 'migrate_202612161800') <> 5
     OR (SELECT count(*) FROM metadata.table_catalog
          WHERE schema_name = 'public_data' AND table_name LIKE 'ksj\_zoning%' AND update_freq = 'irregular' AND usage = 'reference') <> 3 THEN
    RAISE EXCEPTION 'migrate_202612161800: a catalogue row of the five relations is missing, or a table of public_data lacks its cadence';
  END IF;
END $$;
