-- Contract C4: the T1 stations of the decision layer are no more than the station features of the blind product. The T1 stations are the distinct
-- node_id of canonical.demand with valid_tier 'T1_measured', read through the view v_demand_tier (migrate_083, which holds every row of it); the
-- features are the rows of canonical.station_features with product 'v5_blind'. This test is C4's only form (#492; the tier is readable since #727).
-- Returns the two counts when the T1 stations are more.
with counts as (
    select (select count(distinct node_id) from {{ source('canonical_tier', 'v_demand_tier') }} where valid_tier = 'T1_measured') as t1_stations,
           (select count(*) from {{ source('canonical_inputs', 'station_features') }} where product = 'v5_blind') as feature_rows
)
select t1_stations, feature_rows
from counts
where not (t1_stations <= feature_rows)
