-- Contract C2: the fill rate of the FY2024 power flows is at least 99.5 % in each of the ten areas. Per area, the estimation input's FY2024 rows over its
-- FY2024 devices times its FY2024 hours, as a percentage rounded to one decimal, as the runner's C2 computed it; this test is now C2's only form (#492).
-- The view is read once, into one hash aggregate: each row counts once under its device and once under its hour (no count(DISTINCT), which sorts per area and spilled
-- on ESI). A count of groups is a count of distinct values, and count(column) leaves a NULL key out as count(DISTINCT) does.
-- Returns each area below the floor, an area whose rate cannot be computed, and a row when the areas are not ten.
with g as materialized (
    select i.utility, x.per, x.equipment_id, x.ts, count(*) as n
    from {{ source('public_data', 'flow_estimation_input') }} i
    cross join lateral (values (1, i.equipment_id, null::timestamptz), (2, null, i.ts)) as x(per, equipment_id, ts)
    where i.fiscal_year = 2024
    group by 1, 2, 3, 4
),
fill as (
    select utility,
           round(100.0 * sum(n) filter (where per = 1)
                 / nullif(count(equipment_id) filter (where per = 1)::bigint * count(ts) filter (where per = 2), 0), 1) as fill_pct
    from g
    group by utility
)
select utility, fill_pct, null::bigint as n_areas
from fill
where fill_pct is null or fill_pct < 99.5
union all
select null, null, count(*)
from fill
having count(*) <> 10
