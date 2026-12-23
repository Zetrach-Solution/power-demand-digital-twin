-- pgdt_pub's metadata.build_definition for one publication run (#1557, #1580, #1591, #1609, #1671, epic #1395): the rows of stg_pub__legend_scale, the
-- run's legend scale, of stg_pub__service_area_definition, the run's service-area definitions, of stg_pub__frames_definition, the run's member-frame
-- definitions (frames_*: the API reads their hashes, and no loader reads one before the seal; pub_frames_hash_is_recorded holds them to the served
-- frames), of stg_pub__lens_definition, the run's lens definitions (lens_*, lens_inputs_sha256 among them, which the API reads), and of
-- stg_pub__headroom_definition, the headroom map's scale and gridlines, and of stg_pub__build_values, the run's build values, named choices and
-- estimate run ids (#1791; stg_pub__build_values_stops holds every other name of the run to a stage). Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for
-- the unsealed run whose id is in the environment (var pub_target.run_id_var), after the run's headroom is in the lake (tag pub_after_headroom,
-- RUNBOOK's pub build, step 6). Incremental merge on (run_id, name), never fully refreshed: the table
-- belongs to its migration (migrate_pub_001) and the seal writes it too, and pub_build_w may select it and insert into it, never update or delete. The merge
-- clauses are in pub_build.yml: a definition the run does not hold is inserted and one it holds is left as it is, never overwritten; another run's
-- rows and other names are not read. The model never creates the table: without it there is nothing to merge into, and the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'name'], alias='build_definition', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_build_definition merges into metadata.build_definition and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__legend_scale') }} as d
union all
select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__service_area_definition') }} as d
union all
select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__frames_definition') }} as d
union all
select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__lens_definition') }} as d
union all
select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__headroom_definition') }} as d
union all
select
    cast('{{ run_id }}' as varchar) as run_id,
    d.name,
    d.value,
    d.unit
from {{ ref('stg_pub__build_values') }} as d
