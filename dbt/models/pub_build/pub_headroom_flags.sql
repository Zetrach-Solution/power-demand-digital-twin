-- pgdt_pub's pub.headroom_flags for one publication run (#1671, epic #1395): the basis marker and the full reason of each station, both kinds, the
-- stage's rows of tbl headroom_flags, from the base case's Iceberg table. Built by the pub target alone, in step 6 with pub_station_headroom, for the
-- unsealed run whose id is in the environment (var pub_target.run_id_var). Incremental merge on (run_id, station_key, kind), never fully refreshed: the
-- table belongs to its migrations (migrate_pub_002, moved by migrate_pub_006), and pub_build_w may select it, insert into it and set basis and reason,
-- never delete. The merge clauses are in pub_build.yml. The model never creates the table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key', 'kind'], alias='headroom_flags', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_headroom_flags merges into pub.headroom_flags and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    h.station_key,
    h.kind,
    h.basis,
    h.reason
from {{ ref('stg_pub__headroom') }} as h
where h.tbl = 'headroom_flags'
