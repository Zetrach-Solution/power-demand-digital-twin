-- migrate_202612161200: the tables dt/ingest/ksj_railway.py loads through dlt, KSJ railway lines, stations and station ridership with their code lists, made here so the loader's role creates nothing (#1217)
--
-- Why. The warehouse held railway only as a land-use class. MLIT's National Land Numerical Information publishes the network (N02, edition N02-25)
-- and the ridership of each station (S12, edition S12-24, years 2011 to 2023), both CC BY 4.0 under the Government of Japan Standard Terms of Use.
-- dt/ingest/ksj_railway.py loads them as the ingestion pilot loads the holidays (decision 0059, migrate_202612152330): one dlt resource per table,
-- write disposition replace by the strategy insert-from-staging, and a frozen schema contract. Under a frozen contract dlt adds no column of its own
-- design, but a relation that is missing it creates: so every relation the load touches is created here. dlt's own tables (public_data._dlt_loads,
-- _dlt_version, _dlt_pipeline_state and staging._dlt_version) came with migrate_202612152330 and are shared; this file only reads that they are there.
--
-- What it does:
--   public_data.ksj_railway_line              one row per N02 railway section; geometry a LineString in EPSG:4326
--   public_data.ksj_railway_station           one row per N02 line-station (a station on n lines has n rows); geometry a LineString in EPSG:4326
--   public_data.ksj_station_ridership         S12 in long form, one row per (station_code, year)
--   public_data.ksj_railway_class             the code lists, the source codes as they are: railway class, institution type,
--   public_data.ksj_institution_type          and S12's duplicate code and data code
--   public_data.ksj_ridership_duplicate_code
--   public_data.ksj_ridership_data_code
--   staging.<each of the seven>               dlt's staging copy of each: the columns dlt writes, no constraint; emptied by dlt before each load
--   Each new relation is revoked from PUBLIC and from every role the schema's default privileges hand it to, and catalogued in metadata.table_catalog,
--   sensitivity public: the seven of public_data with usage reference and the cadence `irregular` (a new KSJ edition is a new file to pin and a
--   change of the loader, never a date; dt/ingest/cadence.py reads the word), the seven of staging with usage source (dbt never reads them, so the
--   declared-table contract C43 leaves them out by its own rule). The seven of public_data are declared as dbt sources (dbt/models/sources_inputs.yml,
--   sources ksj_railway and ksj_station_ridership) and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612161200").
--
-- Grants, to the layer roles (decision 0065), what dlt runs and nothing more:
--   pgdt_ingest     SELECT, INSERT, TRUNCATE on the fourteen new relations: dlt empties each staging copy and fills it, then empties the table and fills
--                   it from the copy, in one statement batch (insert-from-staging). No UPDATE, no DELETE. pgdt_platform, the loader's login, uses them
--                   through its inheriting membership (migrate_078). TRUNCATE on the seven of public_data is granted on tables this file creates, which
--                   no other writer has.
--   pgdt_transform  SELECT on the seven of public_data.
--
-- Needs 078 (pgdt_ingest), 079 (pgdt_transform), migrate_202612152330 (dlt's own tables), PostGIS (the geometry type) and the handover
-- (pgdt_migrator owns public_data, staging, metadata and their tables). It stops at its first statements if a role, dlt's tables, the right to create
-- in the two schemas or the geometry type is missing, or if a relation it creates already exists. It runs on the warehouse of record and nowhere else,
-- as Flyway's pgdt_migrator (decision 0064). Ends with assertions: the fourteen relations are there; each is granted exactly as above and to no one
-- else but its owner (PUBLIC included); the login pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login role holds a
-- direct grant on them; the fourteen catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612161200_ksj_railway_before.sql (DROP TABLE of the fourteen, the fourteen catalogue rows deleted) and Flyway's history row
-- for 202612161200; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612161200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
  END IF;
END $$;

SET LOCAL lock_timeout = '10s';

-- 1. the preconditions: the roles, dlt's own tables, the right to create in the two schemas, the geometry type, and none of the new relations yet
DO $$
DECLARE
  missing text;
BEGIN
  SELECT string_agg(r, ', ') INTO missing FROM unnest(ARRAY['pgdt_platform', 'pgdt_ingest', 'pgdt_transform']) r WHERE to_regrole(r) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612161200: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: dlt''s own tables are missing: % (migrate_202612152330)', missing;
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612161200: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612161200: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  IF to_regtype('geometry') IS NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: the PostGIS type geometry is not on the search path';
  END IF;
  SELECT string_agg(s || '.' || t, ', ') INTO missing
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['ksj_railway_line', 'ksj_railway_station', 'ksj_station_ridership', 'ksj_railway_class', 'ksj_institution_type',
                      'ksj_ridership_duplicate_code', 'ksj_ridership_data_code']) t
   WHERE to_regclass(s || '.' || t) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: these relations exist already (a load that created them itself?): %', missing;
  END IF;
