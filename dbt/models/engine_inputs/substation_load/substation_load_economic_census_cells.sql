-- The substation load engine's input economic_census_cells: the employees, manufacturing employees and establishments of each 1 km grid cell in
-- the Economic Census for Business Activity (e-Stat table T000918), renamed to the engine's columns. A suppressed value keeps its row with no value.
select
    mesh_1km::bigint                  as mesh_code,
    emp_total::double precision       as employees,
    emp_manu::double precision        as manufacturing_employees,
    estab_total::double precision     as establishments
from {{ source('public_data_engine_inputs', 'econ_census_mesh_1km') }}
