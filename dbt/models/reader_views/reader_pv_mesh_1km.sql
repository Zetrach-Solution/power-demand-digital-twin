-- public_data.pv_mesh_1km under the name its readers use: the model pv_mesh_1km as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in public_data and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select mesh_1km, pv_res_kw, city_key, method
from {{ ref('pv_mesh_1km') }}
