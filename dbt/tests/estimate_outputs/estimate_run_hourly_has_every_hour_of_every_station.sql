-- Every station of the run has every hour of the fiscal year (#1389): var estimate_target.hours_per_station, the engine's own year
-- (substation_load.inputs.HOURS). The key test of _estimate_outputs.yml finds an hour held twice; this one finds a station with an hour missing.
-- Any row returned is a station and the count of hours it has.
select
    h.utility as utility,
    h.substation as substation,
    count(distinct h.hour) as hours
from {{ ref('estimate_run_hourly') }} as h
group by h.utility, h.substation
having count(distinct h.hour) <> {{ var('estimate_target').hours_per_station }}
