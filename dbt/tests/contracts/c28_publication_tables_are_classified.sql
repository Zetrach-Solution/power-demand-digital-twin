-- Contract C28: the publication surface is declared, not improvised (2026-09-08). Whatever dump builds the publication copy decides what leaves the
-- machine, so every base table of canonical and release must be classified by a person before it can ship: a table added there is unclassified until
-- the table catalogue holds its row. It earned its keep before it shipped: canonical.audit_scorecard, our own graded self-assessment, would have
-- travelled with a dump driven by schema name; migrate_017 keeps it internal. The tables are enumerated through pg_class, which needs no grant: the
-- information schema hides a table the role holds no grant on, and a check that enumerated through it passed while looking at nothing. The catalogue
-- is read through the view v_table_classification (migrate_084, every row of it). This test is C28's only form (#492).
-- Returns one row per base table (relkind 'r' or 'p') of canonical or release that has no row in the catalogue.
select n.nspname as schema_name, c.relname as table_name
from pg_catalog.pg_class c
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname in ('{{ source('canonical_catalog', 'v_table_classification').schema }}', 'release')
  and c.relkind in ('r', 'p')
  and not exists (
      select 1
      from {{ source('canonical_catalog', 'v_table_classification') }} t
      where t.schema_name = n.nspname and t.table_name = c.relname
  )
