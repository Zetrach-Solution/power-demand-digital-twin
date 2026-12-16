-- migrate_202612162000: the tables dt/ingest/estat_municipal_stats.py loads through dlt, three e-Stat statistics by municipality (housing 2023, manufacturing 2020 and 2025) with a lookup each, made here so the loader's role creates nothing (#1226)
--
-- Why. The warehouse held no municipal-grain public statistic outside the METI demand statistics. e-Stat publishes the 2023 Housing and Land
-- Survey (dwellings and households, six workbooks), the 2020 Census of Manufactures (establishments with 4 or more persons) and the 2025 Economic
-- Structure Survey of manufacturing establishments (all establishments) by municipality, under the government standard terms of use 2.0,
-- compatible with CC BY 4.0. dt/ingest/estat_municipal_stats.py loads them as the economic census slice does (migrate_202612161600), with that
-- loader's dlt schema, source and run: one dlt resource per table, write disposition replace by the strategy insert-from-staging, and a frozen
-- schema contract. A relation the load touches and that is missing dlt would create, so every one is created here. dlt's own tables
-- (public_data._dlt_loads, _dlt_version, _dlt_pipeline_state and staging._dlt_version) came with migrate_202612152330 and are shared; this file
-- only reads that they are there.
--
-- What it does:
--   public_data.estat_housing_2023_municipality         one row per (municipality_code, indicator_code)
--   public_data.estat_manufactures_2020_municipality    one row per (municipality_code, industry_code, indicator_code)
--   public_data.estat_manufacturing_2025_municipality   the same
--   public_data.estat_housing_2023_indicator, estat_manufactures_2020_indicator, estat_manufacturing_2025_indicator
--                                                       one row per (dimension, code): each indicator's workbook, column, Japanese and English
--                                                       label, unit and reference period; for manufacturing, each industry code too
--   staging.<each of the six>                           dlt's staging copy of each: the columns dlt writes, no constraint; emptied by dlt
--   A suppressed value is null with suppressed true and the publisher's mark kept, and only then (two CHECKs). The municipality codes are of the
--   survey's own vintage (a CHECK on municipality_code_vintage per table), never remapped here. Each new relation is revoked from PUBLIC and from
--   every role the schema's default privileges hand it to, and catalogued in metadata.table_catalog, sensitivity public: the six of public_data
--   with usage reference and the cadence `once` (an edition is loaded once; the next edition is a new slice; dt/ingest/cadence.py reads the word),
--   the six of staging with usage source (dbt never reads them, so the declared-table contract C43 leaves them out by its own rule). The six of
--   public_data are declared as the dbt sources estat_housing_2023, estat_manufactures_2020 and estat_manufacturing_2025
--   (dbt/models/sources_inputs.yml) and pgdt_transform reads them (dbt/grants.yml, select_by_migration "202612162000").
--
-- Grants, to the layer roles (decision 0065), what dlt runs and nothing more:
--   pgdt_ingest     SELECT, INSERT, TRUNCATE on the twelve new relations: dlt empties each staging copy and fills it, then empties the table and
--                   fills it from the copy, in one statement batch (insert-from-staging). No UPDATE, no DELETE. pgdt_platform, the loader's login,
--                   uses them through its inheriting membership (migrate_078). TRUNCATE on the six of public_data is granted on tables this file
--                   creates, which no other writer has.
--   pgdt_transform  SELECT on the six of public_data.
--
-- Needs 078 (pgdt_ingest), 079 (pgdt_transform), migrate_202612152330 (dlt's own tables) and the handover (pgdt_migrator owns public_data, staging,
-- metadata and their tables). It stops at its first statements if a role, dlt's tables or the right to create in the two schemas is missing, or if a
-- relation it creates already exists. It runs on the warehouse of record and nowhere else, as Flyway's pgdt_migrator (decision 0064). Ends with
-- assertions: the twelve relations are there; each is granted exactly as above and to no one else but its owner (PUBLIC included); the login
-- pgdt_platform may do what pgdt_ingest may and neither updates nor deletes; no login role holds a direct grant on them; the twelve catalogue rows are there.
--
-- No transaction control in this file, so governance/migration_engine_reads.py can rehearse it inside a rolled-back transaction, and Flyway runs it in one.
-- Reversal: db/rollback/202612162000_estat_municipal_stats_before.sql (DROP TABLE of the twelve, the twelve catalogue rows deleted) and Flyway's history row
-- for 202612162000; revert the loader's pull request first, since the loader stops without these relations.

