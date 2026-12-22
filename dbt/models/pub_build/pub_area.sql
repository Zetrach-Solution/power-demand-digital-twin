-- pgdt_pub's pub.area for one publication run (#1549, epic #1395): the ten areas of stg_pub__area, north to south. Built by the pub target alone
-- (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var pub_target.run_id_var). Incremental merge on
-- (run_id, utility), never fully refreshed: the table belongs to its migration (migrate_pub_002), and pub_build_w may select it, insert into it and set
-- the columns this model writes, never delete. The merge clauses are in pub_build.yml: a matched area takes the stage's names and order, a new one is
-- inserted; another run's rows are not read. The model never creates the table: without it there is nothing to merge into, and the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'utility'], alias='area', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_area merges into pub.area and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    a.utility,
    a.name_en,
    a.name_ja,
    a.north_south
from {{ ref('stg_pub__area') }} as a
