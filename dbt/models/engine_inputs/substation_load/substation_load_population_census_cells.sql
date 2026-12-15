-- The substation load engine's input population_census_cells: the 2020 Population Census households of each 1 km grid cell. A suppressed
-- cell keeps its row with no value, as the census table holds it.
select
    mesh_1km::bigint                as mesh_code,
    households::double precision    as households
from {{ source('public_data_fit_census', 'census_mesh_1km') }}
