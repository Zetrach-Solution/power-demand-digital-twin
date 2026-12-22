-- pgdt_pub's pub_internal.station_rank_strict for one publication run (#1598, epic #1395): the strict set's rows of stg_pub__station_rank. Built by the pub
-- target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var pub_target.run_id_var), after the run's
-- series are loaded (tag pub_after_series, RUNBOOK's pub build). Incremental merge on (run_id, station_key), never fully refreshed: the table belongs to
-- its migration (migrate_pub_002), and pub_build_w may select it, insert into it and set rank, never delete. The merge clauses are in pub_build.yml: a
-- matched station takes the stage's rank, a new one is inserted; another run's rows are not read. The model never creates the table.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station_rank_strict', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_rank_strict merges into pub_internal.station_rank_strict and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    r.station_key,
    r.rank
from {{ ref('stg_pub__station_rank') }} as r
where r.rank_set = 'strict'
