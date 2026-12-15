-- ===========================================================================
-- 02_schemas.sql: create the data-tier schemas
--
-- Three data tiers by sensitivity, plus one metadata tier. PGDT holds open data only (#728): no proprietary tier is built.
-- Access control (03_roles.sql) is granted along these schema boundaries.
-- ===========================================================================

-- Public tier: public data from government and third parties. Every member (students included) reads it.
--   e-Stat population and economic census meshes, METI electric power statistics, OCCTO supply and demand, N03 boundaries
CREATE SCHEMA IF NOT EXISTS public_data;
COMMENT ON SCHEMA public_data IS
  '公開データ層: e-Stat / METI / OCCTO / N03境界。学生含む全メンバー読取可。'; -- cjk-ok: data

-- Research tier: data the project produced and curated. Researchers write; students read only rows flagged as published.
--   substation register, IPF estimates, PV estimates, grid topology
CREATE SCHEMA IF NOT EXISTS lab_data;
COMMENT ON SCHEMA lab_data IS
  '研究データ層: 変電所マスタ・推計結果。研究者は書込、学生はis_published=trueのみ読取(RLS)。'; -- cjk-ok: data

-- DT tier: the serving views and tables the digital twin front end reads directly.
--   latest-state snapshots, per-scenario results
CREATE SCHEMA IF NOT EXISTS digital_twin;
COMMENT ON SCHEMA digital_twin IS
  'Digital Twin配信層: フロントエンド向けの最新状態・シナリオ結果。主にビューで構成。'; -- cjk-ok: data

-- Metadata tier: the data dictionary (what each table and column means and where it comes from).
CREATE SCHEMA IF NOT EXISTS metadata;
COMMENT ON SCHEMA metadata IS
  'メタデータ層: テーブル/列のデータ辞書。出所・単位・機密度を記録。'; -- cjk-ok: data

\echo 'Schemas created: public_data, lab_data, digital_twin, metadata'
