-- migrate_202612162100: the tables dt/ingest/plateau_buildings.py loads through dlt, PLATEAU's buildings summed on the JIS half mesh (500 m), the usage code lookup and the cities covered, made here so the loader's role creates nothing (#1221)
--
-- Why. PLATEAU (3D City Models, MLIT and the municipalities, PDL-1.0) publishes every building of the cities it covers with its use, height,
-- storeys and footprint: the strongest public proxy for where commercial and residential load sits. The building-level rows (about 27.5 million)
-- go to the lakehouse (Iceberg, bronze.plateau_building), not the warehouse; the warehouse holds their aggregate on the half mesh. Coverage is
-- partial (the cities PLATEAU covers), so a mesh with no row means unknown, never zero; public_data.plateau_municipality lists the cities covered.
-- dt/ingest/plateau_buildings.py loads the three tables as the ingestion pilot loads the holidays (decision 0059, migrate_202612152330) and as the
-- KSJ railway and economic census slices load theirs (migrate_202612161200, migrate_202612161600): one dlt resource per table, write disposition
-- replace by the strategy insert-from-staging, and a frozen schema contract. A relation the load touches and that is missing dlt would create, so
-- every one is created here. dlt's own tables (public_data._dlt_loads, _dlt_version, _dlt_pipeline_state and staging._dlt_version) came with
-- migrate_202612152330 and are shared; this file only reads that they are there.
--
-- What it does:
--   public_data.plateau_building_mesh500   one row per half mesh with a building of a covered city: buildings, footprint area and estimated floor
--                                          area by usage group, PLATEAU's published floor area beside them; covered is true on every row
--   public_data.plateau_building_usage     one row per usage code of PLATEAU's Building_usage list: group, the code lists' label, an English label
--   public_data.plateau_municipality       one row per city covered: its edition, zip, members, building counts and a sha256 over its members
--   staging.<each of the three>            dlt's staging copy of each: the columns dlt writes, no constraint; emptied by dlt
--   Each new relation is revoked from PUBLIC and from every role the schema's default privileges hand it to, and catalogued in
--   metadata.table_catalog, sensitivity public: the three of public_data with usage reference and the cadence `irregular` (PLATEAU adds cities
--   and editions without a schedule; dt/ingest/cadence.py reads the word), the three of staging with usage source (dbt never reads them, so the
--   declared-table contract C43 leaves them out by its own rule). The three of public_data are declared as the dbt source plateau
--   (dbt/models/sources_inputs.yml) and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612162100").
--
-- Grants, to the layer roles (decision 0065), what dlt runs and nothing more:
--   pgdt_ingest     SELECT, INSERT, TRUNCATE on the six new relations: dlt empties each staging copy and fills it, then empties the table and fills
--                   it from the copy, in one statement batch (insert-from-staging). No UPDATE, no DELETE. pgdt_platform, the loader's login, uses them
--                   through its inheriting membership (migrate_078). TRUNCATE on the three of public_data is granted on tables this file creates, which
--                   no other writer has.
--   pgdt_transform  SELECT on the three of public_data.
--
-- Needs 078 (pgdt_ingest), 079 (pgdt_transform), migrate_202612152330 (dlt's own tables) and the handover (pgdt_migrator owns public_data, staging,
-- metadata and their tables). It stops at its first statements if a role, dlt's tables or the right to create in the two schemas is missing, or if a
-- relation it creates already exists. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with
-- assertions: the six relations are there; each is granted exactly as above and to no one else but its owner (PUBLIC included); the login
-- pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login role holds a direct grant on them; the six catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612162100_plateau_buildings_before.sql (DROP TABLE of the six, the six catalogue rows deleted) and Flyway's history row
-- for 202612162100; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612162100 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles, dlt's own tables, the right to create in the two schemas, and none of the new relations yet
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612162100: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: dlt''s own tables are missing: % (migrate_202612152330)', missing;
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612162100: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612162100: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  SELECT string_agg(s || '.' || t, ', ') INTO missing
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality']) t
   WHERE to_regclass(s || '.' || t) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: these relations exist already (a load that created them itself?): %', missing;
  END IF;
END $$;

-- 2. the tables of public_data
CREATE TABLE public_data.plateau_building_mesh500 (
  mesh_code                            text              NOT NULL PRIMARY KEY CHECK (mesh_code ~ '^[0-9]+$' AND length(mesh_code) = 9),
  covered                              boolean           NOT NULL CHECK (covered),
  buildings                            bigint            NOT NULL CHECK (buildings > 0),
  buildings_residential                bigint            NOT NULL CHECK (buildings_residential >= 0),
  footprint_area_m2_residential        double precision  NOT NULL CHECK (footprint_area_m2_residential >= 0),
  estimated_floor_area_m2_residential  double precision  NOT NULL CHECK (estimated_floor_area_m2_residential >= 0),
  buildings_commercial                 bigint            NOT NULL CHECK (buildings_commercial >= 0),
  footprint_area_m2_commercial         double precision  NOT NULL CHECK (footprint_area_m2_commercial >= 0),
  estimated_floor_area_m2_commercial   double precision  NOT NULL CHECK (estimated_floor_area_m2_commercial >= 0),
  buildings_public                     bigint            NOT NULL CHECK (buildings_public >= 0),
  footprint_area_m2_public             double precision  NOT NULL CHECK (footprint_area_m2_public >= 0),
  estimated_floor_area_m2_public       double precision  NOT NULL CHECK (estimated_floor_area_m2_public >= 0),
  buildings_industrial                 bigint            NOT NULL CHECK (buildings_industrial >= 0),
  footprint_area_m2_industrial         double precision  NOT NULL CHECK (footprint_area_m2_industrial >= 0),
  estimated_floor_area_m2_industrial   double precision  NOT NULL CHECK (estimated_floor_area_m2_industrial >= 0),
  buildings_other                      bigint            NOT NULL CHECK (buildings_other >= 0),
  footprint_area_m2_other              double precision  NOT NULL CHECK (footprint_area_m2_other >= 0),
  estimated_floor_area_m2_other        double precision  NOT NULL CHECK (estimated_floor_area_m2_other >= 0),
  buildings_unknown                    bigint            NOT NULL CHECK (buildings_unknown >= 0),
  footprint_area_m2_unknown            double precision  NOT NULL CHECK (footprint_area_m2_unknown >= 0),
  estimated_floor_area_m2_unknown      double precision  NOT NULL CHECK (estimated_floor_area_m2_unknown >= 0),
  published_floor_area_m2              double precision  NOT NULL CHECK (published_floor_area_m2 >= 0),
  buildings_with_published_floor_area  bigint            NOT NULL CHECK (buildings_with_published_floor_area BETWEEN 0 AND buildings),
  buildings_without_estimate           bigint            NOT NULL CHECK (buildings_without_estimate BETWEEN 0 AND buildings),
  source_id                            text              NOT NULL,
  load_batch_id                        bigint            NOT NULL,
  _dlt_load_id                         text              NOT NULL,
  _dlt_id                              text              NOT NULL,
  CHECK (buildings = buildings_residential + buildings_commercial + buildings_public + buildings_industrial + buildings_other + buildings_unknown)
);
CREATE TABLE public_data.plateau_building_usage (
  usage_code                           text              NOT NULL PRIMARY KEY CHECK (usage_code ~ '^[0-9]+$' AND length(usage_code) = 3),
  usage_group                          text              NOT NULL CHECK (usage_group = ANY (ARRAY['residential', 'commercial', 'public', 'industrial', 'other', 'unknown'])),
  label_ja                             text,
  label_en                             text              NOT NULL,
  _dlt_load_id                         text              NOT NULL,
  _dlt_id                              text              NOT NULL
);
CREATE TABLE public_data.plateau_municipality (
  municipality_code                    text              NOT NULL PRIMARY KEY CHECK (municipality_code ~ '^[0-9]+$' AND length(municipality_code) = 5),
  edition_year                         smallint          NOT NULL CHECK (edition_year BETWEEN 2020 AND 2099),
  citygml_url                          text              NOT NULL CHECK (citygml_url LIKE 'https://%'),
  zip_bytes                            bigint            NOT NULL CHECK (zip_bytes > 0),
  gml_members                          bigint            NOT NULL CHECK (gml_members > 0),
  buildings                            bigint            NOT NULL CHECK (buildings > 0),
  buildings_placed                     bigint            NOT NULL CHECK (buildings_placed BETWEEN 0 AND buildings),
  source_sha256                        text              NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  source_id                            text              NOT NULL,
  load_batch_id                        bigint            NOT NULL,
  _dlt_load_id                         text              NOT NULL,
  _dlt_id                              text              NOT NULL
);
COMMENT ON TABLE public_data.plateau_building_mesh500 IS 'PLATEAU buildings (3D City Models, MLIT and the municipalities; PDL-1.0, attribution required) summed on the JIS half mesh (500 m): one row per mesh holding a building of a covered city. A mesh with no row is unknown, not zero: public_data.plateau_municipality lists the cities covered. The buildings themselves are in the lake (bronze.plateau_building). Replaced whole by dlt (dt/ingest/plateau_buildings.py). migrate_202612162100.';
COMMENT ON TABLE public_data.plateau_building_usage IS 'The usage codes of PLATEAU''s Building_usage code list: the group each is summed in, the code lists'' label and an English label. Replaced whole by dlt. migrate_202612162100.';
COMMENT ON TABLE public_data.plateau_municipality IS 'The cities PLATEAU covers, as loaded: one row per city code (a designated city under its city code, not its wards''), its edition and zip, and its building counts. Replaced whole by dlt. migrate_202612162100.';

-- 3. dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.plateau_building_mesh500 (
  mesh_code                            text,
  covered                              boolean,
  buildings                            bigint,
  buildings_residential                bigint,
  footprint_area_m2_residential        double precision,
  estimated_floor_area_m2_residential  double precision,
  buildings_commercial                 bigint,
  footprint_area_m2_commercial         double precision,
  estimated_floor_area_m2_commercial   double precision,
  buildings_public                     bigint,
  footprint_area_m2_public             double precision,
  estimated_floor_area_m2_public       double precision,
  buildings_industrial                 bigint,
  footprint_area_m2_industrial         double precision,
  estimated_floor_area_m2_industrial   double precision,
  buildings_other                      bigint,
  footprint_area_m2_other              double precision,
  estimated_floor_area_m2_other        double precision,
  buildings_unknown                    bigint,
  footprint_area_m2_unknown            double precision,
  estimated_floor_area_m2_unknown      double precision,
  published_floor_area_m2              double precision,
  buildings_with_published_floor_area  bigint,
  buildings_without_estimate           bigint,
  source_id                            text,
  load_batch_id                        bigint,
  _dlt_load_id                         text,
  _dlt_id                              text
);
CREATE TABLE staging.plateau_building_usage (
  usage_code                           text,
  usage_group                          text,
  label_ja                             text,
  label_en                             text,
  _dlt_load_id                         text,
  _dlt_id                              text
);
CREATE TABLE staging.plateau_municipality (
  municipality_code                    text,
  edition_year                         smallint,
  citygml_url                          text,
  zip_bytes                            bigint,
  gml_members                          bigint,
  buildings                            bigint,
  buildings_placed                     bigint,
  source_sha256                        text,
  source_id                            text,
  load_batch_id                        bigint,
  _dlt_load_id                         text,
  _dlt_id                              text
);

-- 4. the grants: what dlt runs, to the layer roles. Every grant but the owner's is stripped first, so the grants below are the whole list.
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOR v IN SELECT (s || '.' || t)::regclass
             FROM unnest(ARRAY['public_data', 'staging']) s,
                  unnest(ARRAY['plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality']) t
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON public_data.plateau_building_mesh500, public_data.plateau_building_usage, public_data.plateau_municipality TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.plateau_building_mesh500, staging.plateau_building_usage, staging.plateau_municipality TO pgdt_ingest;
GRANT SELECT ON public_data.plateau_building_mesh500, public_data.plateau_building_usage, public_data.plateau_municipality TO pgdt_transform;

-- 5. the catalogue rows; a table of public_data carries its cadence (dt/ingest/cadence.py), a staging copy none
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
SELECT w.schema_name, w.table_name, w.cadence, w.usage, w.description, 'migrate_202612162100', 'public', 'platform'
  FROM (VALUES
    ('public_data', 'plateau_building_mesh500', 'irregular', 'reference', 'PLATEAU buildings summed on the 500 m half mesh by usage group (MLIT and the municipalities, PDL-1.0, attribution required); a mesh with no row is unknown, not zero'),
    ('public_data', 'plateau_building_usage',   'irregular', 'reference', 'PLATEAU''s building usage codes: group, Japanese and English label'),
    ('public_data', 'plateau_municipality',     'irregular', 'reference', 'The cities PLATEAU covers, as loaded: edition, zip and building counts (PDL-1.0, attribution required)'),
    ('staging', 'plateau_building_mesh500', NULL, 'source', 'dlt''s staging copy of public_data.plateau_building_mesh500. dbt never reads it.'),
    ('staging', 'plateau_building_usage',   NULL, 'source', 'dlt''s staging copy of public_data.plateau_building_usage. dbt never reads it.'),
    ('staging', 'plateau_municipality',     NULL, 'source', 'dlt''s staging copy of public_data.plateau_municipality. dbt never reads it.')
  ) AS w(schema_name, table_name, cadence, usage, description)
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 6. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the six relations
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality']) t
   WHERE to_regclass(s || '.' || t) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: these relations were not created: %', bad;
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname IN ('plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality')
     AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'))
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND n.nspname = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: a grant on a PLATEAU relation is not one this migration makes: %', bad;
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality']) t
   WHERE NOT (has_table_privilege('pgdt_platform', s || '.' || t, 'SELECT') AND has_table_privilege('pgdt_platform', s || '.' || t, 'INSERT')
              AND has_table_privilege('pgdt_platform', s || '.' || t, 'TRUNCATE'))
      OR has_table_privilege('pgdt_platform', s || '.' || t, 'UPDATE') OR has_table_privilege('pgdt_platform', s || '.' || t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: pgdt_platform does not hold SELECT, INSERT and TRUNCATE, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- dbt's layer role reads the three of public_data
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality']) t
   WHERE NOT has_table_privilege('pgdt_transform', 'public_data.' || t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: pgdt_transform cannot read: %', bad;
  END IF;

  -- no login role holds a direct grant on them: privileges live on the layer roles
  SELECT string_agg(c.oid::regclass::text || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a, pg_roles r
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname IN ('plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality')
     AND c.relkind = 'r' AND a.grantee <> c.relowner AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162100: a login role holds a grant on a PLATEAU relation directly: %', bad;
  END IF;

  -- the six catalogue rows, the three of public_data with their cadence
  IF (SELECT count(*) FROM metadata.table_catalog
       WHERE schema_name IN ('public_data', 'staging') AND table_name IN ('plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality')
         AND source = 'migrate_202612162100') <> 6
     OR (SELECT count(*) FROM metadata.table_catalog
          WHERE schema_name = 'public_data' AND table_name IN ('plateau_building_mesh500', 'plateau_building_usage', 'plateau_municipality')
            AND update_freq = 'irregular' AND usage = 'reference') <> 3 THEN
    RAISE EXCEPTION 'migrate_202612162100: a catalogue row of the six relations is missing, or a table of public_data lacks its cadence';
  END IF;
END $$;
