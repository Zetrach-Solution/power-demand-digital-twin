-- The substation load engine's input grid_cells: each 1 km grid cell (JIS third-order code, as an integer) and the service area it lies in,
-- from the mesh allocation. Only the cell and its area are read; the engine recomputes the assignment of cells to substations itself.
select
    mesh_code::bigint    as mesh_code,
    utility::text        as utility
from {{ source('canonical', 'mesh_substation_allocation') }}
