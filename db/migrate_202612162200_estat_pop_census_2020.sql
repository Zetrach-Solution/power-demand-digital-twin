-- migrate_202612162200: the tables dt/ingest/estat_pop_census_2020.py loads through dlt, the 2020 Population Census on the JIS half mesh (500 m) with its indicator lookup, made here so the loader's role creates nothing (#1223)
--
-- Why. The warehouse holds the 2020 Population Census on the 1 km mesh only, as total population and total households (public_data.census_mesh_1km,
-- e-Stat T001140). e-Stat's statistical GIS publishes the census on the half mesh with the household, labour force and housing items: T001141
-- (households by size and family type), T001144 (migration, labour force status, place of work or schooling) and T001194 (households by tenure
-- of dwelling and type of building), under the government standard terms of use 2.0, compatible with CC BY 4.0. dt/ingest/estat_pop_census_2020.py
-- loads them on the helpers of the 2021 economic census slice (migrate_202612161600), as the ingestion pilot loads the holidays (decision 0059,
-- migrate_202612152330): one dlt resource per table, write disposition replace by the strategy insert-from-staging, and a frozen schema contract.
-- A relation the load touches and that is missing dlt would create, so every one is created here. dlt's own tables (public_data._dlt_loads,
-- _dlt_version, _dlt_pipeline_state and staging._dlt_version) came with migrate_202612152330 and are shared; this file only reads that they are there.
--
-- What it does:
--   public_data.estat_pop_census_2020_mesh500_households         T001141 in long form, one row per (mesh_code, indicator_code)
--   public_data.estat_pop_census_2020_mesh500_labour_commuting   T001144 in long form, the same
--   public_data.estat_pop_census_2020_mesh500_housing            T001194 in long form, the same; it counts households, not dwellings
--   public_data.estat_pop_census_2020_indicator                  one row per indicator code of the three: column, Japanese and English label, unit
--   staging.<each of the four>                                   dlt's staging copy of each: the columns dlt writes, no constraint; emptied by dlt
--   A suppressed value is null with suppressed true, and only then (a CHECK). Each new relation is revoked from PUBLIC and from every role the
--   schema's default privileges hand it to, and catalogued in metadata.table_catalog, sensitivity public: the four of public_data with usage
--   reference and the cadence `once` (a census edition is loaded once; dt/ingest/cadence.py reads the word), the four of staging with usage source
--   (dbt never reads them, so the declared-table contract C43 leaves them out by its own rule). The four of public_data are declared as the dbt
--   source estat_pop_census_2020 (dbt/models/sources_inputs.yml) and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612162200").
--
-- Grants, to the layer roles (decision 0065), what dlt runs and nothing more:
--   pgdt_ingest     SELECT, INSERT, TRUNCATE on the eight new relations: dlt empties each staging copy and fills it, then empties the table and fills
--                   it from the copy, in one statement batch (insert-from-staging). No UPDATE, no DELETE. pgdt_platform, the loader's login, uses them
--                   through its inheriting membership (migrate_078). TRUNCATE on the four of public_data is granted on tables this file creates, which
--                   no other writer has.
--   pgdt_transform  SELECT on the four of public_data.
--
-- Needs 078 (pgdt_ingest), 079 (pgdt_transform), migrate_202612152330 (dlt's own tables) and the handover (pgdt_migrator owns public_data, staging,
-- metadata and their tables). It stops at its first statements if a role, dlt's tables or the right to create in the two schemas is missing, or if a
-- relation it creates already exists. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with
-- assertions: the eight relations are there; each is granted exactly as above and to no one else but its owner (PUBLIC included); the login
-- pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login role holds a direct grant on them; the eight catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612162200_estat_pop_census_2020_before.sql (DROP TABLE of the eight, the eight catalogue rows deleted) and Flyway's history row
-- for 202612162200; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612162200 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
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
    RAISE EXCEPTION 'migrate_202612162200: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612162200: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: dlt''s own tables are missing: % (migrate_202612152330)', missing;
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612162200: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612162200: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  SELECT string_agg(s || '.' || t, ', ') INTO missing
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_pop_census_2020_mesh500_households', 'estat_pop_census_2020_mesh500_labour_commuting', 'estat_pop_census_2020_mesh500_housing',
                      'estat_pop_census_2020_indicator']) t
   WHERE to_regclass(s || '.' || t) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: these relations exist already (a load that created them itself?): %', missing;
  END IF;
