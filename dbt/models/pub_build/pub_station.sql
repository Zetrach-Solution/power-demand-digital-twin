-- pgdt_pub's pub.station for one publication run (#1524, epic #1395): the roster's columns from stg_pub__station_roster and the primary voltage from
-- stg_pub__station_primary_kv, one row per register station. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the
-- unsealed run whose id is in the environment (var pub_target.run_id_var). Incremental merge on (run_id, station_key), never fully refreshed: the
-- table belongs to its migration (migrate_pub_002), and pub_build_w may select it, insert into it and set the columns this model writes, never delete.
-- The merge clauses are in pub_build.yml: a matched row takes the stage's columns, a new station is inserted; another run's rows are not read.
-- The model never creates the table: without it there is nothing to merge into, and the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station merges into pub.station and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    r.station_key,
    r.utility,
    r.name,
    r.municipality,
    r.municipality_code,
    r.operating_capacity_mw,
    r.operating_capacity_source,
    r.rank_eligible_member,
    r.reverse_eligible,
    k.primary_kv
from {{ ref('stg_pub__station_roster') }} as r
left join {{ ref('stg_pub__station_primary_kv') }} as k on k.station_key = r.station_key
