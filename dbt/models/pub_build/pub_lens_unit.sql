-- pgdt_pub's pub.lens_unit for one publication run (#1609, epic #1395): the units of the municipality and prefecture lenses of stg_pub__lens. Built by
-- the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var pub_target.run_id_var),
-- after the run's series are loaded (tag pub_after_series, RUNBOOK's pub build). Incremental merge on (run_id, lens, unit_index), never fully
-- refreshed: the table belongs to its migration (migrate_pub_009), and pub_build_w may select it, insert into it and set its eight value columns, never
-- unit_key and never delete. The merge clauses are in pub_build.yml: a matched unit takes the stage's values, a new one is inserted; another run's rows
-- are not read. The geometry goes over as JSON into jsonb. The model never creates the table: without it there is nothing to merge into, and the build
-- stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'lens', 'unit_index'], alias='lens_unit', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_lens_unit merges into pub.lens_unit and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    u.lens,
    u.unit_index,
    u.unit_key,
    u.name_ja,
    u.parent,
    u.grain,
    u.coverage_demand,
    u.coverage_pv,
    u.centre_lon,
    u.centre_lat,
    u.geometry
from {{ ref('stg_pub__lens') }} as u
