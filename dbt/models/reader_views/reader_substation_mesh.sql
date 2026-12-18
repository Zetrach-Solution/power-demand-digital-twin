-- canonical.substation_mesh under the name its readers use: the model substation_mesh as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in canonical and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select utility, station_id, mesh_1km, mesh_500m
from {{ ref('substation_mesh') }}
