-- The substation dimension (decision 0082 point 7, #1263): one row per distribution substation of the register (node_type 'haihen'), its permanent
-- key, its codes in every source, and each capacity concept once, in a column named by its meaning and its unit. A conformed dimension in silver,
-- built by dbt alone; nothing reads it yet.
-- The key: substation_id, dbt_utils' surrogate key of the register key (utility, station_id). Never derived from a name.
-- The match rule: a register station takes the canonical roster's columns when exactly one roster row of the same utility names it as its
-- legacy_sid. Otherwise the roster's columns stay null and dim_substation_match_exception holds the case. Never a join on names or norm2.
-- Operating capacity is the register's (the Lead's ruling of 2026-12-18): opcap_mva, filed in MVA and read as MW, null unless positive, as
-- dt/publish/station_roster.py reads it. Equipment and available capacity, and the list's date, are the roster's.
-- The location is the register's point (lon, lat), the one the map and the service areas use. Its coordinate source is the matched roster row's
-- src_coord where that row's point is the register's within 1e-6 degrees on both axes, else null; dim_substation_match_exception holds every
-- located station without one (coordinate_not_traced).
with register as (
    select utility, station_id, opcap_mva, lon, lat
    from {{ source('estimates', 'substation_master') }}
    where node_type = 'haihen'
),
roster as (
    select r.*, count(*) over (partition by r.utility, r.legacy_sid) as rows_per_station
    from {{ source('canonical_engine_inputs', 'haihen_roster') }} as r
    where r.legacy_sid is not null
),
matched as (
    select * from roster where rows_per_station = 1
)
select
    {{ dbt_utils.generate_surrogate_key(['g.utility', 'g.station_id']) }}::text      as substation_id,
    g.utility::text                                                                   as utility,
    g.station_id::text                                                                as register_station_id,
    (g.utility || ':' || g.station_id)::text                                          as node_id,
    (g.utility || '/' || g.station_id)::text                                          as station_key,
    m.official_code::text                                                             as roster_official_code,
    m.roster_no::integer                                                              as roster_no,
    m.national_id::integer                                                            as national_id,
    (case when g.opcap_mva > 0 then g.opcap_mva end)::numeric                         as operating_capacity_mw,
    m.equip_mw::numeric                                                               as equipment_capacity_mw,
    m.src_capacity::text                                                              as equipment_capacity_source_id,
    m.aki_mw::numeric                                                                 as available_capacity_mw,
    m.src_aki::text                                                                   as available_capacity_source_id,
    m.doc_date::date                                                                  as capacity_list_date,
    g.lon::double precision                                                           as longitude,
    g.lat::double precision                                                           as latitude,
    (case when abs(m.lon - g.lon) <= 1e-6 and abs(m.lat - g.lat) <= 1e-6
          then nullif(m.src_coord, '') end)::text                                     as coordinate_source_id
from register as g
left join matched as m
    on m.utility = g.utility
   and m.legacy_sid = g.station_id
