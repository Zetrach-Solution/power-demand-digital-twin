-- The substation load engine's input pv_capacity_commercial_cells: certified commercial PV (10 kW and above) of each 1 km grid cell, in kW,
-- placed by each facility's geocoded address, for every fiscal year the cells hold (#1963); the export binds one year.
select
    mesh_1km::bigint               as mesh_code,
    pv_com_kw::double precision    as pv_kw,
    fiscal_year::integer           as fiscal_year
from {{ source('public_data', 'pv_capacity_commercial_cells') }}
