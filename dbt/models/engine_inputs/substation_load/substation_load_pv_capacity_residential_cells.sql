-- The substation load engine's input pv_capacity_residential_cells: certified residential PV (below 10 kW) of each 1 km grid cell, in kW,
-- as the model pv_mesh_1km places it. Named by ref, as every reader of the residential PV names it (dbt/README.md), so dbt builds it first.
select
    mesh_1km::bigint               as mesh_code,
    pv_res_kw::double precision    as pv_kw
from {{ ref('pv_mesh_1km') }}
