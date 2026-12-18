-- dim_substation (#1263): a canonical roster row, (utility, roster_official_code), stands for at most one substation, where a roster row is
-- matched at all. Returns each roster row that more than one substation took.
select utility, roster_official_code, count(*) as substations
from {{ ref('dim_substation') }}
where roster_official_code is not null
group by utility, roster_official_code
having count(*) > 1
