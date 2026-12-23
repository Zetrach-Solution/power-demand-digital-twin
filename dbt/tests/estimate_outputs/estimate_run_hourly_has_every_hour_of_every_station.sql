-- Every station of the run has every hour of the fiscal year (#1389): the year is the run's own, read from its first hour (April starts the year), and
-- its hours come from the calendar (macros/fiscal_calendar.sql), as the engine's own grid does (substation_load.inputs.hours). The key test of
-- _estimate_outputs.yml finds an hour held twice; this one finds a station with an hour missing. Any row returned is a station and the count of hours it has.
with run_year as (
    select extract(year from min(hour)) - case when extract(month from min(hour)) < 4 then 1 else 0 end as fy
    from {{ ref('estimate_run_hourly') }}
)

select
    h.utility as utility,
    h.substation as substation,
    count(distinct h.hour) as hours
from {{ ref('estimate_run_hourly') }} as h
cross join run_year as y
group by h.utility, h.substation, y.fy
having count(distinct h.hour) <> {{ fiscal_year_hours('y.fy') }}
