-- canonical.substation_pv, the engine's PV input, under the name its readers use: the model substation_pv as the prod target builds it, column for
-- column, in the order its readers have always had. dbt builds this view in canonical and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select utility, station_id, pv_res_kw, pv_com_kw, pv_total_kw, n_com_mesh
from {{ ref('substation_pv') }}
