-- grid.crosswalk_utility_area under the name its readers use: the model crosswalk_utility_area as the prod target builds it, column for column, in the
-- order its readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select mesh_code, utility_area
from {{ ref('crosswalk_utility_area') }}
