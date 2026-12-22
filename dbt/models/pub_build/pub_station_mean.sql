-- pgdt_pub's pub.station_mean for one publication run (#1613, epic #1395): the means of the net and pv runs of stg_pub__station_series, taken in
-- float64 and stored as real (dt/publish/station_series.py, mean), one row per station of the run's series. Built by the pub target alone, in step 4
-- with pub_station_series, for the unsealed run whose id is in the environment (var pub_target.run_id_var). Incremental merge on (run_id,
-- station_key), never fully refreshed: the table belongs to its migration (migrate_pub_002), and pub_build_w may select it, insert into it and set
-- mean_net_mw and mean_pv_mw, never delete. The merge clauses are in pub_build.yml. The model never creates the table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station_mean', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_mean merges into pub.station_mean and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.station_key,
    s.mean_net_mw,
    s.mean_pv_mw
from {{ ref('stg_pub__station_series') }} as s
