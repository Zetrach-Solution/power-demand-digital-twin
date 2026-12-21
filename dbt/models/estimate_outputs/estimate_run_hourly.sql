-- One estimate run's hourly output, as the model's image wrote it to the run's scratch folder (#1389): every area's hourly_<AREA>.parquet, read in
-- place. A view of the estimate target alone (dbt_project.yml, models.pgdt.estimate_outputs), so the tests of _estimate_outputs.yml read the files
-- and store nothing of them. Each row carries the run id and the model version; the step record holds them to the run's own before it logs the files.
{{ config(materialized='view') }}

select
    h.utility as utility,
    h.substation as substation,
    h.hour as hour,
    h.net_load_mw as net_load_mw,
    h.gross_demand_mw as gross_demand_mw,
    h.pv_mw as pv_mw,
    h.run_id as run_id,
    h.model_version as model_version
from {{ source('estimate_run', 'hourly') }} as h
