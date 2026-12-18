-- grid.pv_rollup_report under the name its readers use: the model pv_rollup_report as the prod target builds it, column for column, in the order its
-- readers have always had. dbt builds this view in grid and owns it (_reader_views__models.yml: schema, alias, contract, grants).
select item, pv_res_kw, pv_com_kw, note
from {{ ref('pv_rollup_report') }}
