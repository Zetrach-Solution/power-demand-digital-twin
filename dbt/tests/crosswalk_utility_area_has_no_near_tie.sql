-- singular: a tolerance comparison of the two largest per-cell sums of a source, ranked by a window; no generic test ranks aggregates.
-- A cell goes to the utility with the largest share, and a tie to the lower name. The shares are double precision sums, so where the two largest are
-- within 1e-12 relative of each other, which one is larger can depend on the order the overlaps are added in, and a rebuild could move the cell.
-- Any row returned is such a cell, with its two largest shares and the area the model gave it. 1e-12 is the relative tolerance for a
-- floating-point aggregate (the Lead's decision of 2026-11-19, first written out in migrate_063).
with shares as (
    select mesh_code, utility, sum(overlap_area_m2) as share,
           row_number() over (partition by mesh_code order by sum(overlap_area_m2) desc, utility) as pos
    from {{ source('grid', 'crosswalk_substation') }}
    group by mesh_code, utility
)
select a.mesh_code, a.utility as first_utility, a.share as first_share, b.utility as second_utility, b.share as second_share, u.utility_area as model_utility_area
from shares a
join shares b on b.mesh_code = a.mesh_code and b.pos = 2
join {{ ref('crosswalk_utility_area') }} u on u.mesh_code = a.mesh_code
where a.pos = 1
  and a.share - b.share <= 1e-12 * a.share
