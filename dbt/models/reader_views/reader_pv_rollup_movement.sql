-- grid.pv_rollup_movement under the name its readers use: the model pv_rollup_movement as the prod target builds it, column for column, in the order
-- its readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select class, meshes, pv_res_kw, pv_res_moved, pv_com_kw, pv_com_moved
from {{ ref('pv_rollup_movement') }}
