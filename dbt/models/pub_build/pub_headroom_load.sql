-- pgdt_pub's pub.headroom_load for one publication run (#1671, epic #1395): the load headroom of each station that has a load value, the stage's rows
-- of tbl headroom_load, from the base case's Iceberg table. Built by the pub target alone, in step 6 with pub_station_headroom, for the unsealed run whose
-- id is in the environment (var pub_target.run_id_var). Incremental merge on (run_id, station_key), never fully refreshed: the table belongs to its
-- migrations (migrate_pub_002, moved by migrate_pub_006), and pub_build_w may select it, insert into it and set its value columns, never delete. The
-- merge clauses are in pub_build.yml. The model never creates the table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='headroom_load', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_headroom_load merges into pub.headroom_load and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    h.station_key,
    h.operating_capacity_mw,
    h.operating_capacity_source,
    h.reached90,
    h.exceeds_capacity,
    h.long_feeder_likely,
    h.median,
    h.hours_above,
    h.lowest_hour,
    h.lowest_value,
    h.duration_curve,
    h.as_of,
    h.claim_id
from {{ ref('stg_pub__headroom') }} as h
where h.tbl = 'headroom_load'