END $$;

-- 2. the tables of public_data
CREATE TABLE public_data.ksj_railway_line (
  feature_no            bigint                     NOT NULL PRIMARY KEY CHECK (feature_no > 0),
  railway_class_code    smallint                   NOT NULL,
  institution_type_code smallint                   NOT NULL,
  line_name             text                       NOT NULL,
  operator_name         text                       NOT NULL,
  geometry              geometry(LineString, 4326) NOT NULL,
  source_id             text                       NOT NULL,
  source_sha256         text                       NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint                     NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
CREATE TABLE public_data.ksj_railway_station (
  feature_no            bigint                     NOT NULL PRIMARY KEY CHECK (feature_no > 0),
  railway_class_code    smallint                   NOT NULL,
  institution_type_code smallint                   NOT NULL,
  line_name             text                       NOT NULL,
  operator_name         text                       NOT NULL,
  station_name          text                       NOT NULL,
  station_code          text                       NOT NULL UNIQUE CHECK (station_code ~ '^[0-9]+$' AND length(station_code) = 6),
  station_group_code    text                       NOT NULL CHECK (station_group_code ~ '^[0-9]+$' AND length(station_group_code) = 6),
  geometry              geometry(LineString, 4326) NOT NULL,
  source_id             text                       NOT NULL,
  source_sha256         text                       NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint                     NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
CREATE TABLE public_data.ksj_station_ridership (
  station_code          text                       NOT NULL CHECK (station_code ~ '^[0-9]+$' AND length(station_code) = 6),
  year                  smallint                   NOT NULL CHECK (year >= 2011),
  passengers_per_day    bigint                     NOT NULL CHECK (passengers_per_day >= 0),
  duplicate_code        smallint                   NOT NULL,
  data_code             smallint                   NOT NULL,
  source_id             text                       NOT NULL,
  source_sha256         text                       NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint                     NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL,
  PRIMARY KEY (station_code, year)
);
CREATE TABLE public_data.ksj_railway_class (
  code                  smallint                   NOT NULL PRIMARY KEY,
  name_ja               text,
  name_en               text                       NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
CREATE TABLE public_data.ksj_institution_type (
  code                  smallint                   NOT NULL PRIMARY KEY,
  name_ja               text,
  name_en               text                       NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
CREATE TABLE public_data.ksj_ridership_duplicate_code (
  code                  smallint                   NOT NULL PRIMARY KEY,
  name_ja               text,
  name_en               text                       NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
CREATE TABLE public_data.ksj_ridership_data_code (
  code                  smallint                   NOT NULL PRIMARY KEY,
  name_ja               text,
  name_en               text                       NOT NULL,
  _dlt_load_id          text                       NOT NULL,
  _dlt_id               text                       NOT NULL
);
COMMENT ON TABLE public_data.ksj_railway_line IS 'KSJ N02 railway sections (MLIT National Land Numerical Information, edition N02-25, CC BY 4.0, attribution required), one row per section; replaced whole by dlt (dt/ingest/ksj_railway.py). migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_railway_station IS 'KSJ N02 stations (edition N02-25, CC BY 4.0, attribution required), one row per line-station: a station on n lines has n rows, one station group. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_station_ridership IS 'KSJ S12 station ridership (edition S12-24, CC BY 4.0, attribution required), one row per station code and year. To total, sum only the rows with duplicate_code = 1. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_railway_class IS 'The KSJ railway class code list, the source codes as they are. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_institution_type IS 'The KSJ institution type code list, the source codes as they are. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_ridership_duplicate_code IS 'The S12 duplicate code list: 1 marks the row a total counts. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON TABLE public_data.ksj_ridership_data_code IS 'The S12 data code list: whether a figure is published for the station and year. Replaced whole by dlt. migrate_202612161200.';
COMMENT ON COLUMN public_data.ksj_railway_line.geometry IS 'The section, a LineString in EPSG:4326, longitude first; the file''s JGD2011 coordinates unchanged.';
COMMENT ON COLUMN public_data.ksj_railway_station.geometry IS 'The station''s platform line as N02 draws it, a LineString in EPSG:4326; the file''s JGD2011 coordinates unchanged.';

-- 3. dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.ksj_railway_line (
  feature_no            bigint,
  railway_class_code    smallint,
  institution_type_code smallint,
  line_name             text,
  operator_name         text,
  geometry              geometry(LineString, 4326),
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_railway_station (
  feature_no            bigint,
  railway_class_code    smallint,
  institution_type_code smallint,
  line_name             text,
  operator_name         text,
  station_name          text,
  station_code          text,
  station_group_code    text,
  geometry              geometry(LineString, 4326),
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_station_ridership (
  station_code          text,
  year                  smallint,
  passengers_per_day    bigint,
  duplicate_code        smallint,
  data_code             smallint,
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_railway_class (
  code                  smallint,
  name_ja               text,
  name_en               text,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_institution_type (
  code                  smallint,
  name_ja               text,
  name_en               text,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_ridership_duplicate_code (
  code                  smallint,
  name_ja               text,
  name_en               text,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.ksj_ridership_data_code (
  code                  smallint,
  name_ja               text,
  name_en               text,
  _dlt_load_id          text,
  _dlt_id               text
);

-- 4. the grants: what dlt runs, to the layer roles. Every grant but the owner's is stripped first, so the grants below are the whole list.
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOR v IN SELECT (s || '.' || t)::regclass
             FROM unnest(ARRAY['public_data', 'staging']) s,
                  unnest(ARRAY['ksj_railway_line', 'ksj_railway_station', 'ksj_station_ridership', 'ksj_railway_class', 'ksj_institution_type',
                               'ksj_ridership_duplicate_code', 'ksj_ridership_data_code']) t
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON public_data.ksj_railway_line, public_data.ksj_railway_station, public_data.ksj_station_ridership, public_data.ksj_railway_class, public_data.ksj_institution_type, public_data.ksj_ridership_duplicate_code, public_data.ksj_ridership_data_code TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.ksj_railway_line, staging.ksj_railway_station, staging.ksj_station_ridership, staging.ksj_railway_class, staging.ksj_institution_type, staging.ksj_ridership_duplicate_code, staging.ksj_ridership_data_code TO pgdt_ingest;
GRANT SELECT ON public_data.ksj_railway_line, public_data.ksj_railway_station, public_data.ksj_station_ridership, public_data.ksj_railway_class, public_data.ksj_institution_type, public_data.ksj_ridership_duplicate_code, public_data.ksj_ridership_data_code TO pgdt_transform;

-- 5. the catalogue rows; a table of public_data carries its cadence (dt/ingest/cadence.py), a staging copy none
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
SELECT w.schema_name, w.table_name, w.cadence, w.usage, w.description, 'migrate_202612161200', 'public', 'platform'
  FROM (VALUES
    ('public_data', 'ksj_railway_line',             'irregular', 'reference', 'KSJ N02 railway sections (MLIT, edition N02-25, CC BY 4.0, attribution required), one row per section, with geometry'),
    ('public_data', 'ksj_railway_station',          'irregular', 'reference', 'KSJ N02 stations (MLIT, edition N02-25, CC BY 4.0, attribution required), one row per line-station, with geometry'),
    ('public_data', 'ksj_station_ridership',        'irregular', 'reference', 'KSJ S12 station ridership (MLIT, edition S12-24, CC BY 4.0, attribution required), one row per station and year'),
    ('public_data', 'ksj_railway_class',            'irregular', 'reference', 'KSJ railway class code list'),
    ('public_data', 'ksj_institution_type',         'irregular', 'reference', 'KSJ institution type code list'),
    ('public_data', 'ksj_ridership_duplicate_code', 'irregular', 'reference', 'KSJ S12 duplicate code list'),
    ('public_data', 'ksj_ridership_data_code',      'irregular', 'reference', 'KSJ S12 data code list'),
    ('staging', 'ksj_railway_line',             NULL, 'source', 'dlt''s staging copy of public_data.ksj_railway_line. dbt never reads it.'),
    ('staging', 'ksj_railway_station',          NULL, 'source', 'dlt''s staging copy of public_data.ksj_railway_station. dbt never reads it.'),
    ('staging', 'ksj_station_ridership',        NULL, 'source', 'dlt''s staging copy of public_data.ksj_station_ridership. dbt never reads it.'),
    ('staging', 'ksj_railway_class',            NULL, 'source', 'dlt''s staging copy of public_data.ksj_railway_class. dbt never reads it.'),
    ('staging', 'ksj_institution_type',         NULL, 'source', 'dlt''s staging copy of public_data.ksj_institution_type. dbt never reads it.'),
    ('staging', 'ksj_ridership_duplicate_code', NULL, 'source', 'dlt''s staging copy of public_data.ksj_ridership_duplicate_code. dbt never reads it.'),
    ('staging', 'ksj_ridership_data_code',      NULL, 'source', 'dlt''s staging copy of public_data.ksj_ridership_data_code. dbt never reads it.')
  ) AS w(schema_name, table_name, cadence, usage, description)
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 6. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the fourteen relations
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['ksj_railway_line', 'ksj_railway_station', 'ksj_station_ridership', 'ksj_railway_class', 'ksj_institution_type',
                      'ksj_ridership_duplicate_code', 'ksj_ridership_data_code']) t
   WHERE to_regclass(s || '.' || t) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: these relations were not created: %', bad;
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'ksj\_%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'))
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND n.nspname = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: a grant on a KSJ relation is not one this migration makes: %', bad;
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['ksj_railway_line', 'ksj_railway_station', 'ksj_station_ridership', 'ksj_railway_class', 'ksj_institution_type',
                      'ksj_ridership_duplicate_code', 'ksj_ridership_data_code']) t
   WHERE NOT (has_table_privilege('pgdt_platform', s || '.' || t, 'SELECT') AND has_table_privilege('pgdt_platform', s || '.' || t, 'INSERT')
              AND has_table_privilege('pgdt_platform', s || '.' || t, 'TRUNCATE'))
      OR has_table_privilege('pgdt_platform', s || '.' || t, 'UPDATE') OR has_table_privilege('pgdt_platform', s || '.' || t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: pgdt_platform does not hold SELECT, INSERT and TRUNCATE, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- dbt's layer role reads the seven of public_data
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['ksj_railway_line', 'ksj_railway_station', 'ksj_station_ridership', 'ksj_railway_class', 'ksj_institution_type',
                      'ksj_ridership_duplicate_code', 'ksj_ridership_data_code']) t
   WHERE NOT has_table_privilege('pgdt_transform', 'public_data.' || t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: pgdt_transform cannot read: %', bad;
  END IF;

  -- no login role holds a direct grant on them: privileges live on the layer roles
  SELECT string_agg(c.oid::regclass::text || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a, pg_roles r
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'ksj\_%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612161200: a login role holds a grant on a KSJ relation directly: %', bad;
  END IF;

  -- the fourteen catalogue rows, the seven of public_data with their cadence
  IF (SELECT count(*) FROM metadata.table_catalog
       WHERE schema_name IN ('public_data', 'staging') AND table_name LIKE 'ksj\_%' AND source = 'migrate_202612161200') <> 14
     OR (SELECT count(*) FROM metadata.table_catalog
          WHERE schema_name = 'public_data' AND table_name LIKE 'ksj\_%' AND update_freq = 'irregular' AND usage = 'reference') <> 7 THEN
    RAISE EXCEPTION 'migrate_202612161200: a catalogue row of the fourteen relations is missing, or a table of public_data lacks its cadence';
  END IF;
END $$;