-- 0. the refusal: only the warehouse of record
DO $$
DECLARE
  got text;
BEGIN
  SELECT system_identifier::text INTO got FROM pg_control_system();
  IF got IS DISTINCT FROM '7715257019992313899' THEN
    RAISE EXCEPTION 'migrate_202612162000 refuses to run: this server''s system_identifier is % and the warehouse of record''s is 7715257019992313899.', got;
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
    RAISE EXCEPTION 'migrate_202612162000: these roles do not exist: % (migrate_018, migrate_078, migrate_079)', missing;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.roleid = to_regrole('pgdt_ingest') AND m.member = to_regrole('pgdt_platform') AND m.inherit_option) THEN
    RAISE EXCEPTION 'migrate_202612162000: pgdt_platform is not an inheriting member of pgdt_ingest (migrate_078 has not been applied)';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
    FROM unnest(ARRAY['public_data._dlt_loads', 'public_data._dlt_version', 'public_data._dlt_pipeline_state', 'staging._dlt_version']) t
   WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: dlt''s own tables are missing: % (migrate_202612152330)', missing;
  END IF;
  IF NOT (has_schema_privilege(current_user, 'public_data', 'CREATE') AND has_schema_privilege(current_user, 'staging', 'CREATE')) THEN
    RAISE EXCEPTION 'migrate_202612162000: the running role % cannot create in public_data and staging', current_user;
  END IF;
  IF NOT (has_schema_privilege('pgdt_ingest', 'public_data', 'USAGE') AND has_schema_privilege('pgdt_ingest', 'staging', 'USAGE')
          AND has_schema_privilege('pgdt_transform', 'public_data', 'USAGE')) THEN
    RAISE EXCEPTION 'migrate_202612162000: pgdt_ingest lacks USAGE on public_data or staging, or pgdt_transform on public_data (migrate_078, migrate_079)';
  END IF;
  SELECT string_agg(s || '.' || t, ', ') INTO missing
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                      'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator']) t
   WHERE to_regclass(s || '.' || t) IS NOT NULL;
  IF missing IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: these relations exist already (a load that created them itself?): %', missing;
  END IF;
END $$;

