-- The KPIs of one scenario run, served from the Iceberg lake into pgdt_pub's scenario.scenario_result_kpi (#1400, decision 0081 point 2).
-- Built by the lake target alone (dbt_project.yml, models.pgdt.scenario; macros/guards.sql, pgdt_assert_lake_target), for the run whose id the DAG
-- scenario_run puts in the environment. Incremental, append only, never fully refreshed: the table belongs to its migration (migrate_pub_202612211600),
-- and each build adds one run's rows. A second build of the same run adds nothing (the not exists below). The Iceberg table is read at the KPI
-- snapshot the run logged when var lake_target.kpi_snapshot_var names one, else at its current snapshot; the table is append-only either way.
-- The run id is checked to be a UUID before it enters the text, and the snapshot to be digits.
{{ config(materialized='incremental', incremental_strategy='append', full_refresh=false, on_schema_change='fail') }}
{%- set lake = var('lake_target') -%}
{%- set run_id = env_var(lake.run_id_var, '') -%}
{%- set snapshot = env_var(lake.kpi_snapshot_var, '') -%}
{%- if execute and not modules.re.match(lake.run_id_pattern, run_id) -%}
  {{ exceptions.raise_compiler_error(lake.run_id_var ~ " is not a scenario run id (a UUID)") }}
{%- endif -%}
{%- if execute and snapshot and not modules.re.match('^[0-9]+$', snapshot) -%}
  {{ exceptions.raise_compiler_error(lake.kpi_snapshot_var ~ " is not an Iceberg snapshot id") }}
{%- endif %}

with lake_kpi as (
    select * from {{ source('scenario_lake', 'scenario_result_kpi') }}{% if snapshot %} at (version => {{ snapshot }}){% endif %}
)

select
    cast(k.run_id as uuid) as run_id,
    k.scenario_version as scenario_version,
    k.station_id as station_id,
    k.kpi as kpi,
    k.value as value
from lake_kpi as k
where k.run_id = '{{ run_id }}'
{%- if is_incremental() %}
    and not exists (select 1 from {{ this }} as served where served.run_id = cast('{{ run_id }}' as uuid))
{%- endif %}
