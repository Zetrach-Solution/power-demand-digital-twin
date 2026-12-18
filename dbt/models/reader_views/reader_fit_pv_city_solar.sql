-- staging.fit_pv_city_solar under the name its readers use: the model fit_pv_city_solar as the prod target builds it, column for column, in the order
-- its readers have always had. dbt builds this view in staging and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select city_key, res_kw, com_kw, res_cnt, com_cnt
from {{ ref('fit_pv_city_solar') }}
