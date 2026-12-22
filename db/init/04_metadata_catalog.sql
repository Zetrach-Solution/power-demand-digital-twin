-- ===========================================================================
-- 04_metadata_catalog.sql: the data dictionary (metadata catalog)
--
-- Records inside the database what each table and column means, where it comes
-- from, its unit and its sensitivity. Unlike an external document, it lives with
-- the database and cannot drift from it.
--
-- The first query for a new member:
--   SELECT * FROM metadata.column_catalog WHERE table_name = 'substation_master';
--
-- By convention each table definition (schema/*.sql) INSERTs its own description rows here.
-- ===========================================================================

-- ---------------------------------------------------------------------------
-- Dictionary per table
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS metadata.table_catalog (
  schema_name   TEXT NOT NULL,
  table_name    TEXT NOT NULL,
  description   TEXT,            -- what the table is
  source        TEXT,            -- where the data comes from (e-Stat / METI / supplied by Kyushu / own estimate, ...)
  sensitivity   TEXT NOT NULL    -- public / internal / proprietary; lab is the retired name of internal, accepted until the contract step of
                                 -- #1320 (the older migrations still write it on an empty volume; migrate_202612221800 rewrites it)
                  CHECK (sensitivity IN ('public','internal','lab','proprietary')),
  update_freq   TEXT,            -- update frequency (yearly by FY / monthly / once, ...)
  owner         TEXT,            -- who is responsible and answers questions
  notes         TEXT,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (schema_name, table_name)
);
COMMENT ON TABLE metadata.table_catalog IS 'テーブル単位のデータ辞書。出所・機密度・更新頻度を記録。'; -- cjk-ok: data

-- ---------------------------------------------------------------------------
-- Dictionary per column
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS metadata.column_catalog (
  schema_name   TEXT NOT NULL,
  table_name    TEXT NOT NULL,
  column_name   TEXT NOT NULL,
  description   TEXT,            -- what the column means
  unit          TEXT,            -- unit (MVA, kWh, MW, persons, households, yen, ...)
  source        TEXT,            -- source (stated when it differs from the table's)
  example_value TEXT,            -- an example
  notes         TEXT,            -- caveats (CRS, encoding, thresholds, ...)
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (schema_name, table_name, column_name)
);
COMMENT ON TABLE metadata.column_catalog IS '列単位のデータ辞書。意味・単位・出所・注意点を記録。'; -- cjk-ok: data

-- ---------------------------------------------------------------------------
-- The catalog registers itself (it describes itself, and shows how to use it)
-- ---------------------------------------------------------------------------
INSERT INTO metadata.table_catalog (schema_name, table_name, description, source, sensitivity, update_freq, owner)
VALUES
  ('metadata','table_catalog','テーブル単位のデータ辞書','lab','public','随時','PI'), -- cjk-ok: data
  ('metadata','column_catalog','列単位のデータ辞書','lab','public','随時','PI') -- cjk-ok: data
ON CONFLICT (schema_name, table_name) DO NOTHING;

INSERT INTO metadata.column_catalog (schema_name, table_name, column_name, description, unit, example_value, notes)
VALUES
  ('metadata','column_catalog','sensitivity','機密度の分類',NULL,'public','public/lab/proprietary のいずれか'), -- cjk-ok: data
  ('metadata','column_catalog','unit','物理単位',NULL,'MVA','単位の無い列はNULL') -- cjk-ok: data
ON CONFLICT (schema_name, table_name, column_name) DO NOTHING;

\echo 'Metadata catalog created: metadata.table_catalog, metadata.column_catalog'