-- 2. the tables of public_data
CREATE TABLE public_data.estat_housing_2023_municipality (
  municipality_code          text              NOT NULL CHECK (municipality_code ~ '^[0-9]+$' AND length(municipality_code) = 5),
  municipality_code_vintage  text              NOT NULL CHECK (municipality_code_vintage = '2023-10-01'),
  reference_period           text              NOT NULL CHECK (reference_period = '2023-10-01'),
  indicator_code             text              NOT NULL CHECK (left(indicator_code, 13) = ANY (ARRAY['000040209842_', '000040209854_', '000040209857_', '000040209867_', '000040209891_', '000040209909_'])),
  value                      double precision,
  suppressed                 boolean           NOT NULL,
  mark                       text,
  source_id                  text              NOT NULL,
  source_sha256              text              NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id              bigint            NOT NULL,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (municipality_code, indicator_code),
  CHECK ((value IS NULL) = suppressed),
  CHECK ((mark IS NOT NULL) = suppressed)
);
CREATE TABLE public_data.estat_manufactures_2020_municipality (
  municipality_code          text              NOT NULL CHECK (municipality_code ~ '^[0-9]+$' AND length(municipality_code) = 5),
  municipality_code_vintage  text              NOT NULL CHECK (municipality_code_vintage = '2020-06-01'),
  reference_period           text              NOT NULL CHECK (reference_period IN ('2019', '2020-06-01')),
  industry_code              text              NOT NULL CHECK (industry_code ~ '^[0-9]+$' AND length(industry_code) = 2),
  indicator_code             text              NOT NULL CHECK (left(indicator_code, 13) = '000032115236_'),
  value                      double precision,
  suppressed                 boolean           NOT NULL,
  mark                       text,
  source_id                  text              NOT NULL,
  source_sha256              text              NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id              bigint            NOT NULL,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (municipality_code, industry_code, indicator_code),
  CHECK ((value IS NULL) = suppressed),
  CHECK ((mark IS NOT NULL) = suppressed)
);
CREATE TABLE public_data.estat_manufacturing_2025_municipality (
  municipality_code          text              NOT NULL CHECK (municipality_code ~ '^[0-9]+$' AND length(municipality_code) = 5),
  municipality_code_vintage  text              NOT NULL CHECK (municipality_code_vintage = '2025-06-01'),
  reference_period           text              NOT NULL CHECK (reference_period IN ('2024', '2025-06-01')),
  industry_code              text              NOT NULL CHECK (industry_code ~ '^[0-9]+$' AND length(industry_code) = 2),
  indicator_code             text              NOT NULL CHECK (left(indicator_code, 13) = '000040480531_'),
  value                      double precision,
  suppressed                 boolean           NOT NULL,
  mark                       text,
  source_id                  text              NOT NULL,
  source_sha256              text              NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]+$' AND length(source_sha256) = 64),
  load_batch_id              bigint            NOT NULL,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (municipality_code, industry_code, indicator_code),
  CHECK ((value IS NULL) = suppressed),
  CHECK ((mark IS NOT NULL) = suppressed)
);
CREATE TABLE public_data.estat_housing_2023_indicator (
  dimension                  text              NOT NULL CHECK (dimension = 'indicator'),
  code                       text              NOT NULL,
  stat_inf_id                text,
  column_no                  smallint          CHECK (column_no > 0),
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (dimension, code),
  CHECK (stat_inf_id IS NOT NULL AND column_no IS NOT NULL AND label_ja IS NOT NULL AND reference_period IS NOT NULL AND left(code, 13) = stat_inf_id || '_')
);
CREATE TABLE public_data.estat_manufactures_2020_indicator (
  dimension                  text              NOT NULL CHECK (dimension IN ('indicator', 'industry')),
  code                       text              NOT NULL,
  stat_inf_id                text,
  column_no                  smallint          CHECK (column_no > 0),
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (dimension, code),
  CHECK ((dimension = 'indicator') = (stat_inf_id IS NOT NULL AND column_no IS NOT NULL AND label_ja IS NOT NULL AND reference_period IS NOT NULL))
);
CREATE TABLE public_data.estat_manufacturing_2025_indicator (
  dimension                  text              NOT NULL CHECK (dimension IN ('indicator', 'industry')),
  code                       text              NOT NULL,
  stat_inf_id                text,
  column_no                  smallint          CHECK (column_no > 0),
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text              NOT NULL,
  _dlt_id                    text              NOT NULL,
  PRIMARY KEY (dimension, code),
  CHECK ((dimension = 'indicator') = (stat_inf_id IS NOT NULL AND column_no IS NOT NULL AND label_ja IS NOT NULL AND reference_period IS NOT NULL))
);
COMMENT ON TABLE public_data.estat_housing_2023_municipality IS 'The 2023 Housing and Land Survey by municipality (e-Stat, six workbooks of the basic tabulation on dwellings and households), one row per municipality and indicator; a sample survey, the publisher''s estimates. Municipality codes as of 2023-10-01, not remapped. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt (dt/ingest/estat_municipal_stats.py). migrate_202612162000.';
COMMENT ON TABLE public_data.estat_manufactures_2020_municipality IS 'The 2020 Census of Manufactures by municipality and industry major group (e-Stat), establishments with 4 or more persons: not directly comparable with the 2025 Economic Structure Survey, which covers all establishments. Money for 2019, counts as of 2020-06-01. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt. migrate_202612162000.';
COMMENT ON TABLE public_data.estat_manufacturing_2025_municipality IS 'The 2025 Economic Structure Survey, manufacturing establishments, by municipality and industry major group (e-Stat), all establishments: not directly comparable with the 2020 Census of Manufactures, which covers establishments with 4 or more persons. Money for 2024, counts as of 2025-06-01. Government of Japan Standard Terms of Use 2.0 (CC BY 4.0 compatible), attribution required. A suppressed value is null with suppressed true, never imputed. Replaced whole by dlt. migrate_202612162000.';
COMMENT ON TABLE public_data.estat_housing_2023_indicator IS 'The indicators of the 2023 Housing and Land Survey workbooks: workbook, column, Japanese and English label, unit and reference period. Replaced whole by dlt. migrate_202612162000.';
COMMENT ON TABLE public_data.estat_manufactures_2020_indicator IS 'The indicators and industry codes of the 2020 Census of Manufactures table by municipality: Japanese and English label, unit and reference period. Replaced whole by dlt. migrate_202612162000.';
COMMENT ON TABLE public_data.estat_manufacturing_2025_indicator IS 'The indicators and industry codes of the 2025 Economic Structure Survey table by municipality: Japanese and English label, unit and reference period. Replaced whole by dlt. migrate_202612162000.';

