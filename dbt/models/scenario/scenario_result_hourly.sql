-- The hourly delta of one scenario run, served from the Iceberg lake into pgdt_pub's scenario.scenario_result_hourly (#1564, decision 0081 point 2).
-- Built as scenario_result_kpi.sql is: by the lake target alone, for the run whose id the DAG scenario_run puts in the environment, checked to be a
-- UUID; incremental, append only, never fully refreshed (the table belongs to migrate_pub_202612230200); a second build of the same run adds nothing.
-- The Iceberg table is append-only and filtered to the run, so it is read at its current snapshot (the DAG's snapshot variable names the KPI table's).
-- The curtailment profiles (#1704) are null in a run the lake holds from before them; migrate_pub_202612231500 adds their columns.
-- So is the storage operating profile (#1832); migrate_pub_202612232100 adds its columns.
-- A run of more distinct stations than var lake_target.hourly_stations_max serves no hourly row at all, never part of a run; its KPIs are unaffected.
{{ config(materialized='incremental', incremental_strategy='append', full_refresh=false, on_schema_change='fail') }}
{%- set lake = var('lake_target') -%}
{%- set run_id = env_var(lake.run_id_var, '') -%}
{%- if execute and not modules.re.match(lake.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(lake.run_id_var ~ " is not a scenario run id (a UUID)") }}
{%- endif %}

with lake_hourly as (
    select * from {{ source('scenario_lake', 'scenario_result_hourly') }}
    where run_id = '{{ run_id }}'
)

select
    cast(h.run_id as uuid) as run_id,
    h.scenario_version as scenario_version,
    h.station_id as station_id,
    h.hour as hour,
    h.net_flow_kw as net_flow_kw,
    h.demand_kw as demand_kw,
    h.pv_kw as pv_kw,
    h.pv_curtailed_kw as pv_curtailed_kw,
    h.load_curtailed_kw as load_curtailed_kw,
    h.storage_kw as storage_kw,
    h.storage_soc_kwh as storage_soc_kwh
from lake_hourly as h
where (select count(distinct station_id) from lake_hourly) <= {{ lake.hourly_stations_max | int }}
{%- if is_incremental() %}
    and not exists (select 1 from {{ this }} as served where served.run_id = cast('{{ run_id }}' as uuid))
{%- endif %}
