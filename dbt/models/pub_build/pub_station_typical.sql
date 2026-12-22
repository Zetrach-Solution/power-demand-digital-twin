-- pgdt_pub's pub.station_typical for one publication run (#1569, epic #1395): the rows of stg_pub__station_typical, 24 per station of the run's series.
-- Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the environment (var
-- pub_target.run_id_var), after the run's series are loaded (tag pub_after_series, RUNBOOK's pub build). Incremental merge on (run_id, station_key,
-- month, daytype), never fully refreshed: the table belongs to its migration (migrate_pub_002), and pub_build_w may select it, insert into it and set
-- net, gross and pv, never delete. The merge clauses are in pub_build.yml: a matched row takes the stage's three arrays, a new one is inserted; another
-- run's rows are not read. The model never creates the table: without it there is nothing to merge into, and the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key', 'month', 'daytype'], alias='station_typical',
          full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_typical merges into pub.station_typical and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    t.station_key,
    t.month,
    t.daytype,
    t.net,
    t.gross,
    t.pv
from {{ ref('stg_pub__station_typical') }} as t
