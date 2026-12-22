-- pgdt_pub's pub_internal.station_internal for one publication run (#1524, epic #1395): the internal columns of stg_pub__station_roster, one row per
-- register station. Built by the pub target alone, in the one other schema it admits (var pub_target.internal_schema, named in pub_build.yml and
-- admitted by macros/guards.sql generate_schema_name), for the
-- unsealed run in the environment. Incremental merge on (run_id, station_key), never fully refreshed: the table belongs to its migration
-- (migrate_pub_002), and pub_build_w may select it, insert into it and set the columns this model writes, never delete. The merge clauses are in
-- pub_build.yml: a matched row takes the stage's columns, a new station is inserted. The model never creates the table.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station_internal', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_internal merges into pub_internal.station_internal and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    r.station_key,
    r.validation_tier,
    r.layer,
    r.series_basis,
    r.ineligible_reason,
    r.rank_eligible_strict,
    r.load_eligible,
    r.radius_km
from {{ ref('stg_pub__station_roster') }} as r