-- 3. dlt's staging copies, in the scratch schema: the columns dlt writes, unconstrained
CREATE TABLE staging.estat_housing_2023_municipality (
  municipality_code          text,
  municipality_code_vintage  text,
  reference_period           text,
  indicator_code             text,
  value                      double precision,
  suppressed                 boolean,
  mark                       text,
  source_id                  text,
  source_sha256              text,
  load_batch_id              bigint,
  _dlt_load_id               text,
  _dlt_id                    text
);
CREATE TABLE staging.estat_manufactures_2020_municipality (
  municipality_code          text,
  municipality_code_vintage  text,
  reference_period           text,
  industry_code              text,
  indicator_code             text,
  value                      double precision,
  suppressed                 boolean,
  mark                       text,
  source_id                  text,
  source_sha256              text,
  load_batch_id              bigint,
  _dlt_load_id               text,
  _dlt_id                    text
);
CREATE TABLE staging.estat_manufacturing_2025_municipality (
  municipality_code          text,
  municipality_code_vintage  text,
  reference_period           text,
  industry_code              text,
  indicator_code             text,
  value                      double precision,
  suppressed                 boolean,
  mark                       text,
  source_id                  text,
  source_sha256              text,
  load_batch_id              bigint,
  _dlt_load_id               text,
  _dlt_id                    text
);
CREATE TABLE staging.estat_housing_2023_indicator (
  dimension                  text,
  code                       text,
  stat_inf_id                text,
  column_no                  smallint,
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text,
  _dlt_id                    text
);
CREATE TABLE staging.estat_manufactures_2020_indicator (
  dimension                  text,
  code                       text,
  stat_inf_id                text,
  column_no                  smallint,
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text,
  _dlt_id                    text
);
CREATE TABLE staging.estat_manufacturing_2025_indicator (
  dimension                  text,
  code                       text,
  stat_inf_id                text,
  column_no                  smallint,
  label_ja                   text,
  label_en                   text,
  unit                       text,
  reference_period           text,
  _dlt_load_id               text,
  _dlt_id                    text
);

-- 4. the grants: what dlt runs, to the layer roles. Every grant but the owner's is stripped first, so the grants below are the whole list.
DO $$
DECLARE
  v regclass;
  g regrole;
BEGIN
  FOR v IN SELECT (s || '.' || t)::regclass
             FROM unnest(ARRAY['public_data', 'staging']) s,
                  unnest(ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                               'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator']) t
  LOOP
    EXECUTE format('REVOKE ALL ON %s FROM PUBLIC', v);
    FOR g IN SELECT DISTINCT a.grantee::regrole FROM pg_class c, aclexplode(c.relacl) a WHERE c.oid = v AND a.grantee NOT IN (0, c.relowner)
    LOOP
      EXECUTE format('REVOKE ALL ON %s FROM %s', v, g);
    END LOOP;
  END LOOP;
