-- grid.substation_pv_area_weighted under the name its readers use: the model substation_pv_area_weighted as the prod target builds it, column for
-- column, in the order its readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select utility, station_id, station_key, pv_res_kw, pv_com_kw, pv_total_kw
from {{ ref('substation_pv_area_weighted') }}
