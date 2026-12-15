-- The substation load engine's input capacity_tables: the utilities' published capacity lists, one row per station of a list, with its voltages
-- and capacities. A projection of the capacity lists with the engine's column types: the two capacities become double precision. No row filter:
-- the engine applies its own rules to the voltages and capacities. No order: the reader sorts by the key.
select
    utility::text                  as utility,
    official_code::text            as official_code,
    name::text                     as name,
    pri_kv::text                   as pri_kv,
    sec_kv::text                   as sec_kv,
    equip_mw::double precision     as equip_mw,
    opcap_mw::double precision     as opcap_mw
from {{ source('canonical_engine_inputs', 'haihen_roster') }}