END $$;

-- 2. the tables of public_data
CREATE TABLE public_data.estat_pop_census_2020_mesh500_households (
  mesh_code             text      NOT NULL CHECK (mesh_code ~ '^[0-9]+$' AND length(mesh_code) = 9),
  survey_year           smallint  NOT NULL CHECK (survey_year = 2020),
  indicator_code        text      NOT NULL CHECK (indicator_code ~ '^T001141[0-9]+$' AND length(indicator_code) = 10),
  value                 bigint    CHECK (value >= 0),
  suppressed            boolean   NOT NULL,
  source_id             text      NOT NULL,
  source_sha256         text      NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint    NOT NULL,
  _dlt_load_id          text      NOT NULL,
  _dlt_id               text      NOT NULL,
  PRIMARY KEY (mesh_code, indicator_code),
  CHECK ((value IS NULL) = suppressed)
);
CREATE TABLE public_data.estat_pop_census_2020_mesh500_labour_commuting (
  mesh_code             text      NOT NULL CHECK (mesh_code ~ '^[0-9]+$' AND length(mesh_code) = 9),
  survey_year           smallint  NOT NULL CHECK (survey_year = 2020),
  indicator_code        text      NOT NULL CHECK (indicator_code ~ '^T001144[0-9]+$' AND length(indicator_code) = 10),
  value                 bigint    CHECK (value >= 0),
  suppressed            boolean   NOT NULL,
  source_id             text      NOT NULL,
  source_sha256         text      NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint    NOT NULL,
  _dlt_load_id          text      NOT NULL,
  _dlt_id               text      NOT NULL,
  PRIMARY KEY (mesh_code, indicator_code),
  CHECK ((value IS NULL) = suppressed)
);
CREATE TABLE public_data.estat_pop_census_2020_mesh500_housing (
  mesh_code             text      NOT NULL CHECK (mesh_code ~ '^[0-9]+$' AND length(mesh_code) = 9),
  survey_year           smallint  NOT NULL CHECK (survey_year = 2020),
  indicator_code        text      NOT NULL CHECK (indicator_code ~ '^T001194[0-9]+$' AND length(indicator_code) = 10),
  value                 bigint    CHECK (value >= 0),
  suppressed            boolean   NOT NULL,
  source_id             text      NOT NULL,
  source_sha256         text      NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id         bigint    NOT NULL,
  _dlt_load_id          text      NOT NULL,
  _dlt_id               text      NOT NULL,
  PRIMARY KEY (mesh_code, indicator_code),
  CHECK ((value IS NULL) = suppressed)
);
CREATE TABLE public_data.estat_pop_census_2020_indicator (
  indicator_code        text      NOT NULL PRIMARY KEY CHECK (indicator_code ~ '^T0011(41|44|94)[0-9]+$' AND length(indicator_code) = 10),
  stats_id              text      NOT NULL CHECK (stats_id IN ('T001141', 'T001144', 'T001194') AND left(indicator_code, 7) = stats_id),
  column_no             smallint  NOT NULL CHECK (column_no > 0),
  label_ja              text      NOT NULL,
  label_en              text,
  unit                  text      CHECK (unit IN ('households', 'persons')),
  _dlt_load_id          text      NOT NULL,
  _dlt_id               text      NOT NULL
);
COMMENT ON TABLE public_data.estat_pop_census_2020_mesh500_households IS 'The 2020 Population Census on the JIS half mesh (500 m), e-Stat T001141: the household items (households by size and family type), one row per mesh and indicator. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt (dt/ingest/estat_pop_census_2020.py). migrate_202612162200.';
COMMENT ON TABLE public_data.estat_pop_census_2020_mesh500_labour_commuting IS 'The 2020 Population Census on the JIS half mesh (500 m), e-Stat T001144: migration, labour force status, and place of work or schooling, one row per mesh and indicator. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt. migrate_202612162200.';
COMMENT ON TABLE public_data.estat_pop_census_2020_mesh500_housing IS 'The 2020 Population Census on the JIS half mesh (500 m), e-Stat T001194: households by the tenure of their dwelling and the type of building, one row per mesh and indicator. It counts households, not dwellings. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt. migrate_202612162200.';
COMMENT ON TABLE public_data.estat_pop_census_2020_indicator IS 'The indicators of e-Stat T001141, T001144 and T001194 (2020 Population Census, half mesh): the published Japanese label, an English label and the unit of each indicator code. Replaced whole by dlt. migrate_202612162200.';

