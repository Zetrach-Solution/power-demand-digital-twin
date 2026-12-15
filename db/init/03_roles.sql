-- ===========================================================================
-- 03_roles.sql: access-control roles
--
-- Design: group roles (bundles of privileges, NOLOGIN) are kept apart from
--         login users (individuals).
--   - group roles      = student_ro / researcher_rw / pi_admin (defined here)
--   - individual users = alice, bob ... (created one by one, as docs/onboarding.md describes)
--     -> CREATE USER alice PASSWORD '...'; GRANT student_ro TO alice;
--
-- Adding a member is then one GRANT, and removing one is one DROP USER.
-- No password enters git (no individual user is created here).
-- ===========================================================================

-- ---------------------------------------------------------------------------
-- Group roles
-- ---------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'student_ro') THEN
    CREATE ROLE student_ro NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'researcher_rw') THEN
    CREATE ROLE researcher_rw NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pi_admin') THEN
    CREATE ROLE pi_admin NOLOGIN;
  END IF;
END
$$;

COMMENT ON ROLE student_ro    IS '学生: 公開データ全部 + 研究データのうち公開済み(RLS)を読取のみ。専有層は不可視。'; -- cjk-ok: data
COMMENT ON ROLE researcher_rw IS '研究者: 全層読取 + 研究データへ書込。専有層も読取可。'; -- cjk-ok: data
COMMENT ON ROLE pi_admin      IS 'PI/管理者: 全層への全権限。専有データの暗号化キーを保持。'; -- cjk-ok: data

-- ---------------------------------------------------------------------------
-- Schema USAGE (the door: whether a role can see the schema at all)
-- ---------------------------------------------------------------------------
-- Public tier: every role
GRANT USAGE ON SCHEMA public_data TO student_ro, researcher_rw, pi_admin;
-- Research tier: every role (what students see is narrowed by RLS below)
GRANT USAGE ON SCHEMA lab_data     TO student_ro, researcher_rw, pi_admin;
-- DT tier: every role (serving)
GRANT USAGE ON SCHEMA digital_twin TO student_ro, researcher_rw, pi_admin;
-- Metadata tier: every role (anyone can look up the data dictionary)
GRANT USAGE ON SCHEMA metadata     TO student_ro, researcher_rw, pi_admin;

-- ---------------------------------------------------------------------------
-- Table privileges (existing tables)
-- ---------------------------------------------------------------------------
-- public_data: everyone reads, researchers and above write
GRANT SELECT                         ON ALL TABLES IN SCHEMA public_data TO student_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public_data TO researcher_rw, pi_admin;

-- lab_data: students read (rows limited by RLS), researchers and above write
GRANT SELECT                         ON ALL TABLES IN SCHEMA lab_data    TO student_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA lab_data    TO researcher_rw, pi_admin;

-- digital_twin: everyone reads
GRANT SELECT                         ON ALL TABLES IN SCHEMA digital_twin TO student_ro, researcher_rw, pi_admin;

-- metadata: everyone reads, researchers and above write
GRANT SELECT                         ON ALL TABLES IN SCHEMA metadata     TO student_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA metadata     TO researcher_rw, pi_admin;

-- ---------------------------------------------------------------------------
-- Privileges on tables created later (DEFAULT PRIVILEGES)
-- Note: they apply to tables the postgres user creates
-- ---------------------------------------------------------------------------
ALTER DEFAULT PRIVILEGES IN SCHEMA public_data
  GRANT SELECT ON TABLES TO student_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public_data
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO researcher_rw, pi_admin;

ALTER DEFAULT PRIVILEGES IN SCHEMA lab_data
  GRANT SELECT ON TABLES TO student_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA lab_data
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO researcher_rw, pi_admin;

ALTER DEFAULT PRIVILEGES IN SCHEMA digital_twin
  GRANT SELECT ON TABLES TO student_ro, researcher_rw, pi_admin;

ALTER DEFAULT PRIVILEGES IN SCHEMA metadata
  GRANT SELECT ON TABLES TO student_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA metadata
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO researcher_rw, pi_admin;

-- Sequences (serial and identity columns): usage for researchers and above as well
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public_data, lab_data, metadata
  TO researcher_rw, pi_admin;
ALTER DEFAULT PRIVILEGES IN SCHEMA public_data
  GRANT USAGE ON SEQUENCES TO researcher_rw, pi_admin;
ALTER DEFAULT PRIVILEGES IN SCHEMA lab_data
  GRANT USAGE ON SEQUENCES TO researcher_rw, pi_admin;
ALTER DEFAULT PRIVILEGES IN SCHEMA metadata
  GRANT USAGE ON SEQUENCES TO researcher_rw, pi_admin;

\echo 'Roles created: student_ro, researcher_rw, pi_admin (group roles; create individual users via docs/onboarding.md)'