END $$;
GRANT SELECT, INSERT, TRUNCATE ON public_data.estat_housing_2023_municipality, public_data.estat_manufactures_2020_municipality, public_data.estat_manufacturing_2025_municipality, public_data.estat_housing_2023_indicator, public_data.estat_manufactures_2020_indicator, public_data.estat_manufacturing_2025_indicator TO pgdt_ingest;
GRANT SELECT, INSERT, TRUNCATE ON staging.estat_housing_2023_municipality, staging.estat_manufactures_2020_municipality, staging.estat_manufacturing_2025_municipality, staging.estat_housing_2023_indicator, staging.estat_manufactures_2020_indicator, staging.estat_manufacturing_2025_indicator TO pgdt_ingest;
GRANT SELECT ON public_data.estat_housing_2023_municipality, public_data.estat_manufactures_2020_municipality, public_data.estat_manufacturing_2025_municipality, public_data.estat_housing_2023_indicator, public_data.estat_manufactures_2020_indicator, public_data.estat_manufacturing_2025_indicator TO pgdt_transform;

-- 5. the catalogue rows; a table of public_data carries its cadence (dt/ingest/cadence.py), a staging copy none
INSERT INTO metadata.table_catalog (schema_name, table_name, update_freq, usage, description, source, sensitivity, owner)
SELECT w.schema_name, w.table_name, w.cadence, w.usage, w.description, 'migrate_202612162000', 'public', 'platform'
  FROM (VALUES
    ('public_data', 'estat_housing_2023_municipality',       'once', 'reference', '2023 Housing and Land Survey by municipality (e-Stat, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per municipality and indicator'),
    ('public_data', 'estat_manufactures_2020_municipality',  'once', 'reference', '2020 Census of Manufactures by municipality and industry major group, 4 or more persons (e-Stat, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per municipality, industry and indicator'),
    ('public_data', 'estat_manufacturing_2025_municipality', 'once', 'reference', '2025 Economic Structure Survey, manufacturing, by municipality and industry major group, all establishments (e-Stat, Government of Japan Standard Terms of Use 2.0, CC BY 4.0 compatible, attribution required), one row per municipality, industry and indicator'),
    ('public_data', 'estat_housing_2023_indicator',          'once', 'reference', 'The indicators of the 2023 Housing and Land Survey workbooks: Japanese and English label, unit and reference period'),
    ('public_data', 'estat_manufactures_2020_indicator',     'once', 'reference', 'The indicators and industry codes of the 2020 Census of Manufactures table: Japanese and English label, unit and reference period'),
    ('public_data', 'estat_manufacturing_2025_indicator',    'once', 'reference', 'The indicators and industry codes of the 2025 Economic Structure Survey table: Japanese and English label, unit and reference period'),
    ('staging', 'estat_housing_2023_municipality',       NULL, 'source', 'dlt''s staging copy of public_data.estat_housing_2023_municipality. dbt never reads it.'),
    ('staging', 'estat_manufactures_2020_municipality',  NULL, 'source', 'dlt''s staging copy of public_data.estat_manufactures_2020_municipality. dbt never reads it.'),
    ('staging', 'estat_manufacturing_2025_municipality', NULL, 'source', 'dlt''s staging copy of public_data.estat_manufacturing_2025_municipality. dbt never reads it.'),
    ('staging', 'estat_housing_2023_indicator',          NULL, 'source', 'dlt''s staging copy of public_data.estat_housing_2023_indicator. dbt never reads it.'),
    ('staging', 'estat_manufactures_2020_indicator',     NULL, 'source', 'dlt''s staging copy of public_data.estat_manufactures_2020_indicator. dbt never reads it.'),
    ('staging', 'estat_manufacturing_2025_indicator',    NULL, 'source', 'dlt''s staging copy of public_data.estat_manufacturing_2025_indicator. dbt never reads it.')
  ) AS w(schema_name, table_name, cadence, usage, description)
