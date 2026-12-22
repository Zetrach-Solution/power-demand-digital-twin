-- pgdt_pub's pub.station_headroom for one publication run (#1671, epic #1395): each register station's reverse-flow headroom, the stage's rows of tbl
-- station_headroom, from the base case's Iceberg table. Built by the pub target alone (macros/guards.sql, pgdt_assert_pub_target), for the unsealed run
-- whose id is in the environment (var pub_target.run_id_var), in step 6, after the DAG scenario_run with base_run has written the run to the lake (tag
-- pub_after_headroom, RUNBOOK's pub build). Incremental merge on (run_id, station_key, kind), never fully refreshed: the table belongs to its migration
-- (migrate_pub_002), and pub_build_w may select it, insert into it and set its value columns, never delete. The merge clauses are in pub_build.yml.
-- The model never creates the table: without it the build stops here.
{{ config(materialized='incremental', incremental_strategy='merge', unique_key=['run_id', 'station_key', 'kind'], alias='station_headroom', full_refresh=false) }}
{%- set pub = var('pub_target') -%}
{%- set run_id = env_var(pub.run_id_var, '') -%}
{%- if execute and not modules.re.match(pub.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
{%- endif %}
{%- if execute and not is_incremental() -%}
  {{ exceptions.raise_compiler_error("pub_station_headroom merges into pub.station_headroom and never creates the table: apply the migrations first") }}
{%- endif %}

select
    cast('{{ run_id }}' as varchar) as run_id,
    h.station_key,
    h.kind,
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
    h.member_reason,
    h.as_of,
    h.claim_id
from {{ ref('stg_pub__headroom') }} as h
where h.tbl = 'station_headroom'
