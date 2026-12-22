-- pgdt_pub's pub.station_series for one publication run (#1613, epic #1395): the net, gross and pv float16 runs of stg_pub__station_series, one row per
-- station whose card draws a line. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run whose id is in the
-- environment (var pub_target.run_id_var), in step 4 after the roster (RUNBOOK's pub build); step 5's models read the table. Incremental merge on
-- (run_id, station_key), never fully refreshed: the table belongs to its migration (migrate_pub_002), and pub_build_w may select it, insert into it and
-- set net, gross and pv, never delete. The merge clauses are in pub_build.yml: a matched station takes the stage's three runs, a new one is inserted;
-- another run's rows are not read. The model never creates the table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station_series', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_series merges into pub.station_series and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.station_key,
    s.net,
    s.gross,
    s.pv
from {{ ref('stg_pub__station_series') }} as s
