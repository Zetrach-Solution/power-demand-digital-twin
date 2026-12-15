-- The substation load engine's input area_pv_potential: the hourly potential PV of each utility area in fiscal year 2024, the engine's year, before
-- curtailment. Read through the view that holds the generator's table (dbt/grants.yml, views_by_migration). hour is the start of the hour in Japan
-- time without a zone, as the engine's files store it: the warehouse's time zone is Asia/Tokyo, so the cast gives Japan time whether the column
-- carries a zone or not.
select
    utility::text                       as utility,
    ts::timestamp                       as hour,
    pv_potential_mw::double precision   as pv_potential_mw
from {{ source('canonical_engine_inputs', 'v_pv_regional_gen') }}
where fy = 'FY2024'
