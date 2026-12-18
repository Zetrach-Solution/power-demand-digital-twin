-- canonical.mesh_city_map under the name its readers use: the model mesh_city_map as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in canonical and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select mesh_1km, city_code, city_key, method
from {{ ref('mesh_city_map') }}
