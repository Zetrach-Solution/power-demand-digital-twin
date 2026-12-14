-- Contract C32, second part (decision 0020 §2, migrate_028): every relation in the validation schema has a usage in the table catalogue, read through
-- the view v_table_classification (migrate_084, every row of it). The relations are enumerated through pg_class, which needs no grant: dbt's role
-- holds nothing on validation. This test and c32_evaluation_only_is_built_from_evaluation_only_or_source.sql are C32's only form (#492).
-- Returns one row per table, view, materialised view or partitioned table of validation whose catalogue row is missing or has no usage.
select c.relname as relation_name
from pg_catalog.pg_class c
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'validation'
  and c.relkind in ('r', 'v', 'm', 'p')
  and not exists (
      select 1
      from {{ source('canonical_catalog', 'v_table_classification') }} t
      where t.schema_name = 'validation' and t.table_name = c.relname
        and t.usage is not null
  )
