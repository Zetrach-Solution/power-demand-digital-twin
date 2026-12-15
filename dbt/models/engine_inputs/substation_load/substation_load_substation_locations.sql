-- The substation load engine's input substation_locations: the register's distribution substations (node type haihen), one row per station,
-- with its operating capacity, its location and the register's own source tag. A projection of the register with the engine's column types;
-- the row filter is the one that defines the distribution register (CLAUDE.md, the station-count ladder). No order: the reader sorts by the key.
select
    utility::text                  as utility,
    station_id::text               as station_id,
    station_name::text             as station_name,
    opcap_mva::double precision    as opcap_mva,
    lat::double precision          as lat,
    lon::double precision          as lon,
    source::text                   as source
from {{ source('estimates', 'substation_master') }}
where node_type = 'haihen'
