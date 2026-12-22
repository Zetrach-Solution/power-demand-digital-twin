-- pgdt_pub's pub.station.primary_kv for one publication run (#1504, epic #1395): the stage's primary voltage of each register station, a late-arriving
-- attribute of a row load_station_roster.py has already written. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the
-- unsealed run whose id is in the environment (var pub_target.run_id_var). Incremental merge on (run_id, station_key), never fully refreshed: the
-- table belongs to its migration (migrate_pub_002) and to the roster loader, and pub_build_w may only select it and set this one column. The merge
-- clauses are in pub_build.yml: a matched row takes the stage's primary_kv and nothing else; a row of the stage the run does not hold is an error.
-- The model never creates the table: without it there is nothing to merge into, and the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key'], alias='station', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_primary_kv merges into the run's rows of pub.station and never creates the table: apply the migrations and load the roster first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    s.station_key,
    s.primary_kv
from {{ ref('stg_pub__station_primary_kv') }} as s
