-- Contract C43, the declared-table contract (decision 0049, rule 3), the warehouse half: every relation of the warehouse database is declared in dbt,
-- as a source or as a model, seed or snapshot it builds, or is on the baseline list var('c43_undeclared_baseline'), which only shrinks. dbt is the
-- single source of what a dataset is, so a table that dbt does not know is a table nobody has defined.
-- The catalogue: the tables, partitioned tables, views, materialized views and foreign tables of pg_class, which needs no grant (the information
-- schema hides a relation the role holds no grant on, and a check that read it would let that relation through). Left out, each for its reason: the
-- validation schema (dbt holds no grant on it, dbt/grants.yml), information_schema and pg_* (the server's own), an extension's own objects (PostGIS's
-- spatial_ref_sys and its column views), the migration ledger by exact name (Flyway's history, the pre-Flyway ledger and the view over both: the
-- release tool's bookkeeping, #552), a partition (its parent is what is declared), and a relation the catalogue marks evaluation_only or source
-- (decision 0020; dbt holds no grant on it), read through the view v_table_classification (migrate_084).
-- The declarations: dbt's own graph, at execute time. A source declares schema.identifier, unless it is a source of the publication database (named
-- pgdt_pub or whose meta says served_from: pgdt_pub). A model, seed or snapshot that is not ephemeral declares its alias in the schema this run names
-- and in every target's schema (var target_schemas: dbt_dev, dbt_prod), since dbt builds the same model into each.
-- The baseline: its warehouse lines, by schema; the schema `estimates` is the schema of source('estimates'). On the development copy alone (the ci target's copy mark is set) a line of a schema the copy
-- withholds (var c43_withheld_on_copy) and does not have is not judged gone; the warehouse of record, which has no mark, judges every line.
-- The repository half (the publish schema of db/pub/grants.yml against the pgdt_pub sources, the list's growth against its first committed version,
-- every owner a role) is tests/unit/test_declared_tables.py. This test and that unit test are C43's only form (#492).
-- Returns one row per undeclared relation that is not listed, per listed relation that is now declared, per listed relation gone from the catalogue,
-- and one when the catalogue or the declarations are empty (the test would be looking at nothing).
{%- set declared = [] -%}
{%- if execute -%}
  {%- for s in graph.sources.values() -%}
    {%- if s.source_name != 'pgdt_pub' and (s.source_meta or {}).get('served_from') != 'pgdt_pub' -%}
      {%- do declared.append(s.schema ~ '.' ~ (s.identifier or s.name)) -%}
    {%- endif -%}
  {%- endfor -%}
  {%- for n in graph.nodes.values() -%}
    {%- if n.resource_type in ['model', 'seed', 'snapshot'] and n.config.materialized != 'ephemeral' -%}
      {%- for schema in [n.schema] + (var('target_schemas').values() | list) -%}
        {%- do declared.append(schema ~ '.' ~ (n.alias or n.name)) -%}
      {%- endfor -%}
    {%- endif -%}
  {%- endfor -%}
{%- endif -%}
{%- set listed = [] -%}
{%- set estimates = source('estimates', 'estimated_demand_fy2024').schema -%}
{%- for key, tables in var('c43_undeclared_baseline').warehouse.items() -%}
  {%- for table in tables -%}
    {%- do listed.append((estimates if key == 'estimates' else key) ~ '.' ~ table) -%}
  {%- endfor -%}
{%- endfor %}
with catalogue as (
    select n.nspname || '.' || c.relname as rel
    from pg_catalog.pg_class c
    join pg_catalog.pg_namespace n on n.oid = c.relnamespace
    where c.relkind in ('r', 'p', 'v', 'm', 'f')
      and n.nspname not in ('validation', 'information_schema')
      and left(n.nspname, 3) <> 'pg_'
      and not c.relispartition
      and not exists (
          select 1 from pg_catalog.pg_depend d
          where d.classid = 'pg_catalog.pg_class'::regclass and d.objid = c.oid and d.deptype = 'e'
      )
      and (n.nspname, c.relname) not in (('metadata', 'flyway_schema_history'), ('metadata', 'schema_migrations_before_flyway'),
                                         ('metadata', 'schema_migrations'))
      and not exists (
          select 1 from {{ source('canonical_catalog', 'v_table_classification') }} k
          where k.schema_name = n.nspname and k.table_name = c.relname and k.usage in ('evaluation_only', 'source')
      )
),
declared as (
    select distinct unnest(array[{% for r in declared | unique | sort %}'{{ r | replace("'", "''") }}'{{ ", " if not loop.last }}{% endfor %}]::text[]) as rel
),
listed as (
    select unnest(array[{% for r in listed | sort %}'{{ r | replace("'", "''") }}'{{ ", " if not loop.last }}{% endfor %}]::text[]) as rel
),
set_aside as (
    -- the copy's mark is set, the line's schema is one the copy withholds, and the server does not have it
    select l.rel from listed l
    where coalesce(current_setting('{{ var("ci_target").copy_setting }}', true) = '{{ var("ci_target").copy_value }}', false)
      and split_part(l.rel, '.', 1) in ({% for s in var('c43_withheld_on_copy') %}'{{ s }}'{{ ", " if not loop.last }}{% endfor %})
      and not exists (select 1 from pg_catalog.pg_namespace p where p.nspname = split_part(l.rel, '.', 1))
)
select 'undeclared, and not on the baseline list' as problem, c.rel as relation
from catalogue c
where not exists (select 1 from declared d where d.rel = c.rel)
  and not exists (select 1 from listed l where l.rel = c.rel)
union all
select 'on the baseline list and declared now: take its line off', l.rel
from listed l
where exists (select 1 from declared d where d.rel = l.rel)
union all
select 'on the baseline list and gone from the catalogue: take its line off', l.rel
from listed l
where not exists (select 1 from catalogue c where c.rel = l.rel)
  and not exists (select 1 from declared d where d.rel = l.rel)
  and not exists (select 1 from set_aside s where s.rel = l.rel)
union all
select 'the catalogue or the declarations are empty: the test would be looking at nothing', null
where not exists (select 1 from catalogue) or not exists (select 1 from declared)
