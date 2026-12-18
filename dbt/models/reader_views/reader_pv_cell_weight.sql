-- grid.pv_cell_weight under the name its readers use: the model pv_cell_weight as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select utility_area, mesh_code, cap_kw, w_cell, native_resolution, derivation, basis_source
from {{ ref('pv_cell_weight') }}
