-- public_data.input_coverage under the name its readers use (dt/publish/freshness_rows.py, contract C15): the model input_coverage as the prod target builds it,
-- column for column, in the order its readers have always had. dbt builds this view in public_data and owns it (_reader_views__models.yml).
select utility, fiscal_year, n_rows, n_devices, min_ts, max_ts, loaded_at, refreshed_at
from {{ ref('input_coverage') }}