ON CONFLICT (schema_name, table_name) DO NOTHING;

-- 6. the assertions
DO $$
DECLARE
  bad text;
BEGIN
  -- the twelve relations
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                      'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator']) t
   WHERE to_regclass(s || '.' || t) IS NULL;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: these relations were not created: %', bad;
  END IF;

  -- each relation's grants: exactly the ones above, and nothing for anyone else but the owner (PUBLIC is grantee 0)
  SELECT string_agg(c.oid::regclass::text || ' ' || coalesce(nullif(a.grantee, 0)::regrole::text, 'PUBLIC') || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a
   WHERE n.nspname IN ('public_data', 'staging') AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND c.relname = ANY (ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                                'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator'])
     AND NOT (a.grantee = to_regrole('pgdt_ingest') AND a.privilege_type IN ('SELECT', 'INSERT', 'TRUNCATE'))
     AND NOT (a.grantee = to_regrole('pgdt_transform') AND n.nspname = 'public_data' AND a.privilege_type = 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: a grant on a municipal statistics relation is not one this migration makes: %', bad;
  END IF;

  -- the login role the loader runs as: what pgdt_ingest holds, and neither update nor delete
  SELECT string_agg(s || '.' || t, ', ') INTO bad
    FROM unnest(ARRAY['public_data', 'staging']) s,
         unnest(ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                      'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator']) t
   WHERE NOT (has_table_privilege('pgdt_platform', s || '.' || t, 'SELECT') AND has_table_privilege('pgdt_platform', s || '.' || t, 'INSERT')
              AND has_table_privilege('pgdt_platform', s || '.' || t, 'TRUNCATE'))
      OR has_table_privilege('pgdt_platform', s || '.' || t, 'UPDATE') OR has_table_privilege('pgdt_platform', s || '.' || t, 'DELETE');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: pgdt_platform does not hold SELECT, INSERT and TRUNCATE, or holds UPDATE or DELETE, on: %', bad;
  END IF;

  -- dbt's layer role reads the six of public_data
  SELECT string_agg(t, ', ') INTO bad
    FROM unnest(ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                      'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator']) t
   WHERE NOT has_table_privilege('pgdt_transform', 'public_data.' || t, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: pgdt_transform cannot read: %', bad;
  END IF;

  -- no login role holds a direct grant on them: privileges live on the layer roles
  SELECT string_agg(c.oid::regclass::text || ' ' || a.grantee::regrole::text || ':' || a.privilege_type, ', ') INTO bad
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, aclexplode(c.relacl) a, pg_roles r
   WHERE n.nspname IN ('public_data', 'staging') AND c.relkind = 'r' AND a.grantee <> c.relowner
     AND c.relname = ANY (ARRAY['estat_housing_2023_municipality', 'estat_manufactures_2020_municipality', 'estat_manufacturing_2025_municipality',
                                'estat_housing_2023_indicator', 'estat_manufactures_2020_indicator', 'estat_manufacturing_2025_indicator'])
     AND r.oid = a.grantee AND r.rolcanlogin;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'migrate_202612162000: a login role holds a grant on a municipal statistics relation directly: %', bad;
  END IF;

  -- the twelve catalogue rows, the six of public_data with their cadence
  IF (SELECT count(*) FROM metadata.table_catalog WHERE schema_name IN ('public_data', 'staging') AND source = 'migrate_202612162000') <> 12
     OR (SELECT count(*) FROM metadata.table_catalog
          WHERE schema_name = 'public_data' AND source = 'migrate_202612162000' AND update_freq = 'once' AND usage = 'reference') <> 6 THEN
    RAISE EXCEPTION 'migrate_202612162000: a catalogue row of the twelve relations is missing, or a table of public_data lacks its cadence';
  END IF;
END $$;
