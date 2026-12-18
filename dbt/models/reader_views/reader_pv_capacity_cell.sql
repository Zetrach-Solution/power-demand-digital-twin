-- grid.pv_capacity_cell under the name its readers use: the model pv_capacity_cell as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select mesh_code, pv_res_kw, pv_com_kw
from {{ ref('pv_capacity_cell') }}
