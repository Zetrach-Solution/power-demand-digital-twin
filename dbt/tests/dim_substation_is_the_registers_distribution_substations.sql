-- dim_substation (#1263): its (utility, register_station_id) set is the register's set of distribution substations (node_type 'haihen'), no more
-- and no fewer, so the dimension's rung of the station-count ladder is the register's (docs/DATA_CONTRACT.md section 2).
-- Returns each key on one side only, with the side it is missing from.
with register as (
    select utility, station_id
    from {{ source('estimates', 'substation_master') }}
    where node_type = 'haihen'
),
dim as (
    select utility, register_station_id as station_id
    from {{ ref('dim_substation') }}
)
select utility, station_id, 'missing from dim_substation' as side
from (select * from register except select * from dim) as only_register
union all
select utility, station_id, 'missing from the register' as side
from (select * from dim except select * from register) as only_dim