-- 3. dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.estat_pop_census_2020_mesh500_households (
  mesh_code             text,
  survey_year           smallint,
  indicator_code        text,
  value                 bigint,
  suppressed            boolean,
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.estat_pop_census_2020_mesh500_labour_commuting (
  mesh_code             text,
  survey_year           smallint,
  indicator_code        text,
  value                 bigint,
  suppressed            boolean,
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.estat_pop_census_2020_mesh500_housing (
  mesh_code             text,
  survey_year           smallint,
  indicator_code        text,
  value                 bigint,
  suppressed            boolean,
  source_id             text,
  source_sha256         text,
  load_batch_id         bigint,
  _dlt_load_id          text,
  _dlt_id               text
);
CREATE TABLE staging.estat_pop_census_2020_indicator (
  indicator_code        text,
  stats_id              text,
  column_no             smallint,
  label_ja              text,
  label_en              text,
  unit                  text,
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
                  unnest(ARRAY['estat_pop_census_2020_mesh500_households', 'estat_pop_census_2020_mesh500_labour_commuting', 'estat_pop_census_2020_mesh500_housing',
                               'estat_pop_census_2020_indicator']) t
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON public_data.estat_pop_census_2020_mesh500_households, public_data.estat_pop_census_2020_mesh500_labour_commuting, public_data.estat_pop_census_2020_mesh500_housing, public_data.estat_pop_census_2020_indicator TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.estat_pop_census_2020_mesh500_households, staging.estat_pop_census_2020_mesh500_labour_commuting, staging.estat_pop_census_2020_mesh500_housing, staging.estat_pop_census_2020_indicator TO pgdt_ingest;
GRANT SELECT ON public_data.estat_pop_census_2020_mesh500_households, public_data.estat_pop_census_2020_mesh500_labour_commuting, public_data.estat_pop_census_2020_mesh500_housing, public_data.estat_pop_census_2020_indicator TO pgdt_transform;

-- 5. the catalogue rows; a table of public_data carries its cadence (dt/ingest/cadence.py), a staging copy none
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
SELECT w.schema_name, w.table_name, w.cadence, w.usage, w.description, 'migrate_202612162200', 'public', 'platform'
  FROM (VALUES
    ('public_data', 'estat_pop_census_2020_mesh500_households',       'once', 'reference', '2020 Population Census, half mesh, households by size and family type (e-Stat T001141, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per mesh and indicator'),
    ('public_data', 'estat_pop_census_2020_mesh500_labour_commuting', 'once', 'reference', '2020 Population Census, half mesh, migration, labour force status and place of work or schooling (e-Stat T001144, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per mesh and indicator'),
    ('public_data', 'estat_pop_census_2020_mesh500_housing',          'once', 'reference', '2020 Population Census, half mesh, households by tenure of dwelling and type of building, households not dwellings (e-Stat T001194, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per mesh and indicator'),
    ('public_data', 'estat_pop_census_2020_indicator',                'once', 'reference', 'The indicators of e-Stat T001141, T001144 and T001194: Japanese and English label and unit'),
    ('staging', 'estat_pop_census_2020_mesh500_households',       NULL, 'source', 'dlt''s staging copy of public_data.estat_pop_census_2020_mesh500_households. dbt never reads it.'),
    ('staging', 'estat_pop_census_2020_mesh500_labour_commuting', NULL, 'source', 'dlt''s staging copy of public_data.estat_pop_census_2020_mesh500_labour_commuting. dbt never reads it.'),
    ('staging', 'estat_pop_census_2020_mesh500_housing',          NULL, 'source', 'dlt''s staging copy of public_data.estat_pop_census_2020_mesh500_housing. dbt never reads it.'),
    ('staging', 'estat_pop_census_2020_indicator',                NULL, 'source', 'dlt''s staging copy of public_data.estat_pop_census_2020_indicator. dbt never reads it.')
  ) AS w(schema_name, table_name, cadence, usage, description)
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 6. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the eight relations
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_pop_census_2020_mesh500_households', 'estat_pop_census_2020_mesh500_labour_commuting', 'estat_pop_census_2020_mesh500_housing',
                      'estat_pop_census_2020_indicator']) t
   WHERE to_regclass(s || '.' || t) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: these relations were not created: %', bad;
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'estat\_pop\_census\_2020\_%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'))
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND n.nspname = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: a grant on a population census relation is not one this migration makes: %', bad;
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_pop_census_2020_mesh500_households', 'estat_pop_census_2020_mesh500_labour_commuting', 'estat_pop_census_2020_mesh500_housing',
                      'estat_pop_census_2020_indicator']) t
   WHERE NOT (has_table_privilege('pgdt_platform', s || '.' || t, 'SELECT') AND has_table_privilege('pgdt_platform', s || '.' || t, 'INSERT')
              AND has_table_privilege('pgdt_platform', s || '.' || t, 'TRUNCATE'))
      OR has_table_privilege('pgdt_platform', s || '.' || t, 'UPDATE') OR has_table_privilege('pgdt_platform', s || '.' || t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: pgdt_platform does not hold SELECT, INSERT and TRUNCATE, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- dbt's layer role reads the four of public_data
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['estat_pop_census_2020_mesh500_households', 'estat_pop_census_2020_mesh500_labour_commuting', 'estat_pop_census_2020_mesh500_housing',
                      'estat_pop_census_2020_indicator']) t
   WHERE NOT has_table_privilege('pgdt_transform', 'public_data.' || t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: pgdt_transform cannot read: %', bad;
  END IF;

  -- no login role holds a direct grant on them: privileges live on the layer roles
  SELECT string_agg(c.oid::regclass::text || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a, pg_roles r
   WHERE n.nspname IN ('public_data', 'staging') AND c.relname LIKE 'estat\_pop\_census\_2020\_%' AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162200: a login role holds a grant on a population census relation directly: %', bad;
  END IF;

  -- the eight catalogue rows, the four of public_data with their cadence
  IF (SELECT count(*) FROM metadata.table_catalog
       WHERE schema_name IN ('public_data', 'staging') AND table_name LIKE 'estat\_pop\_census\_2020\_%' AND source = 'migrate_202612162200') <> 8
     OR (SELECT count(*) FROM metadata.table_catalog
          WHERE schema_name = 'public_data' AND table_name LIKE 'estat\_pop\_census\_2020\_%' AND update_freq = 'once' AND usage = 'reference') <> 4 THEN
    RAISE EXCEPTION 'migrate_202612162200: a catalogue row of the eight relations is missing, or a table of public_data lacks its cadence';
  END IF;
END $$;
