-- Each estimate run's annual totals by area (#1389): total demand, PV and net flow, in MWh, and the hours of reverse flow (net flow below zero),
-- counted and never dropped. One row per run and area, appended when the run's output passes its tests, so the table is the history of checked runs
-- that the run-over-run test (elementary, _estimate_outputs.yml) computes its anomaly band from. Incremental and never fully refreshed: the guard
-- refuses --full-refresh on the estimate target (macros/guards.sql), and a second build of the same run adds nothing (the not exists below).
{{ config(materialized='incremental', incremental_strategy='append', full_refresh=false, on_schema_change='fail') }}

with hourly as (
    select * from {{ ref('estimate_run_hourly') }}
)

select
    h.run_id as run_id,
    h.utility as utility,
    max(h.model_version) as model_version,
    cast(now() as timestamp) as recorded_at,
    count(distinct h.substation) as stations,
    sum(h.gross_demand_mw) as total_demand_mwh,
    sum(h.pv_mw) as pv_mwh,
    sum(h.net_load_mw) as net_flow_mwh,
    count(*) filter (where h.net_load_mw < 0) as reverse_flow_hours
from hourly as h
{%- if is_incremental() %}
where not exists (select 1 from {{ this }} as recorded where recorded.run_id = h.run_id)
{%- endif %}
group by h.run_id, h.utility
