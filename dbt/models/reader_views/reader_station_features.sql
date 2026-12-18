-- canonical.station_features under the name its readers use: the model station_features as the prod target builds it, column for column, in the order
-- its readers have always had. dbt builds this view in canonical and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select node_id, utility, station_key, fiscal_year, product, run_id, mean_mw, peak_mw, peak_ts, min_mw, load_factor,
       summer_peak_mw, winter_peak_mw, peak_month, min_day_load_mw, gross_peak_mw, pv_mean_mw, pv_peak_mw, reverse_hours,
       reverse_max_mw, src, confidence, n_hours, computed_at
from {{ ref('station_features') }}
